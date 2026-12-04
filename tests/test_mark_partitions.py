"""Reviewed glyphs from related scores must never cross training and measurement partitions."""
from io import BytesIO
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app import mark_training, store
from app.mark_reviews import export_reviews
from research.partitions import real_split


def pixels(seed, width=48, height=32):
    return Image.frombytes("L", (width,height), random.Random(seed).randbytes(width*height))


class MarkPartitionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        store.initialize(self.root)
        self.aliases = {}

    def add_score(self, name, split):
        # Choose reproducible family aliases with controlled initial assignments.
        alias = next(f"{name}-{i}" for i in range(1000) if real_split(f"real:{name}-{i}") == split)
        self.aliases[name] = alias
        with store.connect(self.root,write=True) as db:
            db.execute("INSERT INTO scores(id,title,revision) VALUES(?,?,1)", (name,name))
        return alias

    def add_page(self, score, page, image, labels, region=None):
        stream = BytesIO()
        image.save(stream, format="PNG")
        bounds = region or [0,0,*image.size]
        with store.connect(self.root,write=True) as db:
            db.execute("INSERT INTO originals VALUES(?,?,?)",(page,page,stream.getvalue()))
            db.execute("INSERT INTO pages VALUES(?,?,0,?,?,?,?,?,'[]')",
                       (page,score,page,page,stream.getvalue(),*image.size))
            marks = [{"kind":"chord","value":value,"box":box} for value,box in labels]
            db.execute("""INSERT INTO region_mappings
                (id,score_id,page_id,box,ranges,signature,revision,verified,consent,eligible,mark_labels)
                VALUES(?,?,?,?, '[]','',1,1,1,1,?)""",(page,score,page,json.dumps(bounds),json.dumps(marks)))

    def snapshot(self):
        folder = self.root / "feedback"
        folder.mkdir(exist_ok=True)
        (folder/"families.json").write_text(json.dumps(self.aliases))
        counts = {}
        manifest, n = export_reviews(self.root,self.root/"snapshot",split_counts=counts)
        rows = [json.loads(line) for line in manifest.read_text().splitlines()]
        self.assertEqual(len(rows), n)
        return rows, counts

    def test_multiple_pages_aliases_and_duplicate_crops_promote_entire_work(self):
        self.add_score("A", "train")
        alias = self.add_score("B", "test")
        self.add_score("copy-B", "train")
        self.aliases["copy-B"] = alias
        self.add_score("independent", "train")
        self.add_score("validation", "val")
        pos = [.125,.125,.25,.5]
        other = [.5,.25,.75,.75]
        duplicate = pixels(3)
        contextual = pixels(4,72,48)
        contextual.paste(duplicate, (8,8))
        # Two different pages share a pixel-identical staff crop. One marking agrees and one conflicts.
        self.add_page("A","A1",pixels(2),[("D",pos)])
        self.add_page("A","A2",duplicate,[("G",pos),("C",other)])
        self.add_page("B","B1",contextual,[("G",pos),("F",other)],[8,8,56,40])
        self.add_page("copy-B","alias",pixels(5),[("Am",pos)])
        self.add_page("independent","train-page",pixels(6),[("E7",pos)])
        self.add_page("validation","validation-page",pixels(7),[("F7",pos)])
        rows,counts = self.snapshot()
        self.assertEqual(counts, {"train":1,"val":1,"test":3})
        by_value = {row["value"]:row for row in rows}
        self.assertEqual({by_value[v]["group"] for v in ("G","D","Am")}, {by_value["G"]["group"]})
        self.assertEqual([by_value[v]["split"] for v in ("G","D","Am")], ["test"]*3)
        self.assertEqual(len(by_value["G"]["provenance"]), 2)
        self.assertEqual(set(by_value), {"G","D","Am","E7","F7"})

    def test_identical_pages_with_different_regions_and_glyphs_link_works(self):
        self.add_score("train", "train")
        self.add_score("validation", "val")
        self.add_score("test", "test")
        page = pixels(10)
        self.add_page("train","top",page,[("G",[0,0,.5,.5])],[0,0,24,16])
        self.add_page("validation","bottom",page,[("C",[0,0,.5,.5])],[24,16,48,32])
        other = pixels(18)
        # Reusing a glyph alone holds its connected group out of fitting without erasing occurrences.
        other.paste(page.crop((24,16,36,24)),(12,8))
        self.add_page("test","glyph",other,[("C",[.25,.25,.5,.5])])
        rows,counts = self.snapshot()
        self.assertEqual(counts, {"train":0,"val":0,"test":3})
        self.assertEqual(len({row["group"] for row in rows}),1)

    def test_candidate_receipt_discloses_empty_partitions_and_optional_holdout_metrics(self):
        app = FastAPI()
        app.include_router(mark_training.router(lambda:self.root))
        holdout = {"val":{"expected":0,"matched":0,"recall":None},
                   "test":{"expected":0,"matched":0,"recall":None}}

        def train(args, **kwargs):
            Path(args[args.index("--output")+1]).write_bytes(b"fixture")
            Path(args[args.index("--report")+1]).write_text(json.dumps({"by_kind":{},"reviewed_holdout":holdout}))
            from subprocess import CompletedProcess
            return CompletedProcess(args,0)

        with TestClient(app) as client, patch.object(mark_training.subprocess,"run",side_effect=train):
            latest = client.post("/api/admin/staff-marks/train").json()["latest"]
            self.assertEqual(latest["reviewed_splits"],{"train":0,"val":0,"test":0})
            self.assertEqual(latest["reviewed_holdout"],holdout)
            # Readers still open old receipts without inventing validation/test counts.
            del latest["reviewed_splits"], latest["reviewed_holdout"]
            (self.root/"candidates/marks/candidate.json").write_text(json.dumps(latest))
            self.assertEqual(client.get("/api/admin/staff-marks").json()["latest"],latest)
