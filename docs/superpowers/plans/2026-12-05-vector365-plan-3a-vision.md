# vector365 Plan 3a — Vision Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The overlay's vision loop without any UI: find red aircraft blips in a capture of the in-game map, follow the map's pan and scroll-wheel zoom, keep each blip's identity, and turn blips into grid-nm sightings for the relay (spec section 5).

**Architecture:** Pure numpy/scipy modules under `vector365.overlay.vision`: `blips` (detection), `viewtrack` (frame-to-frame similarity), `tracker` (local ids), `view` (screen to grid) and `engine` (one step of the loop). Tested on the user's real map screenshot with painted aircraft.

**Tech Stack:** Python 3.12, numpy, scipy, pillow (tests only), pytest. Install with `pip install -e .[dev]` (the `overlay` extra adds numpy, scipy, mss, PyQt6).

**Git:** commit only when the user says so after playtesting (project rule).

**Not in 3a:** the PyQt6 window, capture, login and relay client (Plan 3b); coastline drift correction (Plan 3c).

---

### Task 1: Test fixtures (real minimap screenshot + painted aircraft)

**Files:**
- Create: `tests/overlay/conftest.py`

The fixture `tests/fixtures/minimap_sample.png` is the user's real in-game map screenshot. `paint_plane` draws a red plus-shaped icon (area 45 px) so tests use real terrain with known aircraft.

- [ ] **Step 1: Write the fixture**

```python
"""Shared helpers: the real minimap screenshot from the brainstorming session, plus
synthetic red aircraft icons painted onto it (we don't have a capture with other
aircraft yet)."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RED = (225, 45, 45)


@pytest.fixture(scope="session")
def minimap() -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / "minimap_sample.png").convert("RGB")).copy()


def paint_plane(img: np.ndarray, x: int, y: int, size: int = 4, color=RED) -> None:
    """A small plus-shaped 'aircraft' centred on (x, y), about the size of the in-game icon."""
    img[y - 1:y + 2, x - size:x + size + 1] = color
    img[y - size:y + size + 1, x - 1:x + 2] = color
```

### Task 2: Red blip detection

**Files:**
- Create: `src/vector365/overlay/vision/blips.py`
- Test: `tests/overlay/test_blips.py`

Red pixels: `r >= 150` and `r - max(g, b) >= 90`. Terrain is at most ~35 levels redder than its green/blue, so it never passes. Blobs are 8-connected (`scipy.ndimage.label`) and kept at 6–600 px; the green own-aircraft icon is ignored.

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.blips import BlipConfig, detect_blips


def test_real_screenshot_without_other_aircraft_has_no_blips(minimap):
    # Brownish terrain, the green own-aircraft icon and white runway lines must not count.
    assert detect_blips(minimap) == []


def test_finds_painted_aircraft_with_centres(minimap):
    img = minimap.copy()
    for x, y in [(100, 100), (600, 300), (870, 640)]:   # water, land, near the coast
        paint_plane(img, x, y)
    blips = detect_blips(img)
    assert [(round(b.x), round(b.y)) for b in blips] == [(100, 100), (600, 300), (870, 640)]
    assert all(b.area == 45 for b in blips)  # plus shape: 27 + 27 - 9 overlap


def test_ignores_specks_and_huge_red_areas(minimap):
    img = minimap.copy()
    img[50, 50] = (225, 45, 45)                     # single noisy pixel
    img[700:760, 700:760] = (225, 45, 45)           # big red block (not an aircraft)
    paint_plane(img, 300, 900)
    assert [(round(b.x), round(b.y)) for b in detect_blips(img)] == [(300, 900)]


def test_dark_red_is_not_an_aircraft(minimap):
    img = minimap.copy()
    paint_plane(img, 200, 200, color=(120, 40, 40))  # too dark
    assert detect_blips(img) == []


def test_thresholds_are_configurable(minimap):
    img = minimap.copy()
    paint_plane(img, 200, 200, color=(120, 40, 40))
    assert len(detect_blips(img, BlipConfig(min_red=100, min_dominance=60))) == 1


def test_touching_aircraft_form_one_bigger_blip(minimap):
    img = minimap.copy()
    paint_plane(img, 400, 400)
    paint_plane(img, 404, 400)
    blips = detect_blips(img)
    assert len(blips) == 1
    assert blips[0].area > 45
    assert blips[0].x == pytest.approx(402, abs=0.6)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_blips.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/vision/blips.py`:

```python
"""Find other aircraft (bright red icons) in a capture of the in-game map (spec 5.4).

Works on an RGB uint8 array (height x width x 3). Thresholds live in BlipConfig so they
can be tuned against real captures: the brownish terrain in PTFS is at most ~35 levels
redder than its green/blue, while aircraft icons are saturated red.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage


@dataclass(frozen=True)
class BlipConfig:
    min_red: int = 150        # red channel at least this bright
    min_dominance: int = 90   # red at least this much above both green and blue
    min_area: int = 6         # pixels; smaller blobs are noise
    max_area: int = 600       # pixels; bigger blobs aren't aircraft icons


@dataclass(frozen=True)
class Blip:
    x: float      # centroid, pixels in the capture
    y: float
    area: int     # pixel count (a much bigger area than usual can mean merged aircraft)


_EIGHT_CONNECTED = np.ones((3, 3), dtype=bool)


def red_mask(rgb: np.ndarray, cfg: BlipConfig) -> np.ndarray:
    px = rgb.astype(np.int16)
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    return (r >= cfg.min_red) & (r - np.maximum(g, b) >= cfg.min_dominance)


def detect_blips(rgb: np.ndarray, cfg: BlipConfig = BlipConfig()) -> list[Blip]:
    mask = red_mask(rgb, cfg)
    labels, count = ndimage.label(mask, structure=_EIGHT_CONNECTED)
    if count == 0:
        return []
    index = np.arange(1, count + 1)
    areas = ndimage.sum_labels(mask, labels, index)
    centres = ndimage.center_of_mass(mask, labels, index)
    blips = [Blip(float(cx), float(cy), int(area))
             for (cy, cx), area in zip(centres, areas)
             if cfg.min_area <= area <= cfg.max_area]
    return sorted(blips, key=lambda b: (b.y, b.x))
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_blips.py -q`
Expected: all pass

### Task 3: Pan/zoom tracking between frames

**Files:**
- Create: `src/vector365/overlay/vision/viewtrack.py`
- Test: `tests/overlay/test_viewtrack.py`

Phase correlation on a 256 px grey copy finds pans (~7 ms). If the peak is below 0.35, a log-scale search (21 steps up to 1.6x, then refined) finds scroll-wheel zoom (~105 ms). Under 0.08 confidence, or a featureless frame, the delta is not ok and the view goes lost.

- [ ] **Step 1: Write the failing tests**

```python
import numpy as np
import pytest
from scipy import ndimage

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.viewtrack import FrameTracker, to_gray

SIZE = 480  # capture size used in these tests (square map area)


def crop(gray, x0, y0, size=SIZE):
    return gray[y0:y0 + size, x0:x0 + size].copy()


def zoomed_crop(gray, cx, cy, scale, size=SIZE):
    """What the map shows when zoomed by `scale` about image point (cx, cy): out(p) = img(c + (p - m)/scale)."""
    m = (size - 1) / 2
    matrix = np.array([1 / scale, 1 / scale])
    offset = np.array([cy - m / scale, cx - m / scale])
    return ndimage.affine_transform(gray, matrix, offset=offset, output_shape=(size, size), order=1)


@pytest.fixture(scope="module")
def gray(minimap):
    return to_gray(minimap)


@pytest.fixture(scope="module")
def tracker():
    return FrameTracker()


def test_identical_frames(gray, tracker):
    a = crop(gray, 300, 250)
    d = tracker.estimate(a, a)
    assert d.ok
    assert (d.scale, d.dx, d.dy) == pytest.approx((1.0, 0.0, 0.0), abs=0.3)


def test_pan(gray, tracker):
    a = crop(gray, 300, 250)
    b = crop(gray, 315, 241)  # camera moved right 15 / up 9, so content moves left 15 / down 9
    d = tracker.estimate(a, b)
    assert d.ok
    assert d.scale == pytest.approx(1.0, abs=0.01)
    assert (d.dx, d.dy) == pytest.approx((-15.0, 9.0), abs=1.0)


@pytest.mark.parametrize("scale", [1.25, 0.8, 1.1])
def test_zoom_about_centre(gray, tracker, scale):
    cx, cy = 540, 490
    a = zoomed_crop(gray, cx, cy, 1.0)
    b = zoomed_crop(gray, cx, cy, scale)
    d = tracker.estimate(a, b)
    assert d.ok
    assert d.scale == pytest.approx(scale, rel=0.02)
    # zoom about the capture centre: the centre pixel stays put
    m = (SIZE - 1) / 2
    assert d.as_similarity().apply((m, m)) == pytest.approx((m, m), abs=2.0)


def test_zoom_and_pan_maps_points_correctly(gray, tracker):
    a = zoomed_crop(gray, 540, 490, 1.0)
    b = zoomed_crop(gray, 560, 470, 1.2)  # zoomed in and moved
    d = tracker.estimate(a, b)
    assert d.ok
    # image point (600, 520) appears in a at p_a and in b at p_b
    m = (SIZE - 1) / 2
    p_a = (600 - 540 + m, 520 - 490 + m)
    p_b = ((600 - 560) * 1.2 + m, (520 - 470) * 1.2 + m)
    assert d.as_similarity().apply(p_a) == pytest.approx(p_b, abs=2.5)


def test_moving_aircraft_do_not_confuse_tracking(minimap, tracker):
    img_a, img_b = minimap.copy(), minimap.copy()
    for i in range(6):
        paint_plane(img_a, 350 + 40 * i, 400)
        paint_plane(img_b, 360 + 40 * i, 410)  # every aircraft moved
    a = crop(to_gray(img_a), 300, 250)
    b = crop(to_gray(img_b), 310, 250)
    d = tracker.estimate(a, b)
    assert (d.scale, d.dx, d.dy) == pytest.approx((1.0, -10.0, 0.0), abs=1.0)


def test_unrelated_frames_are_not_ok(gray, tracker):
    a = crop(gray, 300, 250)
    rng = np.random.default_rng(1)
    b = rng.uniform(0, 255, a.shape)
    assert not tracker.estimate(a, b).ok


def test_featureless_water_is_not_ok(tracker):
    water = np.full((SIZE, SIZE), 90.0)
    assert not tracker.estimate(water, water).ok
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_viewtrack.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/vision/viewtrack.py`:

```python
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
                 min_confidence: float = 0.08, quick_accept: float = 0.35):
        self.work_size = work_size
        self.min_confidence = min_confidence
        self.quick_accept = quick_accept
        lo, hi = math.log(1 / max_zoom), math.log(max_zoom)
        self.coarse = np.exp(np.linspace(lo, hi, coarse_steps))
        self.coarse_step = (hi - lo) / (coarse_steps - 1)
        self._window_cache: dict[tuple[int, int], np.ndarray] = {}

    # --- image preparation ---------------------------------------------------

    def _shrink(self, gray: np.ndarray) -> tuple[np.ndarray, float]:
        factor = max(gray.shape) / self.work_size
        if factor <= 1:
            return gray.astype(np.float32), 1.0
        return ndimage.zoom(gray.astype(np.float32), 1 / factor, order=1), factor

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
        """Shift d with b(x) ~ a(x - d), and the correlation peak height."""
        cross = fb * np.conj(fa)
        cross /= np.abs(cross) + 1e-9
        surface = np.fft.ifft2(cross).real
        h, w = surface.shape
        py, px = np.unravel_index(int(np.argmax(surface)), surface.shape)
        peak = float(surface[py, px])

        def refine(c_m: float, c_0: float, c_p: float) -> float:
            denom = c_m - 2 * c_0 + c_p
            return 0.0 if abs(denom) < 1e-12 else 0.5 * (c_m - c_p) / denom

        dy = py + refine(surface[(py - 1) % h, px], peak, surface[(py + 1) % h, px])
        dx = px + refine(surface[py, (px - 1) % w], peak, surface[py, (px + 1) % w])
        if dy > h / 2:
            dy -= h
        if dx > w / 2:
            dx -= w
        return dx, dy, peak

    # --- public --------------------------------------------------------------

    def estimate(self, prev_gray: np.ndarray, cur_gray: np.ndarray) -> FrameDelta:
        a, factor = self._shrink(prev_gray)
        b, _ = self._shrink(cur_gray)
        full_c = ((prev_gray.shape[1] - 1) / 2, (prev_gray.shape[0] - 1) / 2)
        fb = self._spectrum(b)
        fa = self._spectrum(a)
        if fa is None or fb is None:
            return FrameDelta(1.0, 0.0, 0.0, *full_c, confidence=0.0, ok=False)

        def score(scale: float) -> tuple[float, float, float]:
            fs = fa if scale == 1.0 else self._spectrum(self._scaled(a, scale))
            if fs is None:
                return 0.0, 0.0, 0.0
            return self._correlate(fs, fb)

        best_scale, (dx, dy, peak) = 1.0, score(1.0)
        if peak < self.quick_accept:  # not a plain pan: search zoom levels
            results = {float(s): score(float(s)) for s in self.coarse}
            best_scale = max(results, key=lambda s: results[s][2])
            dx, dy, peak = results[best_scale]
            step = self.coarse_step
            for _ in range(4):  # refine around the best scale on a log grid
                step /= 2
                for s in (best_scale * math.exp(-step), best_scale * math.exp(step)):
                    r = score(s)
                    if r[2] > peak:
                        best_scale, (dx, dy, peak) = s, r

        ok = peak >= self.min_confidence
        return FrameDelta(best_scale, dx * factor, dy * factor, *full_c, confidence=peak, ok=ok)
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_viewtrack.py -q`
Expected: all pass

### Task 4: Local blip tracker

**Files:**
- Create: `src/vector365/overlay/vision/tracker.py`
- Test: `tests/overlay/test_tracker.py`

Keeps each blip's local id across frames after moving last positions by the map's own motion. Overlapping aircraft are marked `merged`, then `uncertain` when they separate, until the controller confirms.

- [ ] **Step 1: Write the failing tests**

```python
from vector365.overlay.vision.blips import Blip
from vector365.overlay.vision.tracker import LocalTracker
from vector365.shared.grid import Similarity

STILL = Similarity.identity()


def b(x, y, area=45):
    return Blip(float(x), float(y), area)


def positions(tracks):
    return {t.id: (round(t.x), round(t.y)) for t in tracks}


def test_new_blips_get_stable_ids():
    tr = LocalTracker()
    first = tr.update([b(10, 10), b(100, 100)], STILL)
    ids = {t.id for t in first}
    second = tr.update([b(12, 11), b(103, 99)], STILL)
    assert {t.id for t in second} == ids
    assert sorted(positions(second).values()) == [(12, 11), (103, 99)]


def test_map_pan_is_applied_before_matching():
    tr = LocalTracker(max_jump_px=10)
    (t,) = tr.update([b(100, 100)], STILL)
    # the map was dragged 50 px right; the aircraft itself barely moved on the map
    (t2,) = tr.update([b(151, 100)], Similarity(1, 0, 50, 0))
    assert t2.id == t.id


def test_missing_blip_kept_for_a_few_frames_then_dropped():
    tr = LocalTracker(max_missed=2)
    (t,) = tr.update([b(10, 10)], STILL)
    assert [x.id for x in tr.update([], STILL)] == [t.id]      # missed 1
    assert [x.id for x in tr.update([], STILL)] == [t.id]      # missed 2
    assert tr.update([], STILL) == []                         # gone
    assert tr.update([b(10, 10)], STILL)[0].id != t.id        # comes back as a new track


def test_visible_tracks_exclude_missed_ones():
    tr = LocalTracker()
    tr.update([b(10, 10), b(200, 200)], STILL)
    tr.update([b(10, 10)], STILL)
    assert len(tr.visible()) == 1


def test_merge_then_split_marks_both_uncertain():
    tr = LocalTracker(max_jump_px=20)
    a, c = tr.update([b(100, 100), b(120, 100)], STILL)
    merged = tr.update([b(110, 100, area=80)], STILL)
    assert {t.id for t in merged} == {a.id, c.id}
    assert all(t.merged for t in merged)
    assert positions(merged)[a.id] == positions(merged)[c.id] == (110, 100)
    split = tr.update([b(98, 100), b(122, 100)], STILL)
    assert {t.id for t in split} == {a.id, c.id}
    assert all(t.uncertain and not t.merged for t in split)


def test_confirm_clears_uncertain():
    tr = LocalTracker(max_jump_px=20)
    a, c = tr.update([b(100, 100), b(120, 100)], STILL)
    tr.update([b(110, 100, area=80)], STILL)
    tr.update([b(98, 100), b(122, 100)], STILL)
    tr.confirm(a.id)
    assert not tr.get(a.id).uncertain and tr.get(c.id).uncertain


def test_far_jump_is_a_new_track():
    tr = LocalTracker(max_jump_px=20)
    (t,) = tr.update([b(10, 10)], STILL)
    tracks = tr.update([b(300, 300)], STILL)
    assert t.id not in {x.id for x in tr.visible()}
    assert len(tracks) == 2  # old one coasting (missed), new one visible
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_tracker.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/vision/tracker.py`:

```python
"""Keep each blip's identity from frame to frame on one overlay (spec 5.5).

Before matching, last frame's positions are moved by the map's own pan/zoom (the
FrameDelta similarity), so dragging the map doesn't look like every aircraft jumped.
When two aircraft overlap into one blob, both tracks follow the blob and are marked
`merged`; when they separate again, both are marked `uncertain` until the controller
confirms which is which. The tracker never silently guesses.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from vector365.shared.grid import Similarity

from .blips import Blip


@dataclass
class Track:
    id: str
    x: float
    y: float
    area: int
    missed: int = 0
    merged: bool = False
    uncertain: bool = False


class LocalTracker:
    def __init__(self, max_jump_px: float = 30.0, max_missed: int = 5, merge_area_ratio: float = 1.5):
        self.max_jump_px = max_jump_px
        self.max_missed = max_missed
        self.merge_area_ratio = merge_area_ratio
        self._tracks: dict[str, Track] = {}
        self._ids = itertools.count(1)

    def get(self, track_id: str) -> Track | None:
        return self._tracks.get(track_id)

    def visible(self) -> list[Track]:
        return [t for t in self._tracks.values() if t.missed == 0]

    def confirm(self, track_id: str) -> None:
        if track_id in self._tracks:
            self._tracks[track_id].uncertain = False

    def reset(self) -> None:
        self._tracks.clear()

    def update(self, blips: list[Blip], delta: Similarity) -> list[Track]:
        tracks = list(self._tracks.values())
        predicted = {t.id: delta.apply((t.x, t.y)) for t in tracks}

        pairs = sorted(
            (math.dist(predicted[t.id], (bl.x, bl.y)), ti, bi)
            for ti, t in enumerate(tracks) for bi, bl in enumerate(blips)
            if math.dist(predicted[t.id], (bl.x, bl.y)) <= self.max_jump_px
        )
        track_to_blip: dict[int, int] = {}
        used_blips: set[int] = set()
        for _, ti, bi in pairs:
            if ti not in track_to_blip and bi not in used_blips:
                track_to_blip[ti] = bi
                used_blips.add(bi)

        # An unmatched track sitting on a matched, unusually big blob: the two aircraft merged.
        for _, ti, bi in pairs:
            if ti in track_to_blip or bi not in used_blips:
                continue
            if blips[bi].area >= self.merge_area_ratio * tracks[ti].area:
                track_to_blip[ti] = bi

        sharing: dict[int, int] = {}
        for bi in track_to_blip.values():
            sharing[bi] = sharing.get(bi, 0) + 1

        for ti, track in enumerate(tracks):
            if ti in track_to_blip:
                blip = blips[track_to_blip[ti]]
                shared = sharing[track_to_blip[ti]] > 1
                if track.merged and not shared:
                    track.uncertain = True
                track.merged = shared
                track.x, track.y, track.missed = blip.x, blip.y, 0
                if not shared:
                    track.area = blip.area
            else:
                track.x, track.y = predicted[track.id]
                track.missed += 1
                if track.missed > self.max_missed:
                    del self._tracks[track.id]

        for bi, blip in enumerate(blips):
            if bi not in used_blips:
                new = Track(f"b{next(self._ids)}", blip.x, blip.y, blip.area)
                self._tracks[new.id] = new

        return list(self._tracks.values())
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_tracker.py -q`
Expected: all pass

### Task 5: View model and engine

**Files:**
- Create: `src/vector365/overlay/vision/view.py`
- Create: `src/vector365/overlay/vision/engine.py`
- Test: `tests/overlay/test_engine.py`

`ViewModel` holds `screen_to_grid`, set by the line-up lock and updated every frame (`M^-1` then `S`). `VisionEngine.process(rgb)` ties it together and sends no sightings while lost or not locked.

- [ ] **Step 1: Write the failing tests**

```python
import numpy as np
import pytest

from tests.overlay.conftest import paint_plane
from vector365.overlay.vision.engine import VisionEngine
from vector365.overlay.vision.view import ViewModel
from vector365.overlay.vision.viewtrack import FrameDelta
from vector365.shared.grid import Similarity

NM_PER_PX = 0.05


def delta(scale=1.0, dx=0.0, dy=0.0, ok=True, c=(100.0, 100.0)):
    return FrameDelta(scale, dx, dy, c[0], c[1], confidence=0.9 if ok else 0.0, ok=ok)


# --- view model ---------------------------------------------------------------

def test_unlocked_view_is_not_active():
    view = ViewModel()
    assert not view.active
    view.apply(delta(dx=5))
    assert view.screen_to_grid is None


def test_pan_keeps_map_points_fixed():
    view = ViewModel()
    view.lock(Similarity(NM_PER_PX, 0, 10.0, 20.0))
    before = view.to_grid((50, 60))
    view.apply(delta(dx=12, dy=-4))          # content moved right 12, up 4
    assert view.to_grid((62, 56)) == pytest.approx(before)
    assert view.to_screen(before) == pytest.approx((62, 56))


def test_zoom_keeps_map_points_fixed():
    view = ViewModel()
    view.lock(Similarity(NM_PER_PX, 0, 10.0, 20.0))
    before = view.to_grid((150, 100))
    view.apply(delta(scale=2.0))             # zoom x2 about (100, 100): (150,100) -> (200,100)
    assert view.to_grid((200, 100)) == pytest.approx(before)
    assert view.screen_to_grid.scale == pytest.approx(NM_PER_PX / 2)


def test_bad_delta_loses_alignment_and_recentre_restores():
    view = ViewModel()
    ref = Similarity(NM_PER_PX, 0, 10.0, 20.0)
    view.lock(ref)
    view.apply(delta(dx=30))
    view.apply(delta(ok=False))
    assert view.lost and not view.active
    view.apply(delta(dx=5))                  # ignored while lost
    view.recentre()
    assert view.active and view.screen_to_grid == ref


# --- engine (real screenshot + painted aircraft) ------------------------------

SIZE = 400


def frame(minimap, cam_x, cam_y, planes):
    img = minimap.copy()
    for x, y in planes:
        paint_plane(img, x, y)
    return img[cam_y:cam_y + SIZE, cam_x:cam_x + SIZE].copy()


def locked_engine(cam_x, cam_y):
    view = ViewModel()
    # capture pixel p shows image pixel p + cam; say grid = image pixel * NM_PER_PX
    view.lock(Similarity(NM_PER_PX, 0, cam_x * NM_PER_PX, cam_y * NM_PER_PX))
    return VisionEngine(view)


def test_engine_reports_aircraft_in_grid_through_a_pan(minimap):
    engine = locked_engine(300, 250)
    r1 = engine.process(frame(minimap, 300, 250, [(420, 380), (560, 470)]))
    assert not r1.lost
    got = sorted((round(x / NM_PER_PX), round(y / NM_PER_PX)) for _, x, y in r1.sightings)
    assert got == [(420, 380), (560, 470)]

    # camera pans 20 px right / 10 px down; first aircraft moves 3 px east on the map
    r2 = engine.process(frame(minimap, 320, 260, [(423, 380), (560, 470)]))
    got2 = {sid: (x / NM_PER_PX, y / NM_PER_PX) for sid, x, y in r2.sightings}
    ids1 = {sid for sid, _, _ in r1.sightings}
    assert set(got2) == ids1  # same local ids kept through the pan
    assert sorted(got2.values()) == [pytest.approx((423, 380), abs=1.0), pytest.approx((560, 470), abs=1.0)]


def test_engine_lost_on_garbage_frame_sends_nothing(minimap):
    engine = locked_engine(300, 250)
    engine.process(frame(minimap, 300, 250, [(420, 380)]))
    noise = np.random.default_rng(3).integers(0, 255, (SIZE, SIZE, 3), dtype=np.uint8)
    r = engine.process(noise)
    assert r.lost and r.sightings == []


def test_recentre_resumes_from_reference(minimap):
    engine = locked_engine(300, 250)
    engine.process(frame(minimap, 300, 250, []))
    engine.process(np.random.default_rng(3).integers(0, 255, (SIZE, SIZE, 3), dtype=np.uint8))
    engine.recentre()
    r = engine.process(frame(minimap, 300, 250, [(420, 380)]))  # user put the map back on the saved view
    assert not r.lost
    assert [(round(x / NM_PER_PX), round(y / NM_PER_PX)) for _, x, y in r.sightings] == [(420, 380)]
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_engine.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/vision/view.py`:

```python
"""Which part of the world grid the in-game map is showing right now (spec 5.2, 5.3).

`screen_to_grid` maps a pixel in the map capture to grid nm. It's set once by the
line-up (lock) and then updated every frame from the measured pan/zoom. If a frame
can't be tracked, the view is `lost` until the user presses Re-centre after putting
the in-game map back on the saved view.
"""
from __future__ import annotations

from vector365.shared.grid import Point, Similarity

from .viewtrack import FrameDelta


class ViewModel:
    def __init__(self) -> None:
        self.screen_to_grid: Similarity | None = None
        self.reference: Similarity | None = None
        self.lost = False

    @property
    def active(self) -> bool:
        return self.screen_to_grid is not None and not self.lost

    def lock(self, screen_to_grid: Similarity) -> None:
        self.reference = screen_to_grid
        self.screen_to_grid = screen_to_grid
        self.lost = False

    def apply(self, delta: FrameDelta) -> None:
        if not self.active:
            return
        if not delta.ok:
            self.lost = True
            return
        # new pixel = M(old pixel)  =>  grid = S_old(M^-1(new pixel))
        self.screen_to_grid = delta.as_similarity().inverse().then(self.screen_to_grid)

    def recentre(self) -> None:
        if self.reference is not None:
            self.screen_to_grid = self.reference
            self.lost = False

    def to_grid(self, p: Point) -> Point:
        return self.screen_to_grid.apply(p)

    def to_screen(self, g: Point) -> Point:
        return self.screen_to_grid.inverse().apply(g)
```

`src/vector365/overlay/vision/engine.py`:

```python
"""One step of the overlay's vision loop: capture in, sightings out.

process(rgb) measures the map's pan/zoom since the last capture, updates the view,
finds red blips, keeps their identities, and returns grid-position sightings ready
to send to the relay. While the view is lost (or not lined up yet) it sends nothing,
so a misaligned overlay can never push tags to wrong positions (spec 12).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vector365.shared.grid import Similarity

from .blips import BlipConfig, detect_blips
from .tracker import LocalTracker, Track
from .view import ViewModel
from .viewtrack import FrameDelta, FrameTracker, to_gray


@dataclass
class EngineResult:
    lost: bool
    tracks: list[Track]
    sightings: list[tuple[str, float, float]]  # (local id, grid x, grid y)
    delta: FrameDelta | None


class VisionEngine:
    def __init__(self, view: ViewModel, blip_config: BlipConfig = BlipConfig(),
                 frame_tracker: FrameTracker | None = None, tracker: LocalTracker | None = None):
        self.view = view
        self.blip_config = blip_config
        self.frame_tracker = frame_tracker or FrameTracker()
        self.tracker = tracker or LocalTracker()
        self._prev_gray: np.ndarray | None = None

    def recentre(self) -> None:
        """The user put the in-game map back on the saved view: restart from the reference."""
        self.view.recentre()
        self._prev_gray = None
        self.tracker.reset()

    def process(self, rgb: np.ndarray) -> EngineResult:
        gray = to_gray(rgb)
        delta = None
        motion = Similarity.identity()
        if self._prev_gray is not None and self._prev_gray.shape == gray.shape:
            delta = self.frame_tracker.estimate(self._prev_gray, gray)
            self.view.apply(delta)
            if delta.ok:
                motion = delta.as_similarity()
        self._prev_gray = gray

        tracks = self.tracker.update(detect_blips(rgb, self.blip_config), motion)
        if not self.view.active:
            return EngineResult(True, tracks, [], delta)
        sightings = [(t.id, *self.view.to_grid((t.x, t.y))) for t in self.tracker.visible()]
        return EngineResult(False, tracks, sightings, delta)
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_engine.py -q`
Expected: all pass

### Task 6: Dependencies and full suite

- [ ] Add the `overlay` extra (numpy, scipy, mss, PyQt6) and the same plus pillow to `dev` in `pyproject.toml`.
- [ ] Run `.venv\Scripts\python -m pytest -q -p no:warnings`. Expected: all pass.
