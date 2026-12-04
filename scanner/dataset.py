"""Training labels, image normalization, and validation of staff-crop manifests."""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


HEIGHT = 64
MIN_STAFF_HEIGHT = 4
MAX_STAFF_WIDTH = 4096
# Two horizontal pooling stages each halve the number of CTC time steps.
HORIZONTAL_STRIDE = 4
# Spelling matters for score editing. The vocabulary distinguishes F# from Gb.
PITCHES = [
    f"{pitch}{octave}"
    for octave in (4, 5)
    for pitch in ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb",
                  "G", "G#", "Ab", "A", "A#", "Bb", "B")
]
DURATIONS = ("e", "q", "h")
VOCAB = ["<blank>", "|"] + [
    f"{pitch}:{duration}" for pitch in [*PITCHES, "R"] for duration in DURATIONS
]
TOKEN_ID = {token: index for index, token in enumerate(VOCAB)}


@dataclass(frozen=True)
class StaffExample:
    image: Path
    tokens: tuple[str, ...]
    group: str
    split: str
    source: str
    crop_origin: dict | None = None
    meter: tuple[int, int] | None = None
    style: str | None = None


def read_manifest(path: Path) -> list[StaffExample]:
    """Reject ambiguous targets and train/evaluation leakage before any training."""
    examples = []
    groups = {}
    image_splits = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
            tokens, group, split = row["tokens"], row["group"], row["split"]
            if split not in ("train", "val", "test"):
                raise ValueError(f"unknown split {split!r}")
            if not isinstance(group, str) or not group.strip():
                raise ValueError("group must identify the original work")
            if not isinstance(tokens, list) or not tokens:
                raise ValueError("tokens must be a nonempty list")
            for token in tokens:
                if token not in TOKEN_ID or token == "<blank>":
                    raise ValueError(f"unsupported target token {token!r}")
            image = (path.parent / row["image"]).resolve()
            if not image.is_file():
                raise ValueError(f"missing image {image}")
            if groups.setdefault(group, split) != split:
                raise ValueError(f"group {group!r} occurs in multiple splits")
            if image_splits.setdefault(image, split) != split:
                raise ValueError(f"image {image} occurs in multiple splits")
            source = row.get("source", "")
            if not isinstance(source, str):
                raise ValueError("source must be a capture or dataset name")
            crop_origin = None
            if isinstance(row.get("parent_image"), str) and "box" in row and "ranges" in row:
                # The generator records exact geometry. Resolve the parent like the image
                # so its provenance survives writing a new manifest elsewhere.
                crop_origin = {"parent_image": str((path.parent / row["parent_image"]).resolve()),
                               "box": row["box"], "ranges": row["ranges"], "range_unit": "sixteenth"}
            meter = row.get("meter")
            if meter is not None and (not isinstance(meter, list) or len(meter) != 2 or
                    any(type(v) is not int for v in meter) or not 1 <= meter[0] <= 32 or
                    meter[1] not in (1, 2, 4, 8, 16)):
                raise ValueError("meter must contain a supported beat count and beat unit")
            examples.append(StaffExample(image, tuple(tokens), group, split, source, crop_origin,
                                         tuple(meter) if meter else None, row.get("style")))
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
    return examples


def staff_gray(image: Image.Image, align=False) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.height < MIN_STAFF_HEIGHT:
        raise ValueError("Select the full height of a five-line staff")
    if image.mode not in ("L", "RGB"):
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        white.alpha_composite(image)
        image = white
    gray = image.convert("L")
    if align:
        from .layout import align_staff_crop
        gray = align_staff_crop(gray)
    return gray


def normalized_window(gray, width, left, right):
    # All windows sample the same global pixel grid, including at a fractional
    # source-to-model scale. Only the requested strip is resized into memory.
    box = (left * gray.width / width, 0, right * gray.width / width, gray.height)
    window = gray.resize((right-left, HEIGHT), Image.Resampling.BILINEAR, box=box)
    return 1.0 - np.asarray(window, dtype=np.float32) / 255.0


def normalize_staff(image: Image.Image, align=False) -> np.ndarray:
    """Normalize one training sample. Training needs its entire CTC target in memory."""
    gray = staff_gray(image, align)
    width = max(4, round(gray.width * HEIGHT / gray.height))
    if width > MAX_STAFF_WIDTH:
        raise ValueError("Divide this training example into labeled passages")
    return normalized_window(gray, width, 0, width)


def required_ctc_steps(target: list[int]) -> int:
    # Equal adjacent target labels need an intervening blank on the CTC path.
    return len(target) + sum(left == right for left, right in zip(target, target[1:]))


def collapse_ctc(path: list[int]) -> list[str]:
    """Collapse adjacent repeated symbols, then discard blanks."""
    return [
        VOCAB[token] for index, token in enumerate(path)
        if token and (index == 0 or token != path[index - 1])
    ]


def edit_distance(actual, expected) -> int:
    """Unit-cost insertions, deletions, and substitutions over event tokens."""
    prev = list(range(len(expected) + 1))
    for i, actual_token in enumerate(actual, 1):
        current = [i]
        for j, expected_token in enumerate(expected, 1):
            current.append(min(current[-1] + 1, prev[j] + 1,
                               prev[j - 1] + (actual_token != expected_token)))
        prev = current
    return prev[-1]
