"""Export reviewed, opted-in multi-voice source regions as a self-contained research ZIP."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image

from app import store
from app.mapping_ranges import describe_ranges
from app.workspace import DATABASE, inspect_database, resolve_workspace
from research.feedback import fingerprint


def _reviewed_rows(db, archive):
    # The score revision used for review gives the labels actually seen by its contributor.
    # An unrelated later edit need not force a new review. Revoking consent excludes the row.
    reviews = db.execute("""SELECT id, score_id, page_id, revision, version, ranges, box, mark_labels
        FROM region_mappings WHERE verified=1 AND consent=1 AND stale=0 AND eligible=0
        ORDER BY score_id,revision,page_id,id""")
    last_revision = last_page = None
    page_image = None
    written_images = set()
    try:
        for review in reviews:
            revision = (review["score_id"], review["revision"])
            if revision != last_revision:
                record = db.execute("SELECT document FROM revisions WHERE score_id=? AND rev=?", revision).fetchone()
                document = json.loads(record["document"])
                voices = {m["id"]: m.get("voice", 1) for m in document["measures"]}
                last_revision = revision
            ranges = json.loads(review["ranges"])
            if len({voices[r["measure_id"]] for r in ranges}) < 2:
                continue
            description = describe_ranges(document, ranges)

            # Fetch and decode the source page only when it has a multi-voice region to export.
            if last_page != review["page_id"]:
                if page_image is not None:
                    page_image.close()
                page = db.execute("SELECT png FROM pages WHERE id=? AND score_id=?",
                                  (review["page_id"], review["score_id"])).fetchone()
                with Image.open(BytesIO(page["png"])) as original:
                    page_image = original.convert("RGB")
                page_hash = fingerprint(page_image)
                last_page = review["page_id"]
            box = json.loads(review["box"])
            with page_image.crop(tuple(box)) as crop:
                crop.info.clear()  # Never include camera metadata in the exported PNG.
                path = "images/" + fingerprint(crop) + ".png"
                if path not in written_images:
                    with archive.open(path, "w") as member:
                        crop.save(member, format="PNG")
                    written_images.add(path)
            yield {
                "schema": "scorelab.polyphonic-region.v1", "image": path, "ticks_per_quarter": 4,
                # An absent annotation cannot be used as evidence for silence in another voice.
                # Zero-length mapped bars record missing transcription, distinct from a written rest.
                "supervision": {"coverage": "listed_voice_ranges_only",
                                "unwritten_measure_ids": [r["measure_id"] for r in ranges if r["start"] == r["end"]]},
                "voice_streams": description["voice_streams"], "annotations": description["annotations"],
                "mark_labels": json.loads(review["mark_labels"]),
                "provenance": {"score_id": review["score_id"], "page_id": review["page_id"],
                               "mapping_id": review["id"], "revision": review["revision"],
                               "mapping_version": review["version"], "box": box, "page_hash": page_hash,
                               "ranges": description["ranges"], "consent": True},
            }
    finally:
        if page_image is not None:
            page_image.close()


def write_archive(data_dir, output):
    """Write all eligible multi-voice reviews from one database snapshot to a ZIP stream."""
    data_dir = Path(data_dir)
    if not (data_dir / DATABASE).is_file():
        raise ValueError(f"No ScoreLab workspace database found in {data_dir}.")
    with store.connect(data_dir) as db, ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        db.execute("BEGIN")
        # A ZIP can write only one member at a time. Spool the manifest as crops are added.
        with TemporaryFile() as manifest:
            count = 0
            for row in _reviewed_rows(db, archive):
                manifest.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
                count += 1
            manifest.seek(0)
            with archive.open("manifest.jsonl", "w") as member:
                shutil.copyfileobj(manifest, member)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Defaults to the selected ScoreLab workspace")
    parser.add_argument("--output", type=Path, required=True, help="Destination ZIP snapshot")
    args = parser.parse_args()
    path = args.output.resolve()
    if path.suffix.lower() != ".zip":
        parser.error("Choose an output filename ending in .zip.")
    try:
        # A standalone first launch may precede the editor after an upgrade. Run the
        # same migrations (including reviewed voice alignment) on a recognized store.
        data_dir = args.data_dir or resolve_workspace().directory
        inspect_database(data_dir / DATABASE)
        store.initialize(data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
            temp_path = Path(pending.name)
        try:
            # Atomically replace an earlier snapshot only after the new ZIP is complete.
            count = write_archive(data_dir, temp_path)
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"Could not export multi-voice regions: {error}\n")
    print(f"Exported {count} multi-voice regions to {path}")


if __name__ == "__main__":
    main()
