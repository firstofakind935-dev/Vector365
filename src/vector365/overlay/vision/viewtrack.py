"""Measure how the in-game map moved between two captures: pan + zoom (spec 5.3).

Phase correlation finds the shift between two images. Zoom is found by trying a
range of scales (coarse, then refined) and keeping the one whose phase-correlation
peak is strongest. Rotation is ignored: the PTFS map is always north-up.

The result maps a pixel in the previous capture to the same map point in the
current one:   p_now = c + scale * (p_prev - c) + (dx, dy)   with c the capture centre.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from vector365.shared.grid import Similarity


def to_gray(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _block_mean(img: np.ndarray, k: int) -> np.ndarray:
    """Average k x k blocks (cheap, alias-free shrink)."""
    h, w = img.shape[0] // k * k, img.shape[1] // k * k
    if k <= 1:
        return img[:h, :w].astype(np.float32)
    v = img[:h, :w].astype(np.float32)
    return v.reshape(h // k, k, w // k, k, *img.shape[2:]).mean(axis=(1, 3))


@dataclass(frozen=True)
class Prepared:
    """A frame shrunk for tracking: small grey image, its scale factor and the full size."""
    small: np.ndarray
    factor: float
    full_shape: tuple[int, int]


def prepare_rgb(rgb: np.ndarray, work_size: int = 256) -> Prepared:
    """Shrink a colour capture straight to a ~work_size grey image (stride, then 2x2 mean)."""
    k = max(1, math.ceil(max(rgb.shape[:2]) / work_size))
    step = max(1, k // 2)
    small = to_gray(_block_mean(rgb[::step, ::step], max(1, k // step)))
    return Prepared(small, rgb.shape[0] / small.shape[0], rgb.shape[:2])


def prepare_gray(gray: np.ndarray, work_size: int = 256) -> Prepared:
    k = max(1, math.ceil(max(gray.shape) / work_size))
    small = _block_mean(gray, k)
    return Prepared(small, gray.shape[0] / small.shape[0], gray.shape[:2])


@dataclass(frozen=True)
class FrameDelta:
    scale: float
    dx: float
    dy: float
    cx: float
    cy: float
    confidence: float
    ok: bool

    def as_similarity(self) -> Similarity:
        """Previous-capture pixel -> current-capture pixel."""
        s = self.scale
        return Similarity(s, 0.0, self.cx - s * self.cx + self.dx, self.cy - s * self.cy + self.dy)


class FrameTracker:
    def __init__(self, work_size: int = 256, max_zoom: float = 1.6, coarse_steps: int = 21,
                 min_confidence: float = 0.25, quick_accept: float = 0.5, small_zoom_check: float = 0.999):
        self.work_size = work_size
        self.min_confidence = min_confidence
        self.quick_accept = quick_accept
        self.small_zoom_check = small_zoom_check   # a scale-1 peak below this: try small zooms
        lo, hi = math.log(1 / max_zoom), math.log(max_zoom)
        self.coarse = np.exp(np.linspace(lo, hi, coarse_steps))
        self.coarse_step = (hi - lo) / (coarse_steps - 1)
        # At 30 captures a second one frame rarely zooms more than ~30%: search that first,
        # same grid spacing, and only fall back to the full range if nothing matches.
        self.near = self.coarse[np.abs(np.log(self.coarse)) <= math.log(1.3) + 1e-9]
        self._window_cache: dict[tuple[int, int], np.ndarray] = {}
        self._last_zoom = 1.0   # zooms come in runs (scroll wheel): try the last one first

    # --- image preparation ---------------------------------------------------

    def _window(self, shape: tuple[int, int]) -> np.ndarray:
        if shape not in self._window_cache:
            self._window_cache[shape] = np.outer(np.hanning(shape[0]), np.hanning(shape[1])).astype(np.float32)
        return self._window_cache[shape]

    def _spectrum(self, img: np.ndarray) -> np.ndarray | None:
        centred = img - img.mean()
        if centred.std() < 1.0:  # featureless (e.g. open water): nothing to lock on to
            return None
        return np.fft.fft2(centred * self._window(img.shape))

    @staticmethod
    def _scaled(img: np.ndarray, scale: float) -> np.ndarray:
        """img zoomed by `scale` about its centre: out(p) = img(c + (p - c) / scale)."""
        c = (np.array(img.shape) - 1) / 2
        return ndimage.affine_transform(img, np.full(2, 1 / scale), offset=c - c / scale, order=1,
                                        mode="constant", cval=float(img.mean()))

    @staticmethod
    def _correlate(fa: np.ndarray, fb: np.ndarray) -> tuple[float, float, float]:
        """Shift d with b(x) ~ a(x - d), and the match strength.

        Strength is the correlation energy in the 3x3 around the peak, not the single peak
        value: a shift that lands between pixels splits the peak, which would otherwise look
        like a weak match. Measured on the real map: true matches ~1.0, noise and unrelated
        areas <= 0.11, a wrong zoom ~0.12."""
        cross = fb * np.conj(fa)
        cross /= np.abs(cross) + 1e-9
        surface = np.fft.ifft2(cross).real
        h, w = surface.shape
        py, px = np.unravel_index(int(np.argmax(surface)), surface.shape)
        peak = float(surface[py, px])
        rows = [(py - 1) % h, py, (py + 1) % h]
        cols = [(px - 1) % w, px, (px + 1) % w]
        strength = float(surface[np.ix_(rows, cols)].sum())

        def refine(c_m: float, c_0: float, c_p: float) -> float:
            denom = c_m - 2 * c_0 + c_p
            return 0.0 if abs(denom) < 1e-12 else 0.5 * (c_m - c_p) / denom

        dy = py + refine(surface[(py - 1) % h, px], peak, surface[(py + 1) % h, px])
        dx = px + refine(surface[py, (px - 1) % w], peak, surface[py, (px + 1) % w])
        if dy > h / 2:
            dy -= h
        if dx > w / 2:
            dx -= w
        return dx, dy, strength

    # --- public --------------------------------------------------------------

    def estimate(self, prev_gray: np.ndarray, cur_gray: np.ndarray) -> FrameDelta:
        return self.estimate_prepared(prepare_gray(prev_gray, self.work_size),
                                      prepare_gray(cur_gray, self.work_size))

    def estimate_prepared(self, prev: Prepared, cur: Prepared) -> FrameDelta:
        a, b, factor = prev.small, cur.small, prev.factor
        full_c = ((prev.full_shape[1] - 1) / 2, (prev.full_shape[0] - 1) / 2)
        if a.shape != b.shape:
            return FrameDelta(1.0, 0.0, 0.0, *full_c, confidence=0.0, ok=False)
        fb = self._spectrum(b)
        fa = self._spectrum(a)
        if fa is None or fb is None:
            return FrameDelta(1.0, 0.0, 0.0, *full_c, confidence=0.0, ok=False)

        def score(scale: float) -> tuple[float, float, float]:
            fs = fa if scale == 1.0 else self._spectrum(self._scaled(a, scale))
            if fs is None:
                return 0.0, 0.0, 0.0
            return self._correlate(fs, fb)

        def refine(scale: float, result, step: float, rounds: int):
            for _ in range(rounds):  # refine around the best scale on a log grid
                step /= 2
                for s in (scale * math.exp(-step), scale * math.exp(step)):
                    r = score(s)
                    if r[2] > result[2]:
                        scale, result = s, r
            return scale, result

        best_scale, best = 1.0, score(1.0)
        if self.quick_accept <= best[2] < self.small_zoom_check:
            # looks like a pan, but a small zoom step (mid-animation, ~5%) also correlates
            # well at scale 1: check nearby scales, or the zoom error adds up frame by frame
            step = self.coarse_step
            near = max(((sc, score(sc)) for sc in (math.exp(-step), math.exp(step))), key=lambda c: c[1][2])
            if near[1][2] > best[2]:   # a pan stops here (2 extra scores); a zoom refines
                best_scale, best = refine(near[0], near[1], step, 3)
        if best[2] < self.quick_accept:  # not a plain pan
            done = False
            if self._last_zoom != 1.0:   # still scrolling? the zoom step is usually the same
                r = score(self._last_zoom)
                if r[2] >= self.quick_accept:
                    best_scale, best = refine(self._last_zoom, r, self.coarse_step / 2, 2)
                    done = True
            if not done:
                best_scale = self._coarse_search(a, b, self.near)
                best_scale, best = refine(best_scale, score(best_scale), self.coarse_step, 4)
                if best[2] < self.min_confidence:   # a bigger jump: search the full range
                    wide = self._coarse_search(a, b, self.coarse)
                    wide_scale, wide_best = refine(wide, score(wide), self.coarse_step, 4)
                    if wide_best[2] > best[2]:
                        best_scale, best = wide_scale, wide_best
        self._last_zoom = best_scale if abs(math.log(best_scale)) > 1e-3 else 1.0
        dx, dy, peak = best
        ok = peak >= self.min_confidence
        return FrameDelta(best_scale, dx * factor, dy * factor, *full_c, confidence=peak, ok=ok)

    def _coarse_search(self, a: np.ndarray, b: np.ndarray, scales: np.ndarray) -> float:
        """Best zoom on the coarse grid, scored on half-size images (4x cheaper)."""
        a2, b2 = _block_mean(a, 2), _block_mean(b, 2)
        fb2 = self._spectrum(b2)
        best, best_peak = 1.0, -1.0
        for s in scales:
            fs = self._spectrum(self._scaled(a2, float(s)))
            if fs is None or fb2 is None:
                continue
            peak = self._correlate(fs, fb2)[2]
            if peak > best_peak:
                best, best_peak = float(s), peak
        return best
