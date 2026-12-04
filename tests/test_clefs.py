from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from app.notation import export_xml, import_xml, transpose, validate_score
from app.clefs import bar_clefs
from app.voices import bar_duration
from app.mapping_ranges import describe_ranges
from app.store import measure_marks


def photograph_rhythm():
    return {'title':'Two voices in 4/4','fifths':-1,'beats':4,'beat_type':4,'sharedStaff':True,
            'measures':[{'id':'upper','tokens':['R:e','F4:e','A4:h.']},
                        {'id':'lower','startWith':'upper','voice':2,'tokens':['C4:w']}]}


class ClefTests(unittest.TestCase):
    def test_photograph_has_two_full_simultaneous_voices(self):
        score=photograph_rhythm()
        self.assertEqual(validate_score(score),score)
        self.assertEqual([bar_duration(bar) for bar in score['measures']],[16,16])
        self.assertEqual(import_xml(export_xml(score).encode()),score)
        bad=deepcopy(score)
        bad['measures']=[{'id':'wrong','tokens':['C4:w','R:e','F4:e','A4:h.']}]
        with self.assertRaisesRegex(ValueError,'too long'):
            validate_score(bad)

    def test_bass_clef_and_separate_voice_changes_roundtrip(self):
        score=photograph_rhythm()
        score.pop('sharedStaff')
        score['measures'][1].update(clef='bass',tokens=['G2:w'])
        score['measures'].append({'id':'next','clef':'bass','tokens':['C3:w']})
        self.assertEqual(bar_clefs(score),{'upper':'treble','lower':'bass','next':'bass'})
        root=ET.fromstring(export_xml(score))
        self.assertEqual(root.findall('part')[1].findtext('measure/attributes/clef/sign'),'F')
        self.assertEqual(root.findall('part')[1].findtext('measure/attributes/clef/line'),'4')
        self.assertEqual(import_xml(ET.tostring(root)),score)
        self.assertEqual(transpose(transpose(score,1,2),-1,-2),score)
        bass={'title':'Bass','fifths':0,'beats':4,'beat_type':4,'clef':'bass','measures':[{'id':'one','tokens':['G2:w']}]}
        self.assertEqual(import_xml(export_xml(bass).encode()),bass)

    def test_clef_validation_and_review_state(self):
        score=photograph_rhythm()
        before=measure_marks(score)
        score['clef']='bass'
        self.assertNotEqual(before['upper'],measure_marks(score)['upper'])
        info=describe_ranges(score,[{'measure_id':'upper','start':0,'end':16}])
        self.assertFalse(info['training_eligible'])
        self.assertIn('one voice',info['training_reason'])
        self.assertEqual(info['annotations']['bar_markings']['upper']['clef'],'bass')
        score.pop('clef')
        score['measures'][1]['clef']='bass'
        with self.assertRaisesRegex(ValueError,'same clef'):
            validate_score(score)
        score.pop('sharedStaff')
        score['clef']='percussion'
        with self.assertRaisesRegex(ValueError,'treble, bass, alto or tenor'):
            validate_score(score)

    def test_c_clefs_use_the_correct_staff_line_and_survive_transposition(self):
        for name, line in [('alto','3'), ('tenor','4')]:
            score = photograph_rhythm()
            score.update(clef=name, staffGroups=[[1,2]])
            del score['sharedStaff']
            xml = ET.fromstring(export_xml(score))
            clef = xml.find('part/measure/attributes/clef')
            self.assertEqual((clef.findtext('sign'), clef.findtext('line')), ('C',line))
            self.assertEqual(import_xml(ET.tostring(xml)), score)
            self.assertEqual(transpose(transpose(score, 1, 2), -1, -2), score)
            self.assertEqual(bar_clefs(score), {'upper':name,'lower':name})
