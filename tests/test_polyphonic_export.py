"""Integration checks for opt-in ZIP downloads of simultaneous written voice targets."""
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from PIL import Image

from app import main, store
from research import polyphonic_export
from research.feedback import reviewed_rows


class PolyphonicExportTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        data = patch.object(main, "DATA", self.root)
        data.start()
        self.addCleanup(data.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        created = self.client.post("/api/scores", json={"title": "Duet"}).json()
        self.url = "/api/scores/" + created["id"]
        self.score = {**created["score"], "staffGroups": [[1, 2]], "measures": [
            {"id": "a", "tokens": ["C4:q", "E4:q"], "chords": [{"at": 0, "symbol": "Am"}]},
            {"id": "b", "startWith": "a", "voice": 2, "tokens": ["A3:h"]},
            {"id": "c", "tokens": ["C4:q"]},
            {"id": "d", "startWith": "c", "voice": 2, "tokens": ["R:q"]},
        ]}
        saved = self.client.put(self.url, json={"score": self.score, "revision": 1})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.source = Path(__file__).resolve().parents[1] / "examples" / "staff.png"
        uploaded = self.client.post(self.url + "/pages", files={"files": ("duet.png", self.source.read_bytes(), "image/png")})
        self.page = uploaded.json()["pages"][0]["id"]
        self.box = [10, 5, uploaded.json()["pages"][0]["width"] - 10, uploaded.json()["pages"][0]["height"] - 5]
        self.ranges = [{"measure_id": "a", "start": 0, "end": 4},
                       {"measure_id": "b", "start": 0, "end": 8},
                       {"measure_id": "d", "start": 0, "end": 4}]

    def review(self, *, change=None, **edits):
        body = {"page_id": self.page, "box": self.box, "ranges": self.ranges,
                "revision_id": 2, "verified": True, "consent": True, **edits}
        endpoint = self.url + "/mappings"
        if change:
            response = self.client.put(f'{endpoint}/{change["id"]}', json={**body, "version": change["version"]})
        else:
            response = self.client.post(endpoint, json=body)
        self.assertLess(response.status_code, 300, response.text)
        return response.json()["mapping"]

    def download(self):
        result = self.client.get("/api/admin/polyphonic-regions.zip")
        self.assertEqual(result.status_code, 200, result.text[:50] if result.status_code != 200 else "")
        self.assertEqual(result.headers["content-type"], "application/zip")
        with ZipFile(BytesIO(result.content)) as archive:
            self.assertIsNone(archive.testzip())
            rows = [json.loads(line) for line in archive.read("manifest.jsonl").splitlines()]
            assets = {name: archive.read(name) for name in archive.namelist() if name != "manifest.jsonl"}
        return rows, assets

    def test_partial_simultaneous_events_use_one_image_and_reviewed_music(self):
        first = self.review(mark_labels=[{"kind": "chord", "value": "Am", "box": [0.1, 0.1, 0.2, 0.2]}])
        # Another annotation of these identical pixels reuses the same PNG.
        self.review(ranges=self.ranges[:2])
        self.review(ranges=self.ranges[:1])  # A single mapped melody can also share the same crop.
        self.score["title"] = "Revised duet"
        self.client.put(self.url, json={"score": self.score, "revision": 2}).raise_for_status()
        rows, assets = self.download()
        self.assertEqual((len(rows), len(assets)), (2, 1))
        row = next(r for r in rows if r["provenance"]["mapping_id"] == first["id"])
        self.assertNotIn("tokens", row)
        self.assertEqual(row["schema"], "scorelab.polyphonic-region.v1")
        self.assertEqual(row["ticks_per_quarter"], 4)
        self.assertEqual(row["provenance"]["revision"], 2)
        self.assertEqual(row["provenance"]["box"], self.box)
        self.assertEqual(row["mark_labels"][0]["value"], "Am")
        self.assertEqual(row["annotations"]["chords"][0]["symbol"], "Am")
        lead, bass = row["voice_streams"]
        self.assertEqual([lead["voice"], bass["voice"]], [1, 2])
        self.assertEqual([r["bar_offset"] for r in bass["ranges"]], [0, 1])
        for stream, token, end in [(lead, "C4:q", 4), (bass, "A3:h", 8)]:
            event, = stream["ranges"][0]["events"]
            self.assertEqual((event["at"], event["end"], event["token"]), (0, end, token))
        with Image.open(BytesIO(assets[row["image"]])) as image, Image.open(self.source) as original:
            self.assertEqual(image.tobytes(), original.convert("RGB").crop(self.box).tobytes())
        # Current sequence-reader snapshots must never flatten concurrent notes into one label.
        self.assertEqual(reviewed_rows(self.root), [])

    def test_partial_supervision_distinguishes_unwritten_lanes_from_rests(self):
        self.score["measures"][1]["tokens"] = []
        self.client.put(self.url, json={"score": self.score, "revision": 2}).raise_for_status()
        parts = [self.ranges[0], {**self.ranges[1], "end": 0}, self.ranges[2]]
        self.review(ranges=parts, revision_id=3)
        rows, _ = self.download()
        row, = rows
        self.assertEqual(row["supervision"], {"coverage": "listed_voice_ranges_only", "unwritten_measure_ids": ["b"]})
        blank, written_rest = row["voice_streams"][1]["ranges"]
        self.assertEqual(blank["events"], [])
        self.assertEqual(written_rest["events"][0]["token"], "R:q")

    def test_cli_migrates_existing_reviews_before_first_export(self):
        self.review()
        sid = self.url.rsplit("/", 1)[-1]
        # Simulate the older app saving a new, misaligned score revision without
        # noticing that the last excerpt now starts a logical bar later.
        self.score["measures"].insert(2, {"id": "extra", "tokens": ["R:w"]})
        with store.connect(self.root, write=True) as db:
            db.execute("DELETE FROM scorelab_migrations WHERE name='voice_region_alignment_v1'")
            db.execute("INSERT INTO revisions VALUES (?,?,?)", (sid, 3, json.dumps(self.score)))
            db.execute("UPDATE scores SET revision=3 WHERE id=?", (sid,))
        destination = self.root / "dataset.zip"
        args = ["export", "--data-dir", str(self.root), "--output", str(destination)]
        with patch("sys.argv", args), redirect_stdout(StringIO()):
            polyphonic_export.main()
        with ZipFile(destination) as archive:
            self.assertEqual(archive.namelist(), ["manifest.jsonl"])
            self.assertEqual(archive.read("manifest.jsonl"), b"")
        self.assertTrue(self.client.get(self.url).json()["mappings"][0]["stale"])

        # Refuse an unrelated or missing SQLite database and keep any existing export.
        other = self.root / "missing"
        args[2] = str(other)
        original = destination.read_bytes()
        for unrelated in (False, True):
            if unrelated:
                other.mkdir()
                (other / "scorelab.sqlite").touch()
            with patch("sys.argv", args), redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit):
                polyphonic_export.main()
            self.assertIn("scorelab", errors.getvalue().lower())
            self.assertEqual(destination.read_bytes(), original)
            if unrelated:
                self.assertEqual((other / "scorelab.sqlite").stat().st_size, 0)
            else:
                self.assertFalse(other.exists())

    def test_withdrawal_staleness_and_removal_exclude_crops(self):
        mapping = self.review(verified=False, consent=False)
        self.assertEqual(self.download(), ([], {}))
        mapping = self.review(change=mapping)
        self.assertEqual(len(self.download()[0]), 1)
        mapping = self.review(change=mapping, consent=False)
        self.assertEqual(self.download(), ([], {}))
        self.review(change=mapping)
        self.score["measures"][1]["tokens"] = ["D3:h"]
        self.client.put(self.url, json={"score": self.score, "revision": 2}).raise_for_status()
        self.assertEqual(self.download(), ([], {}))
        stale = self.client.get(self.url).json()["mappings"][0]
        self.review(change=stale, revision_id=3)
        self.assertEqual(len(self.download()[0]), 1)
        self.client.delete(self.url + "/mappings/" + stale["id"]).raise_for_status()
        self.assertEqual(self.download(), ([], {}))
        self.review(revision_id=3)
        self.client.delete(self.url, params={"revision": 3}).raise_for_status()
        self.assertEqual(self.download(), ([], {}))
