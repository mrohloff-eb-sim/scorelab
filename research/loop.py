"""Train candidate checkpoints from verified real staff crops and a synthetic JSONL manifest.

From the project directory:
  python -m research.loop --data-dir data --synthetic synthetic/manifest.jsonl --min-new 20 --watch

Use --min-new 0 once to train a synthetic baseline. Outputs are under DATA/candidates/.
To group known copies/works or handwriting by writer, provide DATA/feedback/families.json
mapping score IDs to a common family ID before splitting. Exact pages/crops also link
families automatically. No model is deployed by this command.
"""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from pathlib import Path

from PIL import Image

from app.mapping_ranges import crop_training_reason
from research.feedback import fingerprint, reviewed_rows
from scanner.dataset import read_manifest


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def real_split(group: str) -> str:
    """Assign entire works to permanent partitions, independent of order or sample count."""
    bucket = int(_digest(group)[:8], 16) % 100
    if bucket < 10:
        return "test"
    return "val" if bucket < 25 else "train"


class Families:
    """Join work groups sharing a page or identical decoded crop."""

    def __init__(self):
        self.parents = {}
        self.seen = {}

    def root(self, group):
        self.parents.setdefault(group, group)
        while group != self.parents[group]:
            self.parents[group] = self.parents[self.parents[group]]
            group = self.parents[group]
        return group

    def link(self, group, signature):
        left = self.root(group)
        right = self.root(self.seen.setdefault(signature, group))
        self.parents[max(left, right)] = min(left, right)


def assemble(data_dir: Path, synthetic: Path, reviews: list[dict], *, review_counts=None):
    """Return one row per non-conflicting crop, keeping held-out families out of fitting."""
    groups = Families()
    families_file = data_dir / "feedback" / "families.json"
    aliases = json.loads(families_file.read_text()) if families_file.exists() else {}
    if not isinstance(aliases, dict) or not all(isinstance(v, str) and v for v in aliases.values()):
        raise ValueError(f"{families_file} must map score IDs to nonempty family names")
    examples = []
    for example in read_manifest(synthetic):
        with Image.open(example.image) as image:
            crop_hash = fingerprint(image)
            reader_hash = fingerprint(image.convert("L"))
        # Identical images under different names count as the same observation.
        group = "synthetic:" + example.group
        groups.link(group, ("pixels", reader_hash))
        row = dict(image=str(example.image), reader_hash=reader_hash, tokens=list(example.tokens), group=group,
                   split=example.split, source=example.source or "synthetic", crop_sha256=crop_hash,
                   reviewed=False, usable=True)
        if example.meter:
            row["meter"] = list(example.meter)
        if example.style:
            row["style"] = example.style
        if example.crop_origin:
            row["provenance"] = [example.crop_origin]
            row["target_profile"] = "melody-ctc/v1"
        examples.append(row)
    for review in reviews:
        group = "real:" + aliases.get(review["score_id"], review["score_id"])
        crop_hash = review["crop_hash"]
        path = (data_dir / "feedback" / "images" / f"{crop_hash}.png").resolve()
        if not path.is_file():
            raise ValueError(f"Missing verified crop {path}")
        # The reader observes grayscale ink; a coloring change must not bypass deduplication.
        labels = json.loads(review["tokens"])
        with Image.open(path) as image:
            dimensions = [0, 0, image.width, image.height]
            reader_hash = review.get("gray_crop_hash") or fingerprint(image.convert("L"))
        usable = crop_training_reason(dimensions, labels) is None
        groups.link(group, ("pixels", reader_hash))
        groups.link(group, ("page", review["page_hash"]))
        if review.get("source_page_hash"):
            groups.link(group, ("page", review["source_page_hash"]))
        # Keep the pairing inspectable outside SQLite. Pixel boxes use page coordinates;
        # logical ranges use half-open sixteenth-note offsets in their named musical bar.
        origin = {"score_id": review["score_id"], "revision": review["revision"],
                  "page_id": review["page_id"], "page_sha256": review.get("source_page_hash", review["page_hash"]),
                  "box": json.loads(review["box"]), "verified": True, "consent": True}
        if review.get("mapping_id") is not None:
            origin.update(mapping_id=review["mapping_id"], ranges=json.loads(review["ranges"]),
                          range_unit="sixteenth", annotations=json.loads(review["annotations"]))
        else:
            origin["whole_measures"] = json.loads(review["measures"])
        examples.append(dict(image=str(path), tokens=labels, group=group,
                             split=real_split(group), source="verified", crop_sha256=crop_hash,
                             reviewed=True, reader_hash=reader_hash, usable=usable, origin=origin))

    strictest = {}
    by_crop = defaultdict(list)
    priority = {"train": 0, "val": 1, "test": 2}
    for row in examples:
        root = groups.root(row["group"])
        row["group"] = root
        # A discovered duplicate can quarantine its related work, never pull a test crop into training.
        if priority[row["split"]] > priority.get(strictest.get(root), -1):
            strictest[root] = row["split"]
        by_crop[row.pop("reader_hash")].append(row)

    rows, real_versions = [], set()
    # These buckets count original region reviews. A reviewed crop contributes one
    # unique image row even when several reviews agree on the same pixels.
    counts = dict(region_reviews=len(reviews), merged_reviews=0, conflicting_reviews=0, unusable_reviews=0)
    for crop_hash, matches in sorted(by_crop.items()):
        n_reviews = sum(row["reviewed"] for row in matches)
        if len({tuple(row["tokens"]) for row in matches}) != 1:
            counts["conflicting_reviews"] += n_reviews
            continue  # Conflicting targets on identical pixels need a new review.
        # Older whole-bar reviews could be too narrow for CTC. They still link related
        # works and quarantine label conflicts, but must not abort an otherwise viable run.
        eligible = [row for row in matches if row["usable"]]
        usable_reviews = sum(row["reviewed"] for row in eligible)
        counts["unusable_reviews"] += n_reviews - usable_reviews
        counts["merged_reviews"] += max(0, usable_reviews - 1)
        if not eligible:
            continue
        row = next((row for row in eligible if row["reviewed"]), eligible[0])
        del row["usable"]
        if row["reviewed"]:
            # When several reviews have identical pixels and melody, all attributions
            # stay inspectable while their shared example receives a single training weight.
            row["provenance"] = [match["origin"] for match in matches if match["reviewed"]]
            row["target_profile"] = "melody-ctc/v1"
            del row["origin"]
        row["split"] = strictest[row["group"]]
        rows.append(row)
        if row.pop("reviewed") and row["split"] == "train":
            real_versions.add(_digest([crop_hash, row["tokens"], row["group"]]))
    if review_counts is not None:
        review_counts.update(counts)
    return rows, real_versions


def run_once(data_dir: Path, synthetic: Path, min_new: int, epochs: int) -> str:
    """Snapshot labels, train in a distinct run directory, and record success only after exit."""
    data_dir = data_dir.resolve()
    runs = data_dir / "candidates"
    runs.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(runs / "runs.sqlite3", timeout=1)
    try:
        # Unlike the review database this lock can stay held while the candidate trains.
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                return "Another candidate training job is active."
            raise
        conn.execute("CREATE TABLE IF NOT EXISTS last_run (id INTEGER PRIMARY KEY, digest TEXT, versions TEXT, input_key TEXT)")
        previous = conn.execute("SELECT digest,versions,input_key FROM last_run WHERE id=1").fetchone()
        reviews = reviewed_rows(data_dir)
        if len(reviews) < min_new:
            return f"Waiting for verified training crops ({len(reviews)} eligible before splitting, threshold {min_new})."
        # Watch mode avoids decoding every synthetic image again when the inputs have not changed.
        aliases = data_dir / "feedback" / "families.json"
        input_key = _digest([reviews, str(synthetic.resolve()), synthetic.stat().st_mtime_ns,
                             aliases.read_text() if aliases.exists() else "", epochs])
        if previous and previous[2] == input_key:
            return "Candidate already trained on these inputs."
        rows, versions = assemble(data_dir, synthetic, reviews)
        added = len(versions - (set(json.loads(previous[1])) if previous else set()))
        if added < min_new:
            return f"Waiting for verified training crops ({added} new, threshold {min_new})."
        fit = [row for row in rows if row["split"] in ("train", "val")]
        if {row["split"] for row in fit} != {"train", "val"}:
            raise ValueError("Provide at least one independent training group and one validation group")
        digest = _digest([fit, epochs])
        if previous and previous[0] == digest:
            return "Candidate already trained on this manifest."
        candidate = runs / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
        candidate.mkdir()
        manifest = candidate / "train-val.jsonl"
        manifest.write_text("".join(json.dumps(row) + "\n" for row in fit), encoding="utf-8")
        # Save held-out rows for later human-triggered evaluation, outside the trainer's inputs.
        (candidate / "held-out.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows if row["split"] == "test"), encoding="utf-8"
        )
        output = candidate / "candidate.pt"
        command = [sys.executable, "-m", "scanner.train", "--manifest", str(manifest),
                   "--output", str(output), "--epochs", str(epochs)]
        with (candidate / "training.log").open("w") as log:
            subprocess.run(command, cwd=Path(__file__).resolve().parents[1], stdout=log,
                           stderr=subprocess.STDOUT, check=True)
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError(f"Trainer did not write {output}")
        conn.execute("INSERT OR REPLACE INTO last_run VALUES (1, ?, ?, ?)",
                     (digest, json.dumps(sorted(versions)), input_key))
        conn.commit()
        return f"Candidate available for evaluation: {output}"
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, required=True, help="app's score and feedback data directory")
    parser.add_argument("--synthetic", type=Path, required=True, help="synthetic image/tokens/group/split JSONL")
    parser.add_argument("--min-new", type=int, default=20, help="new or corrected real training crops required")
    parser.add_argument("--epochs", type=int, default=20, help="epochs per candidate")
    parser.add_argument("--watch", action="store_true", help="repeat checks until interrupted")
    parser.add_argument("--poll-seconds", type=float, default=60, help="watch interval")
    args = parser.parse_args(argv)
    if args.min_new < 0 or args.epochs < 1 or args.poll_seconds <= 0:
        parser.error("--min-new must be nonnegative and epochs and polling interval must be positive")
    if not args.synthetic.is_file():
        parser.error(f"Missing synthetic manifest {args.synthetic}")
    while True:
        try:
            print(run_once(args.data_dir, args.synthetic, args.min_new, args.epochs), flush=True)
        except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
            if not args.watch:
                parser.exit(1, f"{exc}\n")
            print(f"Candidate run failed: {exc}", file=sys.stderr, flush=True)
        if not args.watch:
            break
        time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
