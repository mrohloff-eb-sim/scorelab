"""Combine consecutive fragments of a measure, including their score-to-image links."""
from copy import deepcopy
from fractions import Fraction
import json

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import mappings, notation, store
from .clefs import bar_clefs
from .expression import event_boundaries
from .voices import PLAIN_DURATIONS, SUBDIVISIONS, bar_meters, measure_groups, tick_number
from research import feedback


class CombineRequest(BaseModel):
    revision: int = Field(ge=1)
    first_id: str
    preview: bool = True
    keep_line_break: bool = True


def _rest_gap(length):
    # A shorter voice falls silent until the common onset of the second fragment.
    if (SUBDIVISIONS * length).denominator != 1:
        raise ValueError("This voice needs tuplet silence. Write the missing rests before combining.")
    rests = []
    for value, ticks in PLAIN_DURATIONS.items():
        count, length = divmod(length, Fraction(ticks))
        rests.extend(["R:" + value] * int(count))
    return rests


def _duration(bar):
    return event_boundaries(bar)[-1]


def _append_lane(left, right, offset):
    if right["tokens"]:
        left["tokens"].extend(_rest_gap(offset - _duration(left)))
    index_offset = len(left["tokens"])
    left["tokens"].extend(right["tokens"])
    # Notes carry indexed marks, while chord labels belong to a musical tick.
    for field in ("lyrics", "fermatas", "tempos", "noteheads"):
        for mark in right.get(field, []):
            left.setdefault(field, []).append({**mark, "index": mark["index"] + index_offset})
    for mark in right.get("tuplets", []):
        left.setdefault("tuplets", []).append({**mark, "start": mark["start"] + index_offset,
                                              "end": mark["end"] + index_offset})
    for mark in right.get("chords", []):
        left.setdefault("chords", []).append({**mark, "at": tick_number(offset + Fraction(str(mark["at"])))})
    return index_offset


def plan_combine(original, first_id, keep_line_break):
    """Plan on a detached document so preview and commit execute the same checks."""
    doc = deepcopy(original)
    groups = measure_groups(doc["measures"])
    index = next((i for i, g in enumerate(groups) if any(b["id"] == first_id for b in g.values())), None)
    if index is None or index + 1 == len(groups):
        raise ValueError("Choose a bar with another bar after it.")
    first, following = groups[index:index + 2]
    first_ids = {b["id"] for b in first.values()}
    right_ids = {b["id"] for b in following.values()}
    primary, end = first[1], following[1]
    meters, clefs = bar_meters(doc), bar_clefs(doc)
    meter = meters[primary["id"]]
    if meter != meters[end["id"]]:
        raise ValueError("These bars have different time signatures and need separate barlines.")
    if primary.get("repeatEnd") or end.get("repeatStart"):
        raise ValueError("A repeat uses the barline between these bars. Move the repeat before combining.")
    offset = max(map(_duration, first.values()))
    total = offset + max(map(_duration, following.values()))
    capacity = Fraction(meter["beats"] * 16, meter["beat_type"])
    if total > capacity:
        raise ValueError(f"These bars contain {tick_number(total)} ticks together. Their meter holds {tick_number(capacity)}.")
    reference, point_offsets = {}, {}
    for voice, right in following.items():
        if voice in first:
            left = first[voice]
            if clefs[left["id"]] != clefs[right["id"]]:
                raise ValueError(f"Voice {voice} changes clef at this barline. Keep that change at a bar start.")
        else:
            # Preserve the ID and active clef when a lane first appears in the second fragment.
            left = {"id": right["id"], "voice": voice, "startWith": primary["id"], "tokens": []}
            if "clef" in right:
                left["clef"] = right["clef"]
            first[voice] = left
        point_offsets[right["id"]] = _append_lane(left, right, offset)
        reference[right["id"]] = left["id"]
    for span in doc.get("spans", []):
        for point in (span["start"], span["end"]):
            old = point["measureId"]
            if old in reference:
                point.update(measureId=reference[old], index=point["index"] + point_offsets[old])
    # The outer barlines remain. The removed barline can stay as a visual line break.
    cuts = set(primary.get("systemBreaks", []))
    cuts.update(tick_number(offset + Fraction(str(t))) for t in end.get("systemBreaks", []))
    if keep_line_break and 0 < offset < capacity:
        cuts.add(tick_number(offset))
    if cuts:
        primary["systemBreaks"] = sorted(cuts)
    for field in ("openEnd", "repeatEnd"):
        primary.pop(field, None)
        if end.get(field):
            primary[field] = True
    doc["measures"] = [g[v] for i, g in enumerate(groups) if i != index + 1 for v in sorted(g)]
    preview = {"first": index + 1, "second": index + 2, "voices": sorted(first), "offset": tick_number(offset),
               "ticks": tick_number(total), "capacity": tick_number(capacity)}
    return notation.validate_score(doc), preview, reference, first_ids | right_ids


def _remap_ranges(row, reference, offset, document):
    bars = {bar["id"]: bar for bar in document["measures"]}
    ranges = json.loads(row["ranges"])
    for part in ranges:
        old = part["measure_id"]
        if old in reference:
            part["measure_id"] = reference[old]
            for key in ("start", "end"):
                part[key] = tick_number(Fraction(str(part[key])) + Fraction(str(offset)))
        # A visible end stroke of the old first fragment is now internal to its bar.
        if part["measure_id"] in bars and part.get("barline") and part["end"] != tick_number(_duration(bars[part["measure_id"]])):
            part["barline"] = False
    return ranges


def combine_router(root):
    routes = APIRouter(prefix="/api/scores/{sid}")

    @routes.post("/combine-bars")
    def combine(sid: str, body: CombineRequest):
        with store.connect(root(), write=not body.preview) as db:
            row = store.current(db, sid)
            store.check_revision(row, body.revision)
            doc, preview, reference, affected = plan_combine(json.loads(row["document"]), body.first_id,
                                                            body.keep_line_break)
            links = [row for row in db.execute("SELECT * FROM region_mappings WHERE score_id=?", (sid,))
                     if any(r["measure_id"] in affected for r in json.loads(row["ranges"]))]
            if body.preview:
                return {**preview, "affected_mappings": len(links)}
            store.save(db, sid, body.revision, doc)
            # Update mappings in the same transaction. New timing needs fresh label review.
            for link in links:
                ranges = _remap_ranges(link, reference, preview["offset"], doc)
                feedback.withdraw_mapping(db, sid, link["id"])
                mappings._detach_legacy(db, link)
                db.execute("""UPDATE region_mappings SET ranges=?,revision=?,stale=1,verified=0,consent=0,
                              eligible=0,legacy_key=NULL,version=version+1,reason=? WHERE id=?""",
                           (json.dumps(ranges), body.revision + 1,
                            "Bars combined. Review the new intervals against the source.", link["id"]))
            return store.detail(db, sid)

    return routes
