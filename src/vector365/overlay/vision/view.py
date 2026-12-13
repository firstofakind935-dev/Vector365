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

    def unlock(self) -> None:
        """Line-up started again: stop tracking until the next lock."""
        self.screen_to_grid = None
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
