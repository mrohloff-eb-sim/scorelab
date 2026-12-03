"""Linked-bar timing, ordinary partwise notation, and lossless reimport."""

from copy import deepcopy
import unittest
from xml.etree import ElementTree as ET

from app.notation import export_xml, import_xml, transpose, validate_score


def span(kind, first, last):
    return {"kind": kind, "start": {"measureId": first, "index": 0},
            "end": {"measureId": last, "index": 0}}


def ensemble():
    # The pickup ends on the longer of two voices. Voice 3 drops out in bar 3.
    return {"title": "Call and response", "beats": 4, "beat_type": 4, "fifths": 0, "measures": [
        {"id": "p1", "tokens": ["C4:q"]},
        {"id": "voice 3 / α", "voice": 3, "startWith": "p1", "tokens": ["E4:h"]},
        {"id": "p2", "tokens": ["D4:w"], "newSystem": True},
        {"id": "v2", "voice": 3, "startWith": "p2", "tokens": ["E4:w"],
         "chords": [{"at": 4, "symbol": "Am7"}]},
        {"id": "p3", "tokens": ["D4:q"]},
        {"id": "p4", "tokens": []},
        {"id": "empty", "voice": 3, "startWith": "p4", "tokens": []},
    ], "spans": [span("tie", "voice 3 / α", "v2"), span("slur", "p1", "p3")]}


class LinkedBarTests(unittest.TestCase):
    def test_roundtrip_sparse_parts_pickup_and_empty_bars(self):
        score = ensemble()
        original = deepcopy(score)
        root = ET.fromstring(export_xml(score))
        self.assertEqual(root.findtext("part-list/part-group/group-barline"), "yes")
        parts = root.findall("part")
        self.assertEqual(len(parts), 2)
        self.assertEqual([len(part.findall("measure")) for part in parts], [4, 4])
        # Each voice's XML clock reaches the next shared barline at exactly tick eight.
        self.assertEqual(parts[0].findtext("measure/note/duration"), "4")
        self.assertEqual(parts[0].findtext("measure/forward/duration"), "4")
        self.assertEqual(parts[1].findtext("measure/note/duration"), "8")
        self.assertEqual(parts[1][2].findtext("forward/duration"), "4")
        for part in parts:
            self.assertEqual(part[0].get("implicit"), "yes")
            self.assertEqual(part[1].find("print").get("new-system"), "yes")
        restored = import_xml(ET.tostring(root))
        self.assertEqual(restored, validate_score(original))
        self.assertEqual(transpose(transpose(restored, 1, 2), -1, -2), restored)
        self.assertEqual(score, original)
        # A user-chosen id looking like an internal gap must remain editable.
        score["measures"][-1]["id"] = "scorelab-gap-3-4"
        self.assertEqual(import_xml(export_xml(score).encode()), validate_score(score))

    def test_import_ordinary_parallel_treble_parts(self):
        # External part names, IDs and divisions need not use the app conventions.
        xml = b"""<score-partwise><part-list><score-part id="A"><part-name>Flute</part-name></score-part>
        <score-part id="B"><part-name>Violin</part-name></score-part></part-list>
        <part id="A"><measure number="1"><attributes><divisions>12</divisions></attributes>
        <note><rest/><duration>12</duration></note></measure></part>
        <part id="B"><measure number="1"><attributes><divisions>4</divisions></attributes>
        <note><pitch><step>A</step><octave>4</octave></pitch><duration>4</duration></note></measure></part>
        </score-partwise>"""
        bars = import_xml(xml)["measures"]
        self.assertEqual([bar["tokens"] for bar in bars], [["R:q"], ["A4:q"]])
        self.assertNotEqual(bars[0]["id"], bars[1]["id"])
        self.assertEqual((bars[1]["startWith"], bars[1]["voice"]), (bars[0]["id"], 2))
        mismatched = ET.fromstring(xml)
        mismatched.find("part/measure/attributes").append(ET.fromstring("<time><beats>3</beats><beat-type>4</beat-type></time>"))
        with self.assertRaisesRegex(ValueError, "signature"):
            import_xml(ET.tostring(mismatched))

    def test_validate_only_links_with_a_distinct_lane_and_one_leader(self):
        for change in ({"voice": 1}, {"voice": False}, {"voice": 2**53 + 1}, {"voice": 4, "startWith": "empty"},
                       {"startWith": "voice 3 / α"}, {"voice": 3, "newSystem": True}):
            score = ensemble()
            score["measures"][1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_score(score)
        score = ensemble()
        score["measures"].insert(2, {"id": "overbooked", "voice": 3, "startWith": "p1", "tokens": []})
        with self.assertRaisesRegex(ValueError, "distinct voice"):
            validate_score(score)

    def test_ties_respect_longer_voice_and_lane_gaps(self):
        score = ensemble()
        score["measures"][2]["tokens"] = ["C4:w"]
        for invalid in [span("tie", "p1", "p2"), span("slur", "p1", "v2")]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_score({**score, "spans": [invalid]})
        score["measures"][0]["tokens"] = ["C4:h"]
        self.assertIn("spans", validate_score({**score, "spans": [span("tie", "p1", "p2")]}))
        score["measures"][-1]["tokens"] = ["E4:q"]
        with self.assertRaisesRegex(ValueError, "consecutive"):
            validate_score({**score, "spans": [span("tie", "v2", "empty")]})
