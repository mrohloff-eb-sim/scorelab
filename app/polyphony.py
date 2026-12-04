"""Simultaneous pitches on a single rhythmic event."""
from copy import deepcopy
from xml.etree import ElementTree as ET


def note_pitches(bar, index):
    first = bar['tokens'][index].partition(':')[0]
    extra = next((mark['pitches'] for mark in bar.get('noteheads', []) if mark['index'] == index), [])
    return [first, *extra]


def normalize_noteheads(bar):
    from .notation import _token
    marks = bar.get('noteheads', [])
    if not isinstance(marks, list):
        raise ValueError('Additional noteheads must be a list.')
    result, seen = [], set()
    for mark in marks:
        if not isinstance(mark, dict) or set(mark) != {'index', 'pitches'}:
            raise ValueError('Additional noteheads need an event index and pitches.')
        index, pitches = mark['index'], mark['pitches']
        if type(index) is not int or not 0 <= index < len(bar['tokens']) or index in seen:
            raise ValueError('Additional noteheads need a distinct existing event index.')
        if bar['tokens'][index].startswith('R:') or not isinstance(pitches, list) or not pitches:
            raise ValueError('Add pitches to a note. Use another voice for simultaneous rests.')
        for pitch in pitches:
            if not isinstance(pitch, str) or _token(pitch + ':q')[0] is None:
                raise ValueError('Use pitches such as C4, E4 or G#4.')
        all_pitches = [bar['tokens'][index].partition(':')[0], *pitches]
        if len(set(all_pitches)) != len(all_pitches):
            raise ValueError('Each pitch in a chord must be distinct.')
        result.append({'index': index, 'pitches': list(pitches)})
        seen.add(index)
    return sorted(result, key=lambda mark: mark['index'])


def write_noteheads(measure, note, bar, index, key_alters, previous):
    from .notation import _token, ALTER, ACCIDENTALS
    for pitch in note_pitches(bar, index)[1:]:
        letter, accidental, octave, _ = _token(pitch + ':q')
        added = deepcopy(note)
        added.insert(0, ET.Element('chord'))
        old_pitch = added.find('pitch')
        old_pitch.clear()
        ET.SubElement(old_pitch, 'step').text = letter
        alter = ALTER[accidental or '']
        if alter:
            ET.SubElement(old_pitch, 'alter').text = str(alter)
        ET.SubElement(old_pitch, 'octave').text = octave
        old_accidental = added.find('accidental')
        if old_accidental is not None:
            added.remove(old_accidental)
        if previous.get((letter, octave), key_alters.get(letter, 0)) != alter:
            symbol = ET.Element('accidental')
            symbol.text = ACCIDENTALS[alter]
            # Accidental follows the written type/dot and precedes timing/notations.
            position = next((i for i, child in enumerate(added) if child.tag in ('time-modification', 'stem', 'beam', 'notations')), len(added))
            added.insert(position, symbol)
        previous[letter, octave] = alter
        for beam in added.findall('beam'):
            added.remove(beam)
        for notations in added.findall('notations'):
            for mark in list(notations):
                if mark.tag != 'tied':
                    notations.remove(mark)
            if not len(notations):
                added.remove(notations)
        measure.append(added)


def split_staff_voices(root):
    """Normalize a single MusicXML staff's independent voices to editable lanes."""
    from fractions import Fraction
    from .notation import DURATIONS, TYPE, ID_PREFIX, VOICE_PREFIX, _duration_ticks
    from base64 import urlsafe_b64encode
    parts = root.findall('part')
    if len(parts) != 1:
        return root
    part = parts[0]
    import json
    metadata_text = root.findtext("identification/miscellaneous/miscellaneous-field[@name='scorelab.shared-staff-bars.v1']")
    try:
        metadata = json.loads(metadata_text) if metadata_text else {}
    except (ValueError, RecursionError) as exc:
        raise ValueError('Invalid shared-staff voice identifiers.') from exc
    if not isinstance(metadata, dict) or any(not isinstance(key, str) or not isinstance(ids, list) or len(ids) != len(part) or any(not isinstance(mid, str) for mid in ids) for key, ids in metadata.items()):
        raise ValueError('Invalid shared-staff voice identifiers.')
    names = list(dict.fromkeys([*(note.findtext('voice', '1') for note in part.findall('measure/note')), *metadata]))
    if all(name.isascii() and name.isdigit() and int(name)>0 for name in names):
        names.sort(key=int)
    if len(names) < 2:
        return root
    if any(note.findtext('staff', '1') != '1' for note in part.findall('measure/note')):
        raise ValueError('Only a single treble staff is supported for shared-staff voices.')
    result = deepcopy(root)
    result.remove(result.find('part'))
    declared = result.find('part-list')
    if declared is None or any(measure.tag != 'measure' for measure in part):
        raise ValueError('A MusicXML part needs a part list and measures.')
    declared.clear()
    targets = {}
    for number, name in enumerate(names, 1):
        lane = int(name) if metadata else number
        pid = VOICE_PREFIX + str(lane)
        declaration = ET.SubElement(declared, 'score-part', {'id': pid})
        ET.SubElement(declaration, 'part-name').text = 'Voice ' + str(number)
        targets[name] = ET.SubElement(result, 'part', {'id': pid})
    divisions = None
    for ordinal, measure in enumerate(part, 1):
        bars, clocks = {}, {}
        for number, (name, target) in enumerate(targets.items(), 1):
            original_id = measure.get('id', f'm{ordinal}')
            identifier = original_id if number == 1 else f'v{number}-{original_id}'
            encoded = urlsafe_b64encode(identifier.encode()).decode().rstrip('=')
            xml_id = metadata[name][ordinal-1] if name in metadata else ID_PREFIX + encoded
            bars[name] = ET.SubElement(target, 'measure', {**measure.attrib, 'id': xml_id})
            clocks[name] = Fraction(0)
        cursor = Fraction(0)
        previous_onset = None
        previous_voice = None
        def fill_gap(name, end):
            gap = end - clocks[name]
            if gap < 0:
                raise ValueError('Overlapping notes in one voice need separate voice numbers.')
            for duration, ticks in sorted(DURATIONS.items(), key=lambda pair: -pair[1]):
                ticks = Fraction(ticks)
                while gap >= ticks:
                    rest = ET.SubElement(bars[name], 'note')
                    ET.SubElement(rest, 'rest')
                    value = ticks * divisions / 4
                    ET.SubElement(rest, 'duration').text = str(value.numerator) if value.denominator == 1 else str(float(value))
                    ET.SubElement(rest, 'voice').text = name
                    ET.SubElement(rest, 'type').text = TYPE[duration[0]]
                    if duration.endswith('.'):
                        ET.SubElement(rest, 'dot')
                    gap -= ticks
                    clocks[name] += ticks
            if gap:
                raise ValueError('Write explicit rests for the gaps between tuplet notes in each voice.')
        for item in measure:
            if item.tag == 'attributes':
                raw = item.findtext('divisions')
                if raw is not None:
                    if cursor and divisions is not None and Fraction(raw) != divisions:
                        raise ValueError('Change MusicXML divisions at a bar boundary.')
                    divisions = Fraction(raw)
                for bar in bars.values():
                    bar.append(deepcopy(item))
            elif item.tag in ('backup', 'forward'):
                if divisions is None:
                    raise ValueError('Specify divisions before changing the MusicXML cursor.')
                ticks = _duration_ticks(item, divisions)
                if ticks <= 0:
                    raise ValueError('A voice cursor needs a positive duration.')
                cursor += -ticks if item.tag == 'backup' else ticks
                if cursor < 0:
                    raise ValueError('A MusicXML backup crossed the bar boundary.')
                if item.tag == 'forward' and not metadata:
                    name = item.findtext('voice') or previous_voice or names[0]
                    if name not in bars:
                        raise ValueError('A forward refers to an unknown voice.')
                    fill_gap(name, cursor)
            elif item.tag == 'note':
                if divisions is None:
                    raise ValueError('Specify divisions before the first note.')
                name = item.findtext('voice', '1')
                length = _duration_ticks(item, divisions)
                chord = item.find('chord') is not None
                if chord:
                    if name != previous_voice or previous_onset is None:
                        raise ValueError('A chord must follow a note in its own voice.')
                else:
                    fill_gap(name, cursor)
                    previous_onset, previous_voice = cursor, name
                    clocks[name] = cursor + length
                    cursor += length
                bars[name].append(deepcopy(item))
            elif item.tag == 'print':
                name = previous_voice or names[0]
                bars[name].append(deepcopy(item))
            elif item.tag in ('direction', 'harmony'):
                name = item.findtext('voice') or names[0]
                if name not in bars:
                    raise ValueError('A direction refers to an unknown voice.')
                # Place the direction after explicit silence, at the same musical instant.
                fill_gap(name, cursor)
                bars[name].append(deepcopy(item))
            else:
                for bar in bars.values():
                    bar.append(deepcopy(item))
    identity = result.find('identification')
    if identity is None:
        identity = ET.Element('identification')
        position = next((i for i, child in enumerate(result) if child.tag in ('defaults', 'part-list', 'part')), len(result))
        result.insert(position, identity)
    misc = identity.find('miscellaneous')
    if misc is None:
        misc = ET.SubElement(identity, 'miscellaneous')
    ET.SubElement(misc, 'miscellaneous-field', {'name': 'scorelab.shared-staff.v1'}).text = 'true'
    return result


def merge_staff_voices(root):
    """Export independent lanes as standard MusicXML voices using backup elements."""
    import json
    from fractions import Fraction
    parts = root.findall('part')
    if len(parts) < 2:
        return
    metadata = {part.get('id').removeprefix('scorelab-voice-'): [measure.get('id') for measure in part] for part in parts}
    identity = root.find('identification')
    misc = identity.find('miscellaneous')
    ET.SubElement(misc, 'miscellaneous-field', {'name': 'scorelab.shared-staff-bars.v1'}).text = json.dumps(metadata)
    merged = ET.Element('part', {'id': 'P1'})
    for number in range(len(parts[0])):
        measure = ET.SubElement(merged, 'measure', parts[0][number].attrib)
        cursor = Fraction(0)
        barlines = []
        for voice_index, part in enumerate(parts):
            if voice_index and cursor:
                backup = ET.SubElement(measure, 'backup')
                ET.SubElement(backup, 'duration').text = str(cursor.numerator) if cursor.denominator == 1 else str(float(cursor))
                cursor = Fraction(0)
            for item in part[number]:
                if item.tag == 'barline':
                    if voice_index == 0:
                        barlines.append(deepcopy(item))
                    continue
                if voice_index and item.tag in ('attributes', 'print'):
                    continue
                measure.append(deepcopy(item))
                if item.tag == 'forward' or (item.tag == 'note' and item.find('chord') is None):
                    cursor += Fraction(item.findtext('duration'))
        measure.extend(barlines)
    for part in parts:
        root.remove(part)
    root.append(merged)
    declared = root.find('part-list')
    declared.clear()
    name = ET.SubElement(declared, 'score-part', {'id': 'P1'})
    ET.SubElement(name, 'part-name').text = 'Music'
