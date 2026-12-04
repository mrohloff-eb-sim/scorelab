"""Train or evaluate the independent, staff-level PyTorch CTC recognizer."""

import argparse
import hashlib
import json
import os
import random
import secrets
import tempfile
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from torch.utils.data import DataLoader, Dataset, Subset

from .augment import PROFILES
from .dataset import (HEIGHT, HORIZONTAL_STRIDE, TOKEN_ID, VOCAB, edit_distance, normalize_staff,
                      read_manifest, required_ctc_steps)
from .infer import load_model, read_symbols
from .model import MODEL_FORMAT, StaffReader, output_lengths


class StaffDataset(Dataset):
    def __init__(self, examples, augment=False, align=True):
        self.examples = examples
        # Preserve the boolean dataset API while allowing an explicit replay profile.
        if isinstance(augment, bool):
            augment = "subtle" if augment else "none"
        self.transform = PROFILES[augment]
        self.align = align
        self.cache = {}
        self.cache_bytes = 0

    def __len__(self):
        return len(self.examples)

    def __getitem__(self, index):
        row = self.examples[index]
        array = self.cache.get(index)
        if array is None:
            with Image.open(row.image) as image:
                array = normalize_staff(image, self.align)
            if self.cache_bytes + array.nbytes <= 128*1024**2:
                self.cache[index] = array
                self.cache_bytes += array.nbytes
        if self.transform and row.split == "train":
            # Only the clean image enters the cache. Subset repeats and later
            # epochs get new views, paired with the original immutable target.
            array = self.transform(array, required_ctc_steps(row.tokens) * HORIZONTAL_STRIDE)
        return torch.from_numpy(array), row


def collate(items):
    """Pad only the image width. CTC and decoding receive each true length."""
    widths = torch.tensor([pixels.shape[1] for pixels, _ in items], dtype=torch.long)
    batch = torch.zeros(len(items), 1, HEIGHT, int(widths.max()), dtype=torch.float32)
    labels = []
    sizes = []
    for i, (pixels, row) in enumerate(items):
        batch[i, 0, :, :pixels.shape[1]] = pixels
        target = [TOKEN_ID[token] for token in row.tokens]
        if required_ctc_steps(target) > int(output_lengths(widths[i])):
            raise ValueError(f"{row.image}: too few horizontal frames for its target sequence")
        labels.extend(target)
        sizes.append(len(target))
    return batch, widths, torch.tensor(labels), torch.tensor(sizes), [row for _, row in items]


def evaluate(model, examples):
    """Score the same pixel-to-symbol path as a scan, including any window boundaries."""
    counts = {}
    groups = {}
    with torch.inference_mode():
        model.eval()
        for row in examples:
            with Image.open(row.image) as image:
                predicted = read_symbols(image, model)
            source = row.source or "unspecified"
            groups.setdefault(source, set()).add(row.group)
            metric = counts.setdefault(source, [0, 0, 0, 0])
            metric[0] += edit_distance(predicted, row.tokens)
            metric[1] += len(row.tokens)
            metric[2] += tuple(predicted) == row.tokens
            metric[3] += 1
    if not counts:
        raise ValueError("the requested evaluation split is empty")

    def summarize(totals):
        errors, symbols, exact, staves = totals
        return {"staves": staves, "exact_staves": exact, "reference_tokens": symbols, "token_edits": errors,
                "symbol_error_rate": errors / symbols, "exact_staff_rate": exact / staves}

    overall = [sum(column) for column in zip(*counts.values())]
    return {**summarize(overall), "groups": len(set.union(*groups.values())),
            "by_source": {key: {**summarize(v), "groups": len(groups[key])} for key, v in counts.items()}}


def save_checkpoint(path, model, args, epoch, data_hash, parent_hash=None):
    # Publish a complete checkpoint in one rename so readers never see half a model.
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        part = Path(handle.name)
    try:
        torch.save({
            "format": MODEL_FORMAT, "image_height": HEIGHT, "vocab": VOCAB,
            "normalization": "staff-lines-v2" if model.align_staff else "resize-v1",
            "weights": model.state_dict(), "epoch": epoch, "seed": args.seed,
            "manifest_sha256": data_hash, "parent_sha256": parent_hash,
            "torch_version": str(torch.__version__),
            "training": {"batch_size": args.batch_size, "learning_rate": args.lr,
                         "device": args.device, "threads": args.threads, "review_repeats": args.review_repeats,
                         "augmentation": args.augmentation},
        }, part)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def main(argv=None, on_epoch=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="checkpoint to write or evaluate")
    parser.add_argument("--init-checkpoint", type=Path, help="fine-tune validated weights from this checkpoint")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--seed", type=int, help="replay initialization, augmentation and batch order")
    parser.add_argument("--augmentation", choices=PROFILES, default="subtle",
                        help="on-load training filters (legacy replays the original recipe)")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--review-repeats", type=int, default=1,
                        help="maximum visits per reviewed training crop per epoch; additional visits capped at 20%% of the epoch")
    parser.add_argument("--lr", type=float, default=0.001)
    parser.add_argument("--normalization", choices=["resize-v1", "staff-lines-v2"], default="staff-lines-v2",
                        help="vertical alignment used during fitting; evaluation reads it from the checkpoint")
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--evaluate-only", action="store_true")
    parser.add_argument("--split", choices=["train", "val", "test"], default="test",
                        help="subset to score with --evaluate-only")
    args = parser.parse_args(argv)
    if min(args.epochs, args.batch_size, args.threads, args.review_repeats) < 1 or args.lr <= 0:
        parser.error("epochs, batch size, threads, and learning rate must be positive")
    if args.init_checkpoint and (args.evaluate_only or args.init_checkpoint.resolve() == args.output.resolve()):
        parser.error("--init-checkpoint requires training to a separate output checkpoint")

    # Keep initialization and ordering reproducible on the same runtime and device.
    if args.seed is None:
        args.seed = secrets.randbits(32)
    random.seed(args.seed)
    np.random.seed(args.seed % 2**32)
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    rows = read_manifest(args.manifest)

    if args.evaluate_only:
        model = load_model(args.output, args.device)
        result = {"split": args.split, **evaluate(model, (r for r in rows if r.split == args.split))}
        print(json.dumps(result), flush=True)
        return result

    training = [r for r in rows if r.split == "train"]
    if not training:
        raise ValueError("manifest has no 'train' examples")
    align = args.normalization == "staff-lines-v2"
    dataset = StaffDataset(training, augment=args.augmentation, align=align)
    reviewed = [i for i, row in enumerate(training) if row.source == "verified"]
    extra = min(len(training)//4, len(reviewed)*(args.review_repeats-1))
    if extra:
        random.shuffle(reviewed)
        indices = list(range(len(training))) + [reviewed[i % len(reviewed)] for i in range(extra)]
        dataset = Subset(dataset, indices)
    train_loader = DataLoader(dataset, batch_size=args.batch_size,
                              shuffle=True, collate_fn=collate, generator=torch.Generator().manual_seed(args.seed))
    validation = [r for r in rows if r.split == "val"]
    data_hash = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    # Fine-tuning reuses the weights with a fresh optimizer. Record the exact parent for comparisons.
    parent_hash = None
    if args.init_checkpoint:
        parent_hash = hashlib.sha256(args.init_checkpoint.read_bytes()).hexdigest()
        model = load_model(args.init_checkpoint, args.device)
    else:
        model = StaffReader().to(args.device)
    model.align_staff = align
    loss_fn = torch.nn.CTCLoss(blank=0)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    best = None
    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for images, widths, targets, sizes, _ in train_loader:
            optimizer.zero_grad(set_to_none=True)
            log_probs = model(images.to(args.device), widths)
            loss = loss_fn(log_probs, targets.to(args.device), output_lengths(widths), sizes)
            if not torch.isfinite(loss):
                raise ValueError("nonfinite CTC loss; inspect the samples and learning rate")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            optimizer.step()
            total_loss += loss.item() * images.shape[0]
        average = total_loss / len(train_loader.dataset)
        metrics = evaluate(model, validation) if validation else None
        # Select by held-out validation error when available; the test set stays unseen.
        score = (metrics["symbol_error_rate"], average) if metrics else (average,)
        improved = best is None or score < best
        if improved:
            save_checkpoint(args.output, model, args, epoch, data_hash, parent_hash)
            best = score
        event = {"epoch": epoch, "seed": args.seed, "train_loss": average, "validation": metrics,
                 "saved_checkpoint": improved}
        print(json.dumps(event), flush=True)
        if on_epoch:
            on_epoch(event)


if __name__ == "__main__":
    main()
