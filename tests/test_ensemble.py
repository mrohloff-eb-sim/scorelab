"""One physical staff can carry two independently named, synchronized singers."""
from unittest import TestCase
from xml.etree import ElementTree as ET

from app.mapping_ranges import describe_ranges
from app.notation import export_xml, import_xml, transpose, validate_score


def quartet():
    # Keep one missing lane and one editable empty bar to exercise native source IDs.
    return {"title": "Quartet", "artist": "Müller & Co.", "beats": 4, "beat_type": 4,
            "staffGroups": [[1], [2], [3, 4]], "fifths": 0,
            "voiceNames": {"1": "Lead", "2": "Alto", "3": "Bass I", "4": "Bass II"},
            "measures": [
                {"id": "a", "tokens": ["C5:q", "D5:q"], "systemBreaks": [4], "openEnd": True},
                {"id": "a2", "voice": 2, "startWith": "a", "tokens": ["E4:q"]},
                {"id": "a3", "voice": 3, "startWith": "a", "clef": "bass", "tokens": [],
                 "chords": [{"symbol": "F", "at": 0}]},
                {"id": "a4", "voice": 4, "startWith": "a", "clef": "bass", "tokens": ["D3:q","E3:q"],
                 "chords": [{"symbol": "Am", "at": 0}], "lyrics": [{"index": 1, "text": "für <dich>", "syllabic": "begin"}],
                 "tempos": [{"index": 0, "bpm": 111}], "fermatas": [{"index": 0, "hold": 2}],
                 "noteheads": [{"index": 1, "pitches":["G3"]}]},
                {"id": "b", "tokens": ["C4:h"]}, {"id": "b2", "voice": 2, "startWith": "b", "tokens": []},
                {"id": "b4", "voice": 4, "startWith": "b", "tokens": ["E3:h"], "clef": "treble"},
                {"id": "c", "tokens": ["F4:q"]}, {"id": "c3", "voice": 3, "startWith": "c", "tokens": ["B2:q"]},
                {"id": "c4", "voice": 4, "startWith": "c", "tokens": ["F3:q"], "clef": "bass"},
            ]}


class EnsembleTests(TestCase):
    def test_custom_print_order_reserved_staves_and_sparse_voices(self):
        high = 9007199254740991  # Largest voice ID that survives browser JSON exactly.
        score = validate_score({
            "title": "Arbitrary seating", "beats": 4, "beat_type": 4, "fifths": 0,
            "staffGroups": [[71], [high, 4, 2], [1]], "voiceNames": {
                "71": "Solo", str(high): "Clara", "4": "Ana", "2": "Léa", "1": "Lead", "89": "Organ"
            },
            "measures": [
                {"id": "p1", "tokens": ["C5:q"]},
                {"id": "alto-1", "voice": 2, "startWith": "p1", "tokens": ["E4:q"]},
                {"id": "middle-1", "voice": 4, "startWith": "p1", "tokens": ["F4:q"]},
                {"id": "upper-1", "voice": high, "startWith": "p1", "tokens": ["G4:q"]},
                {"id": "p2", "tokens": ["A4:q"], "openEnd": True},
                {"id": "alto-2", "voice": 2, "startWith": "p2", "tokens": ["F4:q"]},
                {"id": "middle-2", "voice": 4, "startWith": "p2", "tokens": []},
            ],
            "spans": [{"kind": "slur", "start": {"measureId": "alto-1", "index": 0},
                       "end": {"measureId": "alto-2", "index": 0}}]
        })
        xml = ET.fromstring(export_xml(score))
        staves = xml.findall('part')
        self.assertEqual([p.findtext('part-name') for p in xml.findall('part-list/score-part')],
                         ["Solo", "Clara / Ana / Léa", "Lead", "Organ"])
        self.assertEqual([n.findtext('voice') for n in staves[1][0].findall('note')], [str(high), '4', '2'])
        self.assertEqual([n.findtext('stem') for n in staves[1][0].findall('note')], ['up', 'up', 'down'])
        self.assertEqual(staves[1][1].findtext('note/stem'), 'down')
        # Two reserved staves have no logical bars, and explicitly empty bars remain editable.
        self.assertIsNone(staves[0].find('measure/note'))
        self.assertEqual(import_xml(ET.tostring(xml)), score)
        shifted = transpose(score, 1, 2)
        self.assertEqual(import_xml(export_xml(shifted).encode()), shifted)
        self.assertEqual(transpose(shifted, -1, -2), score)

    def test_quartet_interchange_alignment_source_anchors_and_transposition(self):
        score = validate_score(quartet())
        xml = export_xml(score)
        root = ET.fromstring(xml)
        self.assertEqual(root.findtext("identification/creator"), "Müller & Co.")
        self.assertEqual([p.findtext("part-name") for p in root.findall("part-list/score-part")],
                         ["Lead", "Alto", "Bass I / Bass II"])
        shared = root.findall("part")[2]
        self.assertEqual([bar.findtext("attributes/clef/sign") for bar in shared], ["F", "G", "F"])
        self.assertIsNotNone(shared.find("measure/backup"))
        self.assertEqual([n.findtext("text") for n in shared.findall(".//lyric")], ["für <dich>"])
        restored = import_xml(xml.encode())
        self.assertEqual(restored, score)
        source = [{"measure_id": "a4", "start": 4, "end": 8}]
        self.assertEqual(describe_ranges(restored, source), describe_ranges(score, source))
        self.assertEqual(transpose(transpose(restored, 1, 2), -1, -2), score)

    def test_foreign_mixed_staffs_and_names(self):
        root = ET.fromstring(export_xml(quartet()))
        # Remove private identity fields, keeping only the actual MusicXML parts/voices.
        misc = root.find('identification/miscellaneous')
        root.find('identification').remove(misc)
        # Truncate after the first bar, containing the complete quartet.
        for part in root.findall('part'):
            for extra in list(part)[1:]:
                part.remove(extra)
        shared = root.findall('part')[2]
        # An empty backup stream is indistinguishable from an absent voice in foreign XML;
        # supply a normal pitched note with a voice number for this external score.
        forward = shared.find('measure/forward')
        note = ET.fromstring('<note><pitch><step>A</step><octave>2</octave></pitch>'
                             '<duration>4</duration><voice>3</voice><type>quarter</type></note>')
        bar = shared.find('measure')
        bar.insert(list(bar).index(forward), note)
        bar.remove(forward)
        # Editing the foreign score strips any ID-dependent placement guarantees.
        for item in shared.findall('.//harmony'):
            bar.remove(item)
        score = import_xml(ET.tostring(root))
        self.assertEqual(score['staffGroups'], [[1],[2],[3,4]])
        self.assertEqual(score['voiceNames']['1'], 'Lead')
        self.assertEqual(score['measures'][3]['lyrics'][0]['text'], 'für <dich>')

    def test_crop_only_contains_lyrics_sung_in_its_interval(self):
        score = quartet()
        bar = score['measures'][3]
        bar['lyrics'] = [{'index': 0, 'text': 'one'}, {'index': 1, 'text': 'two'}]
        region = [{'measure_id': 'a4', 'start': 4, 'end': 8}]
        info = describe_ranges(score, region)
        self.assertEqual(info['annotations']['bar_markings']['a4']['lyrics'], [{'index': 1, 'text': 'two'}])
        self.assertEqual(info['annotations']['staff_voices'], {'a4': [3, 4]})
        bar['lyrics'][0]['text'] = 'another'
        self.assertEqual(info['signature'], describe_ranges(score, region)['signature'])
        # Two written melodic streams on one physical staff are a polyphonic target.
        score['measures'][2]['tokens'] = ['G2:h']
        self.assertIn('one voice', describe_ranges(score, region)['training_reason'])

    def test_mixed_staff_constraints_and_metadata_validation(self):
        for group in ([[1],[2,3],[3,4]], [[1],[False]], [], [[2**53]]):
            with self.subTest(group=group), self.assertRaises(ValueError):
                validate_score({**quartet(), "staffGroups":group})
        bad = quartet()
        bad["measures"][2]["clef"] = "treble"
        with self.assertRaisesRegex(ValueError, "same clef"):
            validate_score(bad)
        bad = quartet()
        bad['measures'][0]['lyrics'] = [{'index': 10, 'text': 'la'}]
        with self.assertRaisesRegex(ValueError, "lyric"):
            validate_score(bad)
        with self.assertRaisesRegex(ValueError, "Voice name"):
            validate_score({**quartet(), "voiceNames":{'1':'bad\x03text'}})
        with self.assertRaisesRegex(ValueError, "Artist"):
            validate_score({**quartet(), "artist":42})
        reserved = {"staffGroups":[[1],[2],[3,4]], "voiceNames":{"4":"Bass"}}
        score = {**reserved, "title":"New","beats":4,"beat_type":4,"fifths":0,"measures":[{"id":"a","tokens":[]}]}
        self.assertEqual(import_xml(export_xml(score).encode()), score)
