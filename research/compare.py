"""Compare synthetic, real and mixed training at a fixed budget on shared real scores.

From the project directory:
  python -m research.compare --manifest RUN/train-val.jsonl --manifest RUN/held-out.jsonl \
      --out results/ablation --epochs 20 --seed 17

Pass one complete labeled JSONL instead if its work/writer partitions are already
assigned. Real inputs default to source=verified and synthetic inputs to synthetic.
Use repeated --real-source and --synthetic-source for alternative source names.
"""

import argparse
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image

from research.feedback import fingerprint
from scanner.dataset import read_manifest


def _write_rows(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
                    encoding="utf-8")


def _save_json(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _collect(manifests, real_sources, synthetic_sources):
    if set(real_sources) & set(synthetic_sources):
        raise ValueError("A source must belong to only one domain.")
    family_splits, pixels = {}, {}
    pools = {"real": {"train": [], "val": [], "test": []}, "synthetic": {"train": []}}
    for manifest in manifests:
        for sample in read_manifest(manifest):
            if sample.source in real_sources:
                domain = "real"
            elif sample.source in synthetic_sources:
                domain = "synthetic"
            else:
                raise ValueError(f"Unclassified source {sample.source!r}; identify it with "
                                 "--real-source or --synthetic-source.")
            if family_splits.setdefault(sample.group, sample.split) != sample.split:
                raise ValueError(f"Family {sample.group!r} occurs in multiple splits.")
            with Image.open(sample.image) as image:
                digest = fingerprint(image)
            # Inspect decoded pixels, including excluded synthetic validation/test rows,
            # to catch re-encoded copies with identical decoded pixels under new paths.
            identity = (sample.group, sample.split, sample.tokens, domain, sample.source)
            if digest in pixels:
                if pixels[digest] != identity:
                    raise ValueError(f"Identical crop {sample.image} has conflicting labels, "
                                     "family, split or source. Reconcile the manifests.")
                continue
            pixels[digest] = identity
            if sample.split in pools[domain]:
                pools[domain][sample.split].append({
                    "image": str(sample.image), "tokens": list(sample.tokens),
                    "group": sample.group, "split": sample.split, "source": sample.source,
                    "crop_sha256": digest,
                })
    return pools


def prepare(manifests, out, *, seed=17, train_size=None, real_sources=("verified",),
            synthetic_sources=("synthetic",)):
    """Materialize three train/validation manifests and one real-only test manifest."""
    pools = _collect(manifests, real_sources, synthetic_sources)
    real, synthetic = pools["real"], pools["synthetic"]
    for split in ("val", "test"):
        if not real[split]:
            raise ValueError(f"No real {split} family. Supply independent real train, "
                             "validation and test families with their splits already assigned.")
    capacity = min(len(real["train"]), len(synthetic["train"]))
    count = capacity if train_size is None else train_size
    if not 2 <= count <= capacity:
        raise ValueError(f"Each arm needs the same training count and at least two unique "
                         f"crops per domain. Found {len(real['train'])} real and "
                         f"{len(synthetic['train'])} synthetic train crops; requested {count}.")

    def sampled(train_rows):
        # A hash order gives deterministic sampling without replacement across path orderings.
        return sorted(train_rows, key=lambda row: hashlib.sha256(
            f"{seed}/{row['crop_sha256']}".encode()).digest())[:count]

    real_train, synth_train = sampled(real["train"]), sampled(synthetic["train"])
    real_count = count // 2
    arms = {"synthetic-only": synth_train, "real-only": real_train,
            "mixed": real_train[:real_count] + synth_train[:count-real_count]}
    # Existing run files might include checkpoints evaluated against another test set.
    # An empty output directory keeps each experiment's logs, models and metrics together.
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"Choose an empty output directory for this experiment: {out}")
    out.mkdir(parents=True, exist_ok=True)
    validation = sorted(real["val"], key=lambda row: row["crop_sha256"])
    test = sorted(real["test"], key=lambda row: row["crop_sha256"])
    test_path = out/"real-test.jsonl"
    _write_rows(test_path, test)
    for name, train in arms.items():
        folder = out/name
        folder.mkdir()
        _write_rows(folder/"train-val.jsonl", train + validation)
    return {
        "train_crops_per_arm": count,
        "arms": {name: {"real": sum(row["source"] in real_sources for row in rows),
                        "synthetic": sum(row["source"] in synthetic_sources for row in rows),
                        "train_families": len({row["group"] for row in rows})}
                 for name, rows in arms.items()},
        "validation": {"crops": len(validation), "families": len({r["group"] for r in validation})},
        "test": {"crops": len(test), "families": len({r["group"] for r in test}),
                 "manifest_sha256": hashlib.sha256(test_path.read_bytes()).hexdigest()},
    }


def _commands(out, args, names):
    common = [sys.executable, "-m", "scanner.train", "--epochs", str(args.epochs),
              "--batch-size", str(args.batch_size), "--seed", str(args.seed),
              "--threads", str(args.threads), "--device", args.device, "--lr", str(args.lr)]
    commands = []
    # Finish all fitting before any test score is reported. Each subprocess starts fresh.
    for phase in ("train", "test"):
        for name in names:
            folder = out/name
            manifest = folder/"train-val.jsonl" if phase == "train" else out/"real-test.jsonl"
            cmd = [*common, "--manifest", str(manifest), "--output", str(folder/"model.pt")]
            if phase == "test":
                cmd.extend(["--evaluate-only", "--split", "test"])
            commands.append({"arm": name, "phase": phase, "argv": cmd})
    return commands


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", action="append", required=True, type=Path)
    parser.add_argument("--out", type=Path, required=True, help="empty directory for this run")
    parser.add_argument("--real-source", action="append", help="real source name (default: verified)")
    parser.add_argument("--synthetic-source", action="append", help="synthetic source name (default: synthetic)")
    parser.add_argument("--train-size", type=int, help="unique crops per arm (default: smaller available pool)")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--lr", type=float, default=.001)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--prepare-only", action="store_true", help="write manifests and commands without fitting")
    args = parser.parse_args(argv)
    if min(args.epochs, args.batch_size, args.threads) < 1 or args.lr <= 0:
        parser.error("Use positive epochs, batch size, threads, and learning rate.")
    out = args.out.resolve()
    try:
        plan = prepare(args.manifest, out, seed=args.seed, train_size=args.train_size,
                       real_sources=args.real_source or ["verified"],
                       synthetic_sources=args.synthetic_source or ["synthetic"])
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    plan.update(seed=args.seed, epochs=args.epochs, batch_size=args.batch_size,
                optimizer_updates_per_arm=math.ceil(plan["train_crops_per_arm"]/args.batch_size)*args.epochs)
    plan["commands"] = _commands(out, args, plan["arms"])
    _save_json(out/"plan.json", plan)
    if args.prepare_only:
        print(f"Prepared manifests and plan in {out}")
        return
    results = {}
    for step in plan["commands"]:
        arm, phase = step["arm"], step["phase"]
        log = out/arm/f"{phase}.log"
        with log.open("w", encoding="utf-8") as handle:
            proc = subprocess.run(step["argv"], cwd=Path(__file__).resolve().parents[1],
                                  stdout=handle, stderr=subprocess.STDOUT)
        if proc.returncode:
            parser.exit(1, f"{arm} {phase} failed with code {proc.returncode}. See {log}\n")
        if phase == "test":
            # The trainer writes one JSON record as its last line, after any library messages.
            results[arm] = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    _save_json(out/"metrics.json", {"test": plan["test"], "arms": results})
    print(f"Three-arm comparison complete: {out/'metrics.json'}")


if __name__ == "__main__":
    main()
