"""Open barlines and timed MusicXML system breaks keep the score and voice clocks intact."""

from copy import deepcopy
import unittest
from xml.etree import ElementTree as ET

from app.notation import export_xml, import_xml, transpose, validate_score


def ensemble():
    # The second voice ends early; its alignment padding must carry the same print positions.
    return {"title": "Across two lines", "fifths": 0, "beats": 4, "beat_type": 4,
            "measures": [{"id": "melody", "tokens": ["C4:q", "D4:q", "D4:q"],
                          "chords": [{"at": 8, "symbol": "Dm"}], "systemBreaks": [4, 8], "openEnd": True},
                         {"id": "bass", "voice": 2, "startWith": "melody", "tokens": ["E4:q"]},
                         {"id": "next", "tokens": ["D4:h"]}],
            "spans": [{"kind": "tie", "start": {"measureId": "melody", "index": 2},
                       "end": {"measureId": "next", "index": 0}}]}


def layout_clock(measure):
    # Read actual positions with only the MusicXML cursor rules used by external players.
    time = 0
    breaks = []
    for element in measure:
        if element.tag == "print" and element.get("new-system") == "yes":
            breaks.append(time)
        elif element.tag in ("note", "forward"):
            time += int(element.findtext("duration"))
    return breaks, time


class OpenLinesTests(unittest.TestCase):
    def test_group_cut_preserves_events_and_timing_in_every_part(self):
        score = ensemble()
        root = ET.fromstring(export_xml(score))
        for part in root.findall("part"):
            measures = part.findall("measure")
            self.assertEqual(len(measures), 2)
            self.assertEqual(layout_clock(measures[0]), ([4, 8], 12))
            self.assertEqual(measures[0].findtext("barline[@location='right']/bar-style"), "none")
            self.assertEqual(layout_clock(measures[1]), ([0], 8))
        restored = import_xml(ET.tostring(root))
        self.assertEqual(restored, score)
        self.assertEqual(transpose(transpose(restored, 1, 2), -1, -2), score)
        # An independently requested wrap remains after the preceding open end is removed.
        score["measures"][2]["newSystem"] = True
        self.assertEqual(import_xml(export_xml(score).encode()), score)

    def test_final_open_bar_and_empty_continuation_do_not_add_silent_time(self):
        score = ensemble()
        bar = score["measures"][2]
        bar.update(openEnd=True, systemBreaks=[8, 12])
        root = ET.fromstring(export_xml(score))
        for part in root.findall("part"):
            last = part.findall("measure")[-1]
            self.assertEqual(layout_clock(last), ([0, 8], 8))
            self.assertEqual(last.findtext("barline/bar-style"), "none")
        self.assertEqual(import_xml(ET.tostring(root)), score)

    def test_line_break_cannot_cut_a_linked_note_or_change_bar_ownership(self):
        score = ensemble()
        for field in [None, "8", [0], [4, True], [4, 4], [8, 4], [16], [1]]:
            case = deepcopy(score)
            case["measures"][0]["systemBreaks"] = field
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_score(case)
        for change in [{"systemBreaks": [4]}, {"openEnd": True}]:
            case = deepcopy(score)
            case["measures"][1].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "primary"):
                validate_score(case)
        case = deepcopy(score)
        case["measures"][1]["tokens"] = ["E4:h"]
        with self.assertRaisesRegex(ValueError, "between notes or rests in every voice"):
            validate_score(case)
        case = deepcopy(score)
        case["measures"][0]["openEnd"] = 1
        with self.assertRaisesRegex(ValueError, "boolean"):
            validate_score(case)

    def test_layout_owned_by_one_part_imports_onto_whole_group(self):
        score = ensemble()
        root = ET.fromstring(export_xml(score))
        upper = root.find("part/measure")
        for mark in upper.findall("print"):
            upper.remove(mark)
        self.assertEqual(import_xml(ET.tostring(root)), score)
