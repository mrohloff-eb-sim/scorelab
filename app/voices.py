"""Musical time shared by bars with a common start line."""

DURATIONS = {"w": 16, "h": 8, "q": 4, "e": 2, "s": 1}


def bar_duration(bar):
    """Return written time in sixteenths; empty bars can still be edited."""
    return sum(DURATIONS[token.rsplit(":", 1)[1]] for token in bar["tokens"])


def measure_groups(measures):
    """Group validated bars by onset, with at most one bar per voice."""
    groups = []
    for bar in measures:
        if "startWith" not in bar:
            groups.append({1: bar})
        else:
            groups[-1][bar["voice"]] = bar
    return groups
