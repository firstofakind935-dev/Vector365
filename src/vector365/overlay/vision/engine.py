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
from .viewtrack import FrameDelta, FrameTracker, Prepared, prepare_rgb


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

    def recentre(self) -> None:
        """The user put the in-game map back on the saved view: restart from the reference."""
        self.view.recentre()
        self._prev = None
        self.tracker.reset()

    def process(self, rgb: np.ndarray) -> EngineResult:
        cur = prepare_rgb(rgb, self.frame_tracker.work_size)
        delta = None
        motion = Similarity.identity()
        if self._prev is not None and self._prev.full_shape == cur.full_shape:
            delta = self.frame_tracker.estimate_prepared(self._prev, cur)
            self.view.apply(delta)
            if delta.ok:
                motion = delta.as_similarity()
        self._prev = cur

        tracks = self.tracker.update(detect_blips(rgb, self.blip_config), motion)
        if not self.view.active:
            return EngineResult(True, tracks, [], delta)
        sightings = [(t.id, *self.view.to_grid((t.x, t.y))) for t in self.tracker.visible()]
        return EngineResult(False, tracks, sightings, delta)
