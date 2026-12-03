"""A single-staff reader can follow a voice across linked bars without reading its siblings."""
import unittest

from app.mapping_ranges import describe_ranges
from app.store import measure_marks


def fragment(mid):
    return {"measure_id": mid, "start": 0, "end": 4}


class VoiceSourceTests(unittest.TestCase):
    def setUp(self):
        self.bars = [
            {"id": "p1", "tokens": ["C4:q"]},
            {"id": "v1", "startWith": "p1", "voice": 2, "tokens": ["E4:q"]},
            {"id": "p2", "tokens": ["D4:q"]},
            {"id": "v2", "startWith": "p2", "voice": 2, "tokens": ["F4:q"]},
        ]
        self.score = {"measures": self.bars, "beats": 4, "beat_type": 4, "fifths": 0, "spans": [
            {"kind": "slur", "start": {"measureId": "v1", "index": 0},
             "end": {"measureId": "v2", "index": 0}},
        ]}

    def describe(self, *mids):
        return describe_ranges(self.score, [fragment(mid) for mid in mids])

    def test_adjacent_secondary_bars_remain_trainable_as_one_melody(self):
        lower = self.describe("v1", "v2")
        self.assertTrue(lower["training_eligible"])
        self.assertEqual(lower["tokens"], ["E4:q", "|", "F4:q", "|"])
        self.assertEqual(lower["annotations"]["voices"], {"v1": 2, "v2": 2})
        self.assertEqual(len(lower["annotations"]["spans"]), 1)
        # A slur from the lower staff must not stale a primary-voice crop.
        upper = self.describe("p1", "p2")
        self.assertTrue(upper["training_eligible"])
        self.assertEqual(upper["annotations"]["spans"], [])
        self.assertFalse(measure_marks(self.score)["p2"].annotated)
        self.score["spans"] = []
        self.assertEqual(upper["signature"], self.describe("p1", "p2")["signature"])

    def test_mixed_voices_and_unwritten_silence_stay_out_of_training(self):
        mixed = self.describe("p1", "v1")
        self.assertFalse(mixed["training_eligible"])
        self.assertIn("one voice", mixed["training_reason"])
        # Explicit rests can be transcribed, while an implicit padding/rest gap has no image label.
        self.bars[0]["tokens"] = ["C4:h"]
        self.assertFalse(self.describe("v1", "v2")["training_eligible"])
        self.assertTrue(self.describe("v2")["training_eligible"])
        self.bars[0]["tokens"] = ["C4:q"]
        self.bars.insert(2, {"id": "silent-in-voice-2", "tokens": ["A4:q"]})
        self.assertFalse(self.describe("v1", "v2")["training_eligible"])

    def test_existing_primary_crop_survives_parallel_voice_addition(self):
        before = self.describe("p1", "p2")["signature"]
        self.score["measures"] = [self.bars[0], self.bars[2]]
        self.score["spans"] = []
        self.assertEqual(before, self.describe("p1", "p2")["signature"])

    def test_explicit_scan_review_survives_open_or_continued_editor_lines(self):
        reviewed = self.describe("v1")
        for layout in ({"openEnd": True}, {"systemBreaks": [4]}, {"systemBreaks": [8]}):
            with self.subTest(layout=layout):
                self.bars[0].update(layout)
                self.assertEqual(self.describe("v1")["tokens"], ["E4:q"])
                explicit = describe_ranges(self.score, reviewed["ranges"])
                self.assertEqual(explicit["signature"], reviewed["signature"])
                self.bars[0].pop(next(iter(layout)))
        # A crop of a shorter voice can end before the longer partner's shared barline.
        self.bars[0]["tokens"] = ["C4:h"]
        self.assertEqual(self.describe("v1")["tokens"], ["E4:q"])
