"""Clef state follows each independent voice through its bars."""


# MusicXML numbers staff lines bottom-up. Both C clefs reference middle C.
CLEF_POSITIONS = {"treble": ("G", "2"), "bass": ("F", "4"),
                  "alto": ("C", "3"), "tenor": ("C", "4")}


def check_clef(value):
    if not isinstance(value, str) or value not in CLEF_POSITIONS:
        raise ValueError("Choose a treble, bass, alto or tenor clef.")
    return value


def clef_from_xml(sign, line=None):
    if line is None:
        line = {"G": "2", "F": "4", "C": "3"}.get(sign)
    for name, position in CLEF_POSITIONS.items():
        if position == (sign, line):
            return name
    raise ValueError("Use a standard treble, bass, alto or tenor clef.")


def normalize_clefs(score, measures):
    opening = check_clef(measures[0].get('clef', check_clef(score.get('clef', 'treble'))))
    current = {}
    for bar in measures:
        voice = bar.get('voice', 1)
        previous = current.get(voice, opening)
        chosen = check_clef(bar.pop('clef', previous))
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
