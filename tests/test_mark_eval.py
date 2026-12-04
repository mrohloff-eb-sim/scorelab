"""Measure known boxes without counting unreviewed ink as false positives."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from scanner.mark_evaluation import evaluate_reviews


class HeldOutMarkTests(unittest.TestCase):
    def test_one_prediction_recovers_one_box_and_training_pixels_stay_unread(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.new("L", (128, 50), 255).save(root / "test.png")
            box = dict(kind="chord", value="C", box=[.1, .1, .2, .2])
            row = {**box, "split": "test", "image": "test.png"}
            rows = [row, {**row, "box": [.1, .1, .22, .21]}, {**row, "image": "unopened.png", "split": "train"}]
            manifest = root / "labels.jsonl"
            manifest.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
            with patch("scanner.mark_evaluation.read_marks", return_value=[box]) as infer:
                result = evaluate_reviews(None, manifest)
            self.assertEqual(infer.call_count, 1)
            self.assertEqual(result["test"], {"matched": 1, "expected": 2, "recall": .5})
            self.assertIsNone(result["val"]["recall"])
