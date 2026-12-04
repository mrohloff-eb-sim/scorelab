from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from app.notation import export_xml, import_xml, validate_score
from app.mapping_ranges import describe_ranges
from app.store import measure_marks
from app.voices import bar_duration


def fixture():
    return {'title': 'Tuplets and holds', 'fifths': 0, 'beats': 4, 'beat_type': 4,
            'measures': [{'id': 'a', 'tokens': ['C4:e', 'D4:e', 'E4:e', 'F4:q'],
                          'tuplets': [{'start': 0, 'end': 2, 'actual': 3, 'normal': 2}],
                          'fermatas': [{'index': 2, 'hold': 2.5}],
                          'tempos': [{'index': 0, 'bpm': 90}, {'index': 3, 'bpm': 132}],
                          'repeatStart': True, 'repeatEnd': True},
                         {'id': 'b', 'tokens': ['R:h'], 'voice': 2, 'startWith': 'a'}]}


class ExpressionTests(unittest.TestCase):
    def test_exact_timing_and_musicxml_roundtrip(self):
        score = fixture()
        self.assertEqual(bar_duration(score['measures'][0]), 8)
        xml = export_xml(score)
        root = ET.fromstring(xml)
        notes = root.findall('part')[0].findall('measure/note')
        self.assertEqual([n.findtext('duration') for n in notes], ['4', '4', '4', '12'])
        self.assertTrue(all(n.findtext('time-modification/actual-notes') == '3' for n in notes[:3]))
        self.assertIsNotNone(notes[2].find('notations/fermata'))
        self.assertEqual(len(root.findall('part/measure/direction[@placement="below"]')), 2)
        self.assertEqual(import_xml(xml.encode()), score)
        duplet = deepcopy(score)
        bar = duplet['measures'][0]
        bar['tuplets'] = [{'start': 0, 'end': 1, 'actual': 2, 'normal': 3}]
        self.assertEqual(bar_duration(bar), 12)
        self.assertEqual(import_xml(export_xml(duplet).encode()), duplet)

    def test_marks_survive_validation_and_invalidate_review(self):
        score = fixture()
        self.assertEqual(validate_score(score), score)
        before = measure_marks(score)
        score['measures'][0]['fermatas'][0]['hold'] = 3
        self.assertNotEqual(before['a'], measure_marks(score)['a'])
        description = describe_ranges(score, [{'measure_id': 'a', 'start': 0, 'end': 8}])
        self.assertFalse(description['training_eligible'])
        self.assertIn('tuplets', description['annotations']['bar_markings']['a'])

    def test_invalid_marks_and_overlapping_groups_rejected(self):
        for key, marks in [('fermatas', [{'index': 99, 'hold': 2}]),
                           ('tempos', [{'index': 0, 'bpm': float('nan')}]),
                           ('tuplets', [{'start': 0, 'end': 2, 'actual': 0, 'normal': 2}]),
                           ('tuplets', [{'start': 0, 'end': 2, 'actual': 3, 'normal': 2},
                                        {'start': 1, 'end': 3, 'actual': 3, 'normal': 2}])]:
            with self.subTest(key=key, marks=marks):
                score = fixture()
                score['measures'][0][key] = marks
                with self.assertRaises(ValueError):
                    validate_score(score)
        score = fixture()
        score['measures'][0]['tokens'] = ['C4:h'] * 4
        with self.assertRaisesRegex(ValueError, 'too long'):
            validate_score(score)
