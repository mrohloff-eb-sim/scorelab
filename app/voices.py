"""Musical time shared by bars with a common start line."""

PLAIN_DURATIONS = {"w": 16, "h": 8, "q": 4, "e": 2, "s": 1}
# Keep existing sixteenth-note positions. A dotted sixteenth needs half a tick.
DURATIONS = {**PLAIN_DURATIONS, "w.": 24, "h.": 12, "q.": 6, "e.": 3, "s.": 1.5, "t": 0.5}


def on_tick_grid(value):
    """JSON score positions are whole or half sixteenth-note ticks."""
    return type(value) is int or (type(value) is float and (2 * value).is_integer())


def tick_number(value):
    """Serialize exact musical time as an integer wherever possible."""
    return int(value) if value % 1 == 0 else round(float(value), 12)


def bar_duration(bar):
    """Return written time in sixteenths; empty bars can still be edited."""
    from .expression import event_boundaries
    return tick_number(event_boundaries(bar)[-1])


def bar_meters(score):
    """Effective time signature at each bar ID, including linked voices."""
    meter = {"beats": score["beats"], "beat_type": score["beat_type"]}
    meters = {}
    for bar in score["measures"]:
        meter = bar.get("meter", meter)
        meters[bar["id"]] = meter
    return meters


def measure_groups(measures):
    """Group validated bars by onset, with at most one bar per voice."""
    groups = []
    for bar in measures:
        if "startWith" not in bar:
            groups.append({1: bar})
        else:
            groups[-1][bar["voice"]] = bar
    return groups
