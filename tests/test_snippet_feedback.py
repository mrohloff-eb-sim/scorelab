"""Partial domains, photographed split bars, overlapping slur ink, and trainable targets."""

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from PIL import Image, ImageDraw

from app.mapping_ranges import crop_training_reason, describe_ranges
from app.notation import from_tokens
from research.feedback import purge_page, purge_score, record_example, record_mapping, reviewed_count, reviewed_rows, withdraw_mapping
from research.loop import assemble, real_split
from scanner.dataset import read_manifest


def part(mid, start, end, **kwargs):
    return {"measure_id": mid, "start": start, "end": end, **kwargs}


class SnippetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = sqlite3.connect(self.root / "app.sqlite")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.score = from_tokens(["C4:q", "D4:q", "E4:q", "F4:q", "|", "G4:q", "A4:q"], "Split bar")
        self.score["measures"][0]["chords"] = [{"at": 8, "symbol": "Am"}]
        self.score["spans"] = [{"kind": "slur", "start": {"measureId": "m1", "index": 1},
                                "end": {"measureId": "m2", "index": 0}}]
        self.image = Image.new("RGB", (240, 120), "white")
        # A long curved stroke crosses the edges of overlapping human-selected regions.
        draw = ImageDraw.Draw(self.image)
        draw.arc((20, 10, 160, 90), 190, 325, fill="black", width=2)
        draw.line((5, 95, 235, 95), fill="blue")

    def record(self, name, box, ranges, *, sid="s", page="p"):
        desc = describe_ranges(self.score, ranges)
        with self.db:
            return record_mapping(self.root, connection=self.db, mapping_id=name, page_id=page,
                                  score_id=sid, image=self.image, box=box, revision=2, description=desc)

    def test_one_logical_bar_two_lines_and_overlapping_context(self):
        # Both portions share the same logical bar ID across independent rectangles.
        self.record("line-one", [30, 0, 220, 65], [part("m1", 0, 8)])
        self.record("line-two", [0, 55, 215, 120], [part("m1", 8, 16), part("m2", 0, 4)])
        self.record("overlaid", [35, 57, 199, 110], [part("m1", 8, 16, barline=False)])
        empty = self.root / "synthetic.jsonl"
        empty.write_text("")
        rows, _ = assemble(self.root, empty, reviewed_rows(self.root))
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({(r["group"], r["split"]) for r in rows}), 1)
        labels = {row["provenance"][0]["mapping_id"]: row for row in rows}
        self.assertEqual(labels["line-one"]["tokens"], ["C4:q", "D4:q"])
        self.assertEqual(labels["line-two"]["tokens"], ["E4:q", "F4:q", "|", "G4:q"])
        self.assertEqual(labels["overlaid"]["tokens"], ["E4:q", "F4:q"])
        src = labels["line-two"]["provenance"][0]
        self.assertEqual(src["annotations"]["chords"][0]["at"], 8)
        self.assertEqual(src["annotations"]["spans"][0]["start"]["at"], 4)
        self.assertEqual(src["ranges"], [part("m1", 8, 16, barline=True), part("m2", 0, 4, barline=False)])
        self.assertEqual(src["box"], [0, 55, 215, 120])
        self.assertTrue(src["consent"])
        with Image.open(labels["line-two"]["image"]) as saved:
            self.assertEqual(saved.tobytes(), self.image.crop(tuple(src["box"])).tobytes())
        manifest = self.root / "examples.jsonl"
        manifest.write_text("".join(json.dumps(row) + "\n" for row in rows))
        self.assertEqual(len(read_manifest(manifest)), 3)

    def test_reject_ambiguous_offsets_and_exclude_gaps_or_tiny_crops(self):
        for ranges in ([part("m1", 1, 4)], [part("m1", 0, 8, barline=True)],
                       [part("m1", 0, 8), part("m1", 4, 12)], [part("missing", 0, 4)]):
            with self.subTest(ranges=ranges), self.assertRaises(ValueError):
                describe_ranges(self.score, ranges)
        gap = [part("m1", 0, 4), part("m1", 8, 12)]
        self.assertFalse(describe_ranges(self.score, gap)["training_eligible"])
        self.assertFalse(self.record("gapped", [0, 0, 220, 80], gap))
        self.assertIsNotNone(crop_training_reason([0, 0, 4, 64], ["C4:q", "C4:q"]))
        self.assertIsNotNone(crop_training_reason([0, 0, 240, 2], ["C4:q"]))
        self.assertFalse(self.record("tiny", [0, 0, 4, 64], [part("m1", 0, 8)]))
        self.assertFalse(reviewed_rows(self.root))

    def test_legacy_impossible_ctc_sample_joins_works_without_entering_training(self):
        # A v0.3 example could save a two-pixel crop with too many target symbols.
        held = next(str(i) for i in range(1000) if real_split("real:" + str(i)) == "test")
        train = next(str(i) for i in range(1000) if real_split("real:" + str(i)) == "train")
        record_example(self.root, image=self.image.convert("L"), page_id="old", score_id=held,
                       box=[15, 0, 17, 120], measure_ids=["one"], revision=1,
                       tokens=["G4:q", "G4:q", "G4:q", "|"], consent=True)
        self.record("full", [5, 60, 200, 120], [part("m1", 8, 16)], sid=train)
        empty = self.root / "synthetic.jsonl"
        empty.write_text("")
        rows, _ = assemble(self.root, empty, reviewed_rows(self.root))
        self.assertEqual(reviewed_count(self.root), 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["split"], "test")
        self.assertEqual(rows[0]["provenance"][0]["mapping_id"], "full")

    def test_targeted_review_and_deduplication(self):
        ranges = [part("m1", 8, 16)]
        first = describe_ranges(self.score, ranges)
        self.score["measures"][0]["tokens"][0] = "G4:q"
        self.assertEqual(first["signature"], describe_ranges(self.score, ranges)["signature"])
        self.score["spans"][0]["end"]["index"] = 1
        self.assertNotEqual(first["signature"], describe_ranges(self.score, ranges)["signature"])
        box = [0, 0, 220, 65]
        self.record("one", box, ranges)
        self.record("two", box, ranges, sid="other")
        empty = self.root / "synthetic.jsonl"
        empty.write_text("")
        rows, _ = assemble(self.root, empty, reviewed_rows(self.root))
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]["provenance"]), 2)
        # Replacing a review with conflicting labels on the exact same pixels quarantines both.
        self.record("two", box, [part("m1", 4, 8)], sid="other")
        self.assertFalse(assemble(self.root, empty, reviewed_rows(self.root))[0])
        with self.db:
            withdraw_mapping(self.db, "s", "one")
        self.assertEqual(len(reviewed_rows(self.root)), 1)
        with self.db:
            purge_page(self.db, "other", "p")
        self.assertFalse(reviewed_rows(self.root))
        self.record("four", box, ranges)
        self.record("five", box, ranges, sid="other")
        with self.db:
            purge_score(self.db, "s")
        self.assertEqual([r["score_id"] for r in reviewed_rows(self.root)], ["other"])
