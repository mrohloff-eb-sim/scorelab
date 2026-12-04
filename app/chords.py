"""Lead-sheet chord symbols on the score timeline, including slash basses."""

from fractions import Fraction
import re
from xml.etree import ElementTree as ET

from .voices import SUBDIVISIONS, on_tick_grid, tick_number


# The keys are ScoreLab's displayed suffixes; values are MusicXML kind values.
KINDS = {
    "": "major", "m": "minor", "7": "dominant", "maj7": "major-seventh",
    "m7": "minor-seventh", "dim": "diminished", "dim7": "diminished-seventh",
    "m7b5": "half-diminished", "aug": "augmented", "sus2": "suspended-second",
    "sus4": "suspended-fourth", "6": "major-sixth", "m6": "minor-sixth",
    "9": "dominant-ninth", "maj9": "major-ninth", "m9": "minor-ninth",
    "11": "dominant-11th", "13": "dominant-13th", "5": "power",
}
SUFFIX_FOR_KIND = {kind: suffix for suffix, kind in KINDS.items()}
ALIASES = {
    "M": "", "maj": "", "major": "", "min": "m", "minor": "m", "-": "m",
    "dom7": "7", "M7": "maj7", "Δ": "maj7", "Δ7": "maj7", "Maj7": "maj7",
    "min7": "m7", "-7": "m7", "°": "dim", "o": "dim", "°7": "dim7",
    "o7": "dim7", "ø": "m7b5", "ø7": "m7b5", "m7(b5)": "m7b5", "+": "aug",
    "sus": "sus4", "M6": "6", "maj6": "6", "min6": "m6", "-6": "m6",
    "M9": "maj9", "Δ9": "maj9", "min9": "m9", "-9": "m9",
}
PATTERN = re.compile(r"([A-Ha-h])(##|bb|#|b)?([^/]*)(?:/([A-Ha-h])(##|bb|#|b)?)?")
GLYPHS = str.maketrans({"♯": "#", "♭": "b", "𝄪": "##", "𝄫": "bb"})
ALTERS = {"bb": -2, "b": -1, "": 0, "#": 1, "##": 2}
SPELLING = {number: spelling for spelling, number in ALTERS.items()}
LETTERS = "CDEFGAB"
NATURALS = (0, 2, 4, 5, 7, 9, 11)

# Each entry gives the diatonic step count and semitones from the root to
# successive chord tones. These recover slash basses from XML inversion numbers.
MAJOR = ((2, 4), (4, 7))
MINOR = ((2, 3), (4, 7))
DIMINISHED = ((2, 3), (4, 6))
DOMINANT = MAJOR + ((6, 10),)
MAJOR_SEVENTH = MAJOR + ((6, 11),)
MINOR_SEVENTH = MINOR + ((6, 10),)
TONES = {
    "": MAJOR, "m": MINOR, "dim": DIMINISHED, "7": DOMINANT,
    "maj7": MAJOR_SEVENTH, "m7": MINOR_SEVENTH,
    "dim7": DIMINISHED + ((6, 9),), "m7b5": DIMINISHED + ((6, 10),),
    "aug": ((2, 4), (4, 8)), "sus2": ((1, 2), (4, 7)), "sus4": ((3, 5), (4, 7)),
    "6": MAJOR + ((5, 9),), "m6": MINOR + ((5, 9),), "5": ((4, 7),),
    "9": DOMINANT + ((8, 14),), "maj9": MAJOR_SEVENTH + ((8, 14),),
    "m9": MINOR_SEVENTH + ((8, 14),), "11": DOMINANT + ((8, 14), (10, 17)),
    "13": DOMINANT + ((8, 14), (10, 17), (12, 21)),
}


def _parse_symbol(symbol):
    if not isinstance(symbol, str):
        raise ValueError("A chord symbol must be text, such as G7/B.")
    match = PATTERN.fullmatch(symbol.strip().translate(GLYPHS))
    if not match:
        raise ValueError(f"Invalid chord symbol {symbol!r}. Try C, F#m or G7/B.")
    letter, accidental, suffix, bass_letter, bass_accidental = match.groups()
    suffix = ALIASES.get(suffix, suffix)
    if suffix not in KINDS:
        raise ValueError(f"Unsupported chord quality in {symbol!r}.")
    # Keep international B-natural internally. Accept German H as an input alias.
    root = letter.upper().replace("H", "B") + (accidental or "")
    bass = (bass_letter.upper().replace("H", "B") + (bass_accidental or "")) if bass_letter else ""
    return root, suffix, bass


def _symbol(root, suffix, bass):
    return root + suffix + ("/" + bass if bass else "")


def normalize_symbol(symbol: str) -> str:
    """Canonical spelling for both the editable score and the chord-entry form."""
    return _symbol(*_parse_symbol(symbol))


def _pitch_class(spelling):
    # Reduce enharmonic names at the octave boundary, including B# and Cbb.
    return (NATURALS[LETTERS.index(spelling[0])] + ALTERS[spelling[1:]]) % 12


def chord_voicing(symbol: str) -> list[int]:
    """Return ascending MIDI pitches for a block chord accompanying the treble melody."""
    root, suffix, bass = _parse_symbol(symbol)
    root_class = _pitch_class(root)
    # Keep roots close to middle C's lower octave, from G2 through F#3.
    root_note = 43 + (root_class - 7) % 12
    intervals = [0] + [semitones for _, semitones in TONES[suffix]]
    if not bass or _pitch_class(bass) == root_class:
        return [root_note + step for step in intervals]

    bass_note = 36 + _pitch_class(bass)  # C2–B2, with room for the harmony above it.
    if root_note <= bass_note:
        root_note += 12
    # Move a matching lower chord tone into the bass. Keep compound extensions
    # in their written upper register, even when the bass doubles an extension.
    upper = [root_note + step for step in intervals
             if step >= 12 or (root_note + step) % 12 != bass_note % 12]
    return [bass_note, *upper]


def normalize_chords(value: list, capacity: int) -> list:
    """Return a detached, ordered list and reject ambiguous same-tick changes."""
    if not isinstance(value, list):
        raise ValueError("Measure chords must be a list.")
    by_tick = {}
    for chord in value:
        if not isinstance(chord, dict) or set(chord) != {"at", "symbol"}:
            raise ValueError("Each chord needs an at position and a symbol.")
        at = chord["at"]
        if not on_tick_grid(at) or not 0 <= at < capacity:
            raise ValueError("Chord positions must be on the 128th-note grid (one eighth of a sixteenth-note tick) inside the measure.")
        if at in by_tick:
            raise ValueError(f"More than one chord was placed at tick {at}.")
        by_tick[at] = {"at": tick_number(at), "symbol": normalize_symbol(chord["symbol"])}
    return [by_tick[at] for at in sorted(by_tick)]


def transpose_symbol(symbol: str, shift) -> str:
    """Use the melody's spelled-interval operation on both independent pitch names."""
    root, suffix, bass = _parse_symbol(symbol)
    root = shift(root[0], root[1:])
    if bass:
        bass = shift(bass[0], bass[1:])
    return _symbol(root, suffix, bass)


def _write_pitch(parent, name, pitch):
    element = ET.SubElement(parent, name)
    ET.SubElement(element, name + "-step").text = pitch[0]
    if pitch[1:]:
        ET.SubElement(element, name + "-alter").text = str(ALTERS[pitch[1:]])


def write_harmony(parent, chord, units_per_tick=1) -> None:
    """Write the chord offset in the MusicXML divisions used by this part."""
    root, suffix, bass = _parse_symbol(chord["symbol"])
    harmony = ET.SubElement(parent, "harmony")
    _write_pitch(harmony, "root", root)
    ET.SubElement(harmony, "kind", {"text": suffix}).text = KINDS[suffix]
    if bass:
        _write_pitch(harmony, "bass", bass)
    if chord["at"]:
        ET.SubElement(harmony, "offset", {"sound": "yes"}).text = str(int(chord["at"] * units_per_tick))


def _children(node, allowed, required):
    # A second root/kind is a stacked harmony; the editable model has one root.
    items = {}
    for child in node:
        if child.tag not in allowed or child.tag in items:
            raise ValueError(f"Unsupported MusicXML <{child.tag}> in <{node.tag}>.")
        items[child.tag] = child
    if not required <= items.keys():
        raise ValueError(f"Unsupported MusicXML <{node.tag}>: expected {', '.join(sorted(required))}.")
    return items


def _number(element):
    # XML decimal values are exact. Fraction keeps offsets on the correct tick
    # when an exporter uses low or unusual divisions rather than four.
    text = (element.text or "").strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,12}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})", text):
        raise ValueError(f"Unsupported MusicXML <{element.tag}> numeric value.")
    return Fraction(text)


def _read_pitch(element):
    name = element.tag
    step, alter = name + "-step", name + "-alter"
    allowed = {step, alter}
    if name == "bass":
        allowed.add("bass-separator")  # Editorial slashes are rendered in house style.
    fields = _children(element, allowed, {step})
    letter = (fields[step].text or "").strip()
    number = _number(fields[alter]) if alter in fields else 0
    if letter not in tuple("ABCDEFG") or number not in SPELLING:
        raise ValueError(f"Unsupported MusicXML {name} pitch or accidental.")
    return letter + SPELLING[number]


def _read_inversion(element, root, suffix, bass):
    number = _number(element)
    if number.denominator != 1 or not 0 <= number <= len(TONES[suffix]):
        raise ValueError("Unsupported MusicXML chord inversion number.")
    if number == 0:
        return bass
    steps, semitones = TONES[suffix][int(number) - 1]
    root_index = LETTERS.index(root[0])
    octave, bass_index = divmod(root_index + steps, 7)
    alter = NATURALS[root_index] + ALTERS[root[1:]] + semitones - 12 * octave - NATURALS[bass_index]
    if alter not in SPELLING:
        raise ValueError("The inverted chord bass exceeds the double-accidental range.")
    spelled = LETTERS[bass_index] + SPELLING[alter]
    if bass and bass != spelled:
        raise ValueError("The MusicXML chord inversion and specified bass disagree.")
    return spelled


def read_harmony(node, cursor: int | float, divisions: int | None) -> dict:
    """Read an absolute bar tick from the current cursor plus an optional XML offset."""
    if node.get("print-object", "yes") == "no" or node.get("type", "explicit") != "explicit":
        raise ValueError("Unsupported MusicXML hidden, implied or alternate harmony.")
    fields = _children(node, {"root", "kind", "bass", "offset", "staff", "inversion"}, {"root", "kind"})
    if "staff" in fields and (fields["staff"].text or "").strip() != "1":
        raise ValueError("Unsupported MusicXML chord staff.")
    root = _read_pitch(fields["root"])
    kind = (fields["kind"].text or "").strip()
    if kind not in SUFFIX_FOR_KIND:
        raise ValueError(f"Unsupported MusicXML chord kind {kind!r}.")
    suffix = SUFFIX_FOR_KIND[kind]
    # Some writers encode an alteration only in the displayed suffix. Silently
    # replacing that text with the base kind would change the musician's part.
    printed = fields["kind"].get("text", "").strip().translate(GLYPHS)
    if printed and printed != kind and ALIASES.get(printed, printed) != suffix:
        raise ValueError(f"Unsupported MusicXML chord display text {printed!r} for {kind!r}.")
    bass = _read_pitch(fields["bass"]) if "bass" in fields else ""
    if "inversion" in fields:
        bass = _read_inversion(fields["inversion"], root, suffix, bass)
    position = Fraction(cursor)
    if "offset" in fields:
        offset = _number(fields["offset"])
        if offset:
            if divisions is None or divisions <= 0:
                raise ValueError("MusicXML divisions must be specified before a nonzero chord offset.")
            position += offset * 4 / divisions
    if SUBDIVISIONS % position.denominator or position < 0:
        raise ValueError("The MusicXML chord offset must land on the 128th-note grid (one eighth of a sixteenth-note tick).")
    return {"at": tick_number(position), "symbol": _symbol(root, suffix, bass)}
