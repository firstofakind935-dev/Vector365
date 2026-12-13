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
