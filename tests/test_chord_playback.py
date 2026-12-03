"""Sounding pitches must agree with the chord symbols accepted by the editor."""
from unittest import TestCase

from fastapi.testclient import TestClient

from app.chords import KINDS, chord_voicing
from app.main import app
from app.notation import transpose


class ChordPlaybackTests(TestCase):
    def test_quality_intervals_including_compound_extensions(self):
        # Reference semitones count from the sounding root; a ninth stays above the seventh.
        intervals = {
            "": [0, 4, 7], "m": [0, 3, 7], "7": [0, 4, 7, 10], "maj7": [0, 4, 7, 11],
            "m7": [0, 3, 7, 10], "dim": [0, 3, 6], "dim7": [0, 3, 6, 9], "m7b5": [0, 3, 6, 10],
            "aug": [0, 4, 8], "sus2": [0, 2, 7], "sus4": [0, 5, 7], "6": [0, 4, 7, 9],
            "m6": [0, 3, 7, 9], "9": [0, 4, 7, 10, 14], "maj9": [0, 4, 7, 11, 14],
            "m9": [0, 3, 7, 10, 14], "11": [0, 4, 7, 10, 14, 17],
            "13": [0, 4, 7, 10, 14, 17, 21], "5": [0, 7],
        }
        self.assertEqual(intervals.keys(), KINDS.keys())
        for suffix, offsets in intervals.items():
            with self.subTest(suffix=suffix):
                self.assertEqual(chord_voicing("C" + suffix), [48 + step for step in offsets])

    def test_slash_bass_spelling_and_enharmonic_edges(self):
        # A non-chord bass adds a pitch. An inversion moves the third down from the upper voices.
        self.assertEqual(chord_voicing("C/D"), [38, 48, 52, 55])
        self.assertEqual(chord_voicing("G7/B"), [47, 55, 62, 65])
        self.assertEqual(chord_voicing("C9/D"), [38, 48, 52, 55, 58, 62])
        self.assertEqual(chord_voicing("D♭Δ7/F"), chord_voicing("C#maj7/E#"))
        self.assertEqual(chord_voicing("Hø7/F♯"), [42, 47, 50, 53, 57])
        self.assertEqual(chord_voicing("B♯/D𝄫"), chord_voicing("C"))
        self.assertEqual(chord_voicing("Cbb"), chord_voicing("Bb"))

    def test_transposed_harmony_and_independent_bass_sound_at_new_pitch(self):
        bar = {"id": "lead", "tokens": [], "chords": [{"at": 8, "symbol": "F#m7/G#"}]}
        score = {"title": "Turn", "fifths": 0, "beats": 4, "beat_type": 4, "measures": [bar]}
        shifted = transpose(score, 1, 2)["measures"][0]["chords"][0]
        self.assertEqual(shifted, {"at": 8, "symbol": "G#m7/A#"})
        old, new = chord_voicing("F#m7/G#"), chord_voicing(shifted["symbol"])
        self.assertEqual(new[0] % 12, (old[0] + 2) % 12)
        self.assertEqual({key % 12 for key in new}, {(key + 2) % 12 for key in old})

    def test_voicing_endpoint_uses_input_keys_and_rejects_bad_batches(self):
        client = TestClient(app)
        route = "/api/chords/voicings"
        response = client.post(route, json={"symbols": ["C", "F♯min", "C", "G7/B"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"voicings": {"C": [48, 52, 55],
                         "F♯min": [54, 57, 61], "G7/B": [47, 55, 62, 65]}})
        self.assertEqual(client.post(route, json={"symbols": []}).json(), {"voicings": {}})
        for body in ({"symbols": "C"}, {"symbols": ["C", "G7/C/"]}, {"symbols": [""]}, {}):
            with self.subTest(body=body):
                self.assertEqual(client.post(route, json=body).status_code, 422)
