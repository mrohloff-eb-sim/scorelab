"""Load a trained checkpoint and transcribe a single horizontal staff crop."""

from pathlib import Path
from typing import BinaryIO

import torch
from PIL import Image

from itertools import groupby

from .dataset import HEIGHT, HORIZONTAL_STRIDE, VOCAB, collapse_ctc, normalized_window, staff_gray
from .model import MODEL_FORMAT, StaffReader
from .rhythm import batch_tokens, measure_batches


def load_model(checkpoint: Path | BinaryIO, device="cpu") -> StaffReader:
    # A model is valid only with the exact alphabet and normalization it was trained on.
    saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
    if (saved.get("format") != MODEL_FORMAT or saved.get("vocab") != VOCAB
            or saved.get("image_height") != HEIGHT):
        raise ValueError(f"{checkpoint} has an incompatible model, vocabulary, or image height")
    model = StaffReader()
    model.load_state_dict(saved["weights"])
    normalization = saved.get("normalization", "resize-v1")
    if normalization not in ("resize-v1", "staff-lines-v2"):
        raise ValueError(f"Unknown staff image normalization {normalization!r}")
    model.align_staff = normalization == "staff-lines-v2"
    return model.to(device).eval()


@torch.inference_mode()
def read_symbols(image: Image.Image, model: StaffReader, *, centers=None) -> list[str]:
    """Read visible symbols, passing long staves through overlapping CNN/LSTM windows."""
    gray = staff_gray(image, model.align_staff)
    width = max(HORIZONTAL_STRIDE, round(gray.width * HEIGHT / gray.height))
    device = next(model.parameters()).device
    # Keep one owner for every global CTC frame and supply extra visual context
    # on both sides. Collapse only once: repeated pitches can straddle a seam.
    core, context = 1024, 128
    path = []
    for start in range(0, width - width % HORIZONTAL_STRIDE, core):
        end = min(start + core, width)
        left, right = max(0, start-context), min(width, end+context)
        pixels = normalized_window(gray, width, left, right)
        tensor = torch.from_numpy(pixels)[None, None].to(device)
        probs = model(tensor, torch.tensor([right-left]))
        first, stop = (start-left)//HORIZONTAL_STRIDE, (end-left)//HORIZONTAL_STRIDE
        path.extend(probs[first:stop, 0].argmax(dim=-1).tolist())
    if centers is not None:
        # Keep the location of each decoded CTC run so a reviewer can align
        # a detected chord or fermata with the closest visible musical event.
        start = 0
        for token_id, group in groupby(path):
            length = sum(1 for _ in group)
            if token_id:
                centers.append((start + length / 2) / len(path))
            start += length
    return collapse_ctc(path)


def scan_with_model(image: Image.Image, model: StaffReader, bar_ticks: int, following_capacities=(), *, clef="treble", marks=()):
    from .scan_context import exclude_header_ink, melody_image, sounding_tokens
    centers = []
    observed = read_symbols(melody_image(image,marks), model, centers=centers)
    observed, centers = exclude_header_ink(observed, centers, marks)
    observed = sounding_tokens(observed, clef)
    bars = measure_batches(observed, bar_ticks, following_capacities)
    return {"tokens": batch_tokens(bars), "observed_tokens": observed, "bars": bars, "bar_ticks": bar_ticks,
            "event_centers": [x for x, token in zip(centers, observed) if token != "|"]}


def predict_with_model(image: Image.Image, model: StaffReader, bar_ticks=16) -> list[str]:
    """Return editable tokens in the supplied meter (4/4 by default)."""
    return scan_with_model(image, model, bar_ticks)["tokens"]


def predict(image: Image.Image, checkpoint: Path, bar_ticks=16) -> list[str]:
    return predict_with_model(image, load_model(checkpoint), bar_ticks)
