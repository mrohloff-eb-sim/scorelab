"""One rectangle may supervise parallel, note-aligned excerpts of several voices."""
import copy
import unittest

from app.mapping_ranges import describe_ranges


def bar(mid, tokens, voice=1, anchor=None, **annotations):
    """Build bars on the shared musical timeline, independent of how staves are ordered."""
    result = {"id": mid, "tokens": tokens, **annotations}
    if anchor:
        result.update(voice=voice, startWith=anchor)
    return result


def segment(mid, start, end):
    return {"measure_id": mid, "start": start, "end": end}


class PolyphonicRangeTests(unittest.TestCase):
    def setUp(self):
        self.doc = {"fifths": 0, "beats": 4, "beat_type": 4, "staffGroups": [[4, 3], [1]], "measures": [
            bar("a", []), bar("a3", ["D4:q", "E4:q"], 3, "a", lyrics=[{"index": 1, "text": "here"}]),
            bar("a4", ["G3:h"], 4, "a", fermatas=[{"index": 0, "hold": 2}]),
            bar("b", []), bar("b3", ["F4:q"], 3, "b"),
            bar("b4", ["R:e", "C4:e"], 4, "b")],
            "spans": [{"kind": "slur", "start": {"measureId": "a3", "index": 0},
                       "end": {"measureId": "b3", "index": 0}}]}
        self.upper = [segment("a3", 4, 8), segment("b3", 0, 4)]
        self.lower = [segment("a4", 0, 8), segment("b4", 0, 4)]

    def test_parallel_onsets_rest_lyrics_spans_and_marks_remain_separate(self):
        # The upper entry starts during the lower voice's half-note.
        result = describe_ranges(self.doc, self.lower + self.upper)
        self.assertEqual(result, describe_ranges(self.doc, [self.upper[0], *self.lower, self.upper[1]]))
        upper, lower = result["voice_streams"]
        self.assertEqual((upper["voice"], lower["voice"]), (3, 4))
        self.assertEqual([r["bar_offset"] for r in lower["ranges"]], [0, 1])
        self.assertEqual(upper["ranges"][0]["events"], [{"index": 1, "at": 4, "end": 8, "token": "E4:q"}])
        self.assertEqual(lower["ranges"][0]["events"], [{"index": 0, "at": 0, "end": 8, "token": "G3:h"}])
        self.assertEqual(lower["ranges"][1]["events"][0]["token"], "R:e")
        self.assertEqual(result["annotations"]["bar_markings"]["a3"]["lyrics"][0]["text"], "here")
        self.assertEqual(result["annotations"]["bar_markings"]["a4"]["fermatas"][0]["index"], 0)
        self.assertEqual(result["annotations"]["spans"][0]["end"]["measure_id"], "b3")
        self.assertEqual(result["tokens"], [])
        self.assertFalse(result["training_eligible"])

    def test_relative_timing_survives_whole_passage_moves_but_catches_misalignment(self):
        ranges = [self.upper[0], self.lower[0]]
        before = describe_ranges(self.doc, ranges)["signature"]
        self.doc["measures"].insert(0, bar("introduction", []))
        self.assertEqual(before, describe_ranges(self.doc, ranges)["signature"])
        # Keep the music and IDs but move the lower bar to a later logical slot.
        moved = self.doc["measures"].pop(3)
        self.doc["measures"][-1] = moved
        moved["startWith"] = "b"
        after = describe_ranges(self.doc, ranges)
        self.assertEqual(after["voice_streams"][1]["ranges"][0]["bar_offset"], 1)
        self.assertNotEqual(before, after["signature"])

    def test_one_voice_cannot_repeat_an_event_around_a_parallel_range(self):
        for last in (self.upper[0], segment("a3", 0, 8)):
            with self.assertRaisesRegex(ValueError, "voice 3"):
                describe_ranges(self.doc, [self.upper[0], *self.lower, last])
        # Only duplicate events within a single region are invalid. Another crop
        # can use any of these events again to include a long slur.
        self.assertTrue(describe_ranges(copy.deepcopy(self.doc), self.upper)["ranges"])
