"""Automatic handoff prompt (spec 6.4) and the vector tool's maths (spec 5.6).

`HandoffWatcher.update(tags, now)` gets my assumed tags each frame. When one comes
within `threshold_nm` of my FIR's edge and its last positions point outward, it
returns a prompt with the FIR it's heading into (or UNICOM). Each tag is prompted
once per approach; it re-arms after moving back inside by a margin.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from shapely.geometry import Point as _Pt

from vector365.shared.airspace import Airspace

HISTORY = 6           # positions kept per tag
MIN_MOVE_NM = 0.05    # ignore jitter: need this much movement across the history
REARM_MARGIN_NM = 1.0


@dataclass(frozen=True)
class Prompt:
    tag_id: str
    callsign: str
    fir_ahead: str    # a FIR id or "UNICOM"


class HandoffWatcher:
    def __init__(self, airspace: Airspace, threshold_nm: float = 2.0, lookahead_nm: float | None = None):
        self.airspace = airspace
        self.threshold_nm = threshold_nm
        self.lookahead_nm = lookahead_nm if lookahead_nm is not None else threshold_nm + 1.0
        self._paths: dict[str, deque] = {}
        self._prompted: set[str] = set()

    def reset(self) -> None:
        self._paths.clear()
        self._prompted.clear()

    def update(self, my_fir: str | None, my_tags: list[tuple[str, str, float, float]]) -> list[Prompt]:
        """my_tags: (tag_id, callsign, x, y) for tags my station owns."""
        if not my_fir or my_fir not in self.airspace.firs:
            self.reset()
            return []
        prompts: list[Prompt] = []
        seen = set()
        for tag_id, callsign, x, y in my_tags:
            seen.add(tag_id)
            path = self._paths.setdefault(tag_id, deque(maxlen=HISTORY))
            if not path or path[-1] != (x, y):
                path.append((x, y))
            inside = self.airspace.firs[my_fir].covers(_Pt(x, y))
            dist = self.airspace.distance_to_boundary(my_fir, x, y)
            if tag_id in self._prompted:
                if inside and dist > self.threshold_nm + REARM_MARGIN_NM:
                    self._prompted.discard(tag_id)
                continue
            if dist > self.threshold_nm and inside:
                continue
            if len(path) < 2 or math.dist(path[0], path[-1]) < MIN_MOVE_NM:
                continue
            # Use the whole short history as the direction, so one noisy fix doesn't decide it.
            ahead = self.airspace.fir_ahead(my_fir, [path[0], path[-1]], self.lookahead_nm + dist)
            if ahead is None:
                continue
            self._prompted.add(tag_id)
            prompts.append(Prompt(tag_id, callsign, ahead))
        for gone in set(self._paths) - seen:
            del self._paths[gone]
            self._prompted.discard(gone)
        return prompts


def heading_distance(a: tuple[float, float], b: tuple[float, float]) -> tuple[str, float]:
    """Vector tool readout from grid point a to b: 3-digit heading (grid north, y is south) and nm."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    dist = math.hypot(dx, dy)
    hdg = math.degrees(math.atan2(dx, -dy)) % 360
    hdg_int = round(hdg) % 360 or 360
    return f"{hdg_int:03d}", dist
