import hashlib
from importlib.util import find_spec
from pathlib import Path
import random
import tempfile
import unittest

import numpy as np
from PIL import Image

from scanner.augment import _add_ink_dots, _stretch_and_shear, subtle
from scanner.dataset import HEIGHT, HORIZONTAL_STRIDE, MAX_STAFF_WIDTH, StaffExample, required_ctc_steps


class SubtleFilterTests(unittest.TestCase):
    def test_specks_are_sparse_faint_single_pixels_on_quiet_paper(self):
        paper = np.zeros((HEIGHT, 1600), dtype=np.float32)
        _add_ink_dots(paper, random.Random(31))
        dots = paper[paper > 0]
        self.assertEqual(len(dots), 8)
        self.assertTrue(np.all((dots >= .06) & (dots <= .12)))
        # A ruling line in every five-pixel patch makes all locations ineligible.
        lined = np.zeros_like(paper)
        lined[::3] = 1
        original = lined.copy()
        _add_ink_dots(lined, random.Random(31))
        np.testing.assert_array_equal(lined, original)

    def test_shear_preserves_edge_marks_on_long_staves(self):
        paper = np.zeros((HEIGHT, MAX_STAFF_WIDTH), dtype=np.float32)
        for rows in (slice(0, 3), slice(-3, None)):
            for columns in (slice(0, 4), slice(-4, None)):
                paper[rows, columns] = 1
        for dx in (-.75, .75):
            for dy in (-.75, .75):
                view = _stretch_and_shear(paper, 4014, dx, dy)
                self.assertEqual(view.shape, (HEIGHT, 4014))
                for rows in (slice(0, 4), slice(-4, None)):
                    for columns in (slice(0, 5), slice(-5, None)):
                        self.assertGreater(view[rows, columns].sum(), 6)

    def test_width_respects_repeated_ctc_targets_and_model_capacity(self):
        targets = ("D4:q", "D4:q", "D4:q", "|")
        minimum = required_ctc_steps(targets) * HORIZONTAL_STRIDE
        for width in (minimum-1, minimum, 512, MAX_STAFF_WIDTH):
            paper = np.zeros((HEIGHT, width), dtype=np.float32)
            for seed in range(12):
                view = subtle(paper, minimum, random.Random(seed))
                self.assertEqual((view.dtype, view.shape[0]), (np.float32, HEIGHT))
                self.assertGreaterEqual(view.min(), 0)
                self.assertLessEqual(view.max(), 1)
                if width < minimum:
                    # Preserve the invalid source so collate can surface its label error.
                    np.testing.assert_array_equal(view, paper)
                else:
                    self.assertGreaterEqual(view.shape[1], max(minimum, round(.98 * width)))
                    self.assertLessEqual(view.shape[1], min(MAX_STAFF_WIDTH, round(1.02 * width)))


@unittest.skipUnless(find_spec("torch"), "Install requirements-ml.txt to test the training loader")
class AugmentedLoaderTests(unittest.TestCase):
    def test_native_probe_is_repeatable_and_keeps_each_original_reference(self):
        from research.augmentation_probe import probe_rows

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "staff.png"
            paper = np.full((120, 420), 255, dtype=np.uint8)
            paper[28:76:9, 2:-2] = 0
            Image.fromarray(paper).save(path)
            source = path.read_bytes()
            row = StaffExample(path, ("G4:e", "|"), "tune", "test", "synthetic")
            outputs = []
            for name, seed in (("a", 19), ("b", 19), ("c", 47)):
                dest = root / name
                dest.mkdir()
                copy, = probe_rows([row], dest, seed)
                self.assertEqual((copy.tokens, copy.group, copy.split), (row.tokens, row.group, row.split))
                self.assertEqual(copy.image.parent, dest)
                outputs.append(copy.image.read_bytes())
            self.assertEqual(outputs[0], outputs[1])
            self.assertNotEqual(outputs[0], outputs[2])
            self.assertNotEqual(outputs[0], source)
            self.assertEqual(path.read_bytes(), source)

    def test_loads_fresh_views_and_replays_them_with_their_original_targets(self):
        from scanner.train import StaffDataset

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "excerpt.png"
            ink = np.full((HEIGHT, 184), 255, dtype=np.uint8)
            ink[20:40:4, 2:-2] = 0
            ink[22:28, 12:18] = 0
            Image.fromarray(ink).save(path)
            original_hash = hashlib.sha256(path.read_bytes()).digest()
            origin = {"ranges": [{"start": 2, "end": 6, "barline": False}]}
            examples = [StaffExample(path, ("D4:q",), f"work-{part}", part, "synthetic",
                                     origin, (3, 4)) for part in ("train", "val", "test")]
            dataset = StaffDataset(examples, augment=True, align=False)
            clean = StaffDataset(examples, augment=False, align=False)[0][0].numpy().copy()
            state = random.getstate()
            self.addCleanup(random.setstate, state)

            def visits():
                random.seed(62149)
                views = []
                for _ in range(16):
                    image, row = dataset[0]
                    self.assertIs(row, examples[0])
                    self.assertEqual((row.tokens, row.meter, row.crop_origin),
                                     (("D4:q",), (3, 4), origin))
                    self.assertFalse(np.shares_memory(image.numpy(), dataset.cache[0]))
                    views.append(image.numpy())
                return views

            first = visits()
            self.assertTrue(any(np.array_equal(item, clean) for item in first))
            self.assertGreater(len({item.tobytes() for item in first}), 5)
            for actual, replay in zip(first, visits()):
                np.testing.assert_array_equal(replay, actual)
            np.testing.assert_array_equal(dataset.cache[0], clean)
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), original_hash)
            # Even a mixed loader with augmentation enabled reads held-out pixels as captured.
            before = random.getstate()
            for index in (1, 2, 1, 2):
                image, row = dataset[index]
                np.testing.assert_array_equal(image.numpy(), clean)
                self.assertIs(row, examples[index])
            self.assertEqual(before, random.getstate())


if __name__ == "__main__":
    unittest.main()
