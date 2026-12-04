from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest

from app.mapping_ranges import describe_ranges
from app.notation import export_xml, import_xml, transpose, validate_score
from app.store import measure_marks
from app.voices import bar_duration, bar_meters
from scanner.rhythm import measure_batches


def fixture():
    return {"title": "Repeat in three", "fifths": 0, "beats": 6, "beat_type": 4,
            "measures": [
                {"id": "a", "tokens": ["C4:w."]},
                {"id": "b", "tokens": ["D4:q.", "D4:e.", "E4:s.", "R:s."],
                 "meter": {"beats": 3, "beat_type": 4}, "repeatStart": True,
                 "chords": [{"at": 10.5, "symbol": "Am"}], "systemBreaks": [10.5]},
                {"id": "lower", "tokens": ["B3:s."], "startWith": "b", "voice": 2},
                {"id": "c", "tokens": ["F4:h."], "repeatEnd": True},
                {"id": "d", "tokens": ["R:t", "G4:s."], "meter": {"beats": 5, "beat_type": 8}}],
            "spans": [{"kind": "tie", "start": {"measureId": "b", "index": 0},
                       "end": {"measureId": "b", "index": 1}}]}


class BarNotationTests(unittest.TestCase):
    def test_round_trip_dot_meter_repeat_and_two_voice_clocks(self):
        score = fixture()
        root = ET.fromstring(export_xml(score))
        parts = root.findall("part")
        for part in parts:
            self.assertEqual(part.findtext("measure/attributes/divisions"), "8")
            self.assertEqual([m.findtext("attributes/time/beats") for m in part], ["6", "3", None, "5"])
            self.assertIsNotNone(part[1].find("barline[@location='left']/repeat[@direction='forward']"))
            self.assertIsNotNone(part[2].find("barline[@location='right']/repeat[@direction='backward']"))
        notes = parts[0][1].findall("note")
        self.assertEqual([n.findtext("type") for n in notes], ["quarter", "eighth", "16th", "16th"])
        self.assertEqual([n.findtext("duration") for n in notes], ["12", "6", "3", "3"])
        self.assertTrue(all(n.find("dot") is not None for n in notes))
        self.assertEqual(parts[0][1].findtext("harmony/offset"), "21")
        self.assertEqual(sum(int(f.text) for f in parts[1][1].findall("forward/duration")), 21)
        self.assertEqual(import_xml(ET.tostring(root)), score)
        self.assertEqual(transpose(transpose(score, 1, 2), -1, -2), score)

    def test_short_notes_rests_and_shared_cut_round_trip_without_rounding(self):
        score = validate_score({
            "title": "Fast passage", "fifths": 0, "beats": 4, "beat_type": 4,
            "staffGroups": [[1, 2]],
            "measures": [
                {"id": "a", "tokens": ["C4:u", "D4:v", "E4:v", "R:v", "F4:v"],
                 "systemBreaks": [.625], "chords": [{"at": .375, "symbol": "Am"}]},
                {"id": "lower", "tokens": ["G3:v", "R:u"], "startWith": "a", "voice": 2},
            ],
        })
        root = ET.fromstring(export_xml(score))
        self.assertEqual(root.findtext(".//divisions"), "32")
        self.assertEqual(root.findtext(".//harmony/offset"), "3")
        lead = [n for n in root.findall(".//note") if n.findtext("voice") == "1"]
        self.assertEqual([n.findtext("type") for n in lead], ["64th"] + ["128th"] * 4)
        self.assertEqual([n.findtext("duration") for n in lead], ["2", "1", "1", "1", "1"])
        self.assertEqual(lead[1].findtext("beam[@number='5']"), "begin")
        self.assertEqual(lead[2].findtext("beam[@number='5']"), "end")
        self.assertEqual(import_xml(ET.tostring(root)), score)
        self.assertEqual(transpose(transpose(score, 1, 2), -1, -2), score)

        # The untrained values can be reviewed and exported with their exact intervals.
        snippet = describe_ranges(score, [{"measure_id": "a", "start": .25, "end": .625}])
        self.assertEqual(snippet["tokens"], ["D4:v", "E4:v", "R:v"])
        self.assertFalse(snippet["training_eligible"])

    def test_chord_alone_sets_musicxml_precision_at_a_128th_offset(self):
        score = validate_score({
            "title": "Offbeat chord", "fifths": 0, "beats": 4, "beat_type": 4,
            "measures": [{"id": "a", "tokens": ["C4:q"], "chords": [{"at": .125, "symbol": "C"}]}],
        })
        exported = export_xml(score)
        self.assertEqual(ET.fromstring(exported).findtext(".//harmony/offset"), "1")
        self.assertEqual(import_xml(exported.encode()), score)

    def test_local_meter_carried_across_voices_and_ranges(self):
        score = fixture()
        meters = bar_meters(score)
        self.assertEqual(meters["b"], meters["lower"])
        self.assertEqual(meters["c"], {"beats": 3, "beat_type": 4})
        self.assertEqual(bar_duration(score["measures"][1]), 12)
        info = describe_ranges(score, [{"measure_id": "b", "start": 10.5, "end": 12}])
        self.assertEqual(info["tokens"], ["R:s.", "|"])
        self.assertEqual(info["annotations"]["beats"], 3)
        self.assertFalse(info["training_eligible"])
        before = measure_marks(score)
        score["measures"][1]["meter"] = {"beats": 4, "beat_type": 4}
        after = measure_marks(score)
        self.assertEqual(before["a"], after["a"])
        self.assertNotEqual(before["c"], after["c"])
        self.assertEqual(before["d"], after["d"])
        score["measures"][1]["meter"] = {"beats": 2, "beat_type": 4}
        with self.assertRaisesRegex(ValueError, "too long for 2/4"):
            validate_score(score)

    def test_foreign_dotted_durations_and_invalid_bar_markings(self):
        score = fixture()
        root = ET.fromstring(export_xml(score))
        # A foreign file may use decimal divisions for a dotted sixteenth.
        bar = root.findall("part")[0][1]
        body = ET.fromstring('<score-partwise><part-list><score-part id="P1"/></part-list>'
                             '<part id="P1"><measure><attributes><divisions>4</divisions></attributes>'
                             '<note><rest/><duration>1.5</duration><type>16th</type><dot/></note>'
                             '<barline><repeat direction="backward"/></barline></measure></part></score-partwise>')
        imported = import_xml(ET.tostring(body))["measures"][0]
        self.assertEqual((imported["tokens"], imported["repeatEnd"]), (["R:s."], True))
        bar.append(ET.fromstring("<attributes><time><beats>2</beats><beat-type>4</beat-type></time></attributes>"))
        with self.assertRaisesRegex(ValueError, "before the first event"):
            import_xml(ET.tostring(root))
        for alteration in ({"repeatEnd": "yes"}, {"repeatEnd": True, "openEnd": True},
                           {"meter": {"beats": 3, "beat_type": 5}}):
            bad = deepcopy(score)
            bad["measures"][1].update(alteration)
            with self.assertRaises(ValueError):
                validate_score(bad)

    def test_scan_fits_a_meter_change_inside_one_region(self):
        tokens = ["A4:q"] * 4 + ["|"] + ["D4:q"] * 3 + ["|"] + ["G4:e"] * 5 + ["|", "C4:e"]
        bars = measure_batches(tokens, 16, [12, 10])
        self.assertEqual([bar_duration(bar) for bar in bars], [16, 12, 10, 2])
        self.assertEqual([bar["barline"] for bar in bars], [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
