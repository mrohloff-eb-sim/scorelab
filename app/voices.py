"""Musical time shared by bars with a common start line."""

# Keep sixteenth-note ticks for existing scores and mappings. A 128th is one eighth of a tick.
PLAIN_DURATIONS = {"w": 16, "h": 8, "q": 4, "e": 2, "s": 1, "t": 0.5, "u": 0.25, "v": 0.125}
DURATIONS = {**PLAIN_DURATIONS, "w.": 24, "h.": 12, "q.": 6, "e.": 3, "s.": 1.5}
SUBDIVISIONS = 8


def on_tick_grid(value):
    """Return whether this JSON number falls on the straight 128th-note grid."""
    return type(value) is int or (type(value) is float and (SUBDIVISIONS * value).is_integer())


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


def scan_voice_context(document, targets, follow_voice):
    """Resolve the meter and clef at each possible destination of a scanned line."""
    from .clefs import bar_clefs
    from .ensemble import physical_staves

    meters = bar_meters(document)
    clefs = bar_clefs(document)
    if not follow_voice:
        return [meters[mid] for mid in targets], [clefs[mid] for mid in targets]

    groups = measure_groups(document["measures"])
    starts = {bar["id"]: (i, voice) for i, group in enumerate(groups) for voice, bar in group.items()}
    start, voice = starts[targets[0]]
    if any(starts[mid] != (start + i, voice) for i, mid in enumerate(targets)):
        raise ValueError("Choose consecutive whole bars in one voice for this scan.")
    upcoming_meters, upcoming_clefs = [], []
    current = clefs[targets[0]]
    for group in groups[start:]:
        if voice in group:
            current = clefs[group[voice]["id"]]
        else:
            # A missing lane inherits its own clef or its current shared staff's clef.
            staves = physical_staves(sorted(set(group) | {voice}), document.get("staffGroups"),
                                     document.get("sharedStaff", False))
            staff = next(staff for staff in staves if voice in staff)
            companion = next((group[v] for v in staff if v in group), None)
            if companion is not None:
                current = clefs[companion["id"]]
        upcoming_meters.append(meters[group[1]["id"]])
        upcoming_clefs.append(current)
    return upcoming_meters, upcoming_clefs
