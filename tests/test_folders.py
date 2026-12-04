"""Exercise filing across score edits, transposition, restarts and older databases."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, store


class FolderTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        data = patch.object(main, "DATA", self.root)
        data.start()
        self.addCleanup(data.stop)
        store.initialize(self.root)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def test_move_preserves_revision_and_editions_can_move_independently(self):
        folder = self.client.post("/api/folders", json={"name":"Rehearsal"}).json()
        score = self.client.post("/api/scores", json={"title":"Trio", "folder_id":folder["id"]}).json()
        path = "/api/scores/" + score["id"]
        self.assertEqual(score["folder_id"], folder["id"])
        edition = self.client.post(path + "/transpose", json={"semitones":2, "steps":1}).json()
        self.assertEqual(edition["folder_id"], folder["id"])
        moved = self.client.put(path + "/folder", json={"folder_id":None})
        self.assertEqual(moved.status_code, 200, moved.text)
        saved = self.client.get(path).json()
        self.assertEqual(saved["revision"], 1)
        self.assertEqual(saved["score"], score["score"])
        self.assertIsNone(saved["folder_id"])
        self.assertEqual(self.client.patch("/api/folders/" + folder["id"], json={"name":"Tour"}).json()["name"], "Tour")
        # A new application instance sees both folder names and their memberships.
        store.initialize(self.root)
        self.assertEqual(self.client.get("/api/folders").json(), [{"id":folder["id"], "name":"Tour"}])
        self.assertEqual(self.client.get("/api/scores/" + edition["id"]).json()["folder_id"],folder["id"])

    def test_folder_names_and_missing_destinations(self):
        folder = self.client.post("/api/folders", json={"name":"  Straße  "}).json()
        self.assertEqual(folder["name"], "Straße")
        self.assertEqual(self.client.post("/api/folders",json={"name":"STRASSE"}).status_code,409)
        self.assertEqual(self.client.post("/api/folders",json={"name":"  "}).status_code,422)
        self.assertEqual(self.client.post("/api/folders",json={"name":"two\nlines"}).status_code,422)
        second = self.client.post("/api/folders", json={"name":"Été"}).json()
        self.assertEqual(self.client.patch("/api/folders/" + second["id"], json={"name":"Straße"}).status_code,409)
        self.assertEqual(self.client.patch("/api/folders/missing", json={"name":"Other"}).status_code,404)
        # A missing destination rolls the entire create transaction back.
        self.assertEqual(self.client.post("/api/scores", json={"folder_id":"missing"}).status_code,404)
        self.assertEqual(self.client.get("/api/scores").json(),[])
        score = self.client.post("/api/scores", json={"folder_id":folder["id"]}).json()
        path = "/api/scores/" + score["id"]
        self.assertEqual(self.client.put(path + "/folder", json={"folder_id":"missing"}).status_code,404)
        self.assertEqual(self.client.put(path + "/folder", json={}).status_code,422)
        self.assertEqual(self.client.get(path).json()["folder_id"],folder["id"])
        self.assertEqual(self.client.delete(path).status_code,204)
        with store.connect(self.root) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM score_folders").fetchone()[0],0)

    def test_old_scores_are_unfiled_and_artist_follows_latest_revision(self):
        score = self.client.post("/api/scores", json={"title":"Study"}).json()
        path = "/api/scores/" + score["id"]
        with store.connect(self.root,write=True) as db:
            db.execute("DROP TABLE score_folders")
            db.execute("DROP TABLE folders")
        store.initialize(self.root)
        self.assertEqual(self.client.get("/api/scores").json(),[
            {"id":score["id"], "title":"Study", "artist":"", "folder_id":None}])
        score["score"]["artist"] = "Duo Été"
        changed = self.client.put(path, json={"revision":1,"score":score["score"]})
        self.assertEqual(changed.status_code,200,changed.text)
        self.assertEqual(self.client.get("/api/scores").json()[0]["artist"],"Duo Été")
