"""Validate human-reviewed glyph boxes and export consented examples for the mark reader."""

from collections import defaultdict
from io import BytesIO
import json
import os
from pathlib import Path

from PIL import Image

from research.feedback import fingerprint
from research.partitions import Families, family_aliases, real_split, work_partitions

from . import store
from .chords import normalize_symbol


def mark_checkpoint(data):
    pinned = os.environ.get("SCORELAB_MARK_MODEL")
    local = Path(data) / "models" / "staff-marks.npz"
    bundled = Path(__file__).resolve().parents[1] / "models" / "staff-marks.npz"
    return Path(pinned) if pinned else local if local.is_file() else bundled


def normalize_mark(mark):
    kind, value = mark["kind"], mark["value"].strip()
    x0, y0, x1, y1 = mark["box"]
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("A mark must have a box inside the selected crop.")
    if kind == "chord":
        value = normalize_symbol(value)
    elif kind == "clef" and value in ("treble", "bass", "alto", "tenor"):
        pass
    elif kind == "fermata" and value == "fermata":
        pass
    elif kind == "meter":
        parts = value.split("/")
        if len(parts) != 2 or not all(v.isascii() and v.isdigit() for v in parts):
            raise ValueError("Use a time signature such as 3/4.")
        beats, unit = map(int, parts)
        if not (1 <= beats <= 32 and unit in (1, 2, 4, 8, 16)):
            raise ValueError("Unsupported time signature.")
        value = f"{beats}/{unit}"
    else:
        raise ValueError("Unsupported staff mark.")
    return {"kind": kind, "value": value, "box": [x0, y0, x1, y1]}


def export_reviews(data, folder, *, split_counts=None):
    """Snapshot reviewed glyphs and hold out entire related works from recognizer fitting."""
    data, folder = Path(data), Path(folder)
    image_dir = folder / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    aliases = family_aliases(data)
    families, locations = Families(), Families()
    works, candidates = set(), []
    with store.connect(data) as db:
        db.execute("BEGIN")
        # A new edition can have different scans while still containing the original work.
        parents = dict(db.execute("""SELECT s.id, COALESCE(s.parent, d.parent_id)
            FROM scores s LEFT JOIN detached_editions d ON d.score_id=s.id"""))
        pages = db.execute("""SELECT id,score_id,png FROM pages WHERE EXISTS
            (SELECT 1 FROM region_mappings m WHERE m.page_id=pages.id AND m.verified=1
             AND m.consent=1 AND m.stale=0 AND m.mark_labels != '[]') ORDER BY id""")
        for page in pages:
            sid = ancestor = page["score_id"]
            while parents.get(ancestor):
                ancestor = parents[ancestor]
            work = "real:" + aliases.get(sid, aliases.get(ancestor, ancestor))
            works.add(work)
            families.link(work, ("edition", ancestor))
            with Image.open(BytesIO(page["png"])) as image:
                gray = image.convert("L")
                page_hash = fingerprint(gray)
                families.link(work, ("page", page_hash))
                for mapping in db.execute("""SELECT id,box,mark_labels FROM region_mappings
                    WHERE page_id=? AND verified=1 AND consent=1 AND stale=0
                    AND mark_labels!='[]' ORDER BY id""", (page["id"],)):
                    x0, y0, x1, y1 = json.loads(mapping["box"])
                    crop = gray.crop((x0, y0, x1, y1))
                    crop_hash = fingerprint(crop)
                    families.link(work, ("pixels", crop_hash))
                    key = crop_hash + ".png"
                    if not (image_dir / key).exists():
                        crop.save(image_dir / key)
                    for mark in json.loads(mapping["mark_labels"]):
                        a, b, c, d = mark["box"]
                        box = (round(a*crop.width), round(b*crop.height),
                               round(c*crop.width), round(d*crop.height))
                        absolute = (x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3])
                        if box[0] >= box[2] or box[1] >= box[3]:
                            continue  # Subpixel boxes have no trainable glyph.
                        location = (page_hash, absolute)
                        locations.link(location, (crop_hash, box))
                        glyph = crop.crop(box)
                        if glyph.getextrema()[0] != glyph.getextrema()[1]:
                            # Even on different backgrounds an exact glyph cannot serve as its own test.
                            families.link(work, ("glyph", fingerprint(glyph)))
                        origin = {"score_id":sid, "page_id":page["id"], "mapping_id":mapping["id"],
                                  "page_box":absolute}
                        candidates.append((location, work, {**mark, "image":"images/"+key}, origin))
    splits = work_partitions(families, ((work, real_split(work)) for work in works))
    # One physical target can appear in overlapping boxes or an identical crop on another page.
    # Consolidate after finding all duplicates so conflicting labels anywhere exclude that box.
    by_location = defaultdict(list)
    for location, work, row, origin in candidates:
        by_location[locations.root(location)].append((work, row, origin))
    counts = dict.fromkeys(("train", "val", "test"), 0)
    manifest = folder / "reviews.jsonl"
    with manifest.open("w", encoding="utf-8") as file:
        for location in sorted(by_location):
            matches = by_location[location]
            if len({(row["kind"], row["value"]) for _, row, _ in matches}) != 1:
                continue
            work, row, _ = matches[0]
            group = families.root(work)
            split = splits[group]
            file.write(json.dumps({**row, "group":group, "split":split,
                                   "provenance":[origin for _, _, origin in matches]}) + "\n")
            counts[split] += 1
    if split_counts is not None:
        split_counts.update(counts)
    return manifest, sum(counts.values())


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    file, count = export_reviews(args.data, args.output)
    print(f"{count} reviewed marks in {file}")
