"""Warm-start the melody CTC on synthetic marked staves and replay its original task.

Run from the checkout with python -m research.adapt_melody --out data/adapt-melody.
The original checkpoint is only read. No uploaded score or real example enters training.
"""
import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image, __version__ as pillow_version
import torch
from torch.utils.data import DataLoader

from app.notation import import_xml
from scanner.dataset import edit_distance, read_manifest
from scanner.generate import METERS, _melody, _render
from scanner.infer import load_model, read_symbols
from scanner.mark_reader import DEFAULT_MODEL, read_marks
from scanner.mark_samples import staff_scene
from scanner.scan_context import exclude_header_ink, melody_image, prefer_marked_melody
from scanner.model import output_lengths
from scanner.train import StaffDataset, collate, evaluate, save_checkpoint

ROOT = Path(__file__).resolve().parents[1]
SEED = 1_940_300_100
COUNTS = {"train":128, "val":32, "test":64}
SOURCES = ("replay", "marked")
# Fixed acceptance budget: at most two percentage points of legacy SER regression.
MAX_REPLAY_INCREASE = .02


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def corpus_digest(examples):
    # Rendering can vary with platform fonts. Hash the exact PNGs used for this run.
    fingerprint = hashlib.sha256()
    for row in sorted(examples, key=lambda x: x.group):
        fingerprint.update(row.group.encode("ascii"))
        fingerprint.update(bytes.fromhex(checksum(row.image)))
    return fingerprint.hexdigest()


def family(tokens):
    # A missing right barline doesn't turn the same melody into a different work.
    canonical = list(tokens)
    if canonical[-1] != "|":
        canonical.append("|")
    return hashlib.sha256(" ".join(canonical).encode()).hexdigest()[:20]


def partition(group):
    # Match the original generator's permanent family partitions.
    bucket = int(group[:8], 16) % 100
    return "test" if bucket < 10 else "val" if bucket < 20 else "train"


def make_corpus(out):
    manifest = out / "manifest.jsonl"
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    excluded = set((ROOT / "scanner/legacy_families.txt").read_text().splitlines())
    used = set()
    rows = []
    for split_index, (split, needed) in enumerate(COUNTS.items()):
        for source_index, source in enumerate(SOURCES):
            count = 0
            seed = SEED + 100_000 * split_index + 40_000 * source_index
            while count < needed:
                seed += 1
                rng = random.Random(seed)
                if source == "marked":
                    # The target is a pitch at a staff position. The independent clef
                    # reader later translates it to the sounding pitch in the score.
                    image, _ = staff_scene(seed, heldout=split != "train")
                    tokens = image.info["position_tokens"]
                else:
                    meter = rng.choice(METERS)
                    tokens = _melody(rng, meter)
                    if len(tokens) > 24:
                        continue
                group = family(tokens)
                if group in used or group in excluded or partition(group) != split:
                    continue
                if source == "replay":
                    image = _render(tokens, seed, count % 2, meter)
                used.add(group)
                path = Path("images") / f"{group}.png"
                image.save(out / path)
                rows.append(dict(image=str(path), source=source, split=split, tokens=tokens, group=group, render_seed=seed))
                count += 1
    manifest.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    return manifest


def errors(metrics):
    return {source: metrics["by_source"][source]["symbol_error_rate"] for source in SOURCES}


def exemplar(model):
    # The supplied staff image is paired with standard MusicXML; its final barline is visible.
    score = import_xml((ROOT / "examples/staff.musicxml").read_bytes())
    target = [token for bar in score["measures"] for token in (*bar["tokens"], "|")]
    with Image.open(ROOT / "examples/staff.png") as image:
        prediction = read_symbols(image, model)
    return dict(reference=target, prediction=prediction, token_edits=edit_distance(prediction, target),
                exact_staves=int(target == prediction), staves=1)


def integrated_metrics(heldout, baseline, selected, mark_checkpoint):
    """Exact deployed image/mask/CTC/filter pipeline, stopping before meter fitting.

    Position-token error tests optical recognition independently of the clef selection
    in the score editor. Both checkpoints and the routing rule see the identical marks.
    """
    mark_hash = checksum(mark_checkpoint)
    modules = ("mark_reader.py", "layout.py", "scan_context.py", "infer.py", "dataset.py", "model.py")
    source_hashes = {f"scanner/{name}": checksum(ROOT / "scanner" / name) for name in modules}
    sources = {}
    routing = Counter()
    bundled = ROOT / "examples/staff.png"
    demo = exemplar(baseline)
    rows = [(row.source, row.image, row.tokens) for row in heldout]
    rows.append(("bundled_example", bundled, demo["reference"]))
    for source, file, reference in rows:
        with Image.open(file) as image:
            marks = read_marks(image, checkpoint=mark_checkpoint)
            cleaned = melody_image(image, marks)
            route_marked = prefer_marked_melody(marks)
            routing[(source, route_marked)] += 1
            predicted = {}
            for role, model in (("parent", baseline), ("adapted", selected)):
                centers = []
                tokens = read_symbols(cleaned, model, centers=centers)
                predicted[role], _ = exclude_header_ink(tokens, centers, marks)
            predicted["routed"] = predicted["adapted" if route_marked else "parent"]
        for role, tokens in predicted.items():
            metrics = sources.setdefault(source, {}).setdefault(role, Counter())
            metrics["staves"] += 1
            metrics["reference_tokens"] += len(reference)
            metrics["token_edits"] += edit_distance(tokens, reference)
            metrics["exact_staves"] += tuple(tokens) == tuple(reference)
    for choices in sources.values():
        for metrics in choices.values():
            metrics["symbol_error_rate"] = metrics["token_edits"] / metrics["reference_tokens"]
    if checksum(mark_checkpoint) != mark_hash or any(checksum(ROOT / file) != value for file, value in source_hashes.items()):
        raise ValueError("The scanner changed during evaluation. Repeat with fixed weights and code.")
    return dict(mark_checkpoint_sha256=mark_hash, inference_source_sha256=source_hashes, scores=sources,
                routed_to_adapted={source: routing[(source, True)] for source in sources},
                stage="raw crop -> detected marks -> accessory ink repair -> CTC -> header filter; before meter fitting",
                labels="treble-coordinate staff positions; sounding pitch uses the editor's separately confirmed clef",
                policy="bundled default only; accept mark confidence >= 0.80 and chord/fermata, non-treble clef, or meter outside the replay generator's 2/4, 3/4, 4/4, 3/8, 6/8",
                vocabulary="same fixed CTC vocabulary and durations as the parent")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parent", type=Path, default=ROOT / "models/synthetic-baseline.pt")
    parser.add_argument("--mark-checkpoint", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--integration-only", action="store_true", help="repeat the integrated check from an existing run, without retraining")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    candidate = args.out / "adapted-melody.pt"
    if candidate.resolve() == args.parent.resolve():
        parser.error("Choose an output directory separate from the parent checkpoint.")
    torch.set_num_threads(2)
    if args.integration_only:
        report_path = args.out / "melody-adaptation.json"
        report = json.loads(report_path.read_text())
        manifest = args.out / "manifest.jsonl"
        if (checksum(args.parent) != report["parent_sha256"] or checksum(candidate) != report["candidate_sha256"] or
                checksum(manifest) != report["manifest_sha256"]):
            parser.error("Use the original melody checkpoints and manifest for this run.")
        rows = read_manifest(manifest)
        if corpus_digest(rows) != report["corpus_png_sha256"]:
            parser.error("The generated crops differ from the original run.")
        heldout = [row for row in rows if row.split == "test"]
        report["integration"] = integrated_metrics(heldout, load_model(args.parent), load_model(candidate), args.mark_checkpoint)
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        return
    torch.manual_seed(SEED)
    np.random.seed(SEED)
    random.seed(SEED)
    print("Rendering independent synthetic work families", flush=True)
    manifest = make_corpus(args.out)
    examples = read_manifest(manifest)
    training = [r for r in examples if r.split == "train"]
    validation = [r for r in examples if r.split == "val"]
    heldout = [r for r in examples if r.split == "test"]
    config = SimpleNamespace(epochs=3, seed=SEED, batch_size=8, lr=.0002, device="cpu",
                             threads=2, review_repeats=1, augmentation="none")
    model = load_model(args.parent)
    parent_validation = evaluate(model, validation)
    parent_errors = errors(parent_validation)
    dataset = StaffDataset(training, align=model.align_staff)
    loader = DataLoader(dataset, batch_size=config.batch_size, shuffle=True, collate_fn=collate)
    criterion = torch.nn.CTCLoss(blank=0)
    optimizer = torch.optim.AdamW(model.parameters(), lr=config.lr)
    parent_hash, manifest_hash = checksum(args.parent), checksum(manifest)
    history, best = [], None
    print("Parent validation", parent_errors, flush=True)
    for epoch in range(1, config.epochs + 1):
        model.train()
        for images, widths, labels, sizes, _ in loader:
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(model(images, widths), labels, output_lengths(widths), sizes)
            if not torch.isfinite(loss):
                raise ValueError("Nonfinite CTC loss.")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5)
            optimizer.step()
        metric = evaluate(model, validation)
        rates = errors(metric)
        # Work-level validation alone selects the candidate, weighting the domains equally.
        # Prefer epochs within the legacy guard; report an unsuccessful run transparently.
        rank = (rates["replay"] > parent_errors["replay"] + MAX_REPLAY_INCREASE, sum(rates.values()))
        history.append(dict(epoch=epoch, validation=metric))
        if best is None or rank < best[0]:
            best = (rank, epoch, rates)
            save_checkpoint(candidate, model, config, epoch, manifest_hash, parent_hash)
        print("Epoch", epoch, rates, flush=True)
    baseline, selected = load_model(args.parent), load_model(candidate)
    old_test, new_test = evaluate(baseline, heldout), evaluate(selected, heldout)
    old_example, new_example = exemplar(baseline), exemplar(selected)
    test_rates, reference = errors(new_test), errors(old_test)
    # This gate decides release only. Held-out observations never choose an epoch.
    accepted = (not best[0][0] and best[2]["marked"] < parent_errors["marked"] and
                sum(best[2].values()) < sum(parent_errors.values()) and
                test_rates["marked"] < reference["marked"] and
                test_rates["replay"] <= reference["replay"] + MAX_REPLAY_INCREASE and
                sum(test_rates.values()) < sum(reference.values()) and
                new_example["token_edits"] <= old_example["token_edits"])
    report = dict(experiment="synthetic-marked-staff-melody-adaptation-v1", config=vars(config),
                  parent_sha256=parent_hash, candidate_sha256=checksum(candidate), manifest_sha256=manifest_hash,
                  split_work_counts=dict(Counter(r.split for r in examples)), unique_work_count=len(examples),
                  data="one synthetic crop per token-sequence family; evaluation uses the held-out mark renderer font palette, which shares its built-in fallback with the training palette",
                  corpus_png_sha256=corpus_digest(examples), pillow_version=pillow_version,
                  torch_version=str(torch.__version__), selection="minimize the sum of domain validation SERs, preferring legacy SER within 0.02 of the parent",
                  acceptance="marked token error must improve and mean domain SER must fall on validation and test; replay SER may rise by at most 0.02; bundled example must not worsen",
                  parent_validation=parent_validation, history=history, selected_epoch=best[1],
                  parent_test=old_test, selected_test=new_test, parent_example=old_example, selected_example=new_example,
                  accepted=bool(accepted),
                  integration=integrated_metrics(heldout, baseline, selected, args.mark_checkpoint))
    (args.out / "melody-adaptation.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Final held-out", reference, test_rates, "example", new_example["token_edits"], "release", accepted, flush=True)


if __name__ == "__main__":
    main()
