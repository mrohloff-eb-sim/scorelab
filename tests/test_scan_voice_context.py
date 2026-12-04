"""Fit scans on consecutive shared bar starts while respecting a single destination voice."""
import unittest
from app.voices import scan_voice_context


class ScanVoiceContextTests(unittest.TestCase):
    def setUp(self):
        self.score = {"beats": 4, "beat_type": 4, "measures": [
            {"id": "p1", "tokens": []}, {"id": "b1", "startWith": "p1", "voice": 2, "clef": "bass", "tokens": []},
            {"id": "p2", "meter": {"beats": 3, "beat_type": 4}, "tokens": []},
            {"id": "p3", "meter": {"beats": 6, "beat_type": 8}, "tokens": []},
            {"id": "b3", "startWith": "p3", "voice": 2, "clef": "tenor", "tokens": []}]}

    def test_sparse_lane_uses_the_meters_of_intermediate_shared_starts(self):
        meters, clefs = scan_voice_context(self.score, ["b1"], True)
        self.assertEqual([(m["beats"], m["beat_type"]) for m in meters], [(4,4), (3,4), (6,8)])
        self.assertEqual(clefs, ["bass", "bass", "tenor"])
        # A fixed partial range keeps its original, explicitly selected musical context.
        self.assertEqual(scan_voice_context(self.score, ["b1"], False), (meters[:1], ["bass"]))

    def test_scan_cannot_follow_a_manually_mixed_voice_range(self):
        with self.assertRaisesRegex(ValueError, "consecutive whole bars in one voice"):
            scan_voice_context(self.score, ["b1", "p2"], True)

    def test_missing_voice_respects_a_clef_change_on_its_shared_staff(self):
        self.score["staffGroups"] = [[1], [2,3]]
        bars = self.score["measures"]
        bars.insert(3, {"id":"v3b", "startWith":"p2", "voice":3, "clef":"alto", "tokens":[]})
        _, clefs = scan_voice_context(self.score, ["b1"], True)
        self.assertEqual(clefs, ["bass", "alto", "tenor"])
