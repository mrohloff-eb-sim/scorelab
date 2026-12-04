"""Fit reviewable mark-reader candidates while the existing scanner stays available."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import uuid

from fastapi import APIRouter, HTTPException

from . import store
from .mark_reviews import export_reviews, mark_checkpoint


@contextmanager
def _lease(root):
    # A separate database supplies a cross-worker lease. A stopped process
    # releases it automatically without blocking writers to the score database.
    root.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "lock.sqlite", timeout=0)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            raise HTTPException(409, "Staff-mark training is already running.") from exc
        yield


def _state(data):
    root = data / "candidates" / "marks"
    try:
        with _lease(root):
            running = False
    except HTTPException:
        running = True
    latest = root / "candidate.json"
    report = json.loads(latest.read_text()) if latest.exists() else None
    with store.connect(data) as db:
        rows = db.execute("""SELECT mark_labels FROM region_mappings
            WHERE verified=1 AND consent=1 AND stale=0 AND mark_labels!='[]'""")
        count = sum(len(json.loads(row["mark_labels"])) for row in rows)
    active = mark_checkpoint(data)
    fingerprint = hashlib.sha256(active.read_bytes()).hexdigest()[:12] if active.is_file() else None
    return {"running":running, "reviewed_labels":count, "latest":report, "active":fingerprint,
            "pinned":"SCORELAB_MARK_MODEL" in os.environ}


def router(data_root):
    endpoints = APIRouter(prefix="/api/admin/staff-marks")

    @endpoints.get("")
    def state():
        return _state(data_root())

    @endpoints.post("/train")
    def train():
        data = data_root()
        root = data / "candidates" / "marks"
        with _lease(root):
            run_id = uuid.uuid4().hex
            run = root / run_id
            split_counts = {}
            manifest, count = export_reviews(data, run, split_counts=split_counts)
            candidate = run / "staff-marks.npz"
            report = run / "evaluation.json"
            args = [sys.executable, "-m", "scanner.train_marks", "--reviews", str(manifest.resolve()),
                    "--output", str(candidate.resolve()), "--report", str(report.resolve())]
            # CPU training runs outside the server interpreter. Only a completed
            # and evaluated model becomes available to activate; prior runs remain intact.
            with (run / "training.log").open("w") as log:
                result = subprocess.run(args,cwd=Path(__file__).resolve().parents[1], stdout=log,stderr=subprocess.STDOUT)
            if result.returncode:
                raise HTTPException(500, f"Training failed. See candidates/marks/{run_id}/training.log.")
            metrics = json.loads(report.read_text())
            receipt = {"id":run_id, "version":hashlib.sha256(candidate.read_bytes()).hexdigest()[:12],
                       "reviewed":count, "reviewed_splits":split_counts, "by_kind":metrics["by_kind"]}
            if "reviewed_holdout" in metrics:
                receipt["reviewed_holdout"] = metrics["reviewed_holdout"]
            temp = run / "candidate.json"
            temp.write_text(json.dumps(receipt),encoding="utf-8")
            os.replace(temp,root / "candidate.json")
        return _state(data)

    @endpoints.post("/activate/{candidate_id}")
    def activate(candidate_id: str):
        data = data_root()
        root = data / "candidates" / "marks"
        with _lease(root):
            if "SCORELAB_MARK_MODEL" in os.environ:
                raise HTTPException(409, "Clear SCORELAB_MARK_MODEL and restart to activate a workspace model.")
            latest = root / "candidate.json"
            if not latest.is_file() or json.loads(latest.read_text())["id"] != candidate_id:
                raise HTTPException(409,"Choose the current evaluated candidate.")
            # Keep the new checkpoint on the same filesystem for atomic publication.
            models = data / "models"
            models.mkdir(parents=True,exist_ok=True)
            pending = models / "pending-staff-marks.npz"
            shutil.copyfile(root/candidate_id/"staff-marks.npz",pending)
            os.replace(pending,models / "staff-marks.npz")
        return _state(data)

    return endpoints
