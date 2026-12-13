"""Screen <-> grid for drawing and line-up (spec 5.1, 5.2).

The vision engine works in *capture pixels* (physical pixels of the map area, origin
at its top-left). The window draws in *logical* (Qt) pixels. With the map area at
(ax, ay) logical and a display scale `dpr`:

    capture pixel p = (L - (ax, ay)) * dpr

`Projection` holds the capture->grid transform plus the area, and gives the
logical<->grid mapping used for painting, hit-testing and line-up pan/zoom.
"""
from __future__ import annotations

from dataclasses import dataclass

from vector365.shared.grid import Point, Similarity


@dataclass(frozen=True)
class Projection:
    capture_to_grid: Similarity
    area: tuple[int, int, int, int]   # x, y, w, h (logical)
    dpr: float = 1.0

    @property
    def logical_to_capture(self) -> Similarity:
        ax, ay = self.area[0], self.area[1]
        return Similarity(self.dpr, 0.0, -ax * self.dpr, -ay * self.dpr)

    @property
    def logical_to_grid(self) -> Similarity:
        return self.logical_to_capture.then(self.capture_to_grid)

    def to_grid(self, logical: Point) -> Point:
        return self.logical_to_grid.apply(logical)

    def to_screen(self, grid: Point) -> Point:
        return self.logical_to_grid.inverse().apply(grid)

    def capture_to_screen(self, p: Point) -> Point:
        return self.logical_to_capture.inverse().apply(p)

    @property
    def nm_per_px(self) -> float:
        return self.logical_to_grid.scale

    def contains(self, logical: Point, margin: float = 0.0) -> bool:
        x, y, w, h = self.area
        return x - margin <= logical[0] <= x + w + margin and y - margin <= logical[1] <= y + h + margin

    def _with_logical(self, logical_to_grid: Similarity) -> Projection:
        return Projection(self.logical_to_capture.inverse().then(logical_to_grid), self.area, self.dpr)

    def panned(self, dx: float, dy: float) -> Projection:
        """The outline was dragged by (dx, dy) logical pixels."""
        return self._with_logical(Similarity(1.0, 0.0, -dx, -dy).then(self.logical_to_grid))

    def zoomed(self, factor: float, about: Point) -> Projection:
        """The outline grew by `factor` around a logical point (mouse wheel)."""
        cx, cy = about
        grow = Similarity(factor, 0.0, cx * (1 - factor), cy * (1 - factor))
        return self._with_logical(grow.inverse().then(self.logical_to_grid))

    @classmethod
    def fit(cls, area: tuple[int, int, int, int], dpr: float, pairs: list[tuple[Point, Point]],
            fallback: Projection) -> Projection:
        """Line-up from clicked airports: pairs of (logical click, airport grid position).

        Two or more airports fix scale and position (least squares, no rotation: the
        in-game map is always north-up). With one airport the fallback's scale is kept
        and the outline is moved so that airport sits under the click.
        """
        if not pairs:
            return fallback
        if len(pairs) == 1:
            (lx, ly), (gx, gy) = pairs[0]
            k = fallback.logical_to_grid.scale
        else:
            n = len(pairs)
            mlx = sum(p[0][0] for p in pairs) / n
            mly = sum(p[0][1] for p in pairs) / n
            mgx = sum(p[1][0] for p in pairs) / n
            mgy = sum(p[1][1] for p in pairs) / n
            num = sum((l[0] - mlx) * (g[0] - mgx) + (l[1] - mly) * (g[1] - mgy) for l, g in pairs)
            den = sum((l[0] - mlx) ** 2 + (l[1] - mly) ** 2 for l, _ in pairs)
            if den == 0 or num <= 0:   # clicks on one spot, or mirrored: can't trust them
                return fallback
            k = num / den
            (lx, ly), (gx, gy) = (mlx, mly), (mgx, mgy)
        logical = Similarity(k, 0.0, gx - k * lx, gy - k * ly)
        return cls(Similarity.identity(), area, dpr)._with_logical(logical)

    @classmethod
    def centred(cls, area: tuple[int, int, int, int], dpr: float, centre: Point, span_nm: float) -> Projection:
        """A starting outline: `centre` (grid) in the middle of the area, `span_nm` across its width."""
        x, y, w, h = area
        k = span_nm / max(w, 1)
        logical = Similarity(k, 0.0, centre[0] - (x + w / 2) * k, centre[1] - (y + h / 2) * k)
        return cls(Similarity(1.0, 0.0, 0.0, 0.0), area, dpr)._with_logical(logical)
