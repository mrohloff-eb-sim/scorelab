"""Integration checks with a real SQLite database, PNG upload and HTTP client."""
from io import BytesIO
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
