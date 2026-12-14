"""One step of the overlay's vision loop: capture in, sightings out.

process(rgb) measures the map's pan/zoom since the last capture, updates the view,
finds red blips, keeps their identities, and returns grid-position sightings ready
to send to the relay. While the view is lost (or not lined up yet) it sends nothing,
so a misaligned overlay can never push tags to wrong positions (spec 12).
"""
from __future__ import annotations

import statistics
import threading
from dataclasses import dataclass

import numpy as np

from vector365.shared.grid import Similarity

from .blips import BlipConfig, detect_blips
from .tracker import LocalTracker, Track
from .view import ViewModel
from .viewtrack import FrameDelta, FrameTracker, Prepared, prepare_rgb


WHEEL_MIN, WHEEL_MAX = 1.05, 2.0
MAX_UNREADABLE = 10   # frames in a row the map can't be read before the view counts as lost


class WheelLearner:
    """In-game zoom per wheel tick, from frames that had exactly one tick."""

    def __init__(self, keep: int = 15, need: int = 3):
        self._samples: list[float] = []
        self.keep, self.need = keep, need

    def add(self, scale: float, ticks: int) -> None:
        if abs(ticks) != 1 or scale <= 0:
            return
        f = scale if ticks > 0 else 1 / scale
        if WHEEL_MIN <= f <= WHEEL_MAX:
            self._samples = (self._samples + [f])[-self.keep:]

    @property
    def factor(self) -> float | None:
        return statistics.median(self._samples) if len(self._samples) >= self.need else None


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
        self._prev: Prepared | None = None
        self.wheel = WheelLearner()
        self._mouse_lock = threading.Lock()
        self._mouse: Similarity | None = None
        self._ticks = 0
        self._unreadable = 0   # frames in a row compared against the last readable one

    def add_mouse(self, motion: Similarity, ticks: int) -> None:
        """Called from the UI thread: map motion seen through the mouse since the last frame."""
        with self._mouse_lock:
            self._mouse = motion if self._mouse is None else self._mouse.then(motion)
            self._ticks += ticks

    def _take_mouse(self) -> tuple[Similarity | None, int]:
        with self._mouse_lock:
            m, t = self._mouse, self._ticks
            self._mouse, self._ticks = None, 0
            return m, t

    def _apply_delta(self, delta: FrameDelta) -> Similarity:
        """Update the view from one frame; returns the motion used for the blip tracker.
        Mouse motion only fills in for frames the image tracker can't read: a readable
        frame already contains it, so using both would count it twice."""
        mouse, ticks = self._take_mouse()
        if not delta.ok and mouse is not None and self.view.active:
            self._unreadable = 0
            self.view.apply_motion(mouse)
            return mouse
        if delta.ok:
            self._unreadable = 0
            self.view.apply(delta)
            self.wheel.add(delta.scale, ticks)
            return delta.as_similarity()
        # one blurry frame mid-zoom shouldn't lose the view: keep comparing against the last
        # readable frame for a few frames, and only then give up
        self._unreadable += 1
        if self._unreadable > MAX_UNREADABLE:
            self.view.apply(delta)
        return Similarity.identity()

    def recentre_on(self, centre_grid, centre_px) -> None:
        """The map was re-centred on the player (small -> big): keep the zoom, move the centre."""
        self.view.recentre_on(centre_grid, centre_px)
        self._take_mouse()
        self._prev = None
        self._unreadable = 0
        self.tracker.reset()

    def recentre(self) -> None:
        """The user put the in-game map back on the saved view: restart from the reference."""
        self.view.recentre()
        self._take_mouse()
        self._prev = None
        self._unreadable = 0
        self.tracker.reset()

    def process(self, rgb: np.ndarray) -> EngineResult:
        cur = prepare_rgb(rgb, self.frame_tracker.work_size)
        delta = None
        motion = Similarity.identity()
        if self._prev is not None and self._prev.full_shape == cur.full_shape:
            delta = self.frame_tracker.estimate_prepared(self._prev, cur)
            motion = self._apply_delta(delta)
        retrying = 0 < self._unreadable <= MAX_UNREADABLE and self.view.active
        if not retrying:
            self._prev = cur

        if retrying:   # not sure where the map is this frame: freeze the tracks, send nothing
            return EngineResult(False, self.tracker.all(), [], delta)
        tracks = self.tracker.update(detect_blips(rgb, self.blip_config), motion)
        if not self.view.active:
            return EngineResult(True, tracks, [], delta)
        sightings = [(t.id, *self.view.to_grid((t.x, t.y))) for t in self.tracker.visible()]
        return EngineResult(False, tracks, sightings, delta)
