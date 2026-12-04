"""Protect score libraries when a new release is extracted into another directory."""
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import workspace


class WorkspaceLocationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pref = self.root / "settings" / "workspace.json"
        self.default = self.root / "user-data"
        locations = patch.object(workspace, "user_locations", return_value=(self.pref, self.default))
        locations.start()
        self.addCleanup(locations.stop)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("SCORELAB_DATA", None)

    def database(self, path, title):
        # A pre-folder installation only needs its original score and revision tables for discovery.
        path.mkdir(parents=True)
        with sqlite3.connect(path / workspace.DATABASE) as db:
            db.execute("CREATE TABLE scores (id TEXT, title TEXT, revision INTEGER)")
            db.execute("CREATE TABLE revisions (score_id TEXT, rev INTEGER, document TEXT)")
            db.execute("INSERT INTO scores VALUES ('a',?,1)", (title,))
        return path / workspace.DATABASE

    def test_existing_checkout_survives_reextract_and_missing_database_is_not_recreated(self):
        old = self.root / "ScoreLab-0.8" / "scorelab"
        db = self.database(old / "data", "Old quartet")
        new = self.root / "ScoreLab-0.8.1" / "scorelab"
        new.mkdir(parents=True)
        selected = workspace.resolve_workspace(old)
        self.assertEqual(selected.directory, old / "data")
        self.assertEqual(workspace.check_selected(selected), 1)
        workspace.remember_after_start(selected)
        self.assertEqual(workspace.resolve_workspace(new).directory, old / "data")
        db.rename(db.with_suffix(".backup"))
        with self.assertRaisesRegex(ValueError, "python -m app.workspace use"):
            workspace.check_selected(workspace.resolve_workspace(new))
        self.assertFalse(db.exists())

    def test_first_library_has_version_independent_location_and_setting_wins_over_auto_registration(self):
        empty = self.root / "unpacked"
        selected = workspace.resolve_workspace(empty)
        self.assertEqual(selected.directory, self.default)
        self.assertIsNone(workspace.check_selected(selected))
        other = self.database(self.root / "elsewhere", "A different score")
        workspace.select_existing(other)
        workspace.remember_after_start(selected)
        self.assertEqual(workspace.resolve_workspace(empty).directory, other.parent)

    def test_explicit_recovery_validates_schema_and_reuses_all_files(self):
        old = self.root / "ScoreLab-0.7"
        db = self.database(old / "scorelab" / "data", "Study")
        for choice in (old, old / "scorelab", db.parent, db):
            self.assertEqual(workspace.select_existing(choice), (db, 1))
        previous = self.pref.read_bytes()
        unknown = self.root / "different" / workspace.DATABASE
        unknown.parent.mkdir()
        with sqlite3.connect(unknown) as connection:
            connection.execute("CREATE TABLE items (id TEXT)")
        with self.assertRaisesRegex(ValueError, "Cannot read a ScoreLab"):
            workspace.select_existing(unknown)
        missing = self.root / "typo"
        with self.assertRaisesRegex(ValueError, "No scorelab.sqlite"):
            workspace.select_existing(missing)
        self.assertFalse(missing.exists())
        self.assertEqual(self.pref.read_bytes(), previous)
        os.environ["SCORELAB_DATA"] = str(self.root / "run-specific")
        selected = workspace.resolve_workspace(old)
        self.assertEqual(selected.directory, self.root / "run-specific")
        workspace.remember_after_start(selected)
        self.assertEqual(self.pref.read_bytes(), previous)

    def test_searches_known_sparse_release_shapes_without_switching(self):
        older = self.database(self.root / "ScoreLab (1)" / "scorelab" / "data", "One")
        latest = self.database(self.root / "ScoreLab-0.8.1" / "scorelab" / "data", "Two")
        self.database(self.root / "unrelated" / "data", "Private")
        self.assertEqual(workspace.list_nearby(checkout=latest.parent.parent),
                         [(older, 1), (latest, 1)])
        self.assertFalse(self.pref.exists())
        # An arbitrary parent can be requested directly when the old installation had a custom name.
        self.assertEqual(workspace.list_nearby(self.root / "unrelated", checkout=self.root / "nowhere"),
                         [(self.root / "unrelated" / "data" / "scorelab.sqlite", 1)])
