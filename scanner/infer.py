"""Load a trained checkpoint and transcribe a single horizontal staff crop."""

from pathlib import Path
from typing import BinaryIO

import torch
from PIL import Image

from .dataset import HEIGHT, VOCAB, collapse_ctc, normalize_staff
from .model import MODEL_FORMAT, StaffReader


def load_model(checkpoint: Path | BinaryIO, device="cpu") -> StaffReader:
    # A model is valid only with the exact alphabet and normalization it was trained on.
    saved = torch.load(checkpoint, map_location="cpu", weights_only=True)
    if (saved.get("format") != MODEL_FORMAT or saved.get("vocab") != VOCAB
            or saved.get("image_height") != HEIGHT):
        raise ValueError(f"{checkpoint} has an incompatible model, vocabulary, or image height")
    model = StaffReader()
    model.load_state_dict(saved["weights"])
    return model.to(device).eval()


@torch.inference_mode()
def predict_with_model(image: Image.Image, model: StaffReader) -> list[str]:
    # One row and one channel form a minibatch of a single normalized staff.
    tensor = torch.from_numpy(normalize_staff(image))[None, None]
    device = next(model.parameters()).device
    probs = model(tensor.to(device), torch.tensor([tensor.shape[-1]]))
    return collapse_ctc(probs[:, 0].argmax(dim=-1).tolist())


def predict(image: Image.Image, checkpoint: Path) -> list[str]:
    """Convenience API. For many staff crops, load once and call predict_with_model."""
    return predict_with_model(image, load_model(checkpoint))
