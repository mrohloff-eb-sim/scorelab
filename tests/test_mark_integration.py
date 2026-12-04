"""Integration boundaries between melody, symbol review, correction and retraining."""

from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app import main, store
from app.mark_reviews import export_reviews
from scanner.scan_context import sounding_tokens


class MarkIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patch = patch.object(main, "DATA", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        store.initialize(self.root)
        self.client = TestClient(main.app)
        detail = self.client.post("/api/scores",json={"title":"Mark review","example":True}).json()
        self.url = "/api/scores/"+detail["id"]
        self.mid = detail["score"]["measures"][0]["id"]
        # A real source page and a real mapping also exercise consent withdrawal.
        stream = BytesIO()
        Image.new("L",(420,90),"white").save(stream,format="PNG")
        self.page = self.client.post(self.url+"/pages",files={"files":("staff.png",stream.getvalue(),"image/png")}).json()["pages"][0]

    def test_scanner_uses_marks_without_melody_dependencies(self):
        from scanner.mark_samples import staff_scene
        stream = BytesIO()
        image, truth = staff_scene(1242,heldout=True)
        image.save(stream,format="PNG")
        src = self.client.post(self.url+"/pages",files={"files":("example.png",stream.getvalue(),"image/png")}).json()["pages"][-1]
        with patch.object(main,"model_path",return_value=self.root/"no-melody.pt"):
            result = self.client.post(self.url+"/recognize",json={"page_id":src["id"],"box":[0,0,*image.size]}).json()
        self.assertTrue(set(m["kind"] for m in result["marks"]) & {m["kind"] for m in truth})
        self.assertEqual(result["tokens"],[])
        self.assertTrue(any("Mark suggestions only" in w for w in result["warnings"]))

    def test_reviewed_marks_snapshot_withdrawal_and_duplicate_conflicts(self):
        label={"kind":"chord","value":"H","box":[0.1,0.1,0.2,0.25]}
        body={"revision_id":1,"page_id":self.page["id"],"box":[0,0,410,80],"ranges":[
              {"measure_id":self.mid,"start":0,"end":4}],"verified":True,"consent":True,"mark_labels":[label]}
        saved=self.client.post(self.url+"/mappings",json=body)
        self.assertEqual(saved.status_code,201,saved.text)
        mapping=saved.json()["mapping"]
        self.assertEqual(mapping["mark_labels"][0]["value"],"B")
        self.assertEqual(self.client.get("/api/admin/staff-marks").json()["reviewed_labels"],1)
        manifest,count=export_reviews(self.root,self.root/"one")
        self.assertEqual(count,1)
        self.assertIn('"value": "B"',manifest.read_text())
        body.update(consent=False,version=mapping["version"])
        saved=self.client.put(self.url+"/mappings/"+mapping["id"],json=body)
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(export_reviews(self.root,self.root/"next")[1],0)

    def test_bass_conversion_keeps_accidentals_and_durations(self):
        self.assertEqual(sounding_tokens(["E4:q","C#4:e","A5:h","R:e","|"],"bass"),
                         ["G2:q","E#2:e","C4:h","R:e","|"])

        self.assertEqual(sounding_tokens(["E4:q"],"alto"),["F3:q"])
        self.assertEqual(sounding_tokens(["E4:q"],"tenor"),["D3:q"])

    def test_only_staff_headers_suppress_spurious_melody_events(self):
        from scanner.scan_context import exclude_header_ink
        boxes = [{"kind":kind,"box":[x-.02,0,x+.02,.25],"x":x,"confidence":.95} for kind,x in
                 [("meter",.13),("chord",.31),("fermata",.89)]]
        original=["G4:h","D4:q","E5:q"]
        self.assertEqual(exclude_header_ink(original,[.13,.31,.89],boxes), (["D4:q","E5:q"],[.31,.89]))

    def test_only_fermata_inside_mapped_snippet_affects_melody_review(self):
        from app.mapping_ranges import describe_ranges
        score={"beats":4,"beat_type":4,"fifths":0,"measures":[
            {"id":"m","tokens":["D4:q","E4:q"],"fermatas":[{"index":1,"hold":2}]}]}
        outside=describe_ranges(score,[{"measure_id":"m","start":0,"end":4}])
        inside=describe_ranges(score,[{"measure_id":"m","start":4,"end":8}])
        self.assertTrue(outside["training_eligible"])
        self.assertFalse(inside["training_eligible"])
        self.assertEqual(inside["annotations"]["bar_markings"]["m"]["fermatas"],[{"index":1,"hold":2}])
