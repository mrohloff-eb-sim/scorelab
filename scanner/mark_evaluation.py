"""Measure recovery of human-confirmed glyphs on held-out works with partial annotations."""
from collections import defaultdict
import json
from pathlib import Path

from PIL import Image

from .mark_reader import read_marks


def _overlap(first, second):
    # IoU allows moderate disagreement about the boundary of small pen strokes.
    left, top = max(first[0], second[0]), max(first[1], second[1])
    right, bottom = min(first[2], second[2]), min(first[3], second[3])
    common = max(0, right - left) * max(0, bottom - top)
    first_area = (first[2] - first[0]) * (first[3] - first[1])
    second_area = (second[2] - second[0]) * (second[3] - second[1])
    return common / (first_area + second_area - common) if common else 0


def evaluate_reviews(checkpoint, reviews_path):
    """Match exact labels to boxes on held-out crops. Other ink may be unlabeled."""
    results = {split: {"expected": 0, "matched": 0, "recall": None} for split in ("val", "test")}
    by_image = defaultdict(list)
    if reviews_path is None:
        return results
    manifest = Path(reviews_path)
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row["split"] in results:
                by_image[(row["split"], manifest.parent / row["image"])].append(row)
    for (split, path), truth in by_image.items():
        with Image.open(path) as image:
            guesses = read_marks(image, checkpoint)
        # One prediction can recover at most one label. Match the closest box first.
        eligible = sorted(((_overlap(a["box"], b["box"]), i, j)
                           for i, a in enumerate(truth) for j, b in enumerate(guesses)
                           if a["kind"] == b["kind"] and a["value"] == b["value"]), reverse=True)
        found, used = set(), set()
        for iou, i, j in eligible:
            if iou >= .25 and i not in found and j not in used:
                found.add(i)
                used.add(j)
        results[split]["expected"] += len(truth)
        results[split]["matched"] += len(found)
    for counts in results.values():
        if counts["expected"]:
            counts["recall"] = round(counts["matched"] / counts["expected"], 4)
    return results
