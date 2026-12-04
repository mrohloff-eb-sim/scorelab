import random
import unittest

from app.voices import DURATIONS, bar_duration
from scanner.rhythm import batch_tokens, measure_batches


class ScanRhythmTests(unittest.TestCase):
    def test_partial_ends_and_missing_or_spurious_strokes(self):
        # A quarter-note pickup, two complete 3/4 bars and a final eighth.
        notes = ["D4:q", "|", "A4:q", "|", "B4:q", "C5:q", "|", "R:h", "A4:q", "G4:e"]
        bars = measure_batches(notes, 12)
        self.assertEqual([bar_duration(b) for b in bars], [4, 12, 12, 2])
        self.assertEqual([b["barline"] for b in bars], [True, True, False, False])
        self.assertEqual([t for t in batch_tokens(bars) if t != "|"], [t for t in notes if t != "|"])
        self.assertNotEqual(batch_tokens(bars)[-1], "|")

    def test_exact_bar_edges_and_empty_predictions(self):
        for tokens in ([], ["|", "|"]):
            self.assertEqual(measure_batches(tokens, 16), [])
        tokens = ["|", "C4:h", "R:h", "|", "|", "D4:h", "D4:h", "|"]
        self.assertEqual(batch_tokens(measure_batches(tokens, 16)), ["C4:h", "R:h", "|", "D4:h", "D4:h", "|"])
        self.assertEqual(batch_tokens(measure_batches(["C4:q"], 16)), ["C4:q"])

    def test_sustains_remain_tied_and_rests_are_never_tied(self):
        bars = measure_batches(["D4:h", "R:q", "D4:q"], 3)
        self.assertTrue(any(b["tie_in"] for b in bars))
        self.assert_sounding_events(bars, ["D4:h", "R:q", "D4:q"])

    def assert_sounding_events(self, bars, original):
        # Recover each note attack and total sounding time; consecutive rests
        # represent the same silence after splitting even without a tie.
        def append(result, pitch, ticks, continued):
            if continued or (pitch == "R" and result and result[-1][0] == "R"):
                self.assertEqual(result[-1][0], pitch)
                result[-1][1] += ticks
            else:
                result.append([pitch, ticks])
        actual, expected = [], []
        for bar in bars:
            for i, token in enumerate(bar["tokens"]):
                p, d = token.split(":")
                if p == "R":
                    self.assertNotIn(i, bar["tie_in"])
                append(actual, p, DURATIONS[d], i in bar["tie_in"])
        for token in original:
            if token != "|":
                p, d = token.split(":")
                append(expected, p, DURATIONS[d], False)
        self.assertEqual(actual, expected)

    def test_random_sequences_preserve_music_and_fill_every_interior_measure(self):
        rng = random.Random(327)
        for capacity in (1, 3, 5, 6, 8, 12, 14, 16, 20, 32, 512):
            for _ in range(12):
                tokens = rng.choices(["A4:e", "R:q", "C5:h", "A4:q", "|"], k=70)
                bars = measure_batches(tokens, capacity)
                self.assertTrue(all(0 < bar_duration(b) <= capacity for b in bars))
                self.assertTrue(all(bar_duration(b) == capacity for b in bars[1:-1]))
                self.assert_sounding_events(bars, tokens)
