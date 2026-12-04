"""Regression checks for the promised sample and the research data split."""
from pathlib import Path
from importlib.util import find_spec
import json
import tempfile
import unittest

from PIL import Image

from scanner.dataset import StaffExample, TOKEN_ID, VOCAB, read_manifest, required_ctc_steps
from scanner.generate import _written_accidentals, generate
from scanner.layout import detect_staffs


ROOT = Path(__file__).resolve().parents[1]


class ScannerTests(unittest.TestCase):
    def test_return_to_natural_is_visible_and_resets_at_the_barline(self):
        events = ["Bb4:e", "R:e", "B4:q", "B4:q", "F#4:e", "|", "F4:e"]
        self.assertEqual(list(_written_accidentals(events)), ["b", "", "natural", "", "#", "", ""])

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to test inference.")
    def test_windows_own_each_frame_and_collapse_ctc_across_the_seam(self):
        import numpy as np
        import torch
        from scanner.infer import read_symbols

        class StripeReader(torch.nn.Module):
            align_staff = False

            def __init__(self):
                super().__init__()
                self.weight = torch.nn.Parameter(torch.zeros(1))
                self.widths = []

            def forward(self, image, widths):
                width = int(widths[0])
                self.widths.append(width)
                ids = (255 * image[0, 0, 32, :width//4*4:4]).round().long()
                return torch.nn.functional.one_hot(ids, len(VOCAB))[:, None, :]

        row = np.full(5203, 255, dtype=np.uint8)
        row[1000:1048] -= TOKEN_ID["C4:q"]  # One symbol spans the first seam.
        row[2036:2048] -= TOKEN_ID["D4:e"]
        row[2052:2064] -= TOKEN_ID["D4:e"]  # Blank border frame separates equal notes.
        row[5172:5188] -= TOKEN_ID["|"]
        reader = StripeReader()
        prediction = read_symbols(Image.fromarray(np.tile(row, (64, 1))), reader)
        self.assertEqual(prediction, ["C4:q", "D4:e", "D4:e", "|"])
        self.assertGreater(len(reader.widths), 4)
        self.assertLessEqual(max(reader.widths), 1280)

    @unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to evaluate.")
    def test_error_counts_follow_predictions_including_the_empty_prediction(self):
        from unittest.mock import patch
        import torch
        from scanner.train import evaluate
        image = ROOT / "examples" / "staff.png"
        rows = [StaffExample(image, ("C4:q","|"), "a", "val", "print"),
                StaffExample(image, ("C4:q","|"), "b", "val", "photo")]
        model = torch.nn.Identity()
        with patch("scanner.train.read_symbols", side_effect=[["C4:q","|"], []]):
            result = evaluate(model, rows)
        self.assertEqual((result["token_edits"], result["reference_tokens"], result["exact_staves"]), (2, 4, 1))
        self.assertEqual(result["symbol_error_rate"], .5)
        self.assertEqual(result["by_source"]["print"]["symbol_error_rate"], 0)
        self.assertEqual(result["by_source"]["photo"]["symbol_error_rate"], 1)
        with self.assertRaisesRegex(ValueError, "empty"):
            evaluate(model, [])

    def test_generation_replays_seed_and_keeps_families_in_permanent_splits(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for name, seed in (("a",39), ("b",39), ("c",40)):
                generate(path/name, pieces=24, seed=seed, variants=1, snippets=True)
            read = lambda name: (path/name/"manifest.jsonl").read_text()
            self.assertEqual(read("a"), read("b"))
            self.assertNotEqual(read("a"), read("c"))
            for line in (read("a")+read("c")).splitlines():
                row = json.loads(line)
                bucket = int(row["group"][:8], 16) % 100
                self.assertEqual(row["split"], "test" if bucket < 10 else "val" if bucket < 20 else "train")
                self.assertNotIn(row["group"], (ROOT/"scanner"/"legacy_families.txt").read_text().splitlines())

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
