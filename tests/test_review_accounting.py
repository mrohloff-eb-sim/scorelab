"""Count verified staff regions independently of the musical bars each image covers."""
from contextlib import redirect_stdout
from importlib.util import find_spec
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app import main, training_admin
from research.feedback import reviewed_rows
from research.loop import assemble, real_split
from scanner.generate import _render, generate


class ReviewAccountingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        data = patch.object(main, 'DATA', self.data)
        data.start()
        self.addCleanup(data.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        detail = self.client.post('/api/scores', json={'title': 'Ten written bars'}).json()
        self.sid = detail['id']
        self.url = '/api/scores/' + self.sid
        doc = detail['score']
        self.bars = []
        strips = []
        for i, pitch in enumerate(['C4', 'D4', 'E4', 'F4', 'G4']):
            # Render the two bars into the same staff image used by the mapping API.
            notes = [pitch + ':h', 'C5:h', '|', 'E4:h', pitch + ':h', '|']
            strips.append(_render(notes, 100+i, 0))
            for j, tokens in enumerate((notes[:2], notes[3:5])):
                self.bars.append({'id': f'bar-{2*i+j}', 'tokens': tokens})
        doc['measures'] = self.bars
        saved = self.client.put(self.url, json={'score': doc, 'revision': detail['revision']}).json()
        self.revision = saved['revision']
        page = Image.new('L', (max(img.width for img in strips), sum(img.height for img in strips)), 255)
        self.boxes = []
        y = 0
        for img in strips:
            page.paste(img, (0,y))
            self.boxes.append([0, y, img.width, y+img.height])
            y += img.height
        image = BytesIO()
        page.save(image, 'PNG')
        self.png = image.getvalue()
        self.page_id = self.upload()
        self.synthetic = self.data / 'synthetic'
        generate(self.synthetic, pieces=4, variants=1)

    def upload(self):
        response = self.client.post(self.url + '/pages', files={'files': ('five-staves.png', self.png, 'image/png')})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['pages'][-1]['id']

    def map(self, crop, phrase, page=None, consent=True):
        ranges = [{'measure_id': b['id'], 'start': 0, 'end': 16} for b in self.bars[2*phrase:2*phrase+2]]
        response = self.client.post(self.url + '/mappings', json={'revision_id': self.revision,
                    'page_id': page or self.page_id, 'box': self.boxes[crop], 'ranges': ranges,
                    'verified': True, 'consent': consent})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['mapping']

    def select_family(self, split):
        # Deterministic aliases let the fixture exercise both fitting and held-out selection.
        family = next(str(i) for i in range(1000) if real_split('real:'+str(i)) == split)
        (self.data/'feedback'/'families.json').write_text(json.dumps({self.sid: family}))

    @unittest.skipUnless(find_spec('torch'), 'Training requires PyTorch')
    def test_five_two_bar_regions_appear_as_five_examples_in_an_actual_run(self):
        for i in range(5):
            self.map(i, i)
        self.select_family('train')
        api = '/api/admin/training'
        status = self.client.get(api).json()
        self.assertEqual(status['eligible_reviews'], 5)
        self.assertEqual(status['review_coverage'], {'regions': 5, 'bars': 10, 'scores': 1})
        with patch.object(training_admin, '_launch'), patch.object(training_admin, '_synthetic',
                          return_value=self.synthetic/'manifest.jsonl'), redirect_stdout(StringIO()):
            job = self.client.post(api+'/jobs', json={'epochs': 1}).json()
            training_admin.run_worker(self.data, job['id'])
        completed = self.client.get(api).json()['job']
        self.assertEqual(completed['status'], 'succeeded', completed['error'])
        counts = completed['counts']
        self.assertEqual((counts['region_reviews'], counts['verified_train'], counts['verified_val'], counts['verified_test']), (5,5,0,0))
        self.assertEqual(counts['conflicting_reviews'] + counts['unusable_reviews'] + counts['merged_reviews'], 0)
        manifest = training_admin._folder(self.data, job['id'])/'train-val.jsonl'
        real = [r for r in map(json.loads, manifest.read_text().splitlines()) if r['source']=='verified']
        self.assertEqual(len(real), 5)
        self.assertTrue(all(len(r['provenance'][0]['ranges']) == r['tokens'].count('|') == 2 for r in real))

    def test_overlap_consent_duplicates_conflicts_and_heldout_group(self):
        for i in range(5):
            self.map(i, i)
        self.select_family('test')
        second = self.upload()
        self.map(0, 0, second)  # Identical ink and identical labels give one image.
        self.map(1, 2, second)  # Conflicting melody excludes both reviews of this crop.
        self.map(3, 3, second, consent=False)
        self.assertEqual(self.client.get('/api/admin/training').json()['review_coverage'],
                         {'regions':7, 'bars':10, 'scores':1})
        counts = {}
        rows, _ = assemble(self.data, self.synthetic/'manifest.jsonl', reviewed_rows(self.data), review_counts=counts)
        self.assertEqual(counts, {'region_reviews':7,'merged_reviews':1,'conflicting_reviews':2,'unusable_reviews':0})
        real = [r for r in rows if r['source']=='verified']
        self.assertEqual(len(real), 4)
        self.assertEqual({r['split'] for r in real}, {'test'})
