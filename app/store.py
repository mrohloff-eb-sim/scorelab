"""Small transactional store for one local ScoreLab workspace."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi import HTTPException


def new_id():
    return uuid4().hex


def initialize(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with connect(root) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS scores (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, revision INTEGER NOT NULL,
            parent TEXT REFERENCES scores(id), parent_revision INTEGER);
        CREATE TABLE IF NOT EXISTS revisions (
            score_id TEXT NOT NULL REFERENCES scores(id), rev INTEGER NOT NULL,
            document TEXT NOT NULL, PRIMARY KEY (score_id, rev));
        CREATE TABLE IF NOT EXISTS originals (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, content BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS pages (
            id TEXT PRIMARY KEY, score_id TEXT NOT NULL REFERENCES scores(id),
            position INTEGER NOT NULL, name TEXT NOT NULL,
            original_id TEXT NOT NULL REFERENCES originals(id), png BLOB NOT NULL,
            width INTEGER NOT NULL, height INTEGER NOT NULL, regions TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS anchors (
            score_id TEXT NOT NULL REFERENCES scores(id), measure_id TEXT NOT NULL,
            page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
            box TEXT NOT NULL, notation TEXT NOT NULL,
            PRIMARY KEY (score_id, measure_id));
        CREATE INDEX IF NOT EXISTS page_order ON pages(score_id, position);
        """)


@contextmanager
def connect(root, write=False):
    # One connection per request. A write lock covers the revision check and new revision.
    db = sqlite3.connect(root / "scorelab.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def current(db, sid):
    row = db.execute(
        """SELECT s.*, r.document FROM scores s JOIN revisions r
           ON r.score_id=s.id AND r.rev=s.revision WHERE s.id=?""", (sid,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Score not found.")
    return row


def detail(db, sid):
    row = current(db, sid)
    pages = []
    for page in db.execute(
        "SELECT id, name, width, height, regions FROM pages WHERE score_id=? ORDER BY position",
        (sid,),
    ):
        pages.append({
            **dict(page), "regions": json.loads(page["regions"]),
            "url": f"/api/scores/{sid}/pages/{page['id']}/image",
        })
    document = json.loads(row["document"])
    anchors = active_anchors(db, sid, document)
    return {
        "id": sid, "title": row["title"], "revision": row["revision"],
        "score": document, "pages": pages, "anchors": anchors,
        "parent_id": row["parent"], "parent_revision": row["parent_revision"],
    }


def create(db, document, parent=None, parent_revision=None):
    sid = new_id()
    db.execute("INSERT INTO scores VALUES (?,?,?,?,?)",
               (sid, document["title"], 1, parent, parent_revision))
    db.execute("INSERT INTO revisions VALUES (?,?,?)", (sid, 1, json.dumps(document)))
    return detail(db, sid)


def check_revision(row, revision):
    if row["revision"] != revision:
        raise HTTPException(409, "This score changed. Reload the current revision before saving.")


def save(db, sid, revision, document):
    row = current(db, sid)
    check_revision(row, revision)
    if json.loads(row["document"]) != document:
        # Keep the exact original for imports, autosaves, scientific review, and editions.
        next_rev = revision + 1
        db.execute("INSERT INTO revisions VALUES (?,?,?)", (sid, next_rev, json.dumps(document)))
        db.execute("UPDATE scores SET revision=?, title=? WHERE id=?",
                   (next_rev, document["title"], sid))
    return detail(db, sid)

def signature(doc, bar):
    # A key or meter change also invalidates a prior match against the original.
    return json.dumps([doc["fifths"], doc["beats"], doc["beat_type"], bar["tokens"]])


def active_anchors(db, sid, document):
    signatures = {bar["id"]: signature(document, bar) for bar in document["measures"]}
    rows = db.execute("SELECT * FROM anchors WHERE score_id=?", (sid,))
    return {r["measure_id"]: {"page_id": r["page_id"], "box": json.loads(r["box"])}
            for r in rows if r["notation"] == signatures.get(r["measure_id"])}
