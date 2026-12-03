"""Delete a library score while preserving independent editions and corpus history."""
from fastapi import APIRouter, Query, Response

from . import store

router = APIRouter()


def initialize_deletion_schema(db):
    # Keep only lineage metadata when the parent score itself is explicitly deleted.
    db.execute("""CREATE TABLE IF NOT EXISTS detached_editions (
        score_id TEXT PRIMARY KEY REFERENCES scores(id) ON DELETE CASCADE,
        parent_id TEXT NOT NULL, parent_revision INTEGER NOT NULL)""")
    # A newly opened workspace gets a demo once. An intentionally empty one stays empty.
    db.execute("""CREATE TABLE IF NOT EXISTS library_state (
        initialized INTEGER PRIMARY KEY CHECK(initialized=1))""")


@router.post("/api/library/starter")
def starter():
    from . import main
    with store.connect(main.DATA, write=True) as db:
        # Another browser might already have opened the workspace since the list was read.
        score = db.execute("SELECT id FROM scores ORDER BY rowid DESC LIMIT 1").fetchone()
        if score:
            return store.detail(db, score["id"])
        if db.execute("SELECT 1 FROM library_state").fetchone():
            return None
        db.execute("INSERT INTO library_state VALUES (1)")
        return store.create(db, main.initial_document("Morning study", True))


@router.delete("/api/scores/{sid}", status_code=204)
def delete_score(sid: str, revision: int | None = Query(default=None, ge=1)):
    from . import main
    from research.feedback import purge_score
    with store.connect(main.DATA, write=True) as db:
        score = store.current(db, sid)
        if revision is not None:
            store.check_revision(score, revision)
        purge_score(db, sid)
        # A multipage original is shared by all of its page previews. Only collect
        # originals belonging to these pages and unused after the score is removed.
        originals = db.execute("SELECT DISTINCT original_id FROM pages WHERE score_id=?",
                               (sid,)).fetchall()
        db.execute("DELETE FROM pages WHERE score_id=?", (sid,))
        db.executemany("""DELETE FROM originals WHERE id=?
                          AND NOT EXISTS (SELECT 1 FROM pages WHERE original_id=originals.id)""",
                       originals)
        # A transposed edition keeps its notation and its source/revision identifiers.
        db.execute("""INSERT INTO detached_editions (score_id,parent_id,parent_revision)
                      SELECT id,parent,parent_revision FROM scores WHERE parent=?""", (sid,))
        db.execute("UPDATE scores SET parent=NULL,parent_revision=NULL WHERE parent=?", (sid,))
        db.execute("DELETE FROM revisions WHERE score_id=?", (sid,))
        db.execute("DELETE FROM scores WHERE id=?", (sid,))
        db.execute("INSERT OR IGNORE INTO library_state VALUES (1)")
    return Response(status_code=204)
