"""Regression cases for verified labels, work-level partitions and candidate isolation."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from research.feedback import record_example, reviewed_rows
from research.loop import assemble, real_split, run_once


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.page = Image.new("RGB", (240, 40), "white")
        ImageDraw.Draw(self.page).line((5, 15, 225, 15), fill="black")
        self.kw = dict(image=self.page, page_id="p", score_id="s", box=[0, 0, 220, 40],
                       measure_ids=["m"], revision=1, tokens=["C4:q"], consent=True)

    def verify(self, **overrides):
        return record_example(self.root, **{**self.kw, **overrides})

    def synth(self, *, reuse_crop=False):
        rows = []
        for i, split in enumerate(("train", "val", "test")):
            path = self.root / f"{split}.png"
            image = Image.new("L", (200, 30), 220 + i)
            if reuse_crop and split == "test":
                image = self.page.crop(tuple(self.kw["box"]))
            image.save(path)
            rows.append(dict(image=path.name, group=split, split=split, tokens=["C4:q", "|"], source="rendered"))
        manifest = self.root / "synthetic.jsonl"
        manifest.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return manifest

    def test_consent_replay_replacement_and_stale_review(self):
        self.assertFalse(self.verify(consent=False))
        self.assertFalse((self.root / "feedback").exists())
        self.assertTrue(self.verify())
        self.assertFalse(self.verify(tokens=["C4:q", "|"]))
        self.assertTrue(self.verify(revision=2, tokens=["E4:h"]))
        self.assertFalse(self.verify(revision=1))
        rows = reviewed_rows(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(json.loads(rows[0]["tokens"]), ["E4:h", "|"])
        with Image.open(self.root / "feedback" / "images" / (rows[0]["crop_hash"] + ".png")) as crop:
            self.assertEqual(crop.size, (220, 40))
        # Unsupported later corrections remove the outdated eligible target.
        self.assertFalse(self.verify(revision=3, tokens=["C3:q"]))
        self.assertFalse(self.verify(revision=2))
        self.assertEqual(reviewed_rows(self.root), [])

    def test_held_out_duplicate_quarantines_all_views_and_linked_work(self):
        manifest = self.synth(reuse_crop=True)
        self.verify()
        self.verify(score_id="different-upload", page_id="other", box=[10, 0, 200, 40])
        rows, versions = assemble(self.root, manifest, reviewed_rows(self.root))
        real = [r for r in rows if r["source"] == "verified"]
        self.assertEqual(len(real), 2)
        self.assertEqual({r["split"] for r in real}, {"test"})
        self.assertEqual(len({r["group"] for r in real}), 1)
        self.assertFalse(versions)

    def test_conflicting_duplicates_are_excluded(self):
        self.verify()
        self.verify(score_id="alias", tokens=["E4:h"])
        rows, _ = assemble(self.root, self.synth(), reviewed_rows(self.root))
        self.assertFalse(any(row["source"] == "verified" for row in rows))

    def test_candidate_threshold_rollback_and_repeat(self):
        manifest = self.synth()
        group = next(str(i) for i in range(100) if real_split("real:" + str(i)) == "train")
        self.assertIn("Waiting", run_once(self.root, manifest, min_new=1, epochs=1))
        self.verify(score_id=group)
        with patch("research.loop.subprocess.run", side_effect=subprocess.CalledProcessError(1, ["train"])):
            with self.assertRaises(subprocess.CalledProcessError):
                run_once(self.root, manifest, min_new=1, epochs=1)

        def fake_trainer(command, **kwargs):
            self.assertEqual(command[1:3], ["-m", "scanner.train"])
            train_file = Path(command[command.index("--manifest") + 1])
            rows = [json.loads(row) for row in train_file.read_text().splitlines()]
            self.assertEqual({r["split"] for r in rows}, {"train", "val"})
            self.assertEqual(sum(r["source"] == "verified" for r in rows), 1)
            Path(command[command.index("--output") + 1]).write_bytes(b"test-checkpoint")

        with patch("research.loop.subprocess.run", side_effect=fake_trainer) as trainer:
            self.assertIn("Candidate available", run_once(self.root, manifest, 1, 1))
            self.assertIn("already trained", run_once(self.root, manifest, 1, 1))
            self.assertEqual(trainer.call_count, 1)
            self.verify(score_id=group, revision=2, tokens=["E4:h"])
            self.assertIn("Candidate available", run_once(self.root, manifest, 1, 1))
            self.assertEqual(trainer.call_count, 2)


if __name__ == "__main__":
    unittest.main()
