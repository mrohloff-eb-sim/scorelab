"""Save explicitly verified page regions for supervised staff recognition."""

import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from PIL import Image

from scanner.dataset import TOKEN_ID


def fingerprint(image: Image.Image) -> str:
    """Identify identical decoded pixels, including dimensions, across file formats."""
    pixels = image.convert("RGB")
    digest = hashlib.sha256(f"{pixels.width}x{pixels.height}:".encode())
    digest.update(pixels.tobytes())
    return digest.hexdigest()


def _create_table(conn: sqlite3.Connection, qualified_name: str):
    # Both names are internal constants. The app can attach this table to its review transaction.
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {qualified_name} (
            score_id TEXT NOT NULL, page_id TEXT NOT NULL, measures TEXT NOT NULL,
            revision INTEGER NOT NULL, box TEXT NOT NULL, page_hash TEXT NOT NULL,
            crop_hash TEXT NOT NULL, tokens TEXT NOT NULL,
            PRIMARY KEY (score_id, page_id, measures)
        )
    """)

    # A stable mapping ID distinguishes two excerpts from the same score, page and bar.
    schema = qualified_name.removesuffix("examples")
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {schema}snippets (
            score_id TEXT NOT NULL, mapping_id TEXT NOT NULL, page_id TEXT NOT NULL,
            measures TEXT NOT NULL, revision INTEGER NOT NULL, box TEXT NOT NULL,
            page_hash TEXT NOT NULL, crop_hash TEXT NOT NULL, tokens TEXT NOT NULL,
            ranges TEXT NOT NULL, annotations TEXT NOT NULL,
            source_page_hash TEXT NOT NULL, gray_crop_hash TEXT NOT NULL,
            PRIMARY KEY (score_id, mapping_id)
        )
    """)


def _open_store(data_dir: Path) -> sqlite3.Connection:
    root = Path(data_dir) / "feedback"
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / "examples.sqlite3", timeout=30)
    conn.row_factory = sqlite3.Row
    _create_table(conn, "examples")
    return conn


def attach_store(conn: sqlite3.Connection, *, create=False) -> bool:
    """Attach the feedback database alongside the app database for transactional changes."""
    databases = {row[1]: row[2] for row in conn.execute("PRAGMA database_list")}
    if "feedback" in databases:
        return True
    folder = Path(databases["main"]).parent / "feedback"
    path = folder / "examples.sqlite3"
    if not create and not path.is_file():
        return False
    folder.mkdir(parents=True, exist_ok=True)
    conn.execute("ATTACH DATABASE ? AS feedback", (str(path),))
    _create_table(conn, "feedback.examples")
    return True


def _store_crop(root, image, box):
    """Write immutable, content-addressed PNG pixels shared by all equivalent reviews."""
    crop = image.crop(tuple(box)).convert("RGB")
    crop.info.clear()  # Strip camera tags and other nonvisual metadata.
    crop_hash = fingerprint(crop)
    folder = root / "images"
    folder.mkdir(parents=True, exist_ok=True)
    file_path = folder / f"{crop_hash}.png"
    if not file_path.exists():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
            pending = Path(handle.name)
        try:
            crop.save(pending, "PNG")
            os.replace(pending, file_path)
        finally:
            pending.unlink(missing_ok=True)
    return crop_hash


def withdraw_mapping(db, score_id, mapping_id):
    """Remove a reviewed snippet when a mapping is edited, deleted or withdrawn."""
    if attach_store(db):
        db.execute("DELETE FROM feedback.snippets WHERE score_id=? AND mapping_id=?", (score_id, mapping_id))


def purge_page(db, score_id, page_id):
    """Remove active labels belonging to a replaced or deleted source page."""
    if attach_store(db):
        for table in ("examples", "snippets"):
            db.execute(f"DELETE FROM feedback.{table} WHERE score_id=? AND page_id=?", (score_id, page_id))


def purge_score(db, score_id):
    """Exclude the score's legacy and snippet reviews from future dataset snapshots."""
    if attach_store(db):
        for table in ("examples", "snippets"):
            db.execute(f"DELETE FROM feedback.{table} WHERE score_id=?", (score_id,))


def record_mapping(data_dir, *, connection, mapping_id, score_id, page_id, image, box,
                   revision, description):
    """Write a verified, opted-in excerpt inside the same transaction as the editor review."""
    from app.mapping_ranges import crop_training_reason
    if len(box) != 4 or any(type(n) is not int for n in box):
        raise ValueError("A training box needs four integer pixel coordinates.")
    if not (0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height):
        raise ValueError("The training crop must be inside the source page.")
    if not description["training_eligible"] or crop_training_reason(box, description["tokens"]):
        withdraw_mapping(connection, score_id, mapping_id)
        return False
    attach_store(connection, create=True)
    old = connection.execute(
        "SELECT * FROM feedback.snippets WHERE score_id=? AND mapping_id=?", (score_id, mapping_id)
    ).fetchone()
    if old is not None and revision < old["revision"]:
        return False
    crop_hash = _store_crop(Path(data_dir) / "feedback", image, box)
    ranges = description["ranges"]
    # Preserve the range order, exact boundaries, barline decisions and written arc endpoints.
    payload = dict(score_id=score_id, mapping_id=mapping_id, page_id=page_id,
                   measures=json.dumps(list(dict.fromkeys(r["measure_id"] for r in ranges))),
                   revision=revision, box=json.dumps(box), page_hash=fingerprint(image.convert("L")), crop_hash=crop_hash,
                   source_page_hash=fingerprint(image), gray_crop_hash=fingerprint(image.crop(tuple(box)).convert("L")),
                   tokens=json.dumps(description["tokens"]), ranges=json.dumps(ranges, sort_keys=True),
                   annotations=json.dumps(description["annotations"], sort_keys=True))
    if old is not None and dict(old) == payload:
        return False
    connection.execute("""INSERT OR REPLACE INTO feedback.snippets
        (score_id,mapping_id,page_id,measures,revision,box,page_hash,crop_hash,tokens,ranges,annotations,source_page_hash,gray_crop_hash)
        VALUES (:score_id,:mapping_id,:page_id,:measures,:revision,:box,:page_hash,:crop_hash,:tokens,:ranges,:annotations,
                :source_page_hash,:gray_crop_hash)
    """, payload)
    return True


def record_example(data_dir, *, image: Image.Image, page_id: str, score_id: str,
                   box: list[int], measure_ids: list[str], revision: int,
                   tokens: list[str], consent: bool, connection: sqlite3.Connection | None = None) -> bool:
    """Record a supported, consented review. Replays, stale or ineligible inputs return False."""
    if consent is not True:
        return False
    if not score_id or not page_id or not measure_ids or not all(isinstance(m, str) and m for m in measure_ids):
        raise ValueError("A verified example needs a score, page, and selected measure IDs")
    if len(set(measure_ids)) != len(measure_ids) or type(revision) is not int or revision < 0:
        raise ValueError("Measure IDs must be unique and the revision must be nonnegative")
    if len(box) != 4 or any(type(n) is not int for n in box):
        raise ValueError("Box must contain integer left, top, right, and bottom coordinates")
    left, top, right, bottom = box
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
        raise ValueError("The verified crop must be inside the original page")
    # Staff crops end at a barline: match the generator even when the editor only sends separators.
    if isinstance(tokens, list) and tokens and tokens[-1] != "|":
        tokens = [*tokens, "|"]
    valid_labels = (
        isinstance(tokens, list) and bool(tokens)
        and all(isinstance(t, str) and t in TOKEN_ID and t != "<blank>" for t in tokens)
        and tokens[0] != "|"
        and tokens.count("|") == len(measure_ids)
        and not any(a == b == "|" for a, b in zip(tokens, tokens[1:]))
    )

    key = (score_id, page_id, json.dumps(sorted(measure_ids)))
    root = Path(data_dir) / "feedback"
    # During web review, commit label changes together with anchors and opt-in changes.
    conn = connection if connection is not None else _open_store(data_dir)
    table = "feedback.examples" if connection is not None else "examples"
    try:
        # Serialize re-reviews so an older browser tab cannot overwrite newer labels.
        if connection is None:
            conn.execute("BEGIN IMMEDIATE")
        else:
            attach_store(conn, create=True)
        old = conn.execute(
            f"SELECT revision, crop_hash, tokens FROM {table} WHERE score_id=? AND page_id=? AND measures=?", key
        ).fetchone()
        if old is not None and revision < old["revision"]:
            return False
        labels = json.dumps(tokens if valid_labels else [])
        crop_hash = (_store_crop(root, image, box) if valid_labels
                     else fingerprint(image.crop(tuple(box))))
        # Keep a version tombstone for unsupported corrections so an old label never comes back.
        conn.execute(
            f"INSERT OR REPLACE INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*key, revision, json.dumps(box), fingerprint(image), crop_hash, labels),
        )
        if connection is None:
            conn.commit()
        return bool(valid_labels and (old is None or old["tokens"] != labels or old["crop_hash"] != crop_hash))
    finally:
        if connection is None:
            conn.close()


def reviewed_rows(data_dir: Path) -> list[dict]:
    """Take a consistent snapshot of the latest eligible reviews."""
    conn = _open_store(data_dir)
    try:
        # One read transaction pins both the older whole-bar records and the new range records.
        conn.execute("BEGIN")
        legacy = conn.execute("SELECT * FROM examples WHERE tokens != '[]' ORDER BY score_id,page_id,measures")
        result = [dict(row) for row in legacy]
        result.extend(dict(row) for row in conn.execute("SELECT * FROM snippets ORDER BY score_id,page_id,mapping_id"))
        return result
    finally:
        conn.close()

def reviewed_count(data_dir):
    """Count eligible examples without reading their range and annotation payloads."""
    conn = _open_store(data_dir)
    try:
        return conn.execute("""
            SELECT (SELECT count(*) FROM examples WHERE tokens != '[]') + (SELECT count(*) FROM snippets)
        """).fetchone()[0]
    finally:
        conn.close()


def reviewed_coverage(data_dir):
    """Count current contributions, distinct written bars and scores before assembling a run."""
    conn = _open_store(data_dir)
    try:
        # A bar can span multiple crops. Group the small ID lists in SQLite and keep
        # only one score's bar IDs in memory; no crop pixels or labels are needed.
        groups = conn.execute("""
            SELECT score_id, measures, count(*) AS regions FROM (
                SELECT score_id, measures FROM examples WHERE tokens != '[]'
                UNION ALL SELECT score_id, measures FROM snippets
            ) GROUP BY score_id, measures ORDER BY score_id
        """)
        previous_score, seen = None, set()
        regions = bars = scores = 0
        for row in groups:
            if row["score_id"] != previous_score:
                bars += len(seen)
                seen.clear()
                previous_score = row["score_id"]
                scores += 1
            regions += row["regions"]
            seen.update(json.loads(row["measures"]))
        return {"regions": regions, "bars": bars + len(seen), "scores": scores}
    finally:
        conn.close()
