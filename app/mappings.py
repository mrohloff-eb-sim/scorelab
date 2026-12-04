"""Persist links from source pixels to note-aligned intervals of a logical score."""

from io import BytesIO
import json

from fastapi import APIRouter, HTTPException
from PIL import Image
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt

from . import store
from .notation import DURATIONS
from .voices import bar_duration
from .mapping_ranges import crop_training_reason, describe_ranges
from research import feedback


class BarRange(BaseModel):
    # A range covers [start, end) in sixteenths; a visible ending barline is optional.
    measure_id: str
    start: StrictInt | StrictFloat
    end: StrictInt | StrictFloat
    barline: StrictBool | None = None


class ReviewedMark(BaseModel):
    # Coordinates are fractions of the exact crop saved with this review.
    kind: str = Field(max_length=8)
    value: str = Field(min_length=1, max_length=64)
    box: list[StrictInt | StrictFloat] = Field(min_length=4, max_length=4)


class MappingInput(BaseModel):
    revision_id: int = Field(ge=1)
    page_id: str
    box: list[StrictInt] = Field(min_length=4, max_length=4)
    ranges: list[BarRange] = Field(min_length=1, max_length=1024)
    mark_labels: list[ReviewedMark] | None = Field(default=None, max_length=1024)
    verified: StrictBool = False
    consent: StrictBool = False
    version: int | None = Field(default=None, ge=1)


def _describe(document, ranges, box):
    description = describe_ranges(document, ranges)
    if description["training_eligible"]:
        reason = crop_training_reason(box, description["tokens"])
        if reason:
            description.update(training_eligible=False, training_reason=reason)
    return description


def _whole_ranges(document, ids):
    selected = set(ids)
    return [{"measure_id": bar["id"], "start": 0,
             "end": bar_duration(bar)}
            for bar in document["measures"] if bar["id"] in selected]


def _public(row):
    # Keep migration markers and signatures private; the browser needs only editable state.
    return {"id": row["id"], "page_id": row["page_id"], "box": json.loads(row["box"]),
            "ranges": json.loads(row["ranges"]), "revision_id": row["revision"],
            "version": row["version"], "verified": bool(row["verified"]),
            "mark_labels": json.loads(row["mark_labels"]),
            "consent": bool(row["consent"]), "stale": bool(row["stale"]),
            "training_eligible": bool(row["eligible"]), "training_reason": row["reason"]}


def list_mappings(db, sid):
    return [_public(row) for row in db.execute(
        "SELECT * FROM region_mappings WHERE score_id=? ORDER BY rowid", (sid,))]


def _write(db, sid, pid, box, revision, desc, verified, consent, mid=None, legacy_key=None):
    # The score revision guards musical edits; a separate version guards edits to this mapping.
    mid = mid or store.new_id()
    db.execute("""
        INSERT INTO region_mappings
        (id,score_id,page_id,box,ranges,signature,revision,verified,consent,eligible,reason,legacy_key)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
          page_id=excluded.page_id, box=excluded.box, ranges=excluded.ranges,
          signature=excluded.signature, revision=excluded.revision, verified=excluded.verified,
          consent=excluded.consent, eligible=excluded.eligible, reason=excluded.reason,
          legacy_key=excluded.legacy_key, stale=0, version=version+1
        """, (mid, sid, pid, json.dumps(box), json.dumps(desc["ranges"]), desc["signature"],
              revision, verified, consent, desc["training_eligible"], desc["training_reason"],
              legacy_key))
    return mid


def _legacy(db, sid, doc, ids, page_id, box, revision, consent, eligible=None):
    # First-generation examples are keyed by sorted measure IDs. Retain the key so editing or
    # deleting the migrated mapping also retracts its original training label.
    key = json.dumps(sorted(ids))
    desc = _describe(doc, _whole_ranges(doc, ids), box)
    if eligible is False:
        desc.update(training_eligible=False, training_reason="Legacy review used the whole-bar vocabulary.")
    existing = db.execute(
        "SELECT id FROM region_mappings WHERE score_id=? AND page_id=? AND legacy_key=?",
        (sid, page_id, key)).fetchone()
    return _write(db, sid, page_id, box, revision, desc, True, consent,
                  mid=existing["id"] if existing else None, legacy_key=key)


def sync_legacy(db, sid, doc, body, eligible):
    # Whole-bar clients can still withdraw their prior contribution by reviewing an intersecting
    # measure. The new snippet endpoints manage consent separately for each independent crop.
    changed = set(body.measure_ids)
    for row in db.execute("""SELECT id,legacy_key FROM region_mappings
                             WHERE score_id=? AND legacy_key IS NOT NULL AND consent=1""", (sid,)):
        if changed.intersection(json.loads(row["legacy_key"])):
            db.execute("UPDATE region_mappings SET consent=0,version=version+1 WHERE id=?", (row["id"],))
    _legacy(db, sid, doc, body.measure_ids, body.page_id, body.box, body.revision,
            eligible and body.consent, eligible=eligible)


def _upgrade_voice_signatures(db):
    """Retain existing mixed-voice reviews and check their original musical alignment."""
    name = "voice_region_alignment_v1"
    if db.execute("SELECT 1 FROM scorelab_migrations WHERE name=?", (name,)).fetchone():
        return
    from .ensemble import prior_staff_order

    # v0.9 allowed score-ordered mixed ranges but its fingerprint did not encode
    # their relative barlines. Compare the pinned review to the current revision
    # once, before the next autosave or training export.
    for row in db.execute("""SELECT m.*, r.document AS reviewed, c.document AS current
                          FROM region_mappings m JOIN scores s ON s.id=m.score_id
                          JOIN revisions r ON r.score_id=s.id AND r.rev=m.revision
                          JOIN revisions c ON c.score_id=s.id AND c.rev=s.revision
                          WHERE m.eligible=0 AND m.stale=0"""):
        ranges = json.loads(row["ranges"])
        if len({r["measure_id"] for r in ranges}) < 2:
            continue
        reviewed = json.loads(row["reviewed"])
        selected = {r["measure_id"] for r in ranges}
        if len({b.get("voice", 1) for b in reviewed["measures"] if b["id"] in selected}) < 2:
            continue
        try:
            expected = describe_ranges(reviewed, ranges)["signature"]
            current = json.loads(row["current"])
            desc = describe_ranges(current, ranges)
            comparison = prior_staff_order(reviewed, current)
            if (expected == desc["signature"] or
                    (comparison is not current and expected == describe_ranges(comparison, ranges)["signature"])):
                db.execute("UPDATE region_mappings SET signature=?, reason=?, ranges=? WHERE id=?",
                           (desc["signature"], desc["training_reason"], json.dumps(desc["ranges"]), row["id"]))
                continue
        except ValueError:
            # Lost measures and invalid event boundaries remain editable as stale links.
            pass
        _invalidate_review(db, row)
    db.execute("INSERT INTO scorelab_migrations(name) VALUES (?)", (name,))


def initialize_mappings(db):
    db.execute("""CREATE TABLE IF NOT EXISTS region_mappings (
        id TEXT PRIMARY KEY, score_id TEXT NOT NULL REFERENCES scores(id) ON DELETE CASCADE,
        page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
        box TEXT NOT NULL, ranges TEXT NOT NULL, signature TEXT NOT NULL, revision INTEGER NOT NULL,
        verified INTEGER NOT NULL, consent INTEGER NOT NULL, eligible INTEGER NOT NULL, reason TEXT,
        stale INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, legacy_key TEXT)""")
    if "mark_labels" not in {row[1] for row in db.execute("PRAGMA table_info(region_mappings)")}:
        db.execute("ALTER TABLE region_mappings ADD COLUMN mark_labels TEXT NOT NULL DEFAULT '[]'")
    db.execute("CREATE INDEX IF NOT EXISTS mappings_by_score ON region_mappings(score_id)")
    db.execute("CREATE TABLE IF NOT EXISTS scorelab_migrations (name TEXT PRIMARY KEY)")
    _upgrade_voice_signatures(db)
    if db.execute("SELECT 1 FROM scorelab_migrations WHERE name='region_mappings'").fetchone():
        return

    # A v0.3 feedback row identifies its whole crop precisely. For local-only anchors, the old
    # format stored no crop identity; group consecutive bars with identical page coordinates.
    has_feedback = feedback.attach_store(db)
    for row in db.execute("""SELECT s.id,s.revision,r.document FROM scores s JOIN revisions r
                             ON s.id=r.score_id AND s.revision=r.rev
                             WHERE EXISTS (SELECT 1 FROM anchors a WHERE a.score_id=s.id)"""):
        sid, doc = row["id"], json.loads(row["document"])
        anchors = store.active_anchors(db, sid, doc)
        if has_feedback:
            for sample in db.execute("""SELECT page_id,box,measures FROM feedback.examples
                                        WHERE score_id=? AND tokens!='[]'""", (sid,)):
                ids, box = json.loads(sample["measures"]), json.loads(sample["box"])
                anchor = {"page_id": sample["page_id"], "box": box}
                if all(anchors.get(mid) == anchor for mid in ids):
                    _legacy(db, sid, doc, ids, sample["page_id"], box, row["revision"], True)
                    for mid in ids:
                        del anchors[mid]
        group = []
        last = None
        for mid in [bar["id"] for bar in doc["measures"]] + [None]:
            anchor = anchors.get(mid)
            if group and anchor != last:
                _legacy(db, sid, doc, group, last["page_id"], last["box"], row["revision"], False)
                group = []
            if anchor:
                group.append(mid)
            last = anchor
    db.execute("INSERT INTO scorelab_migrations VALUES ('region_mappings')")


def _remove_legacy_example(db, row):
    if row["legacy_key"] is not None and feedback.attach_store(db):
        db.execute("DELETE FROM feedback.examples WHERE score_id=? AND page_id=? AND measures=?",
                   (row["score_id"], row["page_id"], row["legacy_key"]))


def _detach_legacy(db, row):
    if row["legacy_key"] is None:
        return
    _remove_legacy_example(db, row)
    # Only remove the old anchor if it still points at this exact crop.
    db.executemany("DELETE FROM anchors WHERE score_id=? AND page_id=? AND box=? AND measure_id=?",
                   [(row["score_id"], row["page_id"], row["box"], mid)
                    for mid in json.loads(row["legacy_key"])])


def invalidate_changed(db, sid, document, comparison=None):
    comparison = document if comparison is None else comparison
    for row in db.execute("SELECT * FROM region_mappings WHERE score_id=? AND stale=0", (sid,)):
        try:
            ranges = json.loads(row["ranges"])
            desc = describe_ranges(document, ranges)
            # A previously silent neighbour may now occupy the same staff crop.
            # Such a crop can no longer train the single-voice reader.
            remains_usable = not row["eligible"] or desc["training_eligible"]
            if remains_usable and desc["signature"] == row["signature"]:
                continue
            if (remains_usable and comparison is not document
                    and describe_ranges(comparison, ranges)["signature"] == row["signature"]):
                # The source pixels and musical labels still match. Leave the
                # original reviewed training snapshot and its consent intact.
                db.execute("UPDATE region_mappings SET signature=? WHERE score_id=? AND id=?",
                           (desc["signature"], sid, row["id"]))
                continue
        except ValueError:
            # A deleted measure or a moved note boundary leaves an editable mapping for repair.
            pass
        _invalidate_review(db, row)


def _invalidate_review(db, row):
    # Removing a review and its previously exported labels is a single transaction.
    feedback.withdraw_mapping(db, row["score_id"], row["id"])
    _remove_legacy_example(db, row)
    db.execute("""UPDATE region_mappings SET stale=1,verified=0,consent=0,eligible=0,
                  reason=?,version=version+1 WHERE id=?""",
               ("The mapped notation changed. Review the intervals against the source again.", row["id"]))


def _find(db, sid, mid, version):
    row = db.execute("SELECT * FROM region_mappings WHERE score_id=? AND id=?", (sid, mid)).fetchone()
    if not row:
        raise HTTPException(404, "Region mapping not found.")
    if version is not None and row["version"] != version:
        raise HTTPException(409, "This mapping changed. Reload the score before editing it again.")
    return row


def _persist(root, sid, body, mid=None):
    with store.connect(root, write=True) as db:
        score = store.current(db, sid)
        store.check_revision(score, body.revision_id)
        old = _find(db, sid, mid, body.version) if mid else None
        if body.verified and score["parent"] is not None:
            raise ValueError("Verify the written notation in the original score edition.")
        if body.consent and not body.verified:
            raise ValueError("Verify the region against its written notes before sharing it for training.")
        page = db.execute("SELECT * FROM pages WHERE score_id=? AND id=?",
                          (sid, body.page_id)).fetchone()
        if not page:
            raise HTTPException(404, "Source page not found.")
        left, top, right, bottom = body.box
        if not (0 <= left < right <= page["width"] and 0 <= top < bottom <= page["height"]):
            raise ValueError("Draw a crop inside the source page.")
        ranges = [item.model_dump(exclude_none=True) for item in body.ranges]
        desc = _describe(json.loads(score["document"]), ranges, body.box)
        from .mark_reviews import normalize_mark
        labels = [normalize_mark(item.model_dump()) for item in body.mark_labels or []]
        if body.mark_labels is None and old and body.page_id == old["page_id"] and body.box == json.loads(old["box"]):
            labels = json.loads(old["mark_labels"])
        # Repeated POSTs for an identical saved mapping are idempotent; overlapping boxes and
        # shared bar intervals are independent even when just one pixel or one note differs.
        def intervals(parts):
            return {(r["measure_id"], r["start"], r["end"], r["barline"]) for r in parts}

        # A stale review can predate a move that changed how the voices interleave.
        # Its identity is still the exact set of source intervals in this rectangle.
        target = intervals(desc["ranges"])
        same_box = db.execute("""SELECT * FROM region_mappings WHERE score_id=? AND page_id=?
            AND box=? AND id!=?""", (sid, body.page_id, json.dumps(body.box), mid or ""))
        duplicate = next((row for row in same_box if intervals(json.loads(row["ranges"])) == target), None)
        if duplicate:
            if (not mid and not duplicate["stale"] and duplicate["verified"] == body.verified
                    and duplicate["consent"] == body.consent and json.loads(duplicate["mark_labels"]) == labels):
                return {"mapping": _public(duplicate), "detail": store.detail(db, sid)}
            raise HTTPException(409, "This exact crop and set of intervals already has a mapping.")
        if old:
            _detach_legacy(db, old)
        mid = _write(db, sid, body.page_id, body.box, body.revision_id, desc,
                     body.verified, body.consent, mid=mid)
        db.execute("UPDATE region_mappings SET mark_labels=? WHERE id=?", (json.dumps(labels), mid))
        if body.verified and body.consent and desc["training_eligible"]:
            with Image.open(BytesIO(page["png"])) as image:
                feedback.record_mapping(root, connection=db, image=image, page_id=body.page_id,
                    score_id=sid, mapping_id=mid, box=body.box, revision=body.revision_id, description=desc)
        else:
            feedback.withdraw_mapping(db, sid, mid)
        return {"mapping": _public(_find(db, sid, mid, None)), "detail": store.detail(db, sid)}


def router(data_root):
    # Resolve the current workspace at request time, just like the editor's existing routes.
    endpoints = APIRouter(prefix="/api/scores/{sid}/mappings")

    @endpoints.post("", status_code=201)
    def create_mapping(sid: str, body: MappingInput):
        return _persist(data_root(), sid, body)

    @endpoints.put("/{mid}")
    def update_mapping(sid: str, mid: str, body: MappingInput):
        return _persist(data_root(), sid, body, mid)

    @endpoints.delete("/{mid}")
    def delete_mapping(sid: str, mid: str, revision_id: int | None = None, version: int | None = None):
        with store.connect(data_root(), write=True) as db:
            score = store.current(db, sid)
            if revision_id is not None:
                store.check_revision(score, revision_id)
            row = _find(db, sid, mid, version)
            _detach_legacy(db, row)
            feedback.withdraw_mapping(db, sid, mid)
            db.execute("DELETE FROM region_mappings WHERE score_id=? AND id=?", (sid, mid))
            return {"detail": store.detail(db, sid)}

    return endpoints
