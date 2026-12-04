from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from app.notation import export_xml, import_xml, transpose, validate_score
from app.beaming import beam_marks
from app.voices import bar_duration
from app.mapping_ranges import describe_ranges


def fixture():
    return {'title':'Voices and chords','fifths':0,'beats':4,'beat_type':4,
            'sharedStaff':True,'measures':[
                {'id':'a','tokens':['C4:e','D4:s','E4:s','C4:e','R:e'],
                 'noteheads':[{'index':0,'pitches':['E4','G4']}],
                 'fermatas':[{'index':3,'hold':2}], 'tempos':[{'index':0,'bpm':100}]},
                {'id':'lower','startWith':'a','voice':3,'tokens':['R:e','C3:q','R:e']},
                {'id':'b','tokens':['G4:q']} ]}


class PolyphonyTests(unittest.TestCase):
    def test_chord_and_shared_staff_musicxml_roundtrip(self):
        score = fixture()
        original = deepcopy(score)
        xml = export_xml(score)
        root = ET.fromstring(xml)
        self.assertEqual(len(root.findall('part')),1)
        self.assertIsNotNone(root.find('part/measure/backup'))
        self.assertEqual(len(root.findall('.//chord')),2)
        self.assertEqual(root.findall('.//note/beam')[0].text,'begin')
        self.assertEqual(bar_duration(score['measures'][0]),8)
        self.assertEqual(import_xml(xml.encode()),score)
        self.assertEqual(transpose(transpose(score,1,2),-1,-2),score)
        self.assertEqual(score,original)
        score.pop('sharedStaff')
        self.assertEqual(len(ET.fromstring(export_xml(score)).findall('part')),2)
        self.assertEqual(import_xml(export_xml(score).encode()),score)

    def test_foreign_voices_and_chords(self):
        xml=b'''<score-partwise><part-list><score-part id="P1"/></part-list><part id="P1"><measure>
        <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
        <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type></note>
        <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice><type>quarter</type></note>
        <note><rest/><duration>4</duration><voice>1</voice><type>quarter</type></note>
        <backup><duration>8</duration></backup>
        <note><rest/><duration>4</duration><voice>2</voice><type>quarter</type></note>
        <note><pitch><step>G</step><octave>3</octave></pitch><duration>4</duration><voice>2</voice><type>quarter</type></note>
        </measure></part></score-partwise>'''
        score=import_xml(xml)
        self.assertTrue(score['sharedStaff'])
        self.assertEqual(score['measures'][0]['tokens'],['C4:q','R:q'])
        self.assertEqual(score['measures'][0]['noteheads'],[{'index':0,'pitches':['E4']}])
        self.assertEqual(score['measures'][1]['tokens'],['R:q','G3:q'])
        self.assertEqual(import_xml(export_xml(score).encode()),score)

    def test_invalid_chords_and_feedback(self):
        score=fixture()
        info=describe_ranges(score,[{'measure_id':'a','start':0,'end':8}])
        self.assertFalse(info['training_eligible'])
        for mark in ({'index':4,'pitches':['G4']},{'index':0,'pitches':['C4']},
                     {'index':0,'pitches':['Q4']},{'index':99,'pitches':['G4']}):
            with self.subTest(mark=mark):
                bad=fixture();bad['measures'][0]['noteheads']=[mark]
                with self.assertRaises(ValueError):validate_score(bad)

    def test_beams_follow_meter_rests_and_partial_levels(self):
        bar={'id':'a','tokens':['C4:e','D4:s','E4:s','R:e','F4:e','G4:t','A4:t','B4:t','C5:t']}
        marks=beam_marks(bar,{'beats':4,'beat_type':4})
        self.assertEqual(marks[0],[(1,'begin')])
        self.assertEqual(marks[1],[(1,'continue'),(2,'begin')])
        self.assertNotIn(4,marks)
        self.assertEqual(marks[5][-1],(3,'begin'))
        six={'id':'b','tokens':['C4:e']*6}
        marks=beam_marks(six,{'beats':6,'beat_type':8})
        self.assertEqual(marks[2],[(1,'end')])
        self.assertEqual(marks[3],[(1,'begin')])
