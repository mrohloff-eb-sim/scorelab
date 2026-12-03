"""Find regular five-line staffs in a page and return their original pixel boxes."""

import math

import numpy as np
from PIL import Image, ImageFilter

_RESAMPLE = Image.Resampling.BILINEAR


def _dark_pixels(image):
    # Compare each pixel with its local background to ignore shadows and yellow paper.
    gray = np.asarray(image, dtype=np.int16)
    local = np.asarray(image.filter(ImageFilter.BoxBlur(5)), dtype=np.int16)
    return (gray < local-17) | (gray < 78)


def _line_candidates(ink):
    # Long dark runs create much stronger row projections than stems, words or heads.
    projection = ink.mean(axis=1)
    cutoff = max(.13, np.percentile(projection, 99.3)*.36)
    active = np.r_[False, projection >= cutoff, False]
    edges = np.flatnonzero(active[1:] != active[:-1])
    bands = []
    for start, end in zip(edges[::2], edges[1::2]):
        weights = projection[start:end]
        center = int(round(np.average(np.arange(start, end), weights=weights)))
        bands.append((center, float(weights.max())))
    return bands


def _groups(bands):
    # Fit five equally spaced peaks. Requiring all five prevents ordinary text rows
    # or the edges of a photo from being returned as notation on a blank page.
    peaks = np.array([row for row, _ in bands])
    matches = []
    for i, (start, strength) in enumerate(bands):
        for j in range(i+1, len(bands)):
            guess = peaks[j]-start
            if guess < 2:
                continue
            if guess > 50:
                break
            # Fitting the span after each line permits small errors at the first gap.
            idxs = [i,j]
            gap = float(guess)
            error = 0.
            for line in (2,3,4):
                target = start+line*gap
                k = int(np.searchsorted(peaks, target))
                options = [idx for idx in (k-1,k) if idxs[-1] < idx < len(peaks)]
                if not options:
                    break
                chosen = min(options, key=lambda a: abs(peaks[a]-target))
                distance = abs(peaks[chosen]-target)
                if distance > max(1.15, gap*.18):
                    break
                idxs.append(chosen)
                error += distance/gap
                gap = (peaks[chosen]-start)/line
            if len(idxs) == 5:
                strengths = [bands[k][1] for k in idxs]
                # Prefer well-aligned, strongly occupied lines to every-other-line matches.
                score = min(strengths) + np.mean(strengths) - .22*error
                matches.append((score, [int(peaks[k]) for k in idxs]))
    taken = []
    for score, rows in sorted(matches, key=lambda pair: pair[0], reverse=True):
        if all(rows[-1] < prev[0] or rows[0] > prev[-1] for _, prev in taken):
            taken.append((float(score), rows))
    return sorted(taken, key=lambda pair: pair[1][0])


def _find(view):
    ink = _dark_pixels(view)
    return ink, _groups(_line_candidates(ink))


def _map_box(box, angle, small_size, original_size):
    # Invert Pillow's center-based rotation and scale all four corners back to the
    # original pixel space. The API returns axis-aligned boxes usable by PIL.crop.
    w, h = small_size
    width, height = original_size
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners = []
    for x in (box[0],box[2]):
        for y in (box[1],box[3]):
            dx, dy = x-w/2, y-h/2
            corners.append(((w/2+c*dx-s*dy)*width/w, (h/2+s*dx+c*dy)*height/h))
    return [max(0,math.floor(min(x for x,_ in corners))),
            max(0,math.floor(min(y for _,y in corners))),
            min(width,math.ceil(max(x for x,_ in corners))),
            min(height,math.ceil(max(y for _,y in corners)))]


def detect_staffs(image: Image.Image) -> list[list[int]]:
    """Locate single-column five-line staffs, returning top-to-bottom [x0,y0,x1,y1].

    Handles moderate camera roll. A blank image or a page with no recognizable staff
    returns an empty list so the caller can offer a manual crop.
    """
    gray = image.convert("L")
    gray.thumbnail((1100, 1700), _RESAMPLE)
    w, h = gray.size
    if w < 20 or h < 12:
        return []
    best = None
    # Try horizontal first; high line coverage lets common scans skip the angle sweep.
    for angle in (0,-1,1,-2,2,-3,3,-4,4,-.5,.5,-1.5,1.5,-2.5,2.5,-3.5,3.5):
        view = gray if not angle else gray.rotate(angle, _RESAMPLE, fillcolor=255)
        ink, groups = _find(view)
        quality = sum(score**2 for score,_ in groups) - .003*abs(angle)
        if groups and (best is None or quality > best[0]):
            best = (quality, angle, ink, groups)
        if angle == 0 and groups and min(s for s,_ in groups) > 1.65:
            break
    if best is None:
        return []
    _, angle, ink, groups = best
    result = []
    for i, (_, rows) in enumerate(groups):
        g = (rows[-1]-rows[0])/4
        # A true staff occupies the same columns across most of its five lines.
        radius = max(1, round(.10*g))
        occupied = np.stack([ink[max(0,y-radius):min(h,y+radius+1)].any(axis=0)
                             for y in rows]).sum(axis=0)
        cols = np.flatnonzero(occupied >= 4)
        if len(cols) < .12*w:
            continue
        x0, x1 = max(0,cols[0]-.6*g), min(w,cols[-1]+.6*g+1)
        # Keep ledger lines, clefs and flags. Stop at the midpoint to a neighbor.
        upper = (groups[i-1][1][-1]+rows[0])/2 if i else 0
        lower = (rows[-1]+groups[i+1][1][0])/2 if i+1 < len(groups) else h
        # Match the amount of surrounding paper in our training crops when space permits.
        box = (x0, max(upper, rows[0]-3.2*g), x1, min(lower, rows[-1]+3.7*g+1))
        result.append(_map_box(box, angle, gray.size, image.size))
    return result
