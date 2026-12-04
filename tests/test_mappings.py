"""Integration checks for source fragments, migration, and consented training labels."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main, store
from research.feedback import reviewed_rows


class RegionMappingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        mock_data = patch.object(main, "DATA", self.root)
        mock_data.start()
        self.addCleanup(mock_data.stop)
        self.client = TestClient(main.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        score = self.client.post("/api/scores", json={"title": "Split staff", "example": True}).json()
        self.url = "/api/scores/" + score["id"]
        self.doc = score["score"]
        self.ids = [m["id"] for m in self.doc["measures"]]
        self.page = self.upload()
        self.box = [0, 0, self.page["width"], self.page["height"]]

    def upload(self):
        image = Path(__file__).resolve().parents[1] / "examples" / "staff.png"
        result = self.client.post(self.url + "/pages", files={"files": ("original.png", image.read_bytes(), "image/png")})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["pages"][-1]

    def part(self, i, start, end):
        return {"measure_id": self.ids[i], "start": start, "end": end}

    def body(self, *parts, **overrides):
        return {"revision_id": 1, "page_id": self.page["id"], "box": self.box, "ranges": parts,
                "verified": True, "consent": True, **overrides}

    def create(self, body):
        result = self.client.post(self.url + "/mappings", json=body)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["mapping"]

    def test_one_crop_keeps_two_overlapping_voices_across_two_bars(self):
        # The same image rectangle describes two independent, partially labeled melodies.
        first, second = self.doc["measures"][:2]
        self.doc["measures"] = [bar for primary in (first, second) for bar in (
            primary, {"id": "l-" + primary["id"], "voice": 4, "startWith": primary["id"],
                      "tokens": ["R:q", "A3:h", "G3:q"]})]
        self.doc["staffGroups"] = [[1, 4]]
        self.assertEqual(self.client.put(self.url, json={"score": self.doc, "revision": 1}).status_code, 200)
        upper = [self.part(0, 0, 8), self.part(1, 0, 4)]
        lower = [{**part, "measure_id": "l-" + part["measure_id"], "start": 4, "end": 12} for part in upper]
        saved = self.create(self.body(*lower, *upper, revision_id=2))
        expected_ids = [r["measure_id"] for pair in zip(upper, lower) for r in pair]
        self.assertEqual([r["measure_id"] for r in saved["ranges"]], expected_ids)
        self.assertTrue(saved["verified"] and saved["consent"])
        self.assertFalse(saved["training_eligible"])
        self.assertEqual(reviewed_rows(self.root), [])
        again = self.create(self.body(lower[0], upper[0], upper[1], lower[1], revision_id=2))
        self.assertEqual((saved["id"], saved["version"]), (again["id"], again["version"]))
        for bad in ([lower[1], *upper, lower[0]], [*upper, lower[0], lower[0]]):
            response = self.client.post(self.url + "/mappings", json=self.body(*bad, revision_id=2))
            self.assertEqual(response.status_code, 422)
        self.doc["measures"][1]["tokens"][2] = "E3:q"  # outside the reviewed interval
        untouched = self.client.put(self.url, json={"score": self.doc, "revision": 2}).json()["mappings"][0]
        self.assertEqual(untouched, saved)
        self.doc["measures"][3]["tokens"][1] = "F3:h"  # inside voice 4's second interval
        stale = self.client.put(self.url, json={"score": self.doc, "revision": 3}).json()["mappings"][0]
        self.assertTrue(stale["stale"])
        self.assertFalse(stale["verified"] or stale["consent"])
        self.assertEqual(stale["ranges"], saved["ranges"])

    def test_upgrade_preserves_mixed_reviews_and_detects_drift_between_voices(self):
        # v0.9 fingerprints could miss a shift of one voice across a barline.
        primary = self.doc["measures"][0]
        self.doc["staffGroups"] = [[1, 2]]
        self.doc["measures"].insert(1, {"id": "lower", "startWith": primary["id"], "voice": 2, "tokens": ["G3:q"]})
        lower = {"measure_id": "lower", "start": 0, "end": 4}
        self.assertEqual(self.client.put(self.url, json={"score": self.doc, "revision": 1}).status_code, 200)
        mapping = self.create(self.body(lower, self.part(1, 0, 4), revision_id=2))

        def simulate_old_workspace(doc):
            # Leave the pinned revision untouched and write the document as an older release would.
            with store.connect(self.root, write=True) as db:
                db.execute("DELETE FROM scorelab_migrations WHERE name='voice_region_alignment_v1'")
                db.execute("UPDATE region_mappings SET signature='old-mixed-fingerprint'")
                db.execute("INSERT OR REPLACE INTO revisions VALUES(?,?,?)",
                           (self.url.rsplit("/", 1)[1], 3, json.dumps(doc)))
                db.execute("UPDATE scores SET revision=3")
            store.initialize(self.root)
        self.doc["title"] = "Updated title"
        simulate_old_workspace(self.doc)
        migrated, = self.client.get(self.url).json()["mappings"]
        self.assertEqual(mapping, migrated)
        voice = self.doc["measures"].pop(1)
        voice["startWith"] = self.ids[1]
        self.doc["measures"].insert(2, voice)
        simulate_old_workspace(self.doc)
        drifted, = self.client.get(self.url).json()["mappings"]
        self.assertEqual(drifted["id"], mapping["id"])
        self.assertTrue(drifted["stale"])
        self.assertFalse(drifted["consent"] or drifted["verified"])
        # New chronological sorting must not create a second crop with identical endpoints.
        duplicate = self.client.post(self.url + "/mappings", json=self.body(self.part(1, 0, 4), lower, revision_id=3))
        self.assertEqual(duplicate.status_code, 409)

    def test_staff_order_is_per_score_and_keeps_source_reviews(self):
        primary = self.doc["measures"][0]
        # A silent companion has its own editable bar, independent of its position on paper.
        self.doc["measures"].insert(1, {"id": "companion", "startWith": primary["id"], "voice": 19, "tokens": []})
        self.doc.update(staffGroups=[[19, 1], [7]], voiceNames={"1": "Lead", "19": "Bass", "7": "Solo"})
        first = self.client.put(self.url, json={"score": self.doc, "revision": 1})
        self.assertEqual(first.status_code, 200, first.text)
        edition = self.client.post(self.url + "/transpose", json={"steps": 1, "semitones": 2, "revision": 2}).json()
        edition_url = "/api/scores/" + edition["id"]
        legacy = self.client.post(self.url + "/verify", json={"revision": 2, "page_id": self.page["id"],
                                  "box": self.box, "measure_ids": [primary["id"]], "consent": False})
        self.assertEqual(legacy.status_code, 200, legacy.text)
        snippet = self.create(self.body(self.part(0, 0, 4), revision_id=2, box=[1, 0, *self.box[2:]]))

        self.doc["staffGroups"] = [[7], [1, 19]]
        reordered = self.client.put(self.url, json={"score": self.doc, "revision": 2})
        self.assertEqual(reordered.status_code, 200, reordered.text)
        self.assertEqual(reordered.json()["anchors"], legacy.json()["anchors"])
        self.assertTrue(all(m["verified"] and not m["stale"] for m in reordered.json()["mappings"]))
        self.assertEqual([r["mapping_id"] for r in reviewed_rows(self.root)], [snippet["id"]])
        self.assertEqual(self.client.get(edition_url).json()["score"]["staffGroups"], [[19, 1], [7]])
        self.assertEqual(self.client.get(self.url).json()["score"]["staffGroups"], [[7], [1, 19]])

        # Once the companion overlaps the crop, its old monophonic label must be withdrawn.
        self.doc["measures"][1]["tokens"] = ["G4:q"]
        updated = self.client.put(self.url, json={"score": self.doc, "revision": 3}).json()
        mapped = next(m for m in updated["mappings"] if m["id"] == snippet["id"])
        self.assertTrue(mapped["stale"])
        self.assertEqual(reviewed_rows(self.root), [])

    def test_synchronizing_a_previously_sequential_phrase_withdraws_its_training_label(self):
        mapped = self.create(self.body(self.part(0, 0, 16), self.part(1, 0, 16)))
        # A crop reviewed as two consecutive measures must not train a fictitious melody
        # after an editor links their starts. The original source link remains repairable.
        bars = self.doc["measures"]
        bars[1].update(startWith=bars[0]["id"], voice=2)
        bars[3].update(startWith=bars[2]["id"], voice=2)
        result = self.client.put(self.url, json={"score": self.doc, "revision": 1})
        self.assertEqual(result.status_code, 200, result.text)
        stale = result.json()["mappings"][0]
        self.assertEqual(stale["id"], mapped["id"])
        self.assertTrue(stale["stale"])
        self.assertEqual(reviewed_rows(self.root), [])
        # Legacy whole-bar review can still follow the second voice through the score.
        review = {"revision": 2, "box": self.box, "page_id": self.page["id"], "consent": True}
        allowed = self.client.post(self.url + "/verify", json={**review, "measure_ids": self.ids[1::2]})
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertTrue(allowed.json()["saved"])
        mixed = self.client.post(self.url + "/verify", json={**review, "measure_ids": self.ids[:2]})
        self.assertEqual(mixed.status_code, 422)

    def test_one_logical_bar_on_two_pages_and_overlap_in_both_directions(self):
        other = self.upload()
        first = self.create(self.body(self.part(0, 0, 8)))
        second = self.create(self.body(self.part(0, 8, 16), self.part(1, 0, 4), page_id=other["id"]))
        # Same paper and some of the same notes can occur in an independent overlapping crop.
        overlap = self.create(self.body(self.part(0, 4, 12), box=[1, 0, *self.box[2:]]))
        samples = {r["mapping_id"]: json.loads(r["tokens"]) for r in reviewed_rows(self.root)}
        self.assertEqual(samples[first["id"]], ["C4:q", "E4:q"])
        self.assertEqual(samples[second["id"]], ["G4:q", "E4:q", "|", "D4:q"])
        self.assertEqual(samples[overlap["id"]], ["E4:q", "G4:q"])
        detail = self.client.get(self.url).json()
        self.assertEqual(len(detail["score"]["measures"]), 4)
        self.assertEqual([m["page_id"] for m in detail["mappings"]], [self.page["id"], other["id"], self.page["id"]])
        self.assertEqual(self.create(self.body(self.part(0, 0, 8)))["id"], first["id"])
        self.assertEqual(len(self.client.get(self.url).json()["mappings"]), 3)

    def test_invalidations_follow_the_excerpt_and_repair_requires_review(self):
        left = self.create(self.body(self.part(0, 0, 8)))
        right = self.create(self.body(self.part(0, 8, 16)))
        self.doc["measures"][0]["tokens"][3] = "F4:q"
        edited = self.client.put(self.url, json={"revision": 1, "score": self.doc}).json()
        maps = {m["id"]: m for m in edited["mappings"]}
        self.assertTrue(maps[left["id"]]["verified"])
        self.assertTrue(maps[right["id"]]["stale"])
        self.assertFalse(maps[right["id"]]["consent"])
        self.assertEqual([r["mapping_id"] for r in reviewed_rows(self.root)], [left["id"]])
        api = self.url + "/mappings/" + right["id"]
        body = self.body(self.part(0, 8, 16), revision_id=2, version=right["version"])
        self.assertEqual(self.client.put(api, json=body).status_code, 409)
        body["version"] = maps[right["id"]]["version"]
        remapped = self.client.put(api, json=body).json()["mapping"]
        self.assertFalse(remapped["stale"])
        self.assertEqual(len(reviewed_rows(self.root)), 2)
        removed = self.client.delete(api, params={"version": remapped["version"], "revision_id": 2})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual([r["mapping_id"] for r in reviewed_rows(self.root)], [left["id"]])
        self.assertEqual(self.client.delete(api).status_code, 404)

    def test_gaps_notes_bounds_and_guarded_training(self):
        # A discontinuous reading can be documented, but a sequence recognizer needs contiguous labels.
        gap = self.create(self.body(self.part(0, 0, 4), self.part(2, 0, 4)))
        self.assertFalse(gap["training_eligible"])
        self.assertEqual(reviewed_rows(self.root), [])
        for body in (self.body(self.part(0, 1, 8)), self.body(self.part(0, 4, 8), self.part(0, 0, 4)),
                     self.body(self.part(0, 0, 4), box=[0, 0, 0, 1]),
                     self.body(self.part(0, 0, 4), verified=False)):
            self.assertEqual(self.client.post(self.url + "/mappings", json=body).status_code, 422)
        revised = self.body(self.part(0, 0, 4), revision_id=5)
        self.assertEqual(self.client.post(self.url + "/mappings", json=revised).status_code, 409)
        external = self.body(self.part(0, 0, 4), page_id="different-score-or-missing")
        self.assertEqual(self.client.post(self.url + "/mappings", json=external).status_code, 404)

    def test_visible_barline_and_consent_belong_to_each_region(self):
        # The cropped ending of a line may carry a barline, or omit it in a different image.
        ending = self.part(0, 8, 16)
        with_line = self.create(self.body(ending))
        without_line = self.create(self.body({**ending, "barline": False}, box=[1, 0, *self.box[2:]]))
        samples = {r["mapping_id"]: json.loads(r["tokens"]) for r in reviewed_rows(self.root)}
        self.assertEqual(samples[with_line["id"]], ["G4:q", "E4:q", "|"])
        self.assertEqual(samples[without_line["id"]], ["G4:q", "E4:q"])
        body = self.body(ending, consent=False, version=with_line["version"])
        response = self.client.put(self.url + "/mappings/" + with_line["id"], json=body)
        self.assertTrue(response.json()["mapping"]["verified"], response.text)
        self.assertEqual([r["mapping_id"] for r in reviewed_rows(self.root)], [without_line["id"]])

    def test_open_ending_uses_observed_barline_for_snippets_and_legacy_review(self):
        self.doc["measures"][0]["openEnd"] = True
        edited = self.client.put(self.url, json={"score": self.doc, "revision": 1})
        self.assertEqual(edited.status_code, 200, edited.text)
        old = {"page_id": self.page["id"], "box": self.box, "revision": 2,
               "measure_ids": self.ids[:1], "consent": True}
        legacy = self.client.post(self.url + "/verify", json=old)
        self.assertTrue(legacy.json()["did_verify"], legacy.text)
        self.assertFalse(legacy.json()["saved"])
        self.assertFalse(legacy.json()["training_eligible"])
        self.assertEqual(reviewed_rows(self.root), [])
        # The range editor can train from the same printed notes without adding a stroke.
        fragment = self.part(0, 8, 16)
        mapped = self.create(self.body(fragment, revision_id=2))
        self.assertFalse(mapped["ranges"][0]["barline"])
        row, = reviewed_rows(self.root)
        self.assertEqual(json.loads(row["tokens"]), ["G4:q", "E4:q"])

    def test_legacy_migration_preserves_exact_crop_and_retracts_original_on_upgrade(self):
        # Model a v0.3 workspace by retaining the old review and removing only the new schema.
        old = {"page_id": self.page["id"], "box": self.box, "revision": 1,
               "measure_ids": self.ids[:2], "consent": True}
        result = self.client.post(self.url + "/verify", json=old)
        self.assertTrue(result.json()["saved"], result.text)
        with store.connect(self.root, write=True) as db:
            db.execute("DROP TABLE region_mappings")
            db.execute("DELETE FROM scorelab_migrations WHERE name='region_mappings'")
        store.initialize(self.root)
        migrated, = self.client.get(self.url).json()["mappings"]
        self.assertEqual([p["measure_id"] for p in migrated["ranges"]], self.ids[:2])
        self.assertTrue(migrated["verified"] and migrated["consent"])
        self.assertEqual(len(reviewed_rows(self.root)), 1)
        api = self.url + "/mappings/" + migrated["id"]
        edited = self.client.put(api, json=self.body(self.part(0, 0, 4))).json()
        self.assertEqual(len(edited["detail"]["mappings"]), 1)
        snippet, = reviewed_rows(self.root)
        self.assertEqual(json.loads(snippet["tokens"]), ["C4:q"])
        self.assertEqual(snippet["mapping_id"], migrated["id"])
        self.client.delete(api)
        store.initialize(self.root)
        self.assertEqual(self.client.get(self.url).json()["mappings"], [])
        self.assertEqual(reviewed_rows(self.root), [])
