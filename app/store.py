"""Small transactional store for one local ScoreLab workspace."""
from contextlib import contextmanager
from dataclasses import dataclass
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
        # Upgrade existing whole-bar links once, before the first score is opened.
        from . import folders
        from .mappings import initialize_mappings
        from .score_delete import initialize_deletion_schema
        db.execute("BEGIN IMMEDIATE")
        folders.initialize(db)
        initialize_deletion_schema(db)
        initialize_mappings(db)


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
        """SELECT s.id,s.title,s.revision,
                  COALESCE(s.parent,e.parent_id) AS parent,
                  COALESCE(s.parent_revision,e.parent_revision) AS parent_revision,r.document,f.folder_id
           FROM scores s LEFT JOIN detached_editions e ON e.score_id=s.id JOIN revisions r
           ON r.score_id=s.id AND r.rev=s.revision LEFT JOIN score_folders f ON f.score_id=s.id WHERE s.id=?""", (sid,)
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
    from .mappings import list_mappings
    anchors = active_anchors(db, sid, document)
    return {
        "id": sid, "title": row["title"], "revision": row["revision"],
        "folder_id": row["folder_id"], "score": document, "pages": pages, "anchors": anchors, "mappings": list_mappings(db, sid),
        "parent_id": row["parent"], "parent_revision": row["parent_revision"],
    }


def create(db, document, parent=None, parent_revision=None, *, folder_id=None):
    sid = new_id()
    db.execute("INSERT INTO scores VALUES (?,?,?,?,?)",
               (sid, document["title"], 1, parent, parent_revision))
    db.execute("INSERT INTO revisions VALUES (?,?,?)", (sid, 1, json.dumps(document)))
    if folder_id is not None:
        from .folders import assign
        assign(db, sid, folder_id)
    elif parent:
        # Keep new editions alongside their source. Later moves remain independent.
        db.execute("""INSERT INTO score_folders(score_id,folder_id)
                      SELECT ?,folder_id FROM score_folders WHERE score_id=?""", (sid, parent))
    return detail(db, sid)


def check_revision(row, revision):
    if row["revision"] != revision:
        raise HTTPException(409, "This score changed. Reload the current revision before saving.")


def save(db, sid, revision, document):
    row = current(db, sid)
    check_revision(row, revision)
    previous = json.loads(row["document"])
    if previous != document:
        from .ensemble import prior_staff_order
        comparison = prior_staff_order(previous, document)
        old_marks, new_marks = measure_marks(previous), measure_marks(document)
        comparable_marks = new_marks if comparison is document else measure_marks(comparison)
        changed = {mid for mid in old_marks if old_marks[mid] != comparable_marks.get(mid)}
        if comparison is not document:
            # A matching source anchor still belongs to the same written bar when
            # its singers exchange positions. Refresh its saved fingerprint only.
            db.executemany("UPDATE anchors SET notation=? WHERE score_id=? AND measure_id=? AND notation=?",
                           [(new_marks[mid].signature, sid, mid, mark.signature) for mid, mark in old_marks.items()
                            if mid not in changed and mark != new_marks[mid]])
        if changed:
            # One multi-bar crop may become stale when only one of its measures changes.
            withdraw_contributions(db, sid, changed)
        # Check each crop against the edited excerpt, including arcs that pass over it.
        from .mappings import invalidate_changed
        invalidate_changed(db, sid, document, comparison)
        # Keep the exact original for imports, autosaves, scientific review, and editions.
        next_rev = revision + 1
        db.execute("INSERT INTO revisions VALUES (?,?,?)", (sid, next_rev, json.dumps(document)))
        db.execute("UPDATE scores SET revision=?, title=? WHERE id=?",
                   (next_rev, document["title"], sid))
    return detail(db, sid)



@dataclass(frozen=True)
class MeasureMark:
    signature: str
    annotated: bool


def measure_marks(doc):
    """Describe the written content on each bar, including arcs that pass over it."""
    from .voices import bar_meters, measure_groups
    from .ensemble import physical_staves
    from .clefs import bar_clefs
    meters = bar_meters(doc)
    clefs = bar_clefs(doc)
    bars = doc["measures"]
    order = {bar["id"]: index for index, bar in enumerate(bars)}
    groups = measure_groups(bars)
    slots = {bar["id"]: i for i, group in enumerate(groups) for bar in group.values()}
    arcs = [[] for _ in bars]
    for span in doc.get("spans", []):
        start, end = span["start"], span["end"]
        first, last = order[start["measureId"]], order[end["measureId"]]
        for index in range(first, last + 1):
            if bars[index].get("voice", 1) != bars[first].get("voice", 1):
                continue  # The arc printed above one staff does not mark its siblings.
            slot = slots[bars[index]["id"]]
            # Include both ends and their relative positions across systems/measures.
            arcs[index].append((span["kind"], start["measureId"], start["index"],
                                end["measureId"], end["index"], slots[start["measureId"]] - slot,
                                slots[end["measureId"]] - slot))
    result = {}
    for i, bar in enumerate(bars):
        meter = meters[bar["id"]]
        primary = groups[slots[bar["id"]]][1]
        payload = [doc["fifths"], meter["beats"], meter["beat_type"], bar["tokens"]]
        chords = sorted((chord["at"], chord["symbol"]) for chord in bar.get("chords", []))
        annotated = bool(chords or arcs[i])
        if annotated:
            payload.append([chords, sorted(arcs[i])])
        signs = {key: primary[key] for key in ("meter", "repeatStart", "repeatEnd") if key in primary}
        # Legacy whole-bar anchors also need to reflect the voices sharing the staff.
        group = groups[slots[bar["id"]]]
        staff = next(staff for staff in physical_staves(group, doc.get("staffGroups"), doc.get("sharedStaff"))
                     if bar.get("voice", 1) in staff)
        if len(staff) > 1:
            signs["staffVoices"] = staff
        for key in ("fermatas", "tempos", "tuplets", "noteheads", "lyrics"):
            if bar.get(key):
                signs[key] = bar[key]
        if clefs[bar["id"]] != "treble" or "clef" in bar:
            signs["clef"] = clefs[bar["id"]]
        if signs:
            payload.append(signs)
            annotated = True
        if bar.get("voice", 1) != 1:
            payload.append({"voice": bar["voice"]})
        # Preserve the exact historic signature for bars without annotations.
        result[bar["id"]] = MeasureMark(json.dumps(payload), annotated)
    return result


def active_anchors(db, sid, document):
    marks = measure_marks(document)
    rows = db.execute("SELECT * FROM anchors WHERE score_id=?", (sid,))
    return {r["measure_id"]: {"page_id": r["page_id"], "box": json.loads(r["box"])}
            for r in rows if r["measure_id"] in marks and r["notation"] == marks[r["measure_id"]].signature}


def withdraw_contributions(db, sid, measure_ids=(), *, page_id=None, keep=None):
    """Drop affected training labels; source verification is managed separately."""
    from research.feedback import attach_store, purge_page
    if page_id is not None:
        purge_page(db, sid, page_id)
        return
    if not attach_store(db):
        return
    affected = set(measure_ids)
    rows = db.execute("SELECT page_id, measures FROM feedback.examples WHERE score_id=?", (sid,))
    obsolete = []
    for row in rows:
        key = (row["page_id"], row["measures"])
        if key != keep and affected.intersection(json.loads(row["measures"])):
            obsolete.append((sid, *key))
    db.executemany("DELETE FROM feedback.examples WHERE score_id=? AND page_id=? AND measures=?", obsolete)
