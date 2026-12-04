"""Phrase slurs and sounding ties attached to stable measure/event coordinates."""

from collections import defaultdict
from xml.etree import ElementTree as ET
from .polyphony import note_pitches
from .voices import bar_duration, measure_groups


def _position(ref, order, measures):
    """Translate a user-facing endpoint to an ordered (bar index, event index)."""
    if not isinstance(ref, dict) or set(ref) != {"measureId", "index"}:
        raise ValueError("A span endpoint needs a measureId and a note index.")
    bar_id, index = ref["measureId"], ref["index"]
    if not isinstance(bar_id, str) or bar_id not in order or type(index) is not int:
        raise ValueError("A span endpoint does not identify a note in this score.")
    bar = order[bar_id]
    tokens = measures[bar]["tokens"]
    if not 0 <= index < len(tokens) or tokens[index].startswith("R:"):
        raise ValueError("Slurs and ties must start and end on pitched notes.")
    return bar, index


def _number_slurs(spans, order, measures):
    """Reuse the lowest free MusicXML number as soon as its previous slur ends."""
    by_voice = defaultdict(dict)
    numbered = []
    for span in spans:
        if span["kind"] == "tie":
            numbered.append((span, None))
            continue
        start, end = span["start"], span["end"]
        position = order[start["measureId"]], start["index"]
        voice = measures[position[0]].get("voice", 1)
        # Each MusicXML part numbers its overlapping slurs independently.
        active = {number: stop for number, stop in by_voice[voice].items() if stop > position}
        by_voice[voice] = active
        number = next((candidate for candidate in range(1, 17) if candidate not in active), None)
        if number is None:
            raise ValueError("MusicXML supports up to 16 simultaneous slurs.")
        active[number] = order[end["measureId"]], end["index"]
        numbered.append((span, number))
    return numbered


def normalize_spans(value, measures):
    """Check all endpoints against the current notes and canonicalize their order."""
    if not isinstance(value, list):
        raise ValueError("Score spans must be a list.")
    order = {bar["id"]: index for index, bar in enumerate(measures)}
    slot = {}
    durations = []
    for index, group in enumerate(measure_groups(measures)):
        durations.append(max(bar_duration(bar) for bar in group.values()))
        slot.update((bar["id"], index) for bar in group.values())
    spans = {}
    for span in value:
        if not isinstance(span, dict) or set(span) != {"kind", "start", "end"} or span["kind"] not in ("slur", "tie"):
            raise ValueError("A span needs a slur or tie kind and two note endpoints.")
        kind = span["kind"]
        start = _position(span["start"], order, measures)
        end = _position(span["end"], order, measures)
        if start >= end:
            raise ValueError("A span must end after it starts.")
        a, i = start
        b, j = end
        if measures[a].get("voice", 1) != measures[b].get("voice", 1):
            raise ValueError("Connect notes belonging to the same voice.")
        if kind == "tie":
            first, last = measures[a]["tokens"], measures[b]["tokens"]
            start_slot, end_slot = slot[measures[a]["id"]], slot[measures[b]["id"]]
            # A shorter voice falls silent while its partner finishes the bar.
            adjacent = (a == b and j == i + 1) or (
                end_slot == start_slot + 1 and i == len(first) - 1 and j == 0
                and bar_duration(measures[a]) == durations[start_slot])
            if not adjacent or sorted(note_pitches(measures[a], i)) != sorted(note_pitches(measures[b], j)):
                raise ValueError("Ties connect consecutive notes with the same spelled pitch and octave.")
        key = (start, end, kind)
        if key in spans:
            raise ValueError(f"Duplicate {kind} between the same notes.")
        spans[key] = {"kind": kind, "start": dict(span["start"]), "end": dict(span["end"])}
    result = [spans[key] for key in sorted(spans)]
    # Fail at edit time if the document could not subsequently be exported.
    _number_slurs(result, order, measures)
    return result


class SpanExporter:
    """Precompute the start/stop marks for each note in document order."""

    def __init__(self, spans, measures):
        self.by_note = defaultdict(list)
        order = {bar["id"]: i for i, bar in enumerate(measures)}
        for span, number in _number_slurs(spans, order, measures):
            for point, mark in (("start", "start"), ("end", "stop")):
                ref = span[point]
                self.by_note[ref["measureId"], ref["index"]].append((span["kind"], mark, number))

    def write_ties(self, note, bar_id, index):
        # Sounding tie goes directly after duration, ahead of the visual note type.
        for kind, mark, _ in self.by_note.get((bar_id, index), ()):
            if kind == "tie":
                ET.SubElement(note, "tie", {"type": mark})

    def write_notations(self, note, bar_id, index):
        marks = self.by_note.get((bar_id, index))
        if not marks:
            return
        notations = note.find("notations")
        if notations is None:
            notations = ET.SubElement(note, "notations")
        # A chain's incoming mark precedes its outgoing mark on the shared note.
        for kind, mark, number in marks:
            attrs = {"type": mark}
            if number is not None:
                attrs["number"] = str(number)
            ET.SubElement(notations, "tied" if kind == "tie" else "slur", attrs)


class SpanImporter:
    """Pair slurs by number and combine visual and sounding tie declarations."""

    def __init__(self):
        self.slurs = {}
        self.tie = None
        self.spans = []

    def read_note(self, note, bar_id, index):
        ref = {"measureId": bar_id, "index": index}
        sounding = []
        visible = []
        for mark in note.findall("tie"):
            if mark.get("time-only") is not None:
                raise ValueError("Unsupported MusicXML repeat-dependent tie.")
            sounding.append(mark.get("type"))
        for notations in note.findall("notations"):
            for mark in notations:
                typ = mark.get("type")
                if mark.tag == "tied":
                    # A middle segment that only adjusts the curve's geometry
                    # carries neither a new endpoint nor a playback instruction.
                    if typ == "continue" and self.tie is not None:
                        continue
                    visible.append(typ)
                elif mark.tag in ("fermata", "tuplet"):
                    continue
                elif mark.tag == "slur":
                    self.read_slur(mark, ref)
                else:
                    raise ValueError(f"Unsupported MusicXML <{mark.tag}> in <notations>.")
        if sounding and visible and set(sounding) != set(visible):
            raise ValueError("Unsupported MusicXML tie with different sounding and visual endpoints.")
        for marks in (sounding, visible):
            if any(mark not in ("start", "stop") for mark in marks) or len(marks) != len(set(marks)):
                raise ValueError("Unsupported MusicXML tie type or duplicate endpoint.")
        marks = sounding or visible
        if self.tie is not None:
            if "stop" not in marks:
                raise ValueError("Unsupported MusicXML tie without a stop on the following note.")
            self.spans.append({"kind": "tie", "start": self.tie, "end": ref})
            self.tie = None
        elif "stop" in marks:
            raise ValueError("Unsupported MusicXML tie stop without a start.")
        if "start" in marks:
            self.tie = ref

    def read_slur(self, mark, ref):
        raw = mark.get("number", "1")
        if not raw.isascii() or not raw.isdigit() or len(raw) > 2 or not 1 <= int(raw) <= 16:
            raise ValueError("Unsupported MusicXML slur number; use 1 to 16.")
        number = int(raw)
        typ = mark.get("type")
        if typ == "start" and number not in self.slurs:
            self.slurs[number] = ref
        elif typ == "stop" and number in self.slurs:
            self.spans.append({"kind": "slur", "start": self.slurs.pop(number), "end": ref})
        elif typ == "continue" and number in self.slurs:
            return  # MusicXML placement at a system break is regenerated on export.
        else:
            raise ValueError("Unsupported MusicXML slur with unmatched or duplicate endpoints.")

    def finish(self):
        if self.slurs or self.tie is not None:
            raise ValueError("Unsupported MusicXML score with an unfinished slur or tie.")
        return self.spans
