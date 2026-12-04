"""Meter-aware beams for MusicXML, matching the editor's engraving groups."""
from .expression import event_boundaries, tuplet_at


def beam_marks(bar, meter):
    counts = {'e': 1, 's': 2, 't': 3, 'u': 4, 'v': 5}
    unit = 16 / meter['beat_type']
    beats = meter['beats']
    units = [1] * beats
    if meter['beat_type'] in (8, 16):
        if beats == 3 or (beats >= 6 and beats % 3 == 0):
            units = [3] * (beats // 3)
        elif beats == 2:
            units = [2]
        elif beats == 4:
            units = [2, 2]
        elif beats == 5:
            units = [3, 2]
        elif beats == 7:
            units = [2, 2, 3]
    edges, end = [], 0
    for count in units:
        end += count * unit
        edges.append(end)
    groups, current, previous = [], [], None
    starts = event_boundaries(bar)
    for index, token in enumerate(bar['tokens']):
        mark = tuplet_at(bar, index)
        key = ('tuplet', mark['start']) if mark else ('beat', next((i for i, edge in enumerate(edges) if starts[index] < edge), -1))
        key = (*key, sum(float(starts[index])+1e-9 >= tick for tick in bar.get('systemBreaks', [])))
        count = counts.get(token.rsplit(':', 1)[1][0], 0)
        if token.startswith('R:') or not count or key != previous:
            if len(current) > 1:
                groups.append(current)
            current = []
        if count and not token.startswith('R:'):
            current.append((index, count))
        previous = key
    if len(current) > 1:
        groups.append(current)
    result = {}
    for group in groups:
        for position, (index, count) in enumerate(group):
            for level in range(1, count + 1):
                before = position > 0 and group[position - 1][1] >= level
                after = position + 1 < len(group) and group[position + 1][1] >= level
                if before and after:
                    typ = 'continue'
                elif before:
                    typ = 'end'
                elif after:
                    typ = 'begin'
                elif position == len(group) - 1:
                    typ = 'backward hook'
                else:
                    typ = 'forward hook'
                result.setdefault(index, []).append((level, typ))
    return result
