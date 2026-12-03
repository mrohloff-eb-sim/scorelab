"""Regression checks for the promised sample and the research data split."""
from pathlib import Path
import json
import tempfile
import unittest

from PIL import Image

from scanner.dataset import read_manifest, required_ctc_steps
from scanner.generate import generate
from scanner.layout import detect_staffs


ROOT = Path(__file__).resolve().parents[1]


class ScannerTests(unittest.TestCase):
    def test_repeated_labels_need_separation(self):
        self.assertEqual(required_ctc_steps([3, 3, 1, 2, 2]), 7)

    def test_generator_splits_whole_melodies(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            generate(path, pieces=8, seed=7, variants=2)
            records = read_manifest(path / "manifest.jsonl")
            self.assertEqual(len(records), 16)
            self.assertEqual({row.split for row in records}, {"train", "val", "test"})
            signatures = {}
            for row in records:
                self.assertEqual(row.tokens[-1], "|")
                self.assertEqual(signatures.setdefault(row.group, (row.tokens, row.split)), (row.tokens, row.split))

    def test_released_checkpoint_on_source_region(self):
        try:
            import torch
        except ImportError:
            self.skipTest("Install requirements-ml.txt to test inference.")
        from scanner.infer import predict
        with Image.open(ROOT / "examples" / "staff.png") as image:
            boxes = detect_staffs(image)
            self.assertEqual(len(boxes), 1)
            torch.set_num_threads(2)
            prediction = predict(image.crop(tuple(boxes[0])), ROOT / "models" / "synthetic-baseline.pt")
        self.assertEqual(prediction, ["G4:q", "D4:q", "D4:e", "F5:q", "E4:e", "|"])

    def test_synthetic_snippets_share_ink_and_reassemble_one_logical_bar(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            generate(path, pieces=5, variants=1, snippets=True)
            rows = [json.loads(line) for line in (path / "manifest.jsonl").read_text().splitlines()]
            self.assertEqual(len(read_manifest(path / "manifest.jsonl")), 15)
            for page, first, second in zip(rows[::3], rows[1::3], rows[2::3]):
                # The shared margin changes the visible context, never the supervised notes.
                self.assertGreater(first["box"][2], second["box"][0])
                self.assertEqual(first["tokens"] + second["tokens"], page["tokens"])
                self.assertNotIn("|", first["tokens"])
                self.assertEqual(first["ranges"][-1]["measure_id"], second["ranges"][0]["measure_id"])
                self.assertEqual(first["ranges"][-1]["end"], second["ranges"][0]["start"])
                self.assertEqual((first["split"], first["group"]), (second["split"], second["group"]))
                with Image.open(path / page["image"]) as source, Image.open(path / second["image"]) as excerpt:
                    self.assertEqual(source.crop(tuple(second["box"])).tobytes(), excerpt.tobytes())
