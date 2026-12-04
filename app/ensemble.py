"""Presentation metadata for named voices, staff assignments and sung text."""
import json
import re
from xml.etree import ElementTree as ET

LAYOUT_FIELD = "scorelab.ensemble.v1"
STAFF_IDS_FIELD = "scorelab.staff-voice-bars.v1"
MAX_VOICE = 2**53 - 1
SYLLABLES = {"single", "begin", "middle", "end"}


def text_value(value, limit, label):
    """Keep printable Unicode, with a bound shared by the editor and API."""
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label} must be text of up to {limit} characters.")
    if any(not (ch in "\t\n\r" or 32 <= ord(ch) <= 0xD7FF or
                0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF)
           for ch in value):
        raise ValueError(f"{label} contains a character that cannot be saved in MusicXML.")
    return value.strip()


def voice_key(key):
    return isinstance(key, str) and re.fullmatch(r"[1-9][0-9]{0,15}", key) and int(key) <= MAX_VOICE


def normalize_metadata(score):
    result = {}
    artist = text_value(score.get("artist", ""), 240, "Artist")
    if artist:
        result["artist"] = artist
    if "staffGroups" in score:
        groups = score["staffGroups"]
        if not isinstance(groups, list) or not groups:
            raise ValueError("A staff plan needs at least one group of voices.")
        seen = set()
        for group in groups:
            if not isinstance(group, list) or not group:
                raise ValueError("Each staff in the plan needs at least one voice.")
            for voice in group:
                if type(voice) is not int or not 1 <= voice <= MAX_VOICE or voice in seen:
                    raise ValueError("Each voice in the staff plan needs a unique positive voice number.")
                seen.add(voice)
        result["staffGroups"] = [list(group) for group in groups]
    names = score.get("voiceNames", {})
    if not isinstance(names, dict) or not all(voice_key(key) for key in names):
        raise ValueError("Voice names must be keyed by positive voice numbers.")
    names = {key: text_value(name, 128, "Voice name") for key, name in names.items()}
    names = {key: name for key, name in names.items() if name}
    if names:
        result["voiceNames"] = names
    return result


def physical_staves(voices, plan, shared):
    """Layout may reserve as-yet unused voices. Leave unassigned voices independent."""
    if not plan:
        return [list(voices)] if shared else [[voice] for voice in voices]
    active = set(voices)
    staves = [[voice for voice in group if voice in active] for group in plan]
    assigned = {voice for group in staves for voice in group}
    return [staff for staff in staves if staff] + [[v] for v in voices if v not in assigned]


def prior_staff_order(previous, document):
    """Keep prior voice order for comparing existing reviews, using the new staff membership."""
    plan = document.get("staffGroups")
    if plan == previous.get("staffGroups") and document.get("sharedStaff") == previous.get("sharedStaff"):
        return document
    voices = sorted({bar.get("voice", 1) for bar in document["measures"]})
    old = physical_staves(voices, previous.get("staffGroups"), previous.get("sharedStaff"))
    current = physical_staves(voices, plan, document.get("sharedStaff"))
    rank = {voice: i for i, voice in enumerate(v for staff in old for v in staff)}
    ordered = [sorted(staff, key=rank.__getitem__) for staff in current]
    # Historical fingerprints included stem/seat order. Use the original order once
    # to tell a reordered staff from one whose written notes or membership changed.
    return document if ordered == current else {**document, "staffGroups": ordered}


def normalize_lyrics(bar):
    marks = bar.get("lyrics", [])
    if not isinstance(marks, list):
        raise ValueError("Lyrics must be a list of note positions and text.")
    result = {}
    for mark in marks:
        if not isinstance(mark, dict) or set(mark) - {"syllabic"} != {"index", "text"}:
            raise ValueError("Each lyric needs a note index and text.")
        index = mark["index"]
        if (type(index) is not int or not 0 <= index < len(bar["tokens"]) or
                index in result or bar["tokens"][index].startswith("R:")):
            raise ValueError("Place one lyric on each pitched event.")
        text = text_value(mark["text"], 256, "Lyric")
        if not text:
            raise ValueError("Remove the lyric or enter text.")
        item = {"index": index, "text": text}
        if "syllabic" in mark:
            if not isinstance(mark["syllabic"], str) or mark["syllabic"] not in SYLLABLES:
                raise ValueError("Choose single, begin, middle or end for a lyric syllable.")
            item["syllabic"] = mark["syllabic"]
        result[index] = item
    return [result[index] for index in sorted(result)]


def read_lyric(note):
    """Import a single line of sung text; reject unsupported verses or melismas explicitly."""
    elements = note.findall("lyric")
    if not elements:
        return None
    if len(elements) != 1 or [el.tag for el in elements[0]] not in (["text"], ["syllabic", "text"]):
        raise ValueError("Unsupported MusicXML lyric. Use a single text syllable per note.")
    lyric = {"text": text_value(elements[0].findtext("text"), 256, "Lyric")}
    if elements[0].find("syllabic") is not None:
        lyric["syllabic"] = elements[0].findtext("syllabic")
    return lyric


def xml_metadata(root, name, default):
    field = root.find(f"identification/miscellaneous/miscellaneous-field[@name='{name}']")
    if field is None:
        return default
    try:
        return json.loads(field.text or "")
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"Invalid MusicXML metadata in {name}.") from exc


def add_xml_metadata(root, name, value):
    """Create identification before the part list, as required by the MusicXML order."""
    identity = root.find("identification")
    if identity is None:
        identity = ET.Element("identification")
        before = next((i for i, el in enumerate(root) if el.tag in ("defaults","part-list","part")), len(root))
        root.insert(before, identity)
    misc = identity.find("miscellaneous")
    if misc is None:
        misc = ET.SubElement(identity, "miscellaneous")
    ET.SubElement(misc, "miscellaneous-field", {"name": name}).text = json.dumps(value, ensure_ascii=False)
