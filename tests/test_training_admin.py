"""Regression coverage for manual creation, warm retraining and atomic activation."""
from contextlib import closing, redirect_stdout
from importlib.util import find_spec
from io import StringIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app import training_admin as admin
from research.feedback import record_example, record_mapping, reviewed_rows
from scanner.generate import generate


class TrainingAdminTests(unittest.TestCase):
    def setUp(self):
        # Exclude the bundled model here so the initial button action really is creation.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.local = self.data / "models" / "active.pt"
        self.bundled = self.data / "absent-baseline.pt"
        app = FastAPI()
        app.include_router(admin.training_router(lambda: self.data,
                           lambda: self.local if self.local.exists() else self.bundled,
                           lambda: self.local, lambda: self.bundled))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.api = "/api/admin/training"

    def test_old_zero_validation_does_not_invent_a_test_measurement(self):
        folder = self.data / "candidates"
        folder.mkdir()
        with closing(sqlite3.connect(folder/"admin-jobs.sqlite3")) as db, db:
            db.execute("""CREATE TABLE jobs (id TEXT PRIMARY KEY, created_at TEXT, mode TEXT,
                status TEXT, stage TEXT, epochs INTEGER, epoch INTEGER, validation TEXT,
                counts TEXT, error TEXT, checkpoint_hash TEXT)""")
            db.execute("INSERT INTO jobs(id,status,validation) VALUES (?, ?, ?)",
                       ("legacy", "succeeded", json.dumps({"symbol_error_rate": 0.0})))
        old = self.client.get(self.api).json()["candidates"][0]
        self.assertEqual(old["validation"]["symbol_error_rate"], 0)
        self.assertIsNone(old["test"])
        self.assertIsNone(old["seed"])

    def test_one_job_at_a_time_and_recovery(self):
        with patch.object(admin, "find_spec", return_value=True), patch.object(admin, "_launch"):
            self.assertEqual(self.client.post(self.api + "/jobs", json={"epochs": 0}).status_code, 422)
            first = self.client.post(self.api + "/jobs", json={"epochs": 1})
            self.assertEqual(first.status_code, 202)
            self.assertEqual(self.client.post(self.api + "/jobs", json={"epochs": 1}).status_code, 409)
            # Simulate a process killed mid-run, leaving a record but no OS-held writer lock.
            with admin._database(self.data) as db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (first.json()["id"],))
            self.assertEqual(self.client.get(self.api).json()["job"]["status"], "failed")
            self.assertEqual(self.client.post(self.api + "/jobs", json={}).status_code, 202)

    def test_model_dependency_message(self):
        with patch.object(admin, "find_spec", return_value=None):
            self.assertFalse(self.client.get(self.api).json()["ml_available"])
            self.assertEqual(self.client.post(self.api + "/jobs", json={}).status_code, 503)

    def test_fixed_crops_are_reused_across_training_seeds(self):
        shared = self.data / "pretraining" / "fixed-crops.jsonl"
        shared.parent.mkdir()
        shared.write_text("shared fixture")
        job = admin._folder(self.data, "fixture")
        job.mkdir(parents=True)
        with patch("scanner.generate.generate") as generate_base:
            for seed in (17, 81):
                self.assertEqual(admin._synthetic(self.data, job, seed), shared)
            legacy = job / "synthetic" / "manifest.jsonl"
            legacy.parent.mkdir()
            legacy.write_text("earlier job's fixture")
            self.assertEqual(admin._synthetic(self.data, job, 17), legacy)
            generate_base.assert_not_called()

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to train")
    def test_real_creation_warm_start_and_activation(self):
        import torch
        synthetic = self.data / "synthetic"
        generate(synthetic, pieces=4, variants=1, snippets=True)
        # A separate, reproducible score plays the role of one reviewed upload for both formats.
        fixture = self.data / "review-fixture"
        generate(fixture, pieces=3, seed=93, variants=1, snippets=True)
        page, excerpt = [json.loads(line) for line in (fixture / "manifest.jsonl").read_text().splitlines()[:2]]
        with Image.open(fixture / page["image"]) as image:
            record_example(self.data, image=image, page_id="page", score_id="score-b", revision=1,
                           box=[0, 0, image.width, image.height], tokens=page["tokens"], consent=True,
                           measure_ids=[str(i) for i in range(page["tokens"].count("|"))])
            with closing(sqlite3.connect(self.data / "scores.sqlite3")) as db, db:
                db.row_factory = sqlite3.Row
                record_mapping(self.data, connection=db, mapping_id="first-fragment", page_id="page",
                               score_id="score-b", revision=1, image=image, box=excerpt["box"],
                               description={**excerpt, "annotations": {}, "training_eligible": True})
        self.assertEqual(self.client.get(self.api).json()["eligible_reviews"], 2)
        self.assertEqual(len(reviewed_rows(self.data)), 2)
        with patch.object(admin, "_launch"), patch.object(admin, "_synthetic",
                         return_value=synthetic / "manifest.jsonl"), redirect_stdout(StringIO()):
            first = self.client.post(self.api + "/jobs", json={"epochs": 1, "seed": 0}).json()
            self.assertEqual(first["mode"], "create")
            admin.run_worker(self.data, first["id"])
            status = self.client.get(self.api).json()
            self.assertEqual(status["job"]["status"], "succeeded", status["job"]["error"])
            self.assertGreater(status["job"]["counts"]["test"], 0)
            self.assertEqual(status["job"]["seed"], 0)
            self.assertEqual(status["job"]["selected_epoch"], 1)
            self.assertEqual(status["job"]["test"]["staves"], status["job"]["counts"]["test"])
            self.assertGreater(status["job"]["test"]["token_edits"], 0)
            self.assertEqual(status["job"]["validation"], status["job"]["latest_validation"])
            held = {r["group"] for r in map(json.loads, (admin._folder(self.data, first["id"]) /
                    "held-out.jsonl").read_text().splitlines())}
            self.assertEqual(status["job"]["counts"]["verified_train"], 2)
            manifest = admin._folder(self.data, first["id"]) / "train-val.jsonl"
            samples = [json.loads(line) for line in manifest.read_text().splitlines()]
            self.assertTrue(held.isdisjoint(r["group"] for r in samples))
            fragment = next(sample for sample in samples if sample.get("provenance") and
                            sample["provenance"][0].get("mapping_id") == "first-fragment")
            self.assertEqual(fragment["provenance"][0]["ranges"], excerpt["ranges"])
            self.assertEqual(fragment["tokens"], excerpt["tokens"])
            self.assertEqual(status["model"]["source"], "none")
            # Activation changes what scans will read only after the user acts.
            activated = self.client.post(f"{self.api}/candidates/{first['id']}/activate")
            self.assertEqual(activated.status_code, 200)
            self.assertTrue(activated.json()["candidates"][0]["active"])
            previous_hash = admin._hash(self.local)
            second = self.client.post(self.api + "/jobs", json={"epochs": 1}).json()
            self.assertEqual(second["mode"], "retrain")
            admin.run_worker(self.data, second["id"])
            status = self.client.get(self.api).json()
            self.assertEqual(status["job"]["status"], "succeeded", status["job"]["error"])
            candidate = admin._folder(self.data, second["id"]) / "candidate.pt"
            saved = torch.load(candidate, weights_only=True, map_location="cpu")
            self.assertEqual(saved["parent_sha256"], previous_hash)
            self.assertEqual(admin._hash(self.local), previous_hash)
            # Changed bytes cannot replace even a perfectly usable existing model.
            with candidate.open("ab") as stream:
                stream.write(b"altered")
            rejected = self.client.post(f"{self.api}/candidates/{second['id']}/activate")
            self.assertEqual(rejected.status_code, 409)
            self.assertEqual(admin._hash(self.local), previous_hash)


if __name__ == "__main__":
    unittest.main()
