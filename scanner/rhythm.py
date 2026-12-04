"""Fit the reader's visible events to the score's meter, keeping their sounding time."""

from app.voices import PLAIN_DURATIONS


def measure_batches(tokens, capacity, following_capacities=()):
    """A crop may start or end inside a measure. Only its interior bars must be full.

    'barline' records observed ink at that endpoint. 'tie_in' names the event
    indices continued from the immediately preceding written note in this voice.
    """
    capacities = (capacity, *following_capacities)
    if any(type(n) is not int or n < 1 for n in capacities):
        raise ValueError("A bar needs a positive length in sixteenth-note ticks")
    events, strokes, ends = [], set(), set()
    total = 0
    for token in tokens:
        if token == "|":
            strokes.add(total)
            continue
        pitch, duration = token.rsplit(":", 1)
        length = PLAIN_DURATIONS[duration]
        events.append((pitch, length))
        total += length
        ends.add(total)
    if not events:
        return []

    def next_capacity(index):
        return capacities[min(index, len(capacities)-1)]

    def cost(first):
        # Choose a pickup length using the visible interior strokes. Among
        # equally supported alignments prefer whole events, then a downbeat.
        hits = int(0 in strokes and first == capacity)
        splits = 0
        at, index = first, 1
        while at < total:
            hits += at in strokes
            splits += at not in ends
            at += next_capacity(index)
            index += 1
        return -hits, splits, first != capacity, -first

    first = min(range(1, capacity + 1), key=cost)
    bars = []
    at = 0
    boundary = first
    for pitch, length in events:
        remaining = length
        while remaining:
            if not bars or at == boundary:
                if bars:
                    boundary += next_capacity(len(bars))
                bars.append({"tokens": [], "tie_in": [], "barline": False})
            bar = bars[-1]
            available = min(remaining, boundary-at)
            # Greedy powers of two use the fewest representable note values.
            duration, ticks = next((name, n) for name, n in PLAIN_DURATIONS.items() if n <= available)
            if remaining < length and pitch != "R":
                bar["tie_in"].append(len(bar["tokens"]))
            bar["tokens"].append(f"{pitch}:{duration}")
            remaining -= ticks
            at += ticks
            if at == boundary or at == total:
                bar["barline"] = at in strokes
    return bars


def batch_tokens(bars):
    """The editable token stream includes inferred boundaries and a visible final stroke."""
    result = []
    for bar in bars:
        if result:
            result.append("|")
        result.extend(bar["tokens"])
    if bars and bars[-1]["barline"]:
        result.append("|")
    return result
