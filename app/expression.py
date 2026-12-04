"""Note-attached performance marks and exact tuplet durations."""
from fractions import Fraction
from math import isfinite
from xml.etree import ElementTree as ET


def normalize_expression(bar):
    result = {}
    count = len(bar['tokens'])
    for key in ('fermatas', 'tempos', 'tuplets'):
        marks = bar.get(key, [])
        if not isinstance(marks, list):
            raise ValueError(f'{key} must be a list.')
        seen = set()
        ordered = []
        for mark in marks:
            fields = {'start', 'end', 'actual', 'normal'} if key == 'tuplets' else {'index', 'hold' if key == 'fermatas' else 'bpm'}
            if not isinstance(mark, dict) or set(mark) != fields:
                raise ValueError(f'Invalid {key} marking.')
            start = mark.get('start', mark.get('index'))
            end = mark.get('end', start)
            if type(start) is not int or type(end) is not int or not 0 <= start <= end < count:
                raise ValueError('A performance marking must refer to existing notes or rests.')
            if key == 'tuplets':
                if start == end or any(type(mark[k]) is not int or not 1 <= mark[k] <= 16 for k in ('actual', 'normal')) or mark['actual'] == mark['normal']:
                    raise ValueError('A tuplet needs two or more events and a distinct ratio from 1 to 16.')
                occupied = set(range(start, end + 1))
                if seen & occupied:
                    raise ValueError('Tuplet groups must not overlap.')
                seen.update(occupied)
            else:
                field = 'hold' if key == 'fermatas' else 'bpm'
                value = mark[field]
                low, high = (1, 8) if key == 'fermatas' else (20, 400)
                if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high or (key == 'fermatas' and value == 1):
                    raise ValueError(f'{field} must be between {low} and {high}' + (' and exceed 1.' if key == 'fermatas' else '.'))
                if start in seen:
                    raise ValueError('Duplicate performance marking on a note.')
                seen.add(start)
                # Preserve the digest of a reviewed region after a MusicXML round trip.
                mark = {**mark, field: int(value) if value % 1 == 0 else value}
            ordered.append(dict(mark))
        if ordered:
            result[key] = sorted(ordered, key=lambda mark: mark.get('start', mark.get('index')))
    return result


def tuplet_at(bar, index):
    return next((mark for mark in bar.get('tuplets', []) if mark['start'] <= index <= mark['end']), None)


def event_duration(bar, index):
    from .voices import DURATIONS
    value = Fraction(DURATIONS[bar['tokens'][index].rsplit(':', 1)[1]])
    mark = tuplet_at(bar, index)
    return value * Fraction(mark['normal'], mark['actual']) if mark else value


def event_boundaries(bar):
    ticks = [Fraction(0)]
    for index in range(len(bar['tokens'])):
        ticks.append(ticks[-1] + event_duration(bar, index))
    return ticks


def write_expression(note, bar, index):
    tuplet = tuplet_at(bar, index)
    if tuplet:
        timing = ET.SubElement(note, 'time-modification')
        ET.SubElement(timing, 'actual-notes').text = str(tuplet['actual'])
        ET.SubElement(timing, 'normal-notes').text = str(tuplet['normal'])
    fermata = next((mark for mark in bar.get('fermatas', []) if mark['index'] == index), None)
    if not fermata and not (tuplet and index in (tuplet['start'], tuplet['end'])):
        return
    notations = note.find('notations')
    if notations is None:
        notations = ET.SubElement(note, 'notations')
    if fermata:
        ET.SubElement(notations, 'fermata', {'type': 'upright', 'id': 'scorelab-hold-' + str(fermata['hold'])})
    if tuplet and index in (tuplet['start'], tuplet['end']):
        ET.SubElement(notations, 'tuplet', {'type': 'start' if index == tuplet['start'] else 'stop', 'number': '1', 'bracket': 'yes', 'placement': 'above'})


def write_tempo(measure, bar, index):
    for mark in bar.get('tempos', []):
        if mark['index'] != index:
            continue
        direction = ET.SubElement(measure, 'direction', {'placement': 'below'})
        metronome = ET.SubElement(ET.SubElement(direction, 'direction-type'), 'metronome')
        ET.SubElement(metronome, 'beat-unit').text = 'quarter'
        ET.SubElement(metronome, 'per-minute').text = str(mark['bpm'])
        ET.SubElement(direction, 'sound', {'tempo': str(mark['bpm'])})


def read_expression_note(note, index, expression):
    ratio = note.find('time-modification')
    marks = note.findall('notations/tuplet')
    starts = [mark for mark in marks if mark.get('type') == 'start']
    stops = [mark for mark in marks if mark.get('type') == 'stop']
    if len(starts) > 1 or len(stops) > 1 or any(mark.get('type') not in ('start', 'stop') for mark in marks):
        raise ValueError('Nested tuplets are unsupported.')
    active = expression.get('_active')
    if ratio is not None:
        actual, normal = int(ratio.findtext('actual-notes')), int(ratio.findtext('normal-notes'))
        if starts and active:
            raise ValueError('Tuplet groups must not overlap.')
        if not active:
            active = {'start': index, 'end': index, 'actual': actual, 'normal': normal}
            expression['tuplets'].append(active)
            expression['_active'] = active
            expression['_explicit'] = bool(starts)
        if (active['actual'], active['normal']) != (actual, normal):
            raise ValueError('A tuplet ratio must stay constant inside its group.')
        active['end'] = index
        if stops or (not expression.get('_explicit') and index - active['start'] + 1 == actual):
            expression.pop('_active', None)
            expression.pop('_explicit', None)
    elif marks or active:
        raise ValueError('Every note in a tuplet needs its time modification.')
    for mark in note.findall('notations/fermata'):
        if mark.get('type', 'upright') != 'upright' or (mark.text or '').strip() not in ('', 'normal'):
            raise ValueError('Only a standard upright fermata is supported.')
        raw = mark.get('id', '')
        try:
            hold = float(raw.removeprefix('scorelab-hold-')) if raw.startswith('scorelab-hold-') else 2
        except ValueError as exc:
            raise ValueError('Invalid fermata hold.') from exc
        expression['fermatas'].append({'index': index, 'hold': hold})


def read_tempo_direction(direction, index, expression):
    allowed = {'direction-type', 'sound', 'offset', 'voice', 'staff'}
    if any(item.tag not in allowed for item in direction):
        raise ValueError('Unsupported MusicXML direction.')
    if direction.findtext('offset', '0') not in ('0', '0.0'):
        raise ValueError('Place a tempo marking on a note boundary.')
    metronomes = direction.findall('direction-type/metronome')
    if any(child.tag != 'metronome' for group in direction.findall('direction-type') for child in group):
        raise ValueError('Unsupported MusicXML tempo direction.')
    sound = direction.find('sound')
    bpm = sound.get('tempo') if sound is not None else None
    if metronomes:
        if len(metronomes) != 1:
            raise ValueError('Use one metronome marking per direction.')
        mark = metronomes[0]
        if mark.findtext('beat-unit') != 'quarter' or any(child.tag not in ('beat-unit', 'per-minute') for child in mark):
            raise ValueError('Use a quarter-note metronome marking.')
        written = mark.findtext('per-minute')
        if bpm is not None and written is not None and float(bpm) != float(written):
            raise ValueError('The displayed and sounding tempos must agree.')
        bpm = written or bpm
    if bpm is None:
        raise ValueError('A tempo direction needs a metronome value.')
    try:
        expression['tempos'].append({'index': index, 'bpm': float(bpm)})
    except ValueError as exc:
        raise ValueError('Invalid tempo value.') from exc
