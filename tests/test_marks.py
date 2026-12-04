"""Integration examples for editable harmony and spans through native MusicXML."""

from copy import deepcopy
from unittest import TestCase
from xml.etree import ElementTree as ET

from app.notation import export_xml, from_tokens, import_xml, transpose, validate_score


def span(kind, start_bar, start_index, end_bar, end_index):
    return {"kind": kind, "start": {"measureId": f"m{start_bar}", "index": start_index},
            "end": {"measureId": f"m{end_bar}", "index": end_index}}


class MarksTests(TestCase):
    def test_roundtrip_chords_and_cross_bar_span_chain(self):
        # The second harmony begins during a held note; the last is in a blank bar.
        score = from_tokens(["C4:w", "|", "C4:q", "C4:q", "R:q", "G4:q", "|", "|"], "Lead sheet")
        score["measures"][0]["chords"] = [{"at": 8, "symbol": "G7/H"}, {"at": 0, "symbol": "F#m"}]
        score["measures"][2]["chords"] = [{"at": 13, "symbol": "Bbmaj7"}]
        score["spans"] = [span("slur", 1, 0, 2, 3), span("tie", 2, 0, 2, 1),
                          span("tie", 1, 0, 2, 0), span("slur", 2, 0, 2, 1)]
        original = deepcopy(score)
        canonical = validate_score(score)
        xml = export_xml(score)
        self.assertEqual(import_xml(xml.encode()), canonical)
        doc = ET.fromstring(xml)
        # Both sound and engraving tie are necessary for interoperability.
        self.assertEqual([x.get("type") for x in doc.findall(".//note/tie")], ["start", "stop", "start", "stop"])
        self.assertEqual([x.get("type") for x in doc.findall(".//notations/tied")], ["start", "stop", "start", "stop"])
        self.assertEqual(doc.findtext(".//harmony/offset"), "8")
        self.assertEqual(len(doc.findall(".//notations/slur")), 4)
        harmony_xml = doc.findall("part/measure/harmony")
        self.assertEqual([h.findtext("kind") for h in harmony_xml], ["minor", "dominant", "major-seventh"])
        self.assertEqual(harmony_xml[1].findtext("bass/bass-step"), "B")
        self.assertEqual(harmony_xml[2].findtext("offset"), "13")
        moved = transpose(score, 1, 2)
        self.assertEqual(moved["measures"][0]["chords"],
                         [{"at": 0, "symbol": "G#m"}, {"at": 8, "symbol": "A7/C#"}])
        self.assertEqual(moved["measures"][2]["chords"], [{"at": 13, "symbol": "Cmaj7"}])
        self.assertEqual(moved["spans"], canonical["spans"])
        self.assertEqual(transpose(import_xml(export_xml(moved).encode()), -1, -2), canonical)
        self.assertEqual(score, original)

    def test_signed_xml_harmony_offset_relative_to_current_note_cursor(self):
        score = from_tokens(["C4:w"], "Held note")
        score["measures"][0]["chords"] = [{"at": 8, "symbol": "G7/B"}]
        root = ET.fromstring(export_xml(score))
        bar = root.find(".//measure")
        harmony = bar.find("harmony")
        # A separate exporter wrote the harmony after the note and offset it back.
        bar.remove(harmony)
        bar.append(harmony)
        root.find(".//divisions").text = "480"
        root.find(".//duration").text = "1920"
        harmony.find("offset").text = "-960"
        self.assertEqual(import_xml(ET.tostring(root)), score)
        # Divisions=480 represents one 128th with 15 units. One more unit is off the grid.
        harmony.find("offset").text = "-975"
        self.assertEqual(import_xml(ET.tostring(root))["measures"][0]["chords"][0]["at"], 7.875)
        harmony.find("offset").text = "-976"
        with self.assertRaisesRegex(ValueError, "sixteenth-note tick"):
            import_xml(ET.tostring(root))

    def test_invalid_span_and_chord_edits_leave_old_docs_unchanged(self):
        source = from_tokens(["C4:q", "C4:q", "R:q", "B#3:q", "|", "|", "C4:q"], "Boundaries")
        self.assertNotIn("spans", validate_score({**source, "spans": []}))
        source["measures"][0]["chords"] = []
        self.assertNotIn("chords", validate_score(source)["measures"][0])
        for item in (span("tie", 1, 1, 1, 3), span("tie", 1, 3, 3, 0),
                     span("slur", 1, 2, 1, 3), span("slur", 1, 3, 1, 1),
                     span("slur", 4, 0, 5, 0), span("tie", 1, 3, 1, 3)):
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate_score({**source, "spans": [item]})
        tied = span("tie", 1, 0, 1, 1)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_score({**source, "spans": [tied, tied]})
        # Identical sounding pitch with different spelling cannot be tied.
        same_sound = from_tokens(["B#3:q", "C4:q"], "Enharmonics")
        with self.assertRaisesRegex(ValueError, "same spelled pitch"):
            validate_score({**same_sound, "spans": [tied]})
        empty_bar = from_tokens(["C4:q", "|", "|", "C4:q"], "Empty bar")
        with self.assertRaisesRegex(ValueError, "consecutive"):
            validate_score({**empty_bar, "spans": [span("tie", 1, 0, 3, 0)]})

    def test_overlapping_slurs_numbering_continue_and_reuse(self):
        score = from_tokens(["C4:s"] * 8, "Phrases")
        score["spans"] = [span("slur", 1, 0, 1, 3), span("slur", 1, 1, 1, 6),
                          span("slur", 1, 3, 1, 5), span("slur", 1, 0, 1, 7)]
        root = ET.fromstring(export_xml(score))
        notes = root.findall(".//note")
        # One slur ends and a second starts on event four; its number is reused.
        marks = notes[3].findall("notations/slur")
        self.assertEqual([mark.get("type") for mark in marks], ["stop", "start"])
        self.assertEqual(marks[0].get("number"), marks[1].get("number"))
        extra = ET.SubElement(notes[2], "notations")
        ET.SubElement(extra, "slur", {"type": "continue", "number": marks[0].get("number")})
        self.assertEqual(import_xml(ET.tostring(root)), validate_score(score))

    def test_genuine_visual_only_or_playback_only_ties(self):
        score = from_tokens(["C5:h", "C5:h"], "Tie")
        score["spans"] = [span("tie", 1, 0, 1, 1)]
        for tag in ("notations", "tie"):
            root = ET.fromstring(export_xml(score))
            for note in root.findall(".//note"):
                note.remove(note.find(tag))
            self.assertEqual(import_xml(ET.tostring(root)), score)
        root = ET.fromstring(export_xml(score))
        root.find(".//tied").set("type", "stop")
        with self.assertRaisesRegex(ValueError, "different sounding and visual"):
            import_xml(ET.tostring(root))
        root = ET.fromstring(export_xml(score))
        ET.SubElement(root.find(".//notations"), "articulations")
        with self.assertRaisesRegex(ValueError, "articulations"):
            import_xml(ET.tostring(root))

    def test_rejects_unpaired_or_unrepresentable_musicxml(self):
        base = export_xml(from_tokens(["F4:q", "G4:q"], "Unpaired"))
        for mark in ('<slur type="start" number="2"/>', '<slur type="stop"/>',
                     '<slur type="continue" number="2"/>', '<tied type="let-ring"/>'):
            with self.subTest(mark=mark):
                root = ET.fromstring(base)
                root.find(".//note").append(ET.fromstring(f"<notations>{mark}</notations>"))
                with self.assertRaisesRegex(ValueError, "Unsupported MusicXML"):
                    import_xml(ET.tostring(root))
        score = from_tokens(["C4:s"] * 16 + ["|"] + ["C4:s"] * 16, "Many phrases")
        score["spans"] = [span("slur", 1, 0, 2, n) for n in range(16)] + [span("slur", 1, 1, 2, 0)]
        with self.assertRaisesRegex(ValueError, "16 simultaneous"):
            validate_score(score)
