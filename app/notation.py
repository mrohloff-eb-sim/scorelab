"""Editable treble voices and their MusicXML interchange format.

The score keeps the title, bars, pitches, rests, durations, chord symbols,
slurs, ties, explicit system starts and a single key/time signature.
Import regenerates page layout, bar labels, beaming and
courtesy accidentals. Credits, composer, part labels and instrument sound are
descriptive metadata outside the model. Unsupported musical markings raise an
error so a scan can be reviewed or entered manually without losing information.
"""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from fractions import Fraction
import json
import re
from xml.etree import ElementTree as ET
from xml.parsers import expat

from .chords import normalize_chords, read_harmony, transpose_symbol, write_harmony
from .spans import SpanExporter, SpanImporter, normalize_spans
from .voices import DURATIONS, bar_duration, measure_groups


LETTERS = "CDEFGAB"
NATURAL = (0, 2, 4, 5, 7, 9, 11)
ALTER = {"bb": -2, "b": -1, "": 0, "#": 1, "##": 2}
SPELLING = {value: key for key, value in ALTER.items()}
TYPE = {"w": "whole", "h": "half", "q": "quarter", "e": "eighth", "s": "16th"}
BY_LENGTH = {length: symbol for symbol, length in DURATIONS.items()}
ACCIDENTALS = {-2: "flat-flat", -1: "flat", 0: "natural", 1: "sharp", 2: "double-sharp"}
TOKEN = re.compile(r"(?:([A-G])(bb|##|b|#)?([0-9])|R):([whqes])")
ID_PREFIX = "scorelab-m-"
MAX_XML_BYTES = 8 * 1024 * 1024


def _integer(value, name):
    """JSON booleans are distinct from numeric music settings."""
    if type(value) is not int:
        raise ValueError(f"{name} must be a whole number.")
    return value


def _token(value):
    match = TOKEN.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError(f"Invalid event {value!r}. Use a pitch such as C#4:q or a rest such as R:h.")
    return match.groups()


def validate_score(score) -> dict:
    """Check all events, preserve measure IDs, and return a detached score."""
    fields = {"title", "fifths", "beats", "beat_type", "measures"}
    if not isinstance(score, dict) or set(score) - {"spans"} != fields:
        raise ValueError("A score needs title, fifths, beats, beat_type and measures.")
    title = score["title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("The score needs a title.")
    if any(not (ch in "\t\n\r" or 32 <= ord(ch) <= 0xD7FF or
                0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF) for ch in title):
        raise ValueError("The title contains characters that cannot be saved in MusicXML.")
    fifths = _integer(score["fifths"], "Key signature")
    beats = _integer(score["beats"], "Beat count")
    beat_type = _integer(score["beat_type"], "Beat unit")
    if not -7 <= fifths <= 7:
        raise ValueError("The key signature must be between seven flats and seven sharps.")
    if not 1 <= beats <= 32 or beat_type not in (1, 2, 4, 8, 16):
        raise ValueError("Use 1 to 32 beats and a beat unit of 1, 2, 4, 8 or 16.")
    if not isinstance(score["measures"], list) or not score["measures"]:
        raise ValueError("A score needs at least one measure.")

    capacity = beats * 16 // beat_type
    measures = []
    ids = set()
    leader = None
    last_voice = 1
    for number, bar in enumerate(score["measures"], 1):
        if not isinstance(bar, dict) or set(bar) - {"chords", "newSystem", "openEnd", "systemBreaks", "voice", "startWith"} != {"id", "tokens"}:
            raise ValueError(f"Measure {number} needs an id and tokens.")
        bar_id = bar["id"]
        if not isinstance(bar_id, str) or not bar_id.strip() or bar_id in ids:
            raise ValueError(f"Measure {number} needs a unique, nonempty string id.")
        try:
            bar_id.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError(f"Measure {number} has an invalid id.") from exc
        ids.add(bar_id)
        if not isinstance(bar["tokens"], list):
            raise ValueError(f"Measure {number} needs a list of events.")
        total = sum(DURATIONS[_token(event)[3]] for event in bar["tokens"])
        if total > capacity:
            raise ValueError(f"Measure {number} is too long for {beats}/{beat_type}.")
        measure = {"id": bar_id, "tokens": list(bar["tokens"])}
        voice = _integer(bar.get("voice", 1), "Voice number")
        # A lane identifier must round-trip exactly through the browser's JSON number type.
        if not 1 <= voice <= 2**53 - 1:
            raise ValueError(f"Measure {number} needs a positive, exactly representable voice number.")
        # Consecutive members have one stable reference and an unambiguous reading order.
        if "startWith" in bar:
            if not isinstance(bar["startWith"], str) or bar["startWith"] != leader:
                raise ValueError(f"Measure {number} must share its start with its group's primary bar.")
            if voice <= last_voice:
                raise ValueError(f"Measure {number} needs a distinct voice in ascending voice order.")
            measure.update(startWith=leader, voice=voice)
            last_voice = voice
        else:
            if voice != 1:
                raise ValueError(f"Measure {number} needs a primary bar to start its voice.")
            leader, last_voice = bar_id, 1
        new_system = bar.get("newSystem", False)
        if type(new_system) is not bool:
            raise ValueError(f"Measure {number}: newSystem must be a boolean.")
        if new_system and number > 1:
            if "startWith" in bar:
                raise ValueError("A line break belongs to the primary bar of a linked group.")
            # The first measure already starts a system. Persist only actual breaks.
            measure["newSystem"] = True
        open_end = bar.get("openEnd", False)
        if type(open_end) is not bool:
            raise ValueError(f"Measure {number}: openEnd must be a boolean.")
        breaks = bar.get("systemBreaks", [])
        if (not isinstance(breaks, list) or
                any(type(tick) is not int or not 0 < tick < capacity for tick in breaks) or
                breaks != sorted(set(breaks))):
            raise ValueError("Continuation points must be distinct sixteenth-note ticks in order inside the bar.")
        if "startWith" in bar and (open_end or breaks):
            raise ValueError("Open endings and continuation points belong to the primary bar of a linked group.")
        if open_end:
            measure["openEnd"] = True
        if breaks:
            measure["systemBreaks"] = list(breaks)
        chords = normalize_chords(bar.get("chords", []), capacity)
        if chords:
            measure["chords"] = chords
        measures.append(measure)
    for group in measure_groups(measures):
        breaks = group[1].get("systemBreaks")
        if breaks:
            for bar in group.values():
                # Shorter parts may have already fallen silent at a continuation point.
                ends = {0}
                at = 0
                for token in bar["tokens"]:
                    at += DURATIONS[token.rsplit(":", 1)[1]]
                    ends.add(at)
                if any(tick < at and tick not in ends for tick in breaks):
                    raise ValueError("A continuation must fall between notes or rests in every voice.")
    result = {"title": title, "fifths": fifths, "beats": beats, "beat_type": beat_type, "measures": measures}
    spans = normalize_spans(score.get("spans", []), measures)
    if spans:
        result["spans"] = spans
    return result


def from_tokens(tokens: list[str], title: str) -> dict:
    """Respect explicit barlines, or divide an unbarred melody into 4/4 bars."""
    if not isinstance(tokens, list):
        raise ValueError("Recognition must supply a list of event tokens.")
    bars = []
    current = []
    used = 0
    explicit = "|" in tokens
    for i, event in enumerate(tokens):
        if explicit and event == "|":
            # A leading/trailing stroke marks the score edge. Internal pairs
            # preserve an empty measure that a reviewer can fill in later.
            if i:
                bars.append(current)
            current = []
            used = 0
            continue
        length = DURATIONS[_token(event)[3]]
        if not explicit and used == 16:
            bars.append(current)
            current = []
            used = 0
        used += length
        if used > 16:
            raise ValueError(f"Measure {len(bars) + 1} exceeds 4/4. Review the durations or barlines.")
        current.append(event)
    if current or not bars:
        bars.append(current)
    measures = [{"id": f"m{i}", "tokens": bar} for i, bar in enumerate(bars, 1)]
    return validate_score({"title": title, "fifths": 0, "beats": 4, "beat_type": 4, "measures": measures})


def _shift_pitch(letter, accidental, octave, steps, semitones):
    """Keep the diatonic spelling for notes, chord roots and slash basses."""
    old_step = LETTERS.index(letter)
    new_octave, new_step = divmod(7 * octave + old_step + steps, 7)
    sounding = octave * 12 + NATURAL[old_step] + ALTER[accidental or ""] + semitones
    new_alter = sounding - (new_octave * 12 + NATURAL[new_step])
    if new_alter not in SPELLING:
        raise ValueError(f"Transposing {letter}{accidental or ''} exceeds the double-accidental range.")
    return f"{LETTERS[new_step]}{SPELLING[new_alter]}", new_octave


def transpose(score, steps: int, semitones: int) -> dict:
    """Move by a spelled interval; a major second is (1 staff step, 2 semitones)."""
    result = validate_score(score)
    _integer(steps, "Diatonic steps")
    _integer(semitones, "Semitones")
    # Moving one perfect fifth adds one sharp. The formula cancels octaves.
    new_key = result["fifths"] + 7 * semitones - 12 * steps
    if not -7 <= new_key <= 7:
        raise ValueError("This spelling needs more than seven key-signature accidentals. Choose another interval spelling.")
    result["fifths"] = new_key

    def shift_class(letter, accidental):
        pitch, _ = _shift_pitch(letter, accidental, 0, steps, semitones)
        return pitch

    for bar in result["measures"]:
        for chord in bar.get("chords", []):
            chord["symbol"] = transpose_symbol(chord["symbol"], shift_class)
        for index, event in enumerate(bar["tokens"]):
            letter, accidental, octave_text, duration = _token(event)
            if letter is None:  # Rests carry no pitch.
                continue
            pitch, new_octave = _shift_pitch(letter, accidental, int(octave_text), steps, semitones)
            if not 0 <= new_octave <= 9:
                raise ValueError(f"Transposing {event} exceeds the supported octave range.")
            bar["tokens"][index] = f"{pitch}{new_octave}:{duration}"
    return result


def _child(parent, name, value):
    ET.SubElement(parent, name).text = str(value)


def _key_alters(fifths):
    order = "FCGDAEB" if fifths >= 0 else "BEADGCF"
    return {letter: 1 if fifths > 0 else -1 for letter in order[:abs(fifths)]}


def _write_attributes(measure, score):
    attributes = ET.SubElement(measure, "attributes")
    _child(attributes, "divisions", 4)
    _child(ET.SubElement(attributes, "key"), "fifths", score["fifths"])
    time = ET.SubElement(attributes, "time")
    _child(time, "beats", score["beats"])
    _child(time, "beat-type", score["beat_type"])
    clef = ET.SubElement(attributes, "clef")
    _child(clef, "sign", "G")
    _child(clef, "line", 2)


def _write_events(measure, bar, key_alters, span_marks, voice, breaks):
    # A harmony offset from the measure start can also fall within a held
    # note or in a bar where no melody notes have yet been entered.
    for chord in bar.get("chords", []):
        write_harmony(measure, chord)
    previous = {}
    tick = 0
    for index, event in enumerate(bar["tokens"]):
        if tick in breaks:
            ET.SubElement(measure, "print", {"new-system": "yes"})
        letter, accidental, octave, duration = _token(event)
        note = ET.SubElement(measure, "note")
        display = None
        if letter is None:
            ET.SubElement(note, "rest")
        else:
            pitch = ET.SubElement(note, "pitch")
            _child(pitch, "step", letter)
            alter = ALTER[accidental or ""]
            if alter:
                _child(pitch, "alter", alter)
            _child(pitch, "octave", octave)
            # Overrides apply to one letter and octave until the barline.
            if previous.get((letter, octave), key_alters.get(letter, 0)) != alter:
                display = ACCIDENTALS[alter]
            previous[letter, octave] = alter
        _child(note, "duration", DURATIONS[duration])
        span_marks.write_ties(note, bar["id"], index)
        if voice is not None:
            _child(note, "voice", voice)
        _child(note, "type", TYPE[duration])
        if display is not None:
            _child(note, "accidental", display)
        span_marks.write_notations(note, bar["id"], index)
        tick += DURATIONS[duration]
    return tick


VOICE_PREFIX = "scorelab-voice-"
GAP_PREFIX = "scorelab-gap-"
OPEN_WRAP_PREFIX = "scorelab-after-open-"
PLANNED_BREAKS = "scorelab.planned-system-breaks.v1"


def export_xml(score) -> str:
    """Write simultaneous voices as separate treble parts sharing numbered measures."""
    score = validate_score(score)
    groups = measure_groups(score["measures"])
    voices = sorted({voice for group in groups for voice in group})
    multipart = len(voices) > 1
    root = ET.Element("score-partwise", {"version": "4.0"})
    _child(ET.SubElement(root, "work"), "work-title", score["title"])
    planned = {}
    for group in groups:
        if group[1].get("systemBreaks"):
            duration = max(bar_duration(bar) for bar in group.values())
            future = [tick for tick in group[1]["systemBreaks"] if tick > duration]
            if future:
                # There is no sounding XML position yet for breaks on blank future beats.
                # Preserve those layout guides without advancing the part clocks.
                planned[group[1]["id"]] = future
    if planned:
        misc = ET.SubElement(ET.SubElement(root, "identification"), "miscellaneous")
        ET.SubElement(misc, "miscellaneous-field", {"name": PLANNED_BREAKS}).text = json.dumps(planned)
    part_list = ET.SubElement(root, "part-list")
    if multipart:
        group_start = ET.SubElement(part_list, "part-group", {"type": "start", "number": "1"})
        _child(group_start, "group-symbol", "line")
        _child(group_start, "group-barline", "yes")
    parts = {}
    for voice in voices:
        part_id = VOICE_PREFIX + str(voice) if multipart else "P1"
        declared = ET.SubElement(part_list, "score-part", {"id": part_id})
        _child(declared, "part-name", f"Voice {voice}" if multipart else "Music")
        parts[voice] = ET.SubElement(root, "part", {"id": part_id})
    if multipart:
        ET.SubElement(part_list, "part-group", {"type": "stop", "number": "1"})

    span_marks = SpanExporter(score.get("spans", []), score["measures"])
    key_alters = _key_alters(score["fifths"])
    capacity = score["beats"] * 16 // score["beat_type"]
    for number, group in enumerate(groups, 1):
        duration = max(bar_duration(bar) for bar in group.values())
        breaks = group[1].get("systemBreaks", [])
        for voice, part in parts.items():
            bar = group.get(voice)
            # Every part has one timed measure per slot. The encoded id distinguishes
            # an editable empty bar from a layout-only gap where this voice is absent.
            if bar is None:
                xml_id = f"{GAP_PREFIX}{voice}-{number}"
            else:
                encoded = urlsafe_b64encode(bar["id"].encode()).decode().rstrip("=")
                xml_id = ID_PREFIX + encoded
            attrs = {"number": str(number), "id": xml_id}
            if duration < capacity:
                attrs["implicit"] = "yes"
            measure = ET.SubElement(part, "measure", attrs)
            if group[1].get("newSystem"):
                ET.SubElement(measure, "print", {"new-system": "yes"})
            elif number > 1 and groups[number - 2][1].get("openEnd"):
                # Distinguish the wrap owned by the previous open end from an independent + Line.
                ET.SubElement(measure, "print", {"new-system": "yes", "id": f"{OPEN_WRAP_PREFIX}{voice}-{number}"})
            if number == 1:
                _write_attributes(measure, score)
            written = 0
            if bar is not None:
                written = _write_events(measure, bar, key_alters, span_marks, voice if multipart else None, breaks)
            for tick in breaks:
                if written <= tick <= duration:
                    # In a short or absent voice, split the normal alignment padding at each break.
                    if written < tick:
                        _child(ET.SubElement(measure, "forward"), "duration", tick - written)
                    ET.SubElement(measure, "print", {"new-system": "yes"})
                    written = tick
            if written < duration:
                # A trailing forward advances the part clock without inventing notes or rests.
                _child(ET.SubElement(measure, "forward"), "duration", duration - written)
            if group[1].get("openEnd"):
                _child(ET.SubElement(measure, "barline", {"location": "right"}), "bar-style", "none")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True).decode()


def _parse_xml(data):
    """Parse common external MusicXML DOCTYPEs offline and reject internal DTDs."""
    if not isinstance(data, bytes) or len(data) > MAX_XML_BYTES:
        raise ValueError("Provide an uncompressed MusicXML file of up to 8 MiB.")
    if data.startswith(b"PK"):
        raise ValueError("Please export uncompressed MusicXML (.musicxml or .xml).")
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate()
    depth = 0
    count = 0

    def start(name, attrs):
        nonlocal depth, count
        depth += 1
        count += 1
        if depth > 64 or count > 200_000:
            raise ValueError("This MusicXML document is too large or deeply nested.")
        builder.start(name, attrs)

    def end(name):
        nonlocal depth
        builder.end(name)
        depth -= 1

    def doctype(_name, _system_id, _public_id, has_subset):
        if has_subset:
            raise ValueError("MusicXML files containing internal DTDs are unsupported.")

    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    # Expat does not fetch external subsets. Decline any external entity use.
    parser.ExternalEntityRefHandler = lambda *_args: 0
    try:
        parser.Parse(data, True)
        return builder.close()
    except (expat.ExpatError, LookupError) as exc:
        raise ValueError(f"Malformed MusicXML: {exc}") from exc


def _allowed(node, names):
    for child in node:
        if child.tag not in names:
            raise ValueError(f"Unsupported MusicXML <{child.tag}> in <{node.tag}>.")


def _one(node, name, required=True):
    matches = node.findall(name)
    if len(matches) > 1 or (required and not matches):
        raise ValueError(f"Expected one <{name}> in <{node.tag}>.")
    return matches[0] if matches else None


def _text(node, name, required=True):
    child = _one(node, name, required)
    return (child.text or "").strip() if child is not None else None


def _num(value, name):
    # Accept integral XML decimals (e.g. 1.00). The only numbers in this
    # notation profile are small counts, octaves, alterations and durations.
    if not isinstance(value, str) or not re.fullmatch(r"[+-]?[0-9]{1,12}(?:\.0{1,12})?", value):
        raise ValueError(f"Expected a whole number for {name}.")
    return int(value.partition(".")[0])


def _read_attrs(node, state, initial):
    _allowed(node, {"divisions", "key", "time", "staves", "clef"})
    if _text(node, "staves", False) not in (None, "1"):
        raise ValueError("Only one staff is supported.")
    divisions = _text(node, "divisions", False)
    if divisions is not None:
        state["divisions"] = _num(divisions, "divisions")
        if state["divisions"] <= 0:
            raise ValueError("MusicXML divisions must be positive.")
    clef = _one(node, "clef", False)
    if clef is not None:
        _allowed(clef, {"sign", "line", "clef-octave-change"})
        if (_text(clef, "sign"), _text(clef, "line", False), _text(clef, "clef-octave-change", False)) not in (
            ("G", "2", None), ("G", None, None), ("G", "2", "0")
        ):
            raise ValueError("Only an unshifted treble clef is supported.")
    key = _one(node, "key", False)
    if key is not None:
        _allowed(key, {"fifths", "mode"})
        if _text(key, "mode", False) not in (None, "major"):
            raise ValueError("Explicit non-major key modes are unsupported in the editable format.")
        fifths = _num(_text(key, "fifths"), "fifths")
        if not initial and fifths != state["fifths"]:
            raise ValueError("Mid-score key signature changes are unsupported.")
        state["fifths"] = fifths
    time = _one(node, "time", False)
    if time is not None:
        _allowed(time, {"beats", "beat-type"})
        meter = (_num(_text(time, "beats"), "beats"), _num(_text(time, "beat-type"), "beat type"))
        if not initial and meter != (state["beats"], state["beat_type"]):
            raise ValueError("Mid-score time signature changes are unsupported.")
        state["beats"], state["beat_type"] = meter


def _read_note(note, state):
    _allowed(note, {"pitch", "rest", "duration", "voice", "type", "accidental", "stem", "staff", "beam", "tie", "notations"})
    if note.get("print-object") == "no" or any(name in note.attrib for name in ("attack", "release", "dynamics", "end-dynamics", "pizzicato")):
        raise ValueError("Hidden events and note playback overrides are unsupported.")
    if _text(note, "staff", False) not in (None, "1"):
        raise ValueError("Only one staff is supported.")
    voice = _text(note, "voice", False) or "1"
    if state["voice"] is not None and voice != state["voice"]:
        raise ValueError("Only one musical voice is supported in each treble part.")
    state["voice"] = voice
    if state["divisions"] is None:
        raise ValueError("MusicXML must specify divisions before its first note.")
    units = Fraction(_num(_text(note, "duration"), "duration") * 4, state["divisions"])
    duration = BY_LENGTH.get(units)
    if duration is None or _text(note, "type", False) not in (None, TYPE[duration]):
        raise ValueError("Use plain whole, half, quarter, eighth or sixteenth durations.")
    pitch = _one(note, "pitch", False)
    rest = _one(note, "rest", False)
    if (pitch is None) == (rest is None):
        raise ValueError("An event must have one pitch or one rest.")
    if rest is not None:
        _allowed(rest, {"display-step", "display-octave"})
        return f"R:{duration}"
    _allowed(pitch, {"step", "alter", "octave"})
    step = _text(pitch, "step")
    octave = _num(_text(pitch, "octave"), "octave")
    alter = _num(_text(pitch, "alter", False) or "0", "alter")
    if step not in tuple(LETTERS) or not 0 <= octave <= 9 or alter not in SPELLING:
        raise ValueError("Only pitches in octaves 0–9 with up to double accidentals are supported.")
    glyph = _text(note, "accidental", False)
    accepted = {None, ACCIDENTALS[alter]}
    if alter == 2:
        accepted.add("sharp-sharp")
    if glyph not in accepted:
        raise ValueError("The accidental marking disagrees with the spelled pitch or is unsupported.")
    return f"{step}{SPELLING[alter]}{octave}:{duration}"


def _bar_id(measure, index):
    bar_id = measure.get("id")
    if bar_id and bar_id.startswith(ID_PREFIX):
        encoded = bar_id[len(ID_PREFIX):]
        try:
            return b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True).decode()
        except (Base64Error, UnicodeDecodeError):
            pass  # An unrelated exporter may coincidentally use our prefix.
    return bar_id or f"m{index}"


def _read_part(part, voice):
    """Read one monophonic treble part; retain its ending clock for alignment."""
    _allowed(part, {"measure"})
    state = {"fifths": 0, "beats": 4, "beat_type": 4, "divisions": None, "voice": None}
    measures = []
    span_marks = SpanImporter()
    endings = []
    for index, measure in enumerate(part, 1):
        # Foreign files often omit measure ids. Scope generated ids to this voice.
        fallback = f"v{voice}-m{index}" if voice != 1 else f"m{index}"
        bar_id = _bar_id(measure, index) if measure.get("id") else fallback
        events = []
        chords = []
        new_system = False
        open_end = False
        breaks = set()
        padded = False
        cursor = 0  # Absolute sixteenths from this barline, regardless of XML divisions.
        try:
            _allowed(measure, {"attributes", "note", "print", "barline", "harmony", "forward"})
            for item in measure:
                if item.tag == "attributes":
                    _read_attrs(item, state, index == 1 and not events)
                elif item.tag == "forward":
                    # Closing silence aligns short parts. Internal offsets need explicit rests.
                    _allowed(item, {"duration", "voice", "staff"})
                    if not state["divisions"] or _text(item, "staff", False) not in (None, "1"):
                        raise ValueError("A forward needs divisions and a supported staff.")
                    if state["voice"] and _text(item, "voice", False) not in (None, state["voice"]):
                        raise ValueError("Only one musical voice is supported in each part.")
                    ticks = Fraction(_num(_text(item, "duration"), "forward duration") * 4, state["divisions"])
                    if ticks.denominator != 1 or ticks <= 0:
                        raise ValueError("A forward needs a positive duration in sixteenth-note ticks.")
                    padded = True
                    cursor += int(ticks)
                elif item.tag == "note":
                    if padded:
                        raise ValueError("Use written rests for silence before a note within a part.")
                    token = _read_note(item, state)
                    span_marks.read_note(item, bar_id, len(events))
                    events.append(token)
                    cursor += DURATIONS[_token(token)[3]]
                elif item.tag == "harmony":
                    chords.append(read_harmony(item, cursor, state["divisions"]))
                elif item.tag == "print":
                    # A page break starts a new system. The model stores the staff
                    # break alone so paper size can change without altering phrasing.
                    flags = (item.get("new-system", "no"), item.get("new-page", "no"))
                    if any(flag not in ("yes", "no") for flag in flags):
                        raise ValueError("MusicXML system and page break attributes must be yes or no.")
                    if "yes" in flags:
                        if cursor:
                            # The MusicXML cursor is still inside this same logical measure.
                            breaks.add(cursor)
                        elif not (measures and measures[-1].get("openEnd") and
                                  item.get("id") == f"{OPEN_WRAP_PREFIX}{voice}-{index}"):
                            new_system = True
                elif item.tag == "barline":
                    # Decorative bar styles may be regenerated, repeat/ending
                    # information changes performance and must be preserved.
                    _allowed(item, {"bar-style"})
                    if item.get("location", "right") == "right" and _text(item, "bar-style", False) == "none":
                        open_end = True
        except ValueError as exc:
            raise ValueError(f"Measure {index}: {exc}") from exc
        measures.append({"id": bar_id, "tokens": events, "chords": chords, "newSystem": new_system,
                         "openEnd": open_end, "systemBreaks": sorted(breaks)})
        endings.append(cursor)
    signature = {name: state[name] for name in ("fifths", "beats", "beat_type")}
    return measures, endings, signature, span_marks.finish()


def import_xml(data: bytes) -> dict:
    """Align the monophonic treble parts of a partwise score by musical measure."""
    root = _parse_xml(data)
    if root.tag != "score-partwise":
        raise ValueError("Only partwise MusicXML scores are supported.")
    _allowed(root, {"work", "movement-number", "movement-title", "identification", "defaults", "credit", "part-list", "part"})
    part_list = _one(root, "part-list")
    _allowed(part_list, {"score-part", "part-group"})
    ids = [part.get("id") for part in part_list.findall("score-part")]
    parts = {part.get("id"): part for part in root.findall("part")}
    if not ids or not all(ids) or set(ids) != parts.keys() or len(ids) != len(parts) or len(root.findall("part")) != len(ids):
        raise ValueError("The MusicXML score parts and part list must match.")

    # Ordinary part ids are independent of their displayed names. Our part ids also
    # preserve sparse lane numbers, e.g. voices 1 and 3 when voice 2 has no bars.
    native = all(re.fullmatch(VOICE_PREFIX + r"[1-9][0-9]*", pid) for pid in ids)
    voices = [int(pid[len(VOICE_PREFIX):]) for pid in ids] if native else list(range(1, len(ids) + 1))
    if voices[0] != 1 or voices != sorted(set(voices)):
        raise ValueError("Expected distinct voices in order from the first treble part.")

    bars_by_voice = []
    spans = []
    signature = None
    for voice, pid in zip(voices, ids):
        bars, endings, settings, marks = _read_part(parts[pid], voice)
        if signature is not None and signature != settings:
            raise ValueError("All linked voices must share a key and time signature.")
        if bars_by_voice and len(bars) != len(bars_by_voice[0][1]):
            raise ValueError("All parts need matching musical measure counts.")
        bars_by_voice.append((voice, bars, endings))
        signature = settings
        spans.extend(marks)

    planned_field = root.find(f"identification/miscellaneous/miscellaneous-field[@name='{PLANNED_BREAKS}']")
    try:
        planned = json.loads(planned_field.text or "{}") if planned_field is not None else {}
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid planned system breaks in MusicXML layout metadata.") from exc
    if not isinstance(planned, dict) or any(
        not isinstance(ticks, list) or any(type(tick) is not int for tick in ticks) for ticks in planned.values()
    ):
        raise ValueError("Invalid planned system breaks in MusicXML layout metadata.")
    measures = []
    for index, primary in enumerate(bars_by_voice[0][1]):
        slot = []
        end = 0
        breaks = set(planned.get(primary["id"], []))
        new_system = False
        open_end = False
        for voice, bars, endings in bars_by_voice:
            bar = bars[index]
            end = max(end, endings[index])
            # Collect layout from every part before placing it once on the primary bar.
            if bar.pop("newSystem", False):
                new_system = True
            if bar.pop("openEnd", False):
                open_end = True
            breaks.update(bar.pop("systemBreaks", []))
            is_gap = native and bar["id"] == f"{GAP_PREFIX}{voice}-{index + 1}" and (
                parts[VOICE_PREFIX + str(voice)][index].get("id") == bar["id"])
            if is_gap:
                if voice == 1 or bar["tokens"] or bar["chords"]:
                    raise ValueError("A voice gap must be an unmarked, silent secondary part.")
                continue
            if voice != 1:
                bar.update(startWith=primary["id"], voice=voice)
            slot.append(bar)
        if end > max(bar_duration(bar) for bar in slot):
            raise ValueError("Use written rests to preserve silence after the last event in every voice.")
        if new_system:
            primary["newSystem"] = True
        if open_end:
            primary["openEnd"] = True
        if breaks:
            primary["systemBreaks"] = sorted(breaks)
        measures.extend(slot)
    title = root.findtext("work/work-title") or root.findtext("movement-title") or "Untitled score"
    return validate_score({"title": title, **signature, "measures": measures, "spans": spans})
