"""Small lead-sheet examples check spelling, sixteenth timing and MusicXML interchange."""

from unittest import TestCase
from xml.etree import ElementTree as ET

from app.chords import KINDS, normalize_chords, read_harmony, transpose_symbol, write_harmony


class ChordTests(TestCase):
    def test_normalization_and_independent_slash_bass(self):
        chords = [{"at": 12, "symbol": "F♯min/H"}, {"at": 0, "symbol": "b♭Δ7/D"}]
        self.assertEqual(normalize_chords(chords, 16), [
            {"at": 0, "symbol": "Bbmaj7/D"}, {"at": 12, "symbol": "F#m/B"}])
        self.assertEqual(chords[0]["symbol"], "F♯min/H")
        lookup = {("B", "b"): "C", ("D", ""): "E"}
        self.assertEqual(transpose_symbol("Bbmaj7/D", lambda step, alter: lookup[step, alter]), "Cmaj7/E")

    def test_rejects_bad_positions_qualities_and_duplicate_changes(self):
        for value in (None, {}, [{"at": True, "symbol": "G"}], [{"at": -1, "symbol": "G"}],
                      [{"at": 16, "symbol": "G"}], [{"at": 0, "symbol": "C7#11"}],
                      [{"at": 0, "symbol": "C/E/G"}], [{"at": 0, "symbol": "C"}] * 2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_chords(value, 16)

    def test_every_supported_quality_roundtrips_with_spelled_bass(self):
        for suffix, kind in KINDS.items():
            with self.subTest(kind=kind):
                chord = {"at": 11, "symbol": "C##" + suffix + "/Ebb"}
                bar = ET.Element("measure")
                write_harmony(bar, chord)
                harmony = bar.find("harmony")
                self.assertEqual(harmony.findtext("kind"), kind)
                self.assertEqual(harmony.findtext("root/root-alter"), "2")
                self.assertEqual(harmony.findtext("bass/bass-alter"), "-2")
                self.assertEqual(harmony.find("offset").get("sound"), "yes")
                self.assertEqual(read_harmony(harmony, 0, 4), chord)

    def test_signed_fractional_offsets_relative_to_existing_note_cursor(self):
        # At divisions=2, an eighth is one division; half of one is one sixteenth.
        node = ET.fromstring("<harmony><root><root-step>G</root-step></root>"
                             "<kind>dominant</kind><offset>-.5</offset></harmony>")
        self.assertEqual(read_harmony(node, 4, 2), {"at": 3, "symbol": "G7"})
        node.find("offset").text = "0.5"
        self.assertEqual(read_harmony(node, 4, 2)["at"], 5)
        with self.assertRaisesRegex(ValueError, "sixteenth-note"):
            read_harmony(node, 4, 3)

    def test_inversions_with_and_without_slash_bass(self):
        xml = ("<harmony><root><root-step>B</root-step></root><kind>half-diminished</kind>"
               "<inversion>2</inversion>{}</harmony>")
        for bass in ("", "<bass><bass-step>F</bass-step></bass>"):
            self.assertEqual(read_harmony(ET.fromstring(xml.format(bass)), 0, 4)["symbol"], "Bm7b5/F")
        conflicting_bass = "<bass><bass-step>F</bass-step><bass-alter>1</bass-alter></bass>"
        with self.assertRaisesRegex(ValueError, "disagree"):
            read_harmony(ET.fromstring(xml.format(conflicting_bass)), 0, 4)
        # Preserve the diatonic pitch letter even for a diminished seventh.
        diminished = xml.format("").replace("half-diminished", "diminished-seventh").replace(">2<", ">3<")
        self.assertEqual(read_harmony(ET.fromstring(diminished), 0, 4)["symbol"], "Bdim7/Ab")

    def test_conflicting_displayed_chord_quality_requires_review(self):
        xml = '<harmony><root><root-step>C</root-step></root><kind text="7#11">dominant</kind></harmony>'
        with self.assertRaisesRegex(ValueError, "display text"):
            read_harmony(ET.fromstring(xml), 0, 4)

    def test_unrepresentable_musicxml_features_fail_visibly(self):
        xml = "<harmony><root><root-step>B</root-step></root><kind>minor</kind>{}</harmony>"
        for fragment in ("<degree/>", "<frame/>", "<root><root-step>D</root-step></root>",
                         "<staff>2</staff>", "<kind>dominant</kind>"):
            with self.subTest(fragment=fragment), self.assertRaisesRegex(ValueError, "Unsupported MusicXML"):
                read_harmony(ET.fromstring(xml.format(fragment)), 0, 4)
