"""Regression cases for joining linked partial bars without losing reviewed source intervals."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, notation
from app.combine_bars import plan_combine


def example():
    return {"title": "Call and response", "beats": 4, "beat_type": 4, "fifths": 0,
            "measures": [{"id": "a", "tokens": ["C4:h"], "openEnd": True},
                         {"id": "low", "tokens": ["F4:q"], "startWith": "a", "voice": 3},
                         {"id": "b", "tokens": ["C4:q", "E4:q"], "lyrics": [{"index": 1, "text": "here"}]},
                         {"id": "lowb", "tokens": ["A4:q"], "fermatas": [{"index": 0, "hold": 2}],
                          "chords": [{"at": 0, "symbol": "Am"}], "voice": 3, "startWith": "b"}],
            "spans": [{"kind": "tie", "start": {"measureId": "a", "index": 0},
                       "end": {"measureId": "b", "index": 0}}]}


class CombineBarsTests(unittest.TestCase):
    def test_remaps_notes_lyrics_performance_and_ties_at_one_common_onset(self):
        old = notation.validate_score(example())
        result, preview, _, _ = plan_combine(old, "low", True)
        top, lower = result["measures"]
        self.assertEqual(preview["offset"], 8)
        self.assertEqual(top["systemBreaks"], [8])
        self.assertEqual(top["lyrics"], [{"index": 2, "text": "here"}])
        self.assertEqual(result["spans"][0]["end"], {"measureId": "a", "index": 1})
        self.assertEqual(lower["tokens"], ["F4:q", "R:q", "A4:q"])
        self.assertEqual(lower["fermatas"], [{"index": 2, "hold": 2}])
        self.assertEqual(lower["chords"], [{"at": 8, "symbol": "Am"}])
        self.assertEqual(len(old["measures"]), 4)

    def test_preview_conflict_and_atomic_mapping_move(self):
        with TemporaryDirectory() as tmp, patch.object(main, "DATA", Path(tmp)), TestClient(main.app) as client:
            score = client.post("/api/scores", json={}).json()
            url = "/api/scores/" + score["id"]
            self.assertEqual(client.put(url, json={"score": example(), "revision": 1}).status_code, 200)
            png = Path(__file__).resolve().parents[1] / "examples" / "staff.png"
            page = client.post(url + "/pages", files={"files": ("scan.png", png.read_bytes(), "image/png")}).json()["pages"][0]
            box = [0, 0, page["width"], page["height"]]
            ranges = [{"measure_id": "b", "start": 0, "end": 8, "barline": True}]
            review = client.post(url + "/mappings", json={"revision_id": 2, "page_id": page["id"], "box": box,
                                   "ranges": ranges, "verified": True, "consent": True})
            self.assertEqual(review.status_code, 201, review.text)
            body = {"first_id": "low", "revision": 2, "keep_line_break": False}
            preview = client.post(url + "/combine-bars", json=body)
            self.assertEqual(preview.json()["affected_mappings"], 1)
            self.assertEqual(client.get(url).json()["revision"], 2)
            result = client.post(url + "/combine-bars", json={**body, "preview": False})
            self.assertEqual(result.status_code, 200, result.text)
            link = result.json()["mappings"][0]
            self.assertEqual(link["ranges"], [{"measure_id": "a", "start": 8, "end": 16, "barline": True}])
            self.assertEqual(link["box"], box)
            self.assertTrue(link["stale"])
            self.assertFalse(link["consent"])
            self.assertEqual(client.post(url + "/combine-bars", json={**body, "preview": False}).status_code, 409)

    def test_overlapping_voice_region_retains_its_independent_note_and_mark_ranges(self):
        from app.mark_reviews import export_reviews
        from research.feedback import reviewed_rows

        with TemporaryDirectory() as tmp, patch.object(main, "DATA", Path(tmp)), TestClient(main.app) as client:
            score = client.post("/api/scores", json={}).json()
            url = "/api/scores/" + score["id"]
            doc = example()
            doc["staffGroups"] = [[1, 3]]
            self.assertEqual(client.put(url, json={"score": doc, "revision": 1}).status_code, 200)
            image = Path(__file__).resolve().parents[1] / "examples" / "staff.png"
            page = client.post(url + "/pages", files={"files": ("scan.png", image.read_bytes(), "image/png")}).json()["pages"][0]
            box = [0, 0, page["width"], page["height"]]
            # Both voices occur in both fragments, with different note durations.
            ranges = [{"measure_id": mid, "start": 0, "end": end}
                      for mid, end in [("a", 8), ("low", 4), ("b", 8), ("lowb", 4)]]
            labels = [{"kind": "fermata", "value": "fermata", "box": [.1, .1, .2, .2]}]
            review = {"revision_id": 2, "page_id": page["id"], "box": box, "ranges": ranges,
                      "verified": True, "consent": True, "mark_labels": labels}
            created = client.post(url + "/mappings", json=review)
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(export_reviews(tmp, Path(tmp)/"before")[1], 1)
            combined = client.post(url + "/combine-bars", json={"revision": 2, "first_id": "a", "preview": False})
            self.assertEqual(combined.status_code, 200, combined.text)
            link = combined.json()["mappings"][0]
            self.assertEqual(link["id"], created.json()["mapping"]["id"])
            self.assertEqual(link["box"], box)
            self.assertEqual(link["mark_labels"], labels)
            self.assertEqual(sorted((r["measure_id"], r["start"], r["end"]) for r in link["ranges"]),
                             [("a", 0, 8), ("a", 8, 16), ("low", 0, 4), ("low", 8, 12)])
            self.assertTrue(link["stale"])
            self.assertEqual(export_reviews(tmp, Path(tmp)/"withdrawn")[1], 0)
            # Reverification can now address two intervals of each voice at its own offsets.
            res = client.put(url + "/mappings/" + link["id"], json={
                **review, "revision_id": 3, "ranges": link["ranges"], "version": link["version"]})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(export_reviews(tmp, Path(tmp)/"reviewed")[1], 1)
            self.assertEqual(reviewed_rows(Path(tmp)), [])

    def test_reject_internal_repeat_and_overfilled_pair(self):
        original = example()
        original["measures"][2]["repeatStart"] = True
        with self.assertRaisesRegex(ValueError, "repeat"):
            plan_combine(original, "a", False)
        del original["measures"][2]["repeatStart"]
        original["measures"][0]["tokens"] = ["C4:w"]
        with self.assertRaisesRegex(ValueError, "ticks"):
            plan_combine(original, "a", False)
