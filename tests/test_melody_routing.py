"""Preserve local training choices when selecting the bundled marked-staff reader."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import main


class ScanRoutingTests(unittest.TestCase):
    def test_explicit_and_promoted_weights_take_precedence(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            base, marked, local = (root / n for n in ("base.pt", "marks.pt", "active.pt"))
            marked.touch()
            marks = [{"kind": "fermata", "value": "fermata", "confidence": .95}]
            with patch.object(main, "_demo_model", base), patch.object(main, "_marked_melody", marked):
                # An operator may intentionally pin the original bundled baseline by its path.
                with patch.dict(os.environ, {"SCORELAB_MODEL": str(base)}):
                    self.assertEqual(main.melody_for_scan(base, marks), base)
                with patch.dict(os.environ):
                    os.environ.pop("SCORELAB_MODEL", None)
                    self.assertEqual(main.melody_for_scan(local, marks), local)
                    self.assertEqual(main.melody_for_scan(base, []), base)
                    self.assertEqual(main.melody_for_scan(base, marks), marked)
                    marked.unlink()
                    self.assertEqual(main.melody_for_scan(base, marks), base)
