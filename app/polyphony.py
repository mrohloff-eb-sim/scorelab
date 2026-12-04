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


def _unpack_part(part, lanes, native_ids):
    """Split a physical staff's MusicXML cursor into independent, editable lanes."""
    from base64 import urlsafe_b64encode
    from fractions import Fraction
    import re
    from .notation import DURATIONS, TYPE, ID_PREFIX, VOICE_PREFIX, OPEN_WRAP_PREFIX, _duration_ticks, _num

    targets = {name: ET.Element('part', {'id': VOICE_PREFIX + str(voice)}) for name, voice in lanes.items()}
    first = next(iter(lanes))
    divisions = None
    for ordinal, measure in enumerate(part, 1):
        if measure.tag != 'measure':
            raise ValueError('A staff part must contain measures.')
        bars, clocks = {}, {}
        for name, voice in lanes.items():
            if native_ids:
                xml_id = native_ids[name][ordinal - 1]
            else:
                original = measure.get('id', f'm{ordinal}')
                identifier = original if voice == 1 else f'v{voice}-{original}'
                xml_id = ID_PREFIX + urlsafe_b64encode(identifier.encode()).decode().rstrip('=')
            bars[name] = ET.SubElement(targets[name], 'measure', {**measure.attrib, 'id': xml_id})
            clocks[name] = Fraction(0)
        cursor = Fraction(0)
        active = first
        last_note = None

        def fill_gap(name, end):
            # External exporters may use cursor jumps before a voice's next onset.
            gap = end - clocks[name]
            if gap < 0:
                raise ValueError('Overlapping notes in one voice need separate voice numbers.')
            for dur, ticks in sorted(DURATIONS.items(), key=lambda pair: -pair[1]):
                ticks = Fraction(ticks)
                while gap >= ticks:
                    rest = ET.SubElement(bars[name], 'note')
                    ET.SubElement(rest, 'rest')
                    value = ticks * divisions / 4
                    ET.SubElement(rest, 'duration').text = str(value.numerator) if value.denominator == 1 else str(float(value))
                    ET.SubElement(rest, 'voice').text = name
                    ET.SubElement(rest, 'type').text = TYPE[dur[0]]
                    if dur.endswith('.'):
                        ET.SubElement(rest, 'dot')
                    gap -= ticks
                    clocks[name] += ticks
            if gap:
                raise ValueError('Write explicit rests for the gaps between tuplet notes in each voice.')

        for item in measure:
            if item.tag == 'attributes':
                raw = item.findtext('divisions')
                if raw is not None:
                    value = _num(raw, 'divisions')
                    if value <= 0 or (cursor and value != divisions):
                        raise ValueError('Specify positive MusicXML divisions at a bar boundary.')
                    divisions = value
                for bar in bars.values():
                    bar.append(deepcopy(item))
            elif item.tag in ('backup', 'forward'):
                if divisions is None:
                    raise ValueError('Specify divisions before changing the MusicXML cursor.')
                ticks = _duration_ticks(item, divisions)
                if ticks <= 0:
                    raise ValueError('A voice cursor needs a positive duration.')
                cursor += -ticks if item.tag == 'backup' else ticks
                last_note = None
                if cursor < 0:
                    raise ValueError('A MusicXML backup crossed the bar boundary.')
                if item.tag == 'forward':
                    name = item.findtext('voice') or active
                    active = name
                    if name not in bars:
                        raise ValueError('A forward refers to an unknown voice.')
                    if native_ids and item.find('voice') is not None:
                        # Keep explicit export padding separate from rests the user entered.
                        bars[name].append(deepcopy(item))
                        clocks[name] = cursor
                    elif not native_ids:
                        fill_gap(name, cursor)
            elif item.tag == 'note':
                if divisions is None:
                    raise ValueError('Specify divisions before the first note.')
                name = item.findtext('voice', '1')
                active = name
                length = _duration_ticks(item, divisions)
                if item.find('chord') is not None:
                    if last_note != name:
                        raise ValueError('A chord must follow a note in its own voice.')
                else:
                    fill_gap(name, cursor)
                    last_note = name
                    clocks[name] = cursor + length
                    cursor += length
                bars[name].append(deepcopy(item))
            elif item.tag == 'print':
                name = active
                if not cursor:
                    name = first
                copy = deepcopy(item)
                if (copy.get('id') or '').startswith(OPEN_WRAP_PREFIX):
                    copy.set('id', f'{OPEN_WRAP_PREFIX}{lanes[name]}-{ordinal}')
                bars[name].append(copy)
            elif item.tag in ('direction', 'harmony'):
                # Harmony has no MusicXML voice child. Native harmony IDs remember
                # which singer owns the symbol when two voices share this staff.
                owner = re.fullmatch(r'scorelab-harmony-v([0-9]+)-[0-9]+-[0-9]+', item.get('id', ''))
                name = owner.group(1) if owner and native_ids else item.findtext('voice') or first
                if name not in bars:
                    raise ValueError('A direction refers to an unknown voice.')
                if item.tag == 'harmony' and not native_ids and clocks[name] != cursor:
                    # An external chord may be positioned inside a held note.
                    copy = deepcopy(item)
                    offset = copy.find('offset')
                    if offset is None:
                        offset = ET.SubElement(copy, 'offset')
                    offset.text = str(float(Fraction(offset.text or '0') + (cursor - clocks[name]) * divisions / 4))
                    bars[name].append(copy)
                else:
                    fill_gap(name, cursor)
                    bars[name].append(deepcopy(item))
            else:
                for bar in bars.values():
                    bar.append(deepcopy(item))
    return targets


def split_staff_voices(root):
    """Accept a mix of one-voice and polyphonic parts, preserving native voice and bar IDs."""
    from .ensemble import (LAYOUT_FIELD, STAFF_IDS_FIELD, add_xml_metadata, voice_key, xml_metadata)
    from .notation import VOICE_PREFIX
    parts = root.findall('part')
    listed = root.findall('part-list/score-part')
    declarations = {node.get('id'): node for node in listed}
    by_id = {node.get('id'): node for node in parts}
    if not parts or len(by_id) != len(parts) or len(declarations) != len(listed) or by_id.keys() != declarations.keys():
        # The main MusicXML reader supplies the diagnostic for a malformed part list.
        return root
    metadata = xml_metadata(root, STAFF_IDS_FIELD, {})
    if not isinstance(metadata, dict) or set(metadata) - by_id.keys():
        raise ValueError('Invalid shared-staff identifiers.')
    legacy = xml_metadata(root, 'scorelab.shared-staff-bars.v1', None)
    if legacy is not None:
        if len(parts) != 1 or metadata:
            raise ValueError('Invalid shared-staff identifiers.')
        metadata = {parts[0].get('id'): legacy}
    descriptions = []
    for pid in declarations:
        part = by_id[pid]
        ids = metadata.get(pid, {})
        if (not isinstance(ids, dict) or any(not voice_key(key) or not isinstance(seq, list) or
               len(seq) != len(part) or any(not isinstance(mid, str) for mid in seq) for key, seq in ids.items())):
            raise ValueError('Invalid shared-staff voice identifiers.')
        names = list(dict.fromkeys([*(note.findtext('voice', '1') for note in part.findall('measure/note')), *ids]))
        if ids and set(names) != set(ids):
            raise ValueError('A note refers to a voice missing from the shared-staff metadata.')
        if ids:
            names = list(ids)
        elif all(voice_key(name) for name in names):
            names.sort(key=int)
        descriptions.append((pid, part, ids, names or ['1']))
    if all(len(names) < 2 for _, _, _, names in descriptions):
        return root

    layout = xml_metadata(root, LAYOUT_FIELD, {})
    if not isinstance(layout, dict):
        raise ValueError('Invalid MusicXML staff plan.')
    # Native IDs identify lanes independently of the order in which staves are printed.
    native = bool(metadata)
    next_voice = 1
    flattened, plan = {}, []
    for pid, part, ids, names in descriptions:
        if ids:
            lanes = {name: int(name) for name in names}
        elif native and pid.startswith(VOICE_PREFIX) and voice_key(pid[len(VOICE_PREFIX):]) and len(names) == 1:
            lanes = {names[0]: int(pid[len(VOICE_PREFIX):])}
        else:
            lanes = {name: n for n, name in enumerate(names, next_voice)}
        next_voice += len(lanes)
        plan.append(list(lanes.values()))
        if len(lanes) > 1:
            children = _unpack_part(part, lanes, ids)
        else:
            # One-voice sources can retain standard encoded bar/gap IDs and timing unchanged.
            children = {names[0]: part}
        part_name = declarations[pid].findtext('part-name', '')
        for name, voice in lanes.items():
            if voice in flattened:
                raise ValueError('The same voice appears on more than one staff.')
            node = children[name]
            node.set('id', VOICE_PREFIX + str(voice))
            label = (layout.get('voiceNames') or {}).get(str(voice)) if isinstance(layout.get('voiceNames'), dict) else None
            if not label and not native and part_name and part_name != 'Music':
                label = part_name if len(lanes) == 1 else f'{part_name} {name}'
            flattened[voice] = (node, label or f'Voice {voice}')

    for part in parts:
        root.remove(part)
    declared = root.find('part-list')
    declared.clear()
    for voice, (node, name) in sorted(flattened.items()):
        root.append(node)
        ref = ET.SubElement(declared, 'score-part', {'id': node.get('id')})
        ET.SubElement(ref, 'part-name').text = name
    if len(plan) == 1 and 'staffGroups' not in layout:
        if root.find("identification/miscellaneous/miscellaneous-field[@name='scorelab.shared-staff.v1']") is None:
            add_xml_metadata(root, 'scorelab.shared-staff.v1', True)
    elif not native and 'staffGroups' not in layout:
        # A foreign part is a physical staff. Reconstruct the represented arrangement.
        layout['staffGroups'] = plan
        old = root.find(f"identification/miscellaneous/miscellaneous-field[@name='{LAYOUT_FIELD}']")
        if old is not None:
            root.find('identification/miscellaneous').remove(old)
        add_xml_metadata(root, LAYOUT_FIELD, layout)
    return root


def _merge_measures(parts, voices, pid):
    """Write independent voices into one physical staff with standard backup elements."""
    from fractions import Fraction
    from .clefs import clef_from_xml
    from .notation import GAP_PREFIX, _write_clef
    merged = ET.Element('part', {'id': pid})
    effective = {}
    last_clef = None
    for index in range(len(parts[0])):
        measure = ET.SubElement(merged, 'measure', parts[0][index].attrib)
        # A missing lane can have an obsolete clef. Print the current sounding lane's clef.
        active = []
        for voice, part in zip(voices, parts):
            sign = part[index].findtext('attributes/clef/sign')
            if sign:
                effective[voice] = clef_from_xml(sign, part[index].findtext('attributes/clef/line'))
            if not part[index].get('id', '').startswith(GAP_PREFIX):
                active.append(voice)
        clef = effective[(active or voices)[0]]
        attributes = deepcopy(parts[0][index].find('attributes'))
        if attributes is None:
            attributes = ET.Element('attributes')
        for old_clef in attributes.findall('clef'):
            attributes.remove(old_clef)
        if clef != last_clef:
            _write_clef(attributes, clef)
            last_clef = clef
        # The first voice owns all staff-wide barlines, new systems and attributes.
        cursor = Fraction(0)
        trailing = []
        for pos, (voice, part) in enumerate(zip(voices, parts)):
            if pos and cursor:
                backup = ET.SubElement(measure, 'backup')
                ET.SubElement(backup, 'duration').text = str(cursor)
                cursor = Fraction(0)
            for i, original in enumerate(part[index]):
                if original.tag == 'attributes' or (original.tag == 'print' and pos):
                    continue
                item = deepcopy(original)
                if item.tag == 'barline':
                    if not pos:
                        if item.get('location') == 'left':
                            measure.append(item)
                        else:
                            trailing.append(item)
                    continue
                if item.tag == 'forward':
                    ET.SubElement(item, 'voice').text = str(voice)
                if item.tag == 'note' and item.find('pitch') is not None and item.findtext('type') != 'whole':
                    # The editor and external engravers use the same upper/lower
                    # voice order, including measures where a companion is silent.
                    stem = ET.Element('stem')
                    stem.text = 'up' if pos < (len(voices) + 1) // 2 else 'down'
                    before = next((j for j, child in enumerate(item)
                                   if child.tag in ('staff', 'beam', 'notations', 'lyric')), len(item))
                    item.insert(before, stem)
                if item.tag == 'harmony':
                    item.set('id', f'scorelab-harmony-v{voice}-{index + 1}-{i}')
                if item.tag == 'direction':
                    tag = ET.Element('voice')
                    tag.text = str(voice)
                    before = next((j for j, child in enumerate(item) if child.tag in ('staff', 'sound')), len(item))
                    item.insert(before, tag)
                measure.append(item)
                if item.tag == 'forward' or (item.tag == 'note' and item.find('chord') is None):
                    cursor += Fraction(item.findtext('duration'))
        if len(attributes):
            before = next((i for i, item in enumerate(measure) if item.tag != 'print'), len(measure))
            measure.insert(before, attributes)
        measure.extend(trailing)
    return merged


def merge_staff_voices(root, score, voices):
    """Only combine the voices assigned to each individual physical staff."""
    from .ensemble import STAFF_IDS_FIELD, add_xml_metadata, physical_staves
    staves = physical_staves(voices, score.get('staffGroups'), score.get('sharedStaff'))
    original = list(root.findall('part'))
    parts = dict(zip(voices, original))
    if staves == [[v] for v in voices]:
        return
    declared = root.find('part-list')
    declared.clear()
    for part in original:
        root.remove(part)
    if len(staves) > 1:
        start = ET.SubElement(declared, 'part-group', {'type':'start', 'number':'1'})
        ET.SubElement(start, 'group-symbol').text = 'line'
        ET.SubElement(start, 'group-barline').text = 'yes'
    ids_by_staff = {}
    for group in staves:
        labels = [score.get('voiceNames', {}).get(str(v), f'Voice {v}') for v in group]
        if len(group) == 1:
            part = parts[group[0]]
        else:
            group_parts = [parts[v] for v in group]
            pid = 'P1' if len(staves) == 1 else f'scorelab-staff-{group[0]}'
            ids_by_staff[pid] = {str(v): [bar.get('id') for bar in parts[v]] for v in group}
            part = _merge_measures(group_parts, group, pid)
        root.append(part)
        ref = ET.SubElement(declared, 'score-part', {'id': part.get('id')})
        ET.SubElement(ref, 'part-name').text = ' / '.join(labels)
    if len(staves) > 1:
        ET.SubElement(declared, 'part-group', {'type':'stop', 'number':'1'})
    if score.get('sharedStaff'):
        add_xml_metadata(root, 'scorelab.shared-staff-bars.v1', next(iter(ids_by_staff.values())))
    elif ids_by_staff:
        add_xml_metadata(root, STAFF_IDS_FIELD, ids_by_staff)
