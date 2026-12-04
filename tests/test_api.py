"""Integration checks with a real SQLite database, PNG upload and HTTP client."""
from io import BytesIO
from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import main
from research.feedback import reviewed_rows


def staff_image():
    image = Image.new("RGB", (380, 100), "white")
    pen = ImageDraw.Draw(image)
    for y in range(28, 69, 10):
        pen.line((12, y, 366, y), fill="black", width=1)
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(main, "DATA", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.context = TestClient(main.app)
        self.client = self.context.__enter__()
        self.addCleanup(self.context.__exit__, None, None, None)
        response = self.client.post("/api/scores", json={"title": "Quartet sketch", "example": True})
        self.assertEqual(response.status_code, 201, response.text)
        self.score = response.json()
        self.url = "/api/scores/" + self.score["id"]

    def upload(self):
        response = self.client.post(self.url + "/pages", files=[
            ("files", ("page.png", staff_image(), "image/png"))])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["pages"][-1]

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to scan.")
    def test_recognize_batches_an_overlong_prediction_in_the_saved_meter(self):
        page = self.upload()
        doc = self.score["score"]
        doc.update(beats=3, beat_type=4, measures=[{"id":"one","tokens":[]}])
        self.save_doc(doc, 1)
        expected = ["A4:q"] * 8 + ["|"]
        baseline = Path(__file__).resolve().parents[1] / "models" / "synthetic-baseline.pt"
        with patch.object(main, "model_path", return_value=baseline), patch(
                "scanner.infer.read_symbols", return_value=expected):
            res = self.client.post(self.url+"/recognize", json={"page_id":page["id"], "box":[0,0,380,100]})
        self.assertEqual(res.status_code, 200, res.text)
        scan = res.json()
        self.assertEqual(scan["bar_ticks"], 12)
        self.assertEqual(scan["observed_tokens"], expected)
        self.assertEqual([len(b["tokens"]) for b in scan["bars"]], [3,3,2])
        self.assertEqual([b["barline"] for b in scan["bars"]], [False,False,True])
        self.assertEqual(scan["tokens"], ["A4:q"]*3+["|"]+["A4:q"]*3+["|","A4:q","A4:q","|"])

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to scan.")
    def test_wide_staff_reaches_the_real_checkpoint_through_the_upload_api(self):
        from app.voices import bar_duration
        root = Path(__file__).resolve().parents[1]
        with Image.open(root/"examples/staff.png") as staff:
            page = Image.new("L", (44*staff.width,staff.height), 255)
            for i in range(44):
                page.paste(staff, (i*staff.width,0))
        png = BytesIO()
        page.save(png, format="PNG")
        res = self.client.post(self.url+"/pages", files={"files":("wide.png",png.getvalue(),"image/png")})
        self.assertEqual(res.status_code, 200, res.text)
        src = res.json()["pages"][-1]
        self.assertGreater(round(64*src["width"]/src["height"]), 4096)
        with patch.object(main, "model_path", return_value=root/"models/synthetic-baseline.pt"):
            res = self.client.post(self.url+"/recognize", json={"page_id":src["id"], "box":[0,0,src["width"],src["height"]]})
        self.assertEqual(res.status_code, 200, res.text)
        result = res.json()
        durations = [bar_duration(b) for b in result["bars"]]
        self.assertGreater(len(durations), 12)
        self.assertTrue(all(0 < n <= result["bar_ticks"] for n in durations))
        self.assertTrue(all(n == result["bar_ticks"] for n in durations[1:-1]))

    def test_conflict_import_and_transposition(self):
        data = self.score["score"]
        data["title"] = "Natural light"
        data["measures"][0]["tokens"][0] = "F4:q"
        updated = self.client.put(self.url, json={"revision": 1, "score": data})
        self.assertEqual(updated.json()["revision"], 2, updated.text)
        stale = self.client.put(self.url, json={"revision": 1, "score": data})
        self.assertEqual(stale.status_code, 409)
        edition = self.client.post(self.url + "/transpose", json={"steps": 1, "semitones": 2})
        self.assertEqual(edition.status_code, 201, edition.text)
        self.assertEqual(edition.json()["parent_id"], self.score["id"])
        self.assertEqual(edition.json()["score"]["measures"][0]["tokens"][0], "G4:q")
        self.assertEqual(self.client.get(self.url).json()["revision"], 2)
        xml = self.client.get(self.url + "/xml")
        imported = self.client.post(self.url + "/import", files={"file": ("score.musicxml", xml.content)},
                                    data={"revision": "2"})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["score"]["measures"][0]["tokens"][0], "F4:q")

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to scan.")
    def test_follow_empty_voice_fits_later_meters_without_using_the_upper_clef(self):
        page, doc = self.upload(), self.score["score"]
        doc["measures"] = [{"id":"a","tokens":["C4:w"]}, {"id":"v2","voice":2,"startWith":"a","clef":"bass","tokens":[]},
                           {"id":"b","tokens":["D4:h."],"meter":{"beats":3,"beat_type":4}},
                           {"id":"c","tokens":[]}, {"id":"v2c","voice":2,"startWith":"c","clef":"tenor","tokens":[]}]
        self.save_doc(doc, 1)
        body = {"page_id":page["id"], "box":[0,0,380,100], "measure_ids":["v2"], "follow_voice":True}
        events = ["E4:q"]*4 + ["|"] + ["E4:q"]*3 + ["|"]
        # A later clef change matters only if the decoded scan actually reaches it.
        with patch("scanner.infer.read_symbols", side_effect=[events, events + ["E4:h", "|"]]):
            result = self.client.post(self.url+"/recognize", json=body)
            self.assertEqual(result.status_code, 200, result.text)
            scan = result.json()
            self.assertEqual([m["beats"] for m in scan["meters"]], [4,3])
            self.assertEqual([b["tokens"] for b in scan["bars"]], [["G2:q"]*4,["G2:q"]*3])
            across = self.client.post(self.url+"/recognize", json=body).json()
            self.assertEqual(across["tokens"], [])
            self.assertTrue(any("clef change" in message for message in across["warnings"]))

    def test_page_crop_verification_reorder_and_replace(self):
        first, second = self.upload(), self.upload()
        self.assertEqual(self.client.get(first["url"]).headers["content-type"], "image/png")
        reordered = self.client.put(self.url + "/pages/order", json={"ids": [second["id"], first["id"]]})
        self.assertEqual(reordered.json()["pages"][0]["id"], second["id"])
        bad = self.client.put(self.url + "/pages/order", json={"ids": [first["id"]]})
        self.assertEqual(bad.status_code, 409)
        body = {"page_id": first["id"], "box": [0, 0, 380, 100], "revision": 1,
                "measure_ids": [self.score["score"]["measures"][0]["id"]], "consent": False}
        self.assertFalse(self.client.post(self.url + "/verify", json=body).json()["saved"])
        body["consent"] = True
        verified = self.client.post(self.url + "/verify", json=body)
        self.assertTrue(verified.json()["saved"], verified.text)
        self.assertIn(body["measure_ids"][0], self.client.get(self.url).json()["anchors"])
        self.assertFalse(self.client.post(self.url + "/verify", json=body).json()["saved"])
        body["box"] = [-1, 0, 380, 100]
        self.assertEqual(self.client.post(self.url + "/verify", json=body).status_code, 422)
        response = self.client.post(self.url + f'/pages/{first["id"]}/replace',
                                    files={"file": ("clearer.png", staff_image(), "image/png")})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(response.json()["pages"][-1]["id"], first["id"])
        self.assertEqual(reviewed_rows(self.root), [])

    def confirm(self, page, mids, revision, consent=True):
        response = self.client.post(self.url + "/verify", json={
            "page_id": page["id"], "box": [0, 0, 380, 100], "measure_ids": mids,
            "revision": revision, "consent": consent,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_bass_clef_save_export_and_scan_capability(self):
        page = self.upload()
        doc = self.score["score"]
        doc["clef"] = "bass"
        saved = self.save_doc(doc, self.score["revision"])
        self.assertEqual(saved["score"]["clef"], "bass")
        exported = self.client.get(self.url + "/xml")
        self.assertIn("<sign>F</sign>", exported.text)
        response = self.client.post(self.url + "/recognize", json={"page_id": page["id"], "box": [0, 0, 380, 100]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("marks", response.json())
        self.assertTrue(any("Bass pitches" in text or "Mark suggestions only" in text
                            for text in response.json()["warnings"]))

    def save_doc(self, doc, revision):
        response = self.client.put(self.url, json={"revision": revision, "score": doc})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_annotated_source_chords_invalidate_overlapping_training_ranges(self):
        doc = self.score["score"]
        page = self.upload()
        mids = [b["id"] for b in doc["measures"]]
        self.assertTrue(self.confirm(page, mids[:2], 1)["saved"])
        # A title change and a chord on a different measure preserve this transcription.
        doc["title"] = "Annotated melody"
        doc["measures"][2]["chords"] = [{"at": 0, "symbol": "F/A"}]
        edited = self.save_doc(doc, 1)
        self.assertEqual(set(edited["anchors"]), set(mids[:2]))
        self.assertEqual(len(reviewed_rows(self.root)), 1)
        doc["measures"][1]["chords"] = [{"at": 0, "symbol": "Bb7"}]
        edited = self.save_doc(doc, 2)
        self.assertEqual(set(edited["anchors"]), {mids[0]})
        self.assertEqual(reviewed_rows(self.root), [])
        result = self.confirm(page, [mids[1]], 3)
        self.assertTrue(result["did_verify"])
        self.assertFalse(result["training_eligible"])
        self.assertFalse(result["saved"])
        self.assertIn(mids[1], self.client.get(self.url).json()["anchors"])
        self.assertEqual(reviewed_rows(self.root), [])

    def test_spans_invalidate_both_ends_and_intermediate_measures(self):
        doc = self.score["score"]
        mids = [b["id"] for b in doc["measures"]]
        page = self.upload()
        # The adjacent end/start notes now have the same pitch for the cross-bar tie.
        doc["measures"][0]["tokens"][-1] = "D4:q"
        edited = self.save_doc(doc, 1)
        self.confirm(page, mids, edited["revision"])
        doc["spans"] = [{"kind": "tie", "start": {"measureId": mids[0], "index": 3},
                          "end": {"measureId": mids[1], "index": 0}}]
        edited = self.save_doc(doc, 2)
        self.assertEqual(set(edited["anchors"]), set(mids[2:]))
        self.assertFalse(self.confirm(page, mids[:2], 3)["training_eligible"])
        doc["spans"].append({"kind": "slur", "start": {"measureId": mids[0], "index": 0},
                             "end": {"measureId": mids[2], "index": 0}})
        edited = self.save_doc(doc, 3)
        self.assertEqual(set(edited["anchors"]), {mids[3]})
        # Verify the intermediate bar, then alter the distant endpoint of its overpassing arc.
        self.assertFalse(self.confirm(page, [mids[1]], 4)["saved"])
        doc["spans"][-1]["end"]["index"] = 1
        edited = self.save_doc(doc, 4)
        self.assertEqual(set(edited["anchors"]), {mids[3]})
        self.assertEqual(reviewed_rows(self.root), [])

    def test_local_reverification_withdraws_prior_contribution_and_keeps_anchor(self):
        doc = self.score["score"]
        mids = [b["id"] for b in doc["measures"]]
        page = self.upload()
        self.assertTrue(self.confirm(page, mids[:2], 1)["saved"])
        self.assertTrue(self.confirm(page, [mids[3]], 1)["saved"])
        result = self.confirm(page, [mids[1]], 1, consent=False)
        self.assertTrue(result["did_verify"])
        self.assertFalse(result["saved"])
        self.assertEqual(set(result["anchors"]), {mids[0], mids[1], mids[3]})
        rows = reviewed_rows(self.root)
        self.assertEqual(len(rows), 1)
        self.assertIn(mids[3], rows[0]["measures"])

    def test_compressed_xml_and_revision_guard(self):
        source = self.client.get(self.url + "/xml").content
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="part.xml"/></rootfiles></container>')
            archive.writestr("part.xml", source)
        file = {"file": ("sample.mxl", stream.getvalue(), "application/zip")}
        imported = self.client.post(self.url + "/import", files=file, data={"revision": "1"})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["score"]["title"], self.score["title"])
        stale = self.client.post(self.url + "/import", files=file, data={"revision": "123"})
        self.assertEqual(stale.status_code, 409)

    def test_batch_is_atomic(self):
        response = self.client.post(self.url + "/pages", files=[
            ("files", ("staff.png", staff_image(), "image/png")),
            ("files", ("bad.png", b"unreadable", "image/png"))])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(self.url).json()["pages"], [])

    def test_pdf_pages(self):
        stream = BytesIO()
        images = [Image.new("RGB", (160, 240), color) for color in ("white", "ivory")]
        images[0].save(stream, format="PDF", save_all=True, append_images=images[1:])
        res = self.client.post(self.url + "/pages", files={"files": ("scan.pdf", stream.getvalue(), "application/pdf")})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(len(res.json()["pages"]), 2)
