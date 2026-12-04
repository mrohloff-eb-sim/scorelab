"""Resolve a source region's half-open ranges against one logical score revision."""

import hashlib
import json

from app.clefs import bar_clefs
from app.ensemble import physical_staves
from app.expression import event_boundaries
from app.voices import bar_duration, bar_meters, measure_groups, tick_number
from scanner.dataset import HEIGHT, HORIZONTAL_STRIDE, MAX_STAFF_WIDTH, MIN_STAFF_HEIGHT, TOKEN_ID, required_ctc_steps


def _boundaries(bar):
    # Events in one voice begin where that voice's preceding event ends.
    return [tick_number(tick) for tick in event_boundaries(bar)]


def suggested_closing_tick(group):
    """Return the common bar-end tick if the editor draws a close after the last event."""
    end = max(bar_duration(member) for member in group.values())
    primary = group[1]
    # A break at or beyond the last event leaves an editable continuation on the next line.
    if not end or primary.get("openEnd") or any(tick >= end for tick in primary.get("systemBreaks", [])):
        return None
    return end


def describe_ranges(document, ranges):
    """Resolve one crop against independent voice timelines and their written annotations."""
    if not isinstance(ranges, list) or not ranges:
        raise ValueError("Select at least one bar or part of a bar.")
    bars = document["measures"]
    order = {bar["id"]: i for i, bar in enumerate(bars)}
    groups = measure_groups(bars)
    closing_ticks = [suggested_closing_tick(group) for group in groups]
    slot = {bar["id"]: i for i, group in enumerate(groups) for bar in group.values()}
    bounds = {}
    segments = []
    previous_by_voice = {}
    has_gap = False
    has_empty = False
    for part in ranges:
        if not isinstance(part, dict) or set(part) - {"measure_id", "start", "end", "barline"}:
            raise ValueError("A range needs a measure ID, start and end.")
        mid, start, end = part.get("measure_id"), part.get("start"), part.get("end")
        if not isinstance(mid, str) or mid not in order:
            raise ValueError("The mapped measure no longer exists.")
        index = order[mid]
        bar = bars[index]
        if mid not in bounds:
            bounds[mid] = _boundaries(bar)
        boundaries = bounds[mid]
        if (type(start) not in (int, float) or type(end) not in (int, float) or start not in boundaries or
                end not in boundaries or (start >= end and not (start == end == 0 and not bar["tokens"]))):
            raise ValueError("Choose start and end on written event boundaries, in reading order.")
        start, end = tick_number(start), tick_number(end)
        # A reviewed barline describes the original scan, even if its engraving differs.
        barline = part.get("barline", bool(bar["tokens"]) and end == closing_ticks[slot[mid]])
        if type(barline) is not bool or (barline and end != boundaries[-1]):
            raise ValueError("A closing barline can only be marked at the end of its musical bar.")
        # Parallel voices may cover the very same beats. Overlap and reading order
        # are constraints within each voice, regardless of how its siblings were entered.
        voice = bar.get("voice", 1)
        if voice in previous_by_voice:
            prev_index, prev_mid, prev_end = previous_by_voice[voice]
            if index < prev_index or (index == prev_index and (start < prev_end or not bar["tokens"])):
                raise ValueError(f"Order the ranges in voice {voice} by their place in the score and avoid overlapping events in that voice.")
            contiguous = ((index == prev_index and start == prev_end) or
                          (slot[mid] == slot[prev_mid] + 1 and start == 0
                           and prev_end == max(bar_duration(member) for member in groups[slot[prev_mid]].values())))
            has_gap = has_gap or not contiguous
        previous_by_voice[voice] = index, mid, end
        segments.append((index, mid, start, end, barline))
        has_empty = has_empty or not bar["tokens"]

    # Store canonical range order, so entering all of one part first creates the
    # same mapping as entering the two parts one bar at a time.
    segments.sort(key=lambda segment: (segment[0], segment[2]))
    polyphonic = len(previous_by_voice) > 1
    first_slot = slot[segments[0][1]]
    streams = {}
    aligned_labels = []
    output_ranges, tokens, chords = [], [], []
    for index, mid, start, end, barline in segments:
        bar = bars[index]
        part = {"measure_id": mid, "start": start, "end": end, "barline": barline}
        output_ranges.append(part)
        boundaries = bounds[mid]
        first, stop = boundaries.index(start), boundaries.index(end)
        if polyphonic:
            # The shared offset aligns entrances across voices, independent of the
            # score's absolute bar numbers and its visual line breaks.
            events = [{"index": i, "at": boundaries[i], "end": boundaries[i + 1],
                       "token": bar["tokens"][i]} for i in range(first, stop)]
            offset = slot[mid] - first_slot
            streams.setdefault(bar.get("voice", 1), []).append({**part, "bar_offset": offset, "events": events})
            # Absolute event indices refer to the reviewed revision. Re-indexing a
            # preceding note outside the crop does not change this time-aligned target.
            aligned_labels.append([offset, [(e["at"], e["end"], e["token"]) for e in events]])
        else:
            tokens.extend(bar["tokens"][first:stop])
            if barline:
                tokens.append("|")
        chords.extend({"measure_id": mid, **chord} for chord in bar.get("chords", [])
                      if start <= chord["at"] < end or
                      (not bar["tokens"] and chord["at"] == 0))

    def endpoint(point):
        mid = point["measureId"]
        if mid not in bounds:
            bounds[mid] = _boundaries(bars[order[mid]])
        return {"measure_id": mid, "at": bounds[mid][point["index"]],
                "token": bars[order[mid]]["tokens"][point["index"]]}

    spans = []
    for span in document.get("spans", []):
        first, last = endpoint(span["start"]), endpoint(span["end"])
        begin = (order[first["measure_id"]], first["at"])
        finish = (order[last["measure_id"]], last["at"])
        # A slur may run across the crop without either endpoint lying in it.
        voice = bars[begin[0]].get("voice", 1)
        if any(bars[i].get("voice", 1) == voice and begin < (i, end) and finish >= (i, start)
               for i, _, start, end, _ in segments):
            spans.append({"kind": span["kind"], "start": first, "end": last})

    meters = bar_meters(document)
    clefs = bar_clefs(document)
    first_meter = meters[segments[0][1]]
    annotations = {"fifths": document["fifths"], **first_meter, "chords": chords, "spans": spans}
    markings = {}
    staff_voices = {}
    overlapping_voice = False
    for _, mid, start, end, _ in segments:
        primary = groups[slot[mid]][1]
        marks = {}
        if meters[mid] != first_meter or ("meter" in primary and start == 0):
            marks["meter"] = meters[mid]
        if start == 0 and primary.get("repeatStart"):
            marks["repeatStart"] = True
        if end == closing_ticks[slot[mid]] and primary.get("repeatEnd"):
            marks["repeatEnd"] = True
        bar = bars[order[mid]]
        voice = bar.get("voice", 1)
        group = groups[slot[mid]]
        for staff in physical_staves(group, document.get("staffGroups"), document.get("sharedStaff")):
            if voice in staff and len(staff) > 1:
                staff_voices[mid] = staff
                # A monophonic melody label cannot describe two visible streams of notes/rests.
                overlapping_voice |= any(bar_duration(group[other]) > start for other in staff if other != voice)
        lyrics = [lyric for lyric in bar.get("lyrics", []) if start <= bounds[mid][lyric["index"]] < end]
        if lyrics:
            # One crop can include several disjoint intervals from this measure.
            previous = markings.get(mid, {}).get("lyrics", [])
            marks["lyrics"] = previous + lyrics
        # A staff snippet can omit marked notes elsewhere in the very same bar.
        # Keep the original event index for cross-reference with its score revision.
        for key in ("fermatas", "tempos", "tuplets", "noteheads"):
            for mark in bar.get(key, []):
                if key == "tuplets":
                    intersects = bounds[mid][mark["start"]] < end and start < bounds[mid][mark["end"]+1]
                else:
                    intersects = start <= bounds[mid][mark["index"]] < end
                if intersects:
                    kept = marks.setdefault(key, list(markings.get(mid, {}).get(key, [])))
                    if mark not in kept:
                        kept.append(mark)
        if clefs[mid] != "treble" or "clef" in bar:
            marks["clef"] = clefs[mid]
        if marks:
            markings.setdefault(mid, {}).update(marks)
    if markings:
        annotations["bar_markings"] = markings
    voices = {mid: bars[index].get("voice", 1) for index, mid, _, _, _ in segments}
    if any(voice != 1 for voice in voices.values()):
        # Officially reviewed secondary parts carry their voice provenance in the manifest.
        # Existing primary-only labels keep their original fingerprints across an upgrade.
        annotations["voices"] = voices
    if staff_voices:
        annotations["staff_voices"] = staff_voices
    reason = None
    if has_empty:
        reason = "Transcribe the empty bar before using this mapping for training."
    elif polyphonic:
        reason = "These voices are mapped together. The melody reader trains on one voice per crop."
    elif overlapping_voice:
        reason = "The melody reader needs one voice per training crop. This staff contains another written voice."
    elif has_gap:
        reason = "The melody reader needs one continuous passage per crop."
    elif any(clefs[mid] != "treble" for _, mid, _, _, _ in segments):
        reason = "Melody training currently uses treble clef labels. Checked symbols still contribute to staff-mark training."
    elif any(any(m.get(key) for key in ("fermatas", "tempos", "tuplets", "noteheads")) for m in markings.values()):
        reason = "This marked passage is outside the melody training vocabulary. Checked symbol boxes can still train the staff-mark reader."
    elif any(token not in TOKEN_ID for token in tokens):
        reason = "This passage contains notes or durations outside the reader vocabulary."
    # Only content that can affect this review participates in its signature.
    # A title, editor line wrap, or a distant bar edit leaves it valid.
    # Keep single-voice fingerprints byte-for-byte compatible with earlier reviews.
    labels = aligned_labels if polyphonic else tokens
    signature = hashlib.sha256(json.dumps(
        [output_ranges, labels, annotations, has_gap, has_empty], sort_keys=True
    ).encode()).hexdigest()
    result = {"ranges": output_ranges, "tokens": tokens, "annotations": annotations,
              "signature": signature, "training_eligible": reason is None, "training_reason": reason}
    if polyphonic:
        result["voice_streams"] = [{"voice": voice, "ranges": streams[voice]} for voice in sorted(streams)]
    return result


def crop_training_reason(box, tokens):
    """Check normalized image dimensions and alignment length before retaining a CTC sample."""
    height = box[3] - box[1]
    if height < MIN_STAFF_HEIGHT:
        return "Select the full height of the staff."
    columns = max(4, round((box[2] - box[0]) * HEIGHT / height))
    if columns > MAX_STAFF_WIDTH:
        return "This strip is too wide for one training example. Select shorter labeled passages to contribute it."
    if required_ctc_steps(tokens) > columns // HORIZONTAL_STRIDE:
        return "The crop is too narrow for this many notes. Widen it or shorten the passage."
    return None
