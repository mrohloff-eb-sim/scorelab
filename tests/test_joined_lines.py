from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from app.notation import export_xml, import_xml, validate_score
from app.store import measure_marks


def fixture():
    return {'title':'Joined lines','fifths':0,'beats':4,'beat_type':4,
            'measures':[{'id':'one','tokens':['C4:q'],'openEnd':True},
                        {'id':'two','tokens':['G2:q'],'clef':'bass','joinPrevious':True},
                        {'id':'three','tokens':['C3:q'],'newSystem':True}]}


class JoinedLineTests(unittest.TestCase):
    def test_explicit_joins_round_trip_with_open_end_and_clef_change(self):
        score=fixture()
        xml=export_xml(score)
        root=ET.fromstring(xml)
        bars=root.findall('part/measure')
        self.assertIsNone(bars[1].find('print'))
        self.assertEqual(bars[1].findtext('attributes/clef/sign'),'F')
        self.assertEqual(bars[2].find('print').get('new-system'),'yes')
        self.assertEqual(import_xml(xml.encode()),score)
        before=measure_marks(score)
        del score['measures'][1]['joinPrevious']
        self.assertEqual(before,measure_marks(score))

    def test_joined_polyphonic_parts_and_internal_continuations_round_trip(self):
        score=fixture()
        score.pop('sharedStaff',None)
        score['measures'][1].pop('clef')
        score['sharedStaff']=True
        score['measures'].insert(1,{'id':'lower','voice':2,'startWith':'one','tokens':['G3:q']})
        score['measures'][2]['tokens']=['C4:q','D4:q','E4:h']
        score['measures'][2]['systemBreaks']=[8]
        self.assertEqual(import_xml(export_xml(score).encode()),score)

    def test_join_flags_are_validated_and_first_bar_canonicalized(self):
        original=fixture()
        for change in ({'joinPrevious':'yes'},{'joinPrevious':True,'newSystem':True}):
            score=deepcopy(original);score['measures'][1].update(change)
            with self.assertRaises(ValueError):validate_score(score)
        score=deepcopy(original)
        score['measures'].insert(1,{'id':'lower','tokens':['C3:q'],'voice':2,'startWith':'one','joinPrevious':True})
        with self.assertRaisesRegex(ValueError,'primary bar'):validate_score(score)
        score=deepcopy(original);score['measures'][0]['joinPrevious']=True
        self.assertNotIn('joinPrevious',validate_score(score)['measures'][0])

    def test_malformed_layout_metadata_is_rejected(self):
        root=ET.fromstring(export_xml(fixture()))
        field=root.find("identification/miscellaneous/miscellaneous-field[@name='scorelab.joined-lines.v1']")
        for text in ('["missing"]','{"two":true}','bad json'):
            field.text=text
            with self.assertRaisesRegex(ValueError,'layout metadata'):import_xml(ET.tostring(root))
