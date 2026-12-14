"""Map motion from the mouse (spec: auto line-up, following the mouse).

Turns the cursor, the left button and wheel ticks over the in-game map into capture-pixel
motion (previous capture px -> current capture px), the same convention as FrameDelta.
Pure: the Win32 reading lives in ui/win32.py.
"""
from __future__ import annotations

from vector365.shared.grid import Point, Similarity

Rect = tuple[int, int, int, int]


def _inside(area: Rect, p: Point) -> bool:
    x, y, w, h = area
    return x <= p[0] < x + w and y <= p[1] < y + h


class MouseWatch:
    def __init__(self) -> None:
        self._last: Point | None = None   # cursor while a drag that began on the map is held

    def reset(self) -> None:
        self._last = None

    def poll(self, area: Rect, cursor: Point, left_down: bool, wheel: list[tuple[int, int, int]],
             factor: float) -> tuple[Similarity | None, int]:
        motion: Similarity | None = None
        if left_down:
            if self._last is not None:
                dx, dy = cursor[0] - self._last[0], cursor[1] - self._last[1]
                if dx or dy:
                    motion = Similarity(1.0, 0.0, float(dx), float(dy))
                self._last = cursor
            elif _inside(area, cursor):
                self._last = cursor
        else:
            self._last = None
        ticks = 0
        for px, py, n in wheel:
            if not n or not _inside(area, (px, py)):
                continue
            f = factor ** n
            cx, cy = px - area[0], py - area[1]
            z = Similarity(f, 0.0, cx * (1 - f), cy * (1 - f))
            motion = z if motion is None else motion.then(z)
            ticks += n
        return motion, ticks
