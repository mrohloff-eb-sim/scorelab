"""Reproduce the fixed, manually labeled check of staff marks on real score pages.

Run from the checkout with `python -m research.mark_spotcheck`. The inputs are
existing example images. These reviewed labels are evaluation data only.
"""
import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image

from scanner.mark_reader import DEFAULT_MODEL, read_marks

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("clef", "meter", "chord", "fermata")
TOLERANCE = .045

# Crops are native-pixel (left, top, right, bottom) rectangles. Locations are
# fractions of the crop width: chord text starts at x, other symbols center on x.
CASES = (
    ("BhASOtUg.jpg", "first staff", (0,598,1390,820), (
         ("clef","treble",.020), ("meter","4/4",.090),
         ("chord","D",.114), ("chord","G",.354), ("chord","D",.495), ("chord","A",.574),
         ("chord","D",.679), ("chord","A",.798), ("chord","D",.860))),
    ("QPojHTbY.jpg", "first violin staff", (107,245,1408,391), (
         ("clef","treble",.035), ("meter","3/4",.078))),
    ("dUeqLfnA.jpg", "first upper staff", (138,271,1400,458), (
         ("clef","treble",.040), ("meter","4/4",.098))),
    ("dUeqLfnA.jpg", "first lower staff", (138,465,1400,584), (
         ("clef","bass",.040), ("meter","4/4",.098), ("clef","treble",.815), ("clef","bass",.955))),
    ("iAh5xygn.jpg", "first upper staff with chord diagrams", (127,265,1433,456), (
         ("clef","treble",.036), ("meter","4/4",.099),
         ("chord","Ab",.117), ("chord","Db/Ab",.331), ("chord","Ab",.760))),
    ("0MALeqFY.jpg", "horn staff beginning at bar 16", (133,860,1388,1015), (
         ("clef","treble",.034), ("fermata","fermata",.403), ("meter","4/4",.498))),
    ("0MALeqFY.jpg", "upper piano staff beginning at bar 20", (133,1142,1388,1303), (
         ("clef","treble",.040), ("fermata","fermata",.337))),
)

# These two works were withheld from development through the second freeze.
# The photo layout and print style resemble other pages in the supplied library.
FRESH = (
    ("OLixl1as.jpg", "first staff", (54,537,1395,760), (
         ("clef","treble",.041), ("meter","2/4",.095), ("chord","G",.188), ("chord","C",.563),
         ("chord","G",.692), ("chord","D",.759), ("chord","G",.857))),
    ("xjdHP7sU.jpg", "second staff", (0,816,1412,1056), (
         ("clef","treble",.020), ("chord","F",.421), ("chord","C",.648),
         ("chord","F",.716), ("chord","G",.783), ("chord","C",.875))),
)


def evaluate(checkpoint, cases):
    observations = []
    counts = {kind:dict(expected=0, matched=0, extra=0) for kind in KINDS}
    for filename, staff, crop, labels in cases:
        with Image.open(ROOT / "examples" / filename) as image:
            predictions = read_marks(image.crop(crop), checkpoint=checkpoint)
        remaining = list(labels)
        for kind, _, _ in labels:
            counts[kind]["expected"] += 1
        # A nearby repeated chord can satisfy only one of the printed symbols.
        for mark in sorted(predictions, key=lambda mark: -mark["confidence"]):
            eligible = [(abs(mark["x"] - x), i) for i, (kind, value, x) in enumerate(remaining)
                        if kind == mark["kind"] and value == mark["value"]]
            if eligible and min(eligible)[0] < TOLERANCE:
                remaining.pop(min(eligible)[1])
                counts[mark["kind"]]["matched"] += 1
            else:
                counts[mark["kind"]]["extra"] += 1
        observations.append(dict(file=filename, staff=staff, crop=crop, truth=labels,
                                 predictions=predictions, missed=remaining))
    for metric in counts.values():
        hits = metric["matched"]
        attempts = hits + metric["extra"]
        metric["recall"] = round(hits/metric["expected"], 3) if metric["expected"] else None
        metric["precision"] = round(hits/attempts, 3) if attempts else None
    return {"counts": counts, "cases": observations}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {
        "checkpoint_sha256": hashlib.sha256(args.model.read_bytes()).hexdigest(),
        # Proposal changes can alter results even for byte-identical classifier weights.
        "source_sha256": {
            module: hashlib.sha256((ROOT / module).read_bytes()).hexdigest()
            for module in ("scanner/mark_reader.py", "scanner/layout.py")
        },
        "scope": "Detected printed clefs, time signatures, chord symbols and fermatas on manually selected staff crops.",
        "metric": "Exact label and x within 4.5% of crop width; greedy one-to-one matching by confidence.",
        "original": {
            "use": "Seven crops from five works. Initial aggregate scores motivated a second training pass. "
                   "Repeat measurement on these crops is a regression check.",
            **evaluate(args.model, CASES)
        },
        "fresh": {
            "use": "Two crops from two additional works excluded from training and development. "
                   "The labels and crops were fixed before the final evaluation. Both are photographed songbook pages.",
            **evaluate(args.model, FRESH)
        }
    }
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({name:result[name]["counts"] for name in ("original","fresh")}, indent=2))
