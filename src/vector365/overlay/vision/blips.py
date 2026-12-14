"""Find other aircraft (bright red icons) in a capture of the in-game map (spec 5.4).

Since the ATC24 map update, aircraft are red plane silhouettes and players on foot are
small solid red triangles. A plane's wings and tail leave much of its convex hull empty
(it fills ~45-55%), while a triangle fills ~90%, so solid blobs are dropped as players.
Helicopters are a body with thin spinning rotor blades: on some frames the blades come
apart from the body by a pixel or two, so red pieces that close are joined into one
blob before it is measured (measured on the red pixels only).

Works on an RGB uint8 array (height x width x 3). Thresholds live in BlipConfig so they
can be tuned against real captures: the brownish terrain in PTFS is at most ~35 levels
redder than its green/blue, while aircraft icons are saturated red.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from scipy.spatial import ConvexHull


@dataclass(frozen=True)
class BlipConfig:
    min_red: int = 150        # red channel at least this bright
    min_dominance: int = 90   # red at least this much above both green and blue
    min_area: int = 6         # pixels; smaller blobs are noise
    max_area: int = 600       # pixels; bigger blobs aren't aircraft icons
    min_peak_dominance: int = 160  # the blob's reddest pixel must be at least this far
                                   # above green/blue: real icons peak at 210+, dull red
                                   # cars (~170,84,72) at ~125 even where they pass
    max_solidity: float = 0.75     # blob area / convex hull area; above this it's a solid
                                   # shape (player triangle ~0.9) rather than a plane (~0.5)


@dataclass(frozen=True)
class Blip:
    x: float      # centroid, pixels in the capture
    y: float
    area: int     # pixel count (a much bigger area than usual can mean merged aircraft)


_EIGHT_CONNECTED = np.ones((3, 3), dtype=bool)


def red_mask(rgb: np.ndarray, cfg: BlipConfig) -> np.ndarray:
    # All in uint8 (no 16-bit copy of the frame). r - min_dominance wraps around when r is
    # small, but those pixels already fail r >= min_red (min_red >= min_dominance).
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mask = r >= cfg.min_red
    mask &= np.maximum(g, b) <= np.subtract(r, np.uint8(cfg.min_dominance), dtype=np.uint8)
    return mask


def solidity(xs: np.ndarray, ys: np.ndarray) -> float:
    """Pixel count over the area of the convex hull of the pixels' squares (0-1]."""
    corners = np.concatenate([np.column_stack((xs + dx, ys + dy)) for dx in (0, 1) for dy in (0, 1)])
    return len(xs) / ConvexHull(corners).volume


def detect_blips(rgb: np.ndarray, cfg: BlipConfig = BlipConfig()) -> list[Blip]:
    mask = red_mask(rgb, cfg)
    if not mask.any():
        return []
    # join pieces up to 2 px apart (helicopter blades), then keep only the red pixels
    joined = ndimage.binary_dilation(mask, structure=_EIGHT_CONNECTED)
    labels, count = ndimage.label(joined, structure=_EIGHT_CONNECTED)
    labels[~mask] = 0
    # Measure each blob inside its own bounding box: ndimage.sum_labels / center_of_mass
    # scan the whole frame (40+ ms on a 1100 px map) even for one tiny blob.
    blips = []
    for i, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        ys, xs = np.nonzero(labels[box] == i)
        area = len(ys)
        if not cfg.min_area <= area <= cfg.max_area:
            continue
        px = rgb[box][labels[box] == i].astype(np.int16)
        if (px[:, 0] - np.maximum(px[:, 1], px[:, 2])).max() < cfg.min_peak_dominance:
            continue
        if solidity(xs, ys) <= cfg.max_solidity:
            blips.append(Blip(float(xs.mean() + box[1].start), float(ys.mean() + box[0].start), area))
    return sorted(blips, key=lambda b: (b.y, b.x))
