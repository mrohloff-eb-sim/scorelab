"""Deleting from the library preserves other scores and withdraws reviewed labels."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from app import main, store
from research.feedback import reviewed_rows


class DeleteScoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = patch.object(main, "DATA", self.root)
        data.start()
        self.addCleanup(data.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def new(self, title):
        response = self.client.post("/api/scores", json={"title": title, "example": True})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_removes_score_scans_and_labels_but_preserves_editions(self):
        score = self.new("Study")
        url = "/api/scores/" + score["id"]
        edition = self.client.post(url + "/transpose", json={"steps": 1, "semitones": 2}).json()
        edition_url = "/api/scores/" + edition["id"]
        # Two uploads give this score one private original and one that we also reference
        # from a second score. The image bytes happen to match, but original IDs differ.
        image_buffer = BytesIO()
        Image.new("RGB", (380, 100), "white").save(image_buffer, "PNG")
        files = [("files", (name, image_buffer.getvalue(), "image/png"))
                 for name in ("shared.png", "private.png")]
        pages = self.client.post(url + "/pages", files=files).json()["pages"]
        bar_id = score["score"]["measures"][0]["id"]
        confirm = self.client.post(url + "/verify", json={
            "page_id": pages[0]["id"], "box": [0, 0, 380, 100], "revision": 1,
            "measure_ids": [bar_id], "consent": True,
        })
        self.assertTrue(confirm.json()["saved"], confirm.text)
        # A partial-range review has its own mapping and feedback row.
        mapped = self.client.post(url + "/mappings", json={
            "page_id": pages[0]["id"], "box": [0, 0, 190, 100], "revision_id": 1,
            "ranges": [{"measure_id": bar_id, "start": 0, "end": 8}],
            "verified": True, "consent": True,
        })
        mapped.raise_for_status()
        self.assertEqual(len(reviewed_rows(self.root)), 2)
        with store.connect(self.root, write=True) as db:
            db.execute("""INSERT INTO pages
                          SELECT 'shared',?,0,name,original_id,png,width,height,regions
                          FROM pages WHERE id=?""", (edition["id"], pages[0]["id"]))

        # A stale tab cannot delete a newer revision or withdraw its training rows.
        document = score["score"]
        document["title"] = "Study, revised"
        self.client.put(url, json={"revision": 1, "score": document}).raise_for_status()
        self.assertEqual(self.client.delete(url + "?revision=1").status_code, 409)
        self.assertEqual(len(reviewed_rows(self.root)), 2)
        self.assertEqual(self.client.delete(url + "?revision=2").status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(self.client.get(pages[0]["url"]).status_code, 404)
        self.assertEqual(reviewed_rows(self.root), [])
        surviving = self.client.get(edition_url).json()
        self.assertEqual(surviving["score"], edition["score"])
        self.assertEqual((surviving["parent_id"], surviving["parent_revision"]), (score["id"], 1))
        self.assertEqual(self.client.get(surviving["pages"][0]["url"]).status_code, 200)
        with store.connect(self.root) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT name FROM originals")], ["shared.png"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM revisions WHERE score_id=?",
                                        (score["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_last_score_stays_deleted_across_restarts(self):
        first = self.client.post("/api/library/starter").json()
        self.assertEqual(first["id"], self.client.post("/api/library/starter").json()["id"])
        self.assertEqual(self.client.delete("/api/scores/" + first["id"]).status_code, 204)
        store.initialize(self.root)
        self.assertEqual(self.client.get("/api/scores").json(), [])
        self.assertIsNone(self.client.post("/api/library/starter").json())
        # The user can intentionally begin a new score from the empty state.
        new = self.new("New study")
        self.assertEqual(self.client.post("/api/library/starter").json()["id"], new["id"])
