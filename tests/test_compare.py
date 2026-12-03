"""Regression cases for matched training budgets and independent comparison splits."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from research.compare import main, prepare


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rows = []
        # Pixel values are unique identifiers here; these are partition tests, not accuracy data.
        for source in ("verified", "synthetic"):
            for split in ("train", "train", "train", "train", "val", "test"):
                i = len(self.rows)
                image = Image.new("L", (120, 45), 243)
                ImageDraw.Draw(image).line((5+i, 4, 6+i, 40), fill=25)
                file = self.root/f"{i}.png"
                image.save(file)
                self.rows.append(dict(image=file.name, group=f"family-{i}", split=split,
                                      tokens=["C4:q", "|"], source=source))

    def manifest(self, name, rows):
        path = self.root/name
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return path

    def read_rows(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()]

    def test_paired_conditions_and_shared_held_out_real_data(self):
        # The candidate loop supplies separate train/val and holdout files.
        fit = self.manifest("fit.jsonl", [row for row in self.rows if row["split"] != "test"])
        held = self.manifest("held.jsonl", [row for row in self.rows if row["split"] == "test"])
        out = self.root/"results"
        main(["--manifest", str(fit), "--manifest", str(held), "--out", str(out),
              "--prepare-only", "--batch-size", "3", "--epochs", "5"])
        plan = json.loads((out/"plan.json").read_text())
        self.assertEqual(plan["optimizer_updates_per_arm"], 10)
        self.assertEqual(plan["arms"]["mixed"]["real"], 2)
        self.assertEqual(plan["arms"]["mixed"]["synthetic"], 2)
        self.assertEqual([x["phase"] for x in plan["commands"]], ["train"]*3+["test"]*3)
        test = self.read_rows(out/"real-test.jsonl")
        self.assertEqual(len(test), 1)
        self.assertEqual(test[0]["source"], "verified")
        training = {}
        validations = set()
        for arm in plan["arms"]:
            rows = self.read_rows(out/arm/"train-val.jsonl")
            train = [r for r in rows if r["split"] == "train"]
            self.assertEqual(len(train), 4)
            self.assertTrue(all(Path(r["image"]).is_absolute() for r in rows))
            self.assertNotIn(test[0]["group"], {r["group"] for r in rows})
            vals = [r for r in rows if r["split"] == "val"]
            self.assertEqual(len(vals), 1)
            validations.add(vals[0]["crop_sha256"])
            training[arm] = {r["crop_sha256"] for r in train}
        self.assertEqual(len(validations), 1)
        self.assertFalse(training["real-only"] & training["synthetic-only"])
        self.assertEqual(len(training["mixed"] & training["real-only"]), 2)

    def test_no_real_test_data_or_unclassified_sources(self):
        missing = [row for row in self.rows
                   if (row["source"], row["split"]) != ("verified", "test")]
        with self.assertRaisesRegex(ValueError, "No real test family"):
            prepare([self.manifest("missing.jsonl", missing)], self.root/"empty")
        modified = [dict(row, source="other") for row in self.rows]
        with self.assertRaisesRegex(ValueError, "Unclassified source"):
            prepare([self.manifest("unknown.jsonl", modified)], self.root/"empty")

    def test_cross_file_family_and_pixel_leakage(self):
        first = self.manifest("one.jsonl", self.rows)
        original = self.rows[0]
        conflict = dict(self.rows[5], group=original["group"])
        with self.assertRaisesRegex(ValueError, "Family .* multiple splits"):
            prepare([first, self.manifest("two.jsonl", [conflict])], self.root/"empty")
        # A re-encoded BMP has distinct bytes but the same decoded pixels as its PNG.
        with Image.open(self.root/original["image"]) as image:
            image.save(self.root/"copy.bmp")
        reused = dict(self.rows[5], image="copy.bmp")
        with self.assertRaisesRegex(ValueError, "Identical crop"):
            prepare([first, self.manifest("copy.jsonl", [reused])], self.root/"empty")

    def test_deduplicates_before_counting_and_rejects_insufficient_training(self):
        small = [self.rows[0], self.rows[4], self.rows[5], *self.rows[6:]]
        small.extend(self.rows[:1]*4)
        with self.assertRaisesRegex(ValueError, "Found 1 real"):
            prepare([self.manifest("small.jsonl", small)], self.root/"empty")
