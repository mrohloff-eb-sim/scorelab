"""Regression cases for reading staff geometry and extra marks without PyTorch."""
from pathlib import Path
import tempfile
import json
import unittest

import numpy as np
from PIL import Image, ImageDraw

from scanner.layout import _annotation_top
from scanner.mark_reader import read_marks
from scanner.train_marks import reviewed_samples


ROOT = Path(__file__).resolve().parents[1]


class MarkReaderTests(unittest.TestCase):
    def test_bundled_crop_supports_four_kinds(self):
        # The printed C-clef's location determines tenor; the identical glyph on
        # the middle staff line would be alto. The two fermatas have separate owners.
        with Image.open(ROOT / "examples/reading-marks.png") as image:
            found = read_marks(image)
        self.assertCountEqual([(m["kind"], m["value"]) for m in found], [
            ("clef","tenor"), ("meter","4/4"), ("chord","C6"),
            ("fermata","fermata"), ("fermata","fermata")])
        for mark in found:
            x0,y0,x1,y1=mark["box"]
            self.assertTrue(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1)
            self.assertTrue(x0 <= mark["x"] <= x1)

    def test_blank_and_multiple_staffs_abstain(self):
        blank=Image.new("L",(500,180),255)
        self.assertEqual(read_marks(blank),[])
        # Two complete systems need separate reviewed rectangles on the source page.
        with Image.open(ROOT / "examples/reading-marks.png") as staff:
            double=Image.new("L",(staff.width,2*staff.height),255)
            double.paste(staff,(0,0))
            double.paste(staff,(0,staff.height))
        self.assertEqual(read_marks(double),[])

    def test_automatic_margin_follows_ink_and_respects_neighbor(self):
        gap,top=10,150
        blank=np.zeros((200,400),bool)
        self.assertEqual(_annotation_top(blank,0,400,top,gap,70),118)
        # Three small letters over a diagram warrant additional headroom.
        ink=Image.fromarray(blank.astype(np.uint8))
        pen=ImageDraw.Draw(ink)
        for x in (74,80,87):
            pen.rectangle((x,78,x+3,88), fill=255)
        pen.rectangle((70,96,98,115),outline=255)
        for x in range(75,97,5):
            pen.line((x,96,x,115),fill=255)
        marked=np.asarray(ink)>0
        self.assertLessEqual(_annotation_top(marked,0,400,top,gap,70),78)
        self.assertGreaterEqual(_annotation_top(marked,0,400,top,gap,105),105)

    def test_training_keeps_heldout_groups_out(self):
        image=str(ROOT/"examples/reading-marks.png")
        with Image.open(image) as pictured:
            mark=next(m for m in read_marks(pictured) if m["kind"]=="chord")
        row={"image":image,"kind":"chord","value":"Dm/F","box":mark["box"],"group":"source"}
        with tempfile.TemporaryDirectory() as work:
            manifest=Path(work)/"marks.jsonl"
            def write(rows):
                manifest.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
            write([{**row,"split":"val"}])
            self.assertFalse(reviewed_samples(manifest))
            write([{**row,"split":"train"}])
            self.assertEqual(len(reviewed_samples(manifest)["chord:Dm/F"]),1)
            write([{**row,"split":"train"},{**row,"split":"test","group":"alias"}])
            with self.assertRaisesRegex(ValueError,"inconsistent source split"):
                reviewed_samples(manifest)
