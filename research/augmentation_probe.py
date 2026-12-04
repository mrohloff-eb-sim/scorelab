"""Compare saved scanners on the same mildly distorted copies of held-out crops."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import random
import tempfile

import numpy as np
from PIL import Image
import torch

from scanner.augment import distort
from scanner.dataset import HEIGHT, read_manifest, staff_gray
from scanner.infer import load_model
from scanner.train import evaluate


def probe_rows(rows, folder, seed):
    rng = random.Random(seed)
    copies = []
    for index, row in enumerate(rows):
        with Image.open(row.image) as original:
            gray = staff_gray(original)
        ink = 1 - np.asarray(gray, dtype=np.float32) / 255
        # Scale the speck size and the shear to the source photograph. The scanner
        # still has to find the staff and read the perturbed crop from scratch.
        view = distort(ink, 1, max(1, round(gray.width * 1.02)), rng, gray.height / HEIGHT)
        path = folder / f"{index}.png"
        Image.fromarray(np.rint((1 - view) * 255).astype(np.uint8)).save(path)
        copies.append(replace(row, image=path))
    return copies


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--checkpoints", type=Path, nargs="+", required=True)
    parser.add_argument("--split", choices=("val", "test"), default="test")
    parser.add_argument("--seed", type=int, default=81723)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args(argv)
    torch.set_num_threads(args.threads)
    rows = [row for row in read_manifest(args.manifest) if row.split == args.split]
    with tempfile.TemporaryDirectory() as temp:
        copies = probe_rows(rows, Path(temp), args.seed)
        for checkpoint in args.checkpoints:
            metrics = evaluate(load_model(checkpoint), copies)
            print(json.dumps({"checkpoint": str(checkpoint), "probe_seed": args.seed,
                              "split": args.split, **metrics}), flush=True)


if __name__ == "__main__":
    main()
