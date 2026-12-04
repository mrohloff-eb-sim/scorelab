"""Small, audible examples exercise the editable score's interchange contract."""

from copy import deepcopy
from unittest import TestCase
from xml.etree import ElementTree as ET

from app.notation import export_xml, from_tokens, import_xml, transpose, validate_score


def serialize(root):
    return ET.tostring(root, encoding="utf-8")


class NotationTests(TestCase):
    def test_explicit_new_system_on_empty_measure_survives_xml_and_transposition(self):
        score = from_tokens(["C4:q", "|", "|", "D4:q"], "Systems")
        score["measures"][1]["newSystem"] = True
        score["measures"][2]["newSystem"] = True
        moved = transpose(score, 1, 2)
        root = ET.fromstring(export_xml(moved))
        measures = root.findall("part/measure")
        self.assertIsNone(measures[0].find("print"))
        for measure in measures[1:]:
            self.assertEqual((measure[0].tag, measure[0].attrib), ("print", {"new-system": "yes"}))
        self.assertFalse(moved["measures"][1]["tokens"])
        self.assertEqual(import_xml(serialize(root)), moved)

    def test_system_break_defaults_and_strict_boolean_validation(self):
        score = from_tokens(["D4:q", "|", "E4:q"], "Ordinary bars")
        marked = deepcopy(score)
        marked["measures"][0]["newSystem"] = True
        marked["measures"][1]["newSystem"] = False
        self.assertEqual(validate_score(marked), score)
        self.assertEqual(export_xml(marked), export_xml(score))
        for invalid in ("yes", 1, None):
            marked["measures"][0]["newSystem"] = invalid
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "boolean"):
                validate_score(marked)

    def test_import_page_start_and_print_only_layout(self):
        score = from_tokens(["F4:q", "|", "G4:q", "|", "A4:q"], "Pagination")
        root = ET.fromstring(export_xml(score))
        first, second, third = root.findall("part/measure")
        first.insert(0, ET.fromstring('<print new-system="yes" new-page="yes"/>'))
        second.insert(0, ET.fromstring('<print new-page="yes"/>'))
        third.insert(0, ET.fromstring('<print new-system="no"><system-layout/></print>'))
        score["measures"][1]["newSystem"] = True
        imported = import_xml(serialize(root))
        self.assertEqual(imported, score)
        self.assertEqual(ET.fromstring(export_xml(imported)).findall(".//print")[0].attrib, {"new-system": "yes"})
        # A print after this quarter note continues the same unfinished bar on a new line.
        third.append(ET.fromstring('<print new-system="yes"/>'))
        self.assertEqual(import_xml(serialize(root))["measures"][2]["systemBreaks"], [4])

    def test_partial_bars_and_roundtrip_keep_editable_data(self):
        # The opening bar is an anacrusis. A title can contain XML punctuation.
        score = from_tokens(["|", "Eb4:e", "|", "C##5:h", "R:s", "Dbb5:e", "|"], "A & B")
        score["fifths"] = -3
        score["measures"][0]["id"] = "page 1 • bar 0"
        self.assertEqual(len(score["measures"]), 2)
        xml = export_xml(score)
        self.assertEqual(import_xml(xml.encode()), score)
        self.assertEqual(ET.fromstring(xml).find("part/measure").get("implicit"), "yes")

    def test_from_tokens_respects_explicit_bars_and_groups_full_automatic_bars(self):
        automatic = from_tokens(["C4:w", "D4:q"], "Melody")
        self.assertEqual([m["tokens"] for m in automatic["measures"]], [["C4:w"], ["D4:q"]])
        explicit = from_tokens(["C4:q", "|", "|", "D4:q"], "Melody")
        self.assertEqual([m["tokens"] for m in explicit["measures"]], [["C4:q"], [], ["D4:q"]])
        with self.assertRaisesRegex(ValueError, "exceeds"):
            from_tokens(["R:q", "D4:w"], "Unrepresentable tie")

    def test_transposition_spells_intervals_and_leaves_source_intact(self):
        score = from_tokens(["B4:q", "C#5:q", "F#4:q", "R:q"], "Example")
        original = deepcopy(score)
        shifted = transpose(score, 1, 2)
        self.assertEqual(shifted["fifths"], 2)
        self.assertEqual(shifted["measures"][0]["tokens"], ["C#5:q", "D#5:q", "G#4:q", "R:q"])
        self.assertEqual(transpose(shifted, -1, -2), original)
        self.assertEqual(score, original)
        # One semitone can be a minor second or an augmented unison.
        self.assertEqual(transpose(score, 1, 1)["measures"][0]["tokens"][0], "C5:q")
        self.assertEqual(transpose(score, 0, 1)["measures"][0]["tokens"][0], "B#4:q")
        self.assertEqual(transpose(score, 7, 12)["fifths"], 0)

    def test_unsupported_interval_does_not_silently_change_spelling(self):
        score = from_tokens(["B##4:q"], "Accidentals")
        with self.assertRaisesRegex(ValueError, "double-accidental"):
            transpose(score, 0, 1)
        with self.assertRaisesRegex(ValueError, "seven"):
            transpose(score, 0, 2)
        with self.assertRaisesRegex(ValueError, "octave"):
            transpose(from_tokens(["C0:q"], "Low"), -7, -12)

    def test_export_naturals_and_restore_key_accidentals_within_each_bar(self):
        score = from_tokens(["F#4:q", "F4:q", "F4:q", "F#4:q", "|", "F#4:q"], "G major")
        score["fifths"] = 1
        root = ET.fromstring(export_xml(score))
        accidentals = [note.findtext("accidental") for note in root.findall(".//note")]
        self.assertEqual(accidentals, [None, "natural", None, "sharp", None])

    def test_validate_rejects_malformed_and_overlong_bars(self):
        score = from_tokens(["R:w"], "Bar")
        for invalid in ("C:q", "C4:q..", "R:wxyz", "C-1:q"):
            bad = deepcopy(score)
            bad["measures"][0]["tokens"] = [invalid]
            with self.subTest(token=invalid), self.assertRaises(ValueError):
                validate_score(bad)
        bad = deepcopy(score)
        bad["measures"][0]["tokens"].append("C4:e")
        with self.assertRaisesRegex(ValueError, "too long"):
            validate_score(bad)

    def test_reject_unsupported_music_even_if_the_rest_is_valid(self):
        base = export_xml(from_tokens(["C4:q", "|", "D4:q"], "Input"))
        for location, markup in [
            (".//note", "<chord/>"),
            (".//note", '<tie type="start"/>'),
            (".//note", "<dot/>"),
            (".//note", "<lyric><text>la</text><elision> </elision><text>da</text></lyric>"),
            (".//measure", "<harmony/>"),
            (".//measure", '<barline><ending number="1" type="start"/></barline>'),
            (".//attributes", "<transpose><chromatic>-2</chromatic></transpose>"),
        ]:
            with self.subTest(markup=markup):
                root = ET.fromstring(base)
                root.find(location).append(ET.fromstring(markup))
                with self.assertRaisesRegex(ValueError, "Unsupported MusicXML"):
                    import_xml(serialize(root))

        root = ET.fromstring(base)
        root.findall(".//measure")[1].insert(0, ET.fromstring("<attributes><key><fifths>1</fifths></key></attributes>"))
        with self.assertRaisesRegex(ValueError, "key signature changes"):
            import_xml(serialize(root))
        root = ET.fromstring(base)
        ET.SubElement(root.findall(".//note")[1], "voice").text = "2"
        polyphonic = import_xml(serialize(root))
        self.assertTrue(polyphonic["sharedStaff"])
        self.assertEqual(len(polyphonic["measures"]), 4)
        self.assertEqual(polyphonic["measures"][3]["tokens"], ["D4:q"])
        root = ET.fromstring(base)
        root.find(".//clef/sign").text = "F"
        with self.assertRaisesRegex(ValueError, "treble"):
            import_xml(serialize(root))

    def test_import_offline_musicxml_with_doctype_and_alternate_divisions(self):
        root = ET.fromstring(export_xml(from_tokens(["Eb4:e"], "Practice")))
        root.find(".//divisions").text = "480"
        root.find(".//duration").text = "240"
        root.find(".//alter").text = "-1.0"
        doctype = b'<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">'
        self.assertEqual(import_xml(doctype + serialize(root))["measures"][0]["tokens"], ["Eb4:e"])
        with self.assertRaisesRegex(ValueError, "internal DTD"):
            import_xml(b'<!DOCTYPE score-partwise [<!ENTITY x "x">]>' + serialize(root))
