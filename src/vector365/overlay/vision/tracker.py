"""Keep each blip's identity from frame to frame on one overlay (spec 5.5).

Before matching, last frame's positions are moved by the map's own pan/zoom (the
FrameDelta similarity), so dragging the map doesn't look like every aircraft jumped.
When two aircraft overlap into one blob, both tracks follow the blob and are marked
`merged`; when they separate again, both are marked `uncertain` until the controller
confirms which is which. The tracker never silently guesses.

Each track also keeps its own velocity (smoothed, in map-fixed pixels per frame), and
matching uses where it should be by now rather than where it was. So two aircraft that
cross or overlap keep their own identity: while merged each coasts along its own heading
(kept inside the blob), and when they separate each takes the blip ahead of it. Only
aircraft too slow to have a direction are marked `uncertain` after a split.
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
    vx: float = 0.0   # smoothed motion over the map, capture px per frame
    vy: float = 0.0

    @property
    def speed(self) -> float:
        return math.hypot(self.vx, self.vy)


VELOCITY_SMOOTHING = 0.15   # weight of the newest frame in the velocity average
MIN_SPEED_PX = 0.2          # slower than this per frame: no usable direction


class LocalTracker:
    def __init__(self, max_jump_px: float = 30.0, max_missed: int = 5, merge_area_ratio: float = 1.5):
        self.max_jump_px = max_jump_px
        self.max_missed = max_missed
        self.merge_area_ratio = merge_area_ratio
        self._tracks: dict[str, Track] = {}
        self._ids = itertools.count(1)

    def get(self, track_id: str) -> Track | None:
        return self._tracks.get(track_id)

    def all(self) -> list[Track]:
        return list(self._tracks.values())

    def visible(self) -> list[Track]:
        return [t for t in self._tracks.values() if t.missed == 0]

    def confirm(self, track_id: str) -> None:
        if track_id in self._tracks:
            self._tracks[track_id].uncertain = False

    def reset(self) -> None:
        self._tracks.clear()

    def update(self, blips: list[Blip], delta: Similarity) -> list[Track]:
        tracks = list(self._tracks.values())
        for t in tracks:   # the map's zoom scales on-screen speed too
            t.vx, t.vy = delta.a * t.vx - delta.b * t.vy, delta.b * t.vx + delta.a * t.vy
        held = {t.id: delta.apply((t.x, t.y)) for t in tracks}          # map motion only
        predicted = {t.id: (held[t.id][0] + t.vx, held[t.id][1] + t.vy) for t in tracks}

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
                if track.merged and not shared and track.speed < MIN_SPEED_PX:
                    track.uncertain = True   # parked/slow: no direction to tell them apart
                track.merged = shared
                if shared and track.speed >= MIN_SPEED_PX:
                    # overlapping: coast along its own heading, but stay on the blob
                    px, py = predicted[track.id]
                    reach = math.sqrt(blip.area)
                    off = math.hypot(px - blip.x, py - blip.y)
                    if off > reach:
                        px, py = blip.x + (px - blip.x) * reach / off, blip.y + (py - blip.y) * reach / off
                    track.x, track.y = px, py
                else:
                    if not shared:
                        hx, hy = held[track.id]
                        k = VELOCITY_SMOOTHING
                        track.vx = (1 - k) * track.vx + k * (blip.x - hx)
                        track.vy = (1 - k) * track.vy + k * (blip.y - hy)
                        track.area = blip.area
                    track.x, track.y = blip.x, blip.y
                track.missed = 0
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
