"""Compatibility checks for the model status and the score editor's chord input."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main


class ModelStatusTests(unittest.TestCase):
    def test_hash_streams_full_checkpoint(self):
        # Exceed a chunk so hashing only the first or the last read would be caught.
        payload = b"ScoreLab header" + bytes(range(256)) * 5531 + b"trailing weights"
        with tempfile.TemporaryDirectory() as folder:
            checkpoint = Path(folder) / "model.pt"
            checkpoint.write_bytes(payload)
            with patch.object(main, "model_path", return_value=checkpoint), patch.object(main, "find_spec", return_value=True):
                status = TestClient(main.app).get("/api/status")
            self.assertEqual(status.status_code, 200)
            info = status.json()
            self.assertTrue(info["model_ready"])
            self.assertEqual(info["model_version"], hashlib.sha256(payload).hexdigest()[:12])
            self.assertIsInstance(info["mark_model_ready"], bool)

    def test_chord_input_uses_the_exporters_grammar(self):
        # The field used by the dialog should give the same result before and after reload.
        client = TestClient(main.app)
        self.assertEqual(client.post("/api/chords/normalize", json={"symbol": "Hø7/F♯"}).json(), {"symbol": "Bm7b5/F#"})
        self.assertEqual(client.post("/api/chords/normalize", json={"symbol": "not a chord"}).status_code, 422)
