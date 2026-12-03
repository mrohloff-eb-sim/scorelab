"""Generate reproducible synthetic treble-staff crops and labeled JSONL rows.

Run from the project directory with python -m scanner.generate --out data/demo.
Synthetic print and camera-like variants share the split of their original melody.
"""

import argparse
import hashlib
import json
import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

PITCHES = ("C4", "D4", "E4", "F4", "G4", "A4", "B4", "C5", "D5", "E5", "F5", "G5", "A5")
TICKS = {"e": 1, "q": 2, "h": 4}


def _melody(rng):
    # Work in eighth-note units so every generated measure fills four beats.
    tokens = []
    for _ in range(rng.choice((1, 1, 2))):
        remaining = 8
        while remaining:
            durations = [name for name, ticks in TICKS.items() if ticks <= remaining]
            duration = rng.choice(durations)
            pitch = "R" if rng.random() < 0.13 else rng.choice(PITCHES)
            tokens.append(f"{pitch}:{duration}")
            remaining -= TICKS[duration]
        tokens.append("|")
    return tokens


class _Pen:
    def __init__(self, image, ink, scale):
        # Supersampling lets stems and slanted heads survive resizing and rotation.
        self.draw = ImageDraw.Draw(image)
        self.ink = ink
        self.scale = scale

    def points(self, coords):
        return [(round(x * self.scale), round(y * self.scale)) for x, y in coords]

    def line(self, coords, width=1.3):
        self.draw.line(self.points(coords), fill=self.ink,
                       width=max(1, round(width * self.scale)), joint="curve")

    def polygon(self, coords, fill=None):
        self.draw.polygon(self.points(coords), fill=self.ink if fill is None else fill)


def _ellipse(x, y, radius_x, radius_y, tilt=-0.31):
    # Tilt the notehead around its center in screen coordinates.
    coords = []
    for i in range(32):
        angle = math.tau * i / 32
        a, b = radius_x * math.cos(angle), radius_y * math.sin(angle)
        coords.append((x + a * math.cos(tilt) - b * math.sin(tilt),
                       y + a * math.sin(tilt) + b * math.cos(tilt)))
    return coords


def _clef(pen, x, g_line, gap):
    # Trace the G-clef loop around the second line from the bottom.
    shape = [(.15, 2.45), (-.27, 2.42), (-.42, 2.14), (-.27, 1.94),
             (-.05, 2.03), (.03, 2.20), (.26, 2.22), (.45, 1.95),
             (.42, 1.48), (-.24, -2.72), (-.18, -3.32), (.05, -3.75),
             (.25, -3.88), (.43, -3.59), (.39, -3.05), (.12, -2.57),
             (-.53, -1.93), (-1.02, -1.34), (-1.20, -.78), (-1.15, -.17),
             (-.80, .38), (-.30, .65), (.25, .69), (.75, .48),
             (1.00, .08), (.96, -.35), (.69, -.69), (.28, -.84),
             (-.19, -.74), (-.47, -.46), (-.53, -.13), (-.39, .13),
             (-.15, .24)]
    pen.line([(x + a * gap, g_line + b * gap) for a, b in shape], .23 * gap)


def _rest(pen, x, mid, g, duration):
    # The half rest sits on the middle staff line; the two shorter rests have tails.
    if duration == "h":
        pen.polygon([(x-.65*g, mid), (x+.65*g, mid), (x+.65*g, mid-.45*g),
                     (x-.65*g, mid-.45*g)])
    elif duration == "q":
        path = [(-.26,-1.30), (.49,-.65), (.05,-.10), (.49,.46),
                (-.14,.28), (-.38,.49), (-.12,1.10), (-.62,.66),
                (-.57,.28), (-.18,.06), (.02,.04), (-.49,-.42), (.04,-.87)]
        pen.polygon([(x+a*g, mid+b*g) for a,b in path])
    else:
        pen.polygon(_ellipse(x-.35*g, mid-.38*g, .34*g, .31*g))
        pen.line([(x-.39*g, mid-.39*g), (x-.12*g, mid-.13*g),
                  (x+.24*g, mid-.23*g), (x+.53*g, mid-.59*g),
                  (x-.10*g, mid+1.14*g)], .18*g)


def _flag(pen, x, y, gap, up):
    # A single curved flag points back toward the head of an isolated eighth note.
    sign = 1 if up else -1
    offsets = [(0,0), (.35,.36), (.85,.77), (1.01,1.23),
               (.92,1.62), (.69,1.87), (.78,1.36), (.63,1.07), (.29,.84), (0,.74)]
    pen.polygon([(x+a*gap, y+sign*b*gap) for a,b in offsets])


def _render(tokens, seed, variant):
    rng = random.Random(seed)
    g = rng.choice((8, 9, 10))
    top = 3.2*g + rng.uniform(-1, 1)
    left = rng.randint(8, 13)
    x = left + 6.7*g
    beat = 0
    events = []
    for token in tokens:
        if token == "|":
            events.append((token, x, None, beat))
            x += 2.0*g
            beat = 0
            continue
        pitch, duration = token.split(":")
        # E4 lies on the bottom line, C4 on the first ledger below.
        y = None if pitch == "R" else top + (5-PITCHES.index(pitch)/2)*g
        events.append((token, x, y, beat))
        x += g * ({"e": 2.35, "q": 2.8, "h": 3.35}[duration] + rng.uniform(-.12, .12))
        beat += TICKS[duration]
    right = events[-1][1]
    width, height = math.ceil(right+left), math.ceil(top+7.7*g)
    scale = 3
    paper = rng.randint(241, 255)
    img = Image.new("L", (width*scale, height*scale), paper)
    pen = _Pen(img, rng.randint(7, 42), scale)
    for line in range(5):
        y = top + line*g
        pen.line([(left, y), (right, y)], rng.uniform(.72, 1.0))
    _clef(pen, left+1.7*g, top+3*g, g)
    # A stacked 4/4 explicitly identifies the measure length in each staff crop.
    for y in (top, top+2*g):
        fx = left+4.25*g
        pen.line([(fx+.3*g,y+.12*g),(fx-.6*g,y+1.18*g),(fx+.48*g,y+1.18*g)], .21*g)
        pen.line([(fx+.23*g,y+.22*g),(fx+.23*g,y+1.75*g)], .23*g)

    i = 0
    while i < len(events):
        token, x, y, beat = events[i]
        if token == "|":
            pen.line([(x,top), (x,top+4*g)], .15*g)
            i += 1
            continue
        pitch, duration = token.split(":")
        if pitch == "R":
            _rest(pen, x, top+2*g, g, duration)
            i += 1
            continue
        # Beam eighth notes together when they occupy the same quarter-note beat.
        pair = (duration == "e" and beat % 2 == 0 and i+1 < len(events)
                and events[i+1][0].endswith(":e") and events[i+1][2] is not None)
        notes = events[i:i+(2 if pair else 1)]
        up = sum(note[2] for note in notes)/len(notes) > top+2*g
        anchor = min(note[2] for note in notes) if up else max(note[2] for note in notes)
        stem_base = anchor + (-3.15 if up else 3.15)*g
        beam = []
        for tok, nx, ny, _ in notes:
            if tok.startswith("C4:"):
                pen.line([(nx-.93*g,ny),(nx+.93*g,ny)], .13*g)
            pen.polygon(_ellipse(nx, ny, .64*g, .43*g))
            if duration == "h":
                pen.polygon(_ellipse(nx, ny, .40*g, .20*g), paper)
            sx = nx + (.54 if up else -.54)*g
            sy = stem_base + (.17*(ny-anchor) if pair else 0)
            pen.line([(sx,ny), (sx,sy)], .15*g)
            beam.append((sx,sy))
        if pair:
            (x0,y0),(x1,y1) = beam
            inward = (.46 if up else -.46)*g
            pen.polygon([(x0,y0),(x1,y1),(x1,y1+inward),(x0,y0+inward)])
        elif duration == "e":
            _flag(pen, *beam[0], g, up)
        i += len(notes)

    img = img.resize((width,height), Image.Resampling.LANCZOS)
    angle = 0.
    if variant > 0:
        # Simulate capture artifacts, preserving musical content and the original split.
        angle = rng.uniform(-1.35,1.35)
        img = img.rotate(angle, Image.Resampling.BICUBIC, fillcolor=paper)
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(.15,.55)))
        arr = np.asarray(img, dtype=np.float32)
        noise = np.random.default_rng(seed).normal(0, rng.uniform(.8,2.7), arr.shape)
        shade = np.linspace(-rng.uniform(1,18), 0, width, dtype=np.float32)
        img = Image.fromarray(np.uint8(np.clip(arr + noise + shade, 0, 255)))
    # Keep the known extent of the five ruling lines as a layout evaluation label.
    # The layout API adds context above and below these lines for clefs and stems.
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners = []
    for px in (left, right):
        for py in (top, top+4*g):
            dx, dy = px-width/2, py-height/2
            corners.append((width/2+c*dx+s*dy, height/2-s*dx+c*dy))
    img.info["staff_lines_box"] = [
        math.floor(min(x for x, _ in corners)), math.floor(min(y for _, y in corners)),
        math.ceil(max(x for x, _ in corners))+1, math.ceil(max(y for _, y in corners))+1,
    ]
    # One cut within the first bar yields two excerpts from the same printed notes.
    # Cut between noteheads; the little shared margin retains ink from beams and stems.
    first_bar = tokens.index("|")
    split = first_bar // 2
    boundary = (events[split-1][1] + events[split][1]) / 2
    img.info["snippet_cut"] = (split, round(boundary), max(1, round(.20*g)))
    return img


def _snippet_rows(out, img, row):
    """Crop a page twice while retaining the piece ID, split and logical measure timeline."""
    split, boundary, overlap = img.info["snippet_cut"]
    parts = [(0, split, 0, boundary + overlap),
             (split, len(row["tokens"]), boundary - overlap, img.width)]
    for number, (start, stop, left, right) in enumerate(parts, 1):
        ranges = []
        measure = 1
        tick = 0
        for index, token in enumerate(row["tokens"]):
            if token == "|":
                if start <= index < stop:
                    ranges[-1]["barline"] = True
                tick = 0
                measure += 1
                continue
            duration = 2*TICKS[token.split(":")[1]]  # The editor uses sixteenth-note ticks.
            if start <= index < stop:
                measure_id = f"{row['group']}-m{measure}"
                if not ranges or ranges[-1]["measure_id"] != measure_id:
                    ranges.append(dict(measure_id=measure_id, start=tick, end=tick, barline=False))
                ranges[-1]["end"] = tick + duration
            tick += duration
        name = f"{row['image'][:-4]}-part{number}.png"
        box = [left, 0, right, img.height]
        img.crop(tuple(box)).save(out/name)
        yield dict(image=name, tokens=row["tokens"][start:stop], source=row["source"],
                   style=row["style"], group=row["group"], split=row["split"],
                   parent_image=row["image"], box=box, ranges=ranges)


def generate(out, pieces=150, seed=7, variants=2, snippets=False):
    if pieces < 3 or variants < 1:
        raise ValueError("Choose at least three pieces and one variant to cover all splits.")
    out = Path(out)
    (out/"images").mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    groups = {}
    while len(groups) < pieces:
        melody = _melody(rng)
        group = hashlib.sha256(" ".join(melody).encode()).hexdigest()[:20]
        groups.setdefault(group, melody)
    # Shuffle entire melodies before augmentation. Each held-out split has at least one.
    ids = list(groups)
    rng.shuffle(ids)
    n_eval = max(1, round(.10*pieces))
    counts = {"train": 0, "val": 0, "test": 0}
    with (out/"manifest.jsonl").open("w", encoding="utf-8") as handle:
        for index, group in enumerate(ids):
            split = "test" if index < n_eval else "val" if index < 2*n_eval else "train"
            for variant in range(variants):
                # Hash the rendering seed to make individual examples reproducible.
                value = hashlib.sha256(f"{group}/{variant}/{seed}".encode()).digest()
                img = _render(groups[group], int.from_bytes(value[:8], "big"), variant)
                name = f"images/{group}-{variant}.png"
                img.save(out/name)
                row = dict(image=name, tokens=groups[group], group=group, split=split,
                           staff_lines_box=img.info["staff_lines_box"],
                           source="synthetic", style="print" if variant == 0 else "simulated_photo")
                handle.write(json.dumps(row) + "\n")
                counts[split] += 1
                if snippets:
                    for excerpt in _snippet_rows(out, img, row):
                        handle.write(json.dumps(excerpt) + "\n")
                        counts[split] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pieces", type=int, default=150)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--variants", type=int, default=2)
    parser.add_argument("--snippets", action="store_true", help="also render two overlapping excerpts per staff")
    args = parser.parse_args()
    print(json.dumps(generate(args.out, args.pieces, args.seed, args.variants, args.snippets)))


if __name__ == "__main__":
    main()
