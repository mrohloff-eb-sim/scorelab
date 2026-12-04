"""Clef state follows each independent voice through its bars."""


def normalize_clefs(score, measures):
    if score.get('clef', 'treble') not in ('treble', 'bass'):
        raise ValueError('Choose a treble or bass clef.')
    opening = measures[0].get('clef', score.get('clef', 'treble'))
    if opening not in ('treble', 'bass'):
        raise ValueError('Choose a treble or bass clef.')
    current = {}
    for bar in measures:
        voice = bar.get('voice', 1)
        previous = current.get(voice, opening)
        chosen = bar.pop('clef', previous)
        if chosen not in ('treble', 'bass'):
            raise ValueError('Choose a treble or bass clef.')
        if chosen != previous:
            bar['clef'] = chosen
        current[voice] = chosen
    return opening


def bar_clefs(score):
    current, result = {}, {}
    for bar in score['measures']:
        voice = bar.get('voice', 1)
        current[voice] = bar.get('clef', current.get(voice, score.get('clef', 'treble')))
        result[bar['id']] = current[voice]
    return result
