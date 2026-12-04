"""On-load training views of a normalized staff. Paper is 0 and dark ink is 1."""

import random

import numpy as np
from PIL import Image

from .dataset import MAX_STAFF_WIDTH


def _stretch_and_shear(pixels, width, dx, dy):
    """Fit the entire source rectangle. dx and dy are edge-to-edge shear in pixels."""
    height, original_width = pixels.shape
    # Reserve room for the tilt on each axis, including on very long or edge-cut staves.
    # Centering the transform keeps all four source corners on the output paper.
    forward = np.array([[(width - abs(dx)) / original_width, dx / height],
                        [dy / original_width, (height - abs(dy)) / height]])
    inverse = np.linalg.inv(forward)
    offset = (np.array([original_width, height]) - inverse @ [width, height]) / 2
    affine = np.column_stack((inverse, offset)).ravel()
    view = Image.fromarray(pixels).transform((width, height), Image.Transform.AFFINE,
                                             affine, Image.Resampling.BILINEAR, fillcolor=0.0)
    return np.array(view, dtype=np.float32)


def _add_ink_dots(pixels, rng, pixel_scale=1.0):
    height, width = pixels.shape
    # About one proposed pixel per 160 columns, capped on long inputs. A quiet
    # patch of paper keeps a speck off a stem, a ruling line or an existing dot.
    proposals = min(8, int(width / (160 * pixel_scale) + rng.random()))
    dot = max(1, round(pixel_scale))
    margin = max(1, round(2 * pixel_scale))
    for _ in range(proposals):
        x, y = rng.randrange(width), rng.randrange(height)
        patch = pixels[max(0, y-margin):y+dot+margin, max(0, x-margin):x+dot+margin]
        if patch.max() <= .28 and np.ptp(patch) <= .04:
            pixels[y:y+dot, x:x+dot] += rng.uniform(.06, .12)


def distort(pixels, minimum_width, maximum_width, rng, pixel_scale=1.0):
    """Distort ink at model scale, or at the equivalent scale of an original scan."""
    height, width = pixels.shape
    new_width = min(maximum_width, max(minimum_width, round(width * rng.uniform(.98, 1.02))))
    # Bound slope and total drift. Even a tiny constant angle could move a line
    # by several staff spaces if it were applied across thousands of columns.
    dx = rng.uniform(-1, 1) * min(.75 * pixel_scale, .015 * height, .01 * width)
    dy = rng.uniform(-1, 1) * min(.75 * pixel_scale, .015 * width)
    view = _stretch_and_shear(pixels, new_width, dx, dy)
    _add_ink_dots(view, rng, pixel_scale)
    return view


def subtle(pixels, minimum_width, rng=random):
    """Take a fresh draw on every visit. One in five visits uses the clean sample."""
    if rng.random() < .20 or pixels.shape[1] < minimum_width:
        return pixels.copy()
    return distort(pixels, minimum_width, MAX_STAFF_WIDTH, rng)


def legacy(pixels, minimum_width, rng=random):
    """Replay the width, vertical shift and ink gain used by the earlier checkpoints."""
    height, width = pixels.shape
    if width < minimum_width:
        return pixels.copy()
    width = min(MAX_STAFF_WIDTH, max(minimum_width, round(width * rng.uniform(.90, 1.10))))
    resized = Image.fromarray(pixels).resize((width, height), Image.Resampling.BILINEAR)
    shift = rng.randint(-2, 2)
    view = np.asarray(resized.transform(resized.size, Image.Transform.AFFINE, (1, 0, 0, 0, 1, shift)))
    return (view * rng.uniform(.83, 1.04)).clip(0, 1)


PROFILES = {"subtle": subtle, "legacy": legacy, "none": None}
