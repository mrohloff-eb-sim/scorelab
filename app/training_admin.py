"""Local training jobs with durable progress and explicit checkpoint activation."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import traceback
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from research.feedback import reviewed_coverage, reviewed_rows


class TrainingRequest(BaseModel):
    # Bound one interactive CPU job while allowing longer experiments from the CLI.
    epochs: int = Field(default=3, ge=1, le=100)


@contextmanager
def _database(data):
    folder = data / "candidates"
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "admin-jobs.sqlite3", timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, created_at TEXT NOT NULL, mode TEXT NOT NULL,
            status TEXT NOT NULL, stage TEXT NOT NULL, epochs INTEGER NOT NULL,
            epoch INTEGER DEFAULT 0, validation TEXT, counts TEXT, error TEXT,
            checkpoint_hash TEXT)""")
        # A multi-process server still admits just one interactive job at a time.
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_admin_job ON jobs((1))
                      WHERE status IN ('queued','running')""")
        with db:
            yield db


def _folder(data, job_id):
    return data / "candidates" / "admin" / job_id


def _timestamp():
    return datetime.now(timezone.utc).isoformat()


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@lru_cache(maxsize=8)
def _model_version(path, identity):
    # A new inode or a changed file invalidates the cached digest between admin polls.
    return _hash(path)


def _job(row):
    # Convert the two nested JSON fields once for both polling and candidate history.
    item = dict(row)
    for field in ("counts", "validation"):
        item[field] = json.loads(item[field]) if item[field] else None
    item.pop("checkpoint_hash")
    return item


def _reconcile(db, data):
    """Report a dead worker even after a hard shutdown or web-server restart."""
    row = db.execute("SELECT id,status,created_at FROM jobs WHERE status IN ('queued','running')").fetchone()
    if not row:
        return
    if row["status"] == "queued":
        age = datetime.now(timezone.utc) - datetime.fromisoformat(row["created_at"])
        if age.total_seconds() < 60:
            return  # The worker may still be starting its interpreter.
    # An OS-released SQLite write lock is portable and cannot be fooled by PID reuse.
    path = _folder(data, row["id"]) / "worker.sqlite3"
    if path.parent.is_dir():
        with closing(sqlite3.connect(path, timeout=0)) as lease:
            try:
                lease.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc):
                    return
                raise
    db.execute("""UPDATE jobs SET status='failed',stage='Interrupted',error=?
                  WHERE id=? AND status IN ('queued','running')""",
               ("The training worker stopped before publishing a candidate. Start another run.", row["id"]))


def _snapshot(data, model, target, bundled):
    configured = target != (data / "models" / "active.pt").resolve()
    active_hash = None
    if model.is_file():
        stat = model.stat()
        active_hash = _model_version(model, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    if not active_hash:
        source = "none"
    elif model == bundled:
        source = "bundled"
    else:
        source = "configured" if configured else "local"
    with _database(data) as db:
        db.execute("BEGIN IMMEDIATE")
        _reconcile(db, data)
        latest = db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone()
        busy = bool(latest and latest["status"] in ("queued", "running"))
        candidates = []
        for row in db.execute("SELECT * FROM jobs WHERE status='succeeded' ORDER BY rowid DESC"):
            item = _job(row)
            active = row["checkpoint_hash"] == active_hash
            candidates.append({**item, "active": active, "can_activate": not (active or busy or configured)})
    coverage = reviewed_coverage(data)
    return {"ml_available": find_spec("torch") is not None, "activation_pinned": configured, "model": {"source": source,
            "version": active_hash[:12] if active_hash else None}, "eligible_reviews": coverage["regions"],
            "review_coverage": coverage,
            "job": _job(latest) if latest else None, "candidates": candidates}


def _launch(data, job_id):
    # A worker has its own interpreter so training never blocks HTTP editing or scan requests.
    folder = _folder(data, job_id)
    with (folder / "training.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "app.training_admin", str(data), job_id],
                                   cwd=Path(__file__).resolve().parents[1], stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    Thread(target=process.wait, daemon=True).start()


def _start(data, get_model, epochs):
    if find_spec("torch") is None:
        raise HTTPException(503, "Install requirements-ml.txt in the environment running ScoreLab.")
    job_id = uuid.uuid4().hex
    folder = _folder(data, job_id)
    with _database(data) as db:
        db.execute("BEGIN IMMEDIATE")
        _reconcile(db, data)
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
            raise HTTPException(409, "A training job is already running.")
        model = get_model()
        mode = "retrain" if model.is_file() else "create"
        folder.mkdir(parents=True)
        try:
            if mode == "retrain":
                # Keep the parent weights stable even if the configured file changes later.
                shutil.copyfile(model, folder / "parent.pt")
            db.execute("""INSERT INTO jobs(id,created_at,mode,status,stage,epochs)
                          VALUES (?,?,?,'queued','Queued',?)""", (job_id, _timestamp(), mode, epochs))
        except BaseException:
            shutil.rmtree(folder)
            raise
        queued = _job(db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())
    try:
        _launch(data, job_id)
    except OSError as exc:
        _fail(data, job_id, exc)
        raise HTTPException(500, "Could not start the training process.") from exc
    return queued


def _fail(data, job_id, exc):
    with _database(data) as db:
        db.execute("UPDATE jobs SET status='failed',stage='Failed',error=? WHERE id=?",
                   (f"{type(exc).__name__}: {exc}"[:1200], job_id))


def _synthetic(data):
    from scanner.generate import generate
    cache = data / "candidates" / "admin-synthetic-snippets-v1"
    if not (cache / "manifest.jsonl").is_file():
        # Generate to a temporary directory, so an interrupted run leaves no partial cache.
        with tempfile.TemporaryDirectory(dir=cache.parent) as temp:
            built = Path(temp) / "dataset"
            generate(built, pieces=24, seed=613, variants=2, snippets=True)
            built.rename(cache)
    return cache / "manifest.jsonl"


def run_worker(data, job_id):
    """Capture eligible reviews, fit the candidate, then publish its validation metrics."""
    from research.loop import assemble
    folder = _folder(data, job_id)
    with closing(sqlite3.connect(folder / "worker.sqlite3", timeout=0)) as lease:
        lease.execute("BEGIN IMMEDIATE")
        try:
            with _database(data) as db:
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                if not row or row["status"] != "queued":
                    return
                db.execute("UPDATE jobs SET status='running',stage='Preparing dataset' WHERE id=?", (job_id,))
            # Fit only training rows; validation picks the epoch and test stays outside the trainer.
            counts = {name: 0 for name in ("train", "val", "test", "verified_train", "verified_val", "verified_test")}
            rows, _ = assemble(data, _synthetic(data), reviewed_rows(data), review_counts=counts)
            manifest = folder / "train-val.jsonl"
            with manifest.open("w", encoding="utf-8") as fit, (folder / "held-out.jsonl").open("w", encoding="utf-8") as held:
                for example in rows:
                    split = example["split"]
                    counts[split] += 1
                    if any(item.get("verified") is True for item in example.get("provenance", [])):
                        counts["verified_" + split] += 1
                    print(json.dumps(example, ensure_ascii=False), file=held if split == "test" else fit)
            if not counts["train"] or not counts["val"]:
                raise ValueError("The dataset needs independent training and validation groups.")
            with _database(data) as db:
                db.execute("UPDATE jobs SET stage='Training',counts=? WHERE id=?", (json.dumps(counts), job_id))
            from scanner import train
            from scanner.infer import load_model
            checkpoint = folder / "candidate.pt"
            args = ["--manifest", str(manifest), "--output", str(checkpoint), "--epochs", str(row["epochs"])]
            if row["mode"] == "retrain":
                args.extend(["--init-checkpoint", str(folder / "parent.pt"), "--lr", "0.00015"])

            def progress(event):
                # Retain the validation result of the checkpoint saved for this run.
                with _database(data) as db:
                    db.execute("""UPDATE jobs SET epoch=?,validation=COALESCE(?,validation) WHERE id=?""",
                               (event["epoch"], json.dumps(event["validation"]) if event["saved_checkpoint"] else None,
                                job_id))

            train.main(args, on_epoch=progress)
            load_model(checkpoint)  # Only a checkpoint accepted by the scanner can be activated.
            with _database(data) as db:
                db.execute("UPDATE jobs SET status='succeeded',stage='Candidate ready',checkpoint_hash=? WHERE id=?",
                           (_hash(checkpoint), job_id))
        except Exception as exc:
            traceback.print_exc()
            _fail(data, job_id, exc)


def _activate(data, target, job_id):
    if target != (data / "models" / "active.pt").resolve():
        raise HTTPException(409, "SCORELAB_MODEL pins an external checkpoint. Clear it to activate a local candidate.")
    with _database(data) as db:
        db.execute("BEGIN IMMEDIATE")
        _reconcile(db, data)
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running')").fetchone():
            raise HTTPException(409, "Wait for the running training job to finish.")
        row = db.execute("SELECT * FROM jobs WHERE id=? AND status='succeeded'", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Completed training candidate not found.")
        candidate = _folder(data, row["id"]) / "candidate.pt"
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            staged = Path(handle.name)
        try:
            # Hash the actual staged bytes, then atomically switch the app's active checkpoint.
            if not candidate.is_file():
                raise HTTPException(409, "The candidate checkpoint is missing.")
            shutil.copyfile(candidate, staged)
            if _hash(staged) != row["checkpoint_hash"]:
                raise HTTPException(409, "The candidate checkpoint changed since training.")
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)


def training_router(data_dir, current_model, active_target, bundled_model):
    """Use the same model selection and data directory as the editor's scanner."""
    router = APIRouter(prefix="/api/admin/training")

    @router.get("")
    def status():
        return _snapshot(data_dir(), current_model(), active_target(), bundled_model())

    @router.post("/jobs", status_code=202)
    def start(body: TrainingRequest):
        return _start(data_dir(), current_model, body.epochs)

    @router.post("/candidates/{job_id}/activate")
    def activate(job_id: str):
        _activate(data_dir(), active_target(), job_id)
        return status()

    return router


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("job_id", type=lambda value: uuid.UUID(value).hex)
    args = parser.parse_args()
    run_worker(args.data.resolve(), args.job_id)
