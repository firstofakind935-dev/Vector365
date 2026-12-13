"""FIR/TMA geometry in grid nm."""
from __future__ import annotations

import math

from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon
from shapely.ops import unary_union

UNICOM = "UNICOM"
Point = tuple[float, float]


def _polygon(points: list[list[float]]) -> Polygon:
    poly = Polygon(points)
    return poly if poly.is_valid else poly.buffer(0)


class Airspace:
    def __init__(self, firs: dict[str, Polygon], tmas: dict[str, Polygon], touch_tolerance_nm: float = 0.3,
                 inner_borders: list[list[Point]] | None = None):
        self.firs = firs
        self.tmas = tmas
        self.inner_borders = inner_borders or []   # old borders inside a merged sector (drawn faintly)
        ids = list(firs)
        neighbours: dict[str, set[str]] = {i: set() for i in ids}
        for i, a in enumerate(ids):
            grown = firs[a].buffer(touch_tolerance_nm)
            for b in ids[i + 1:]:
                if grown.intersects(firs[b]):
                    neighbours[a].add(b)
                    neighbours[b].add(a)
        self._neighbours = {k: frozenset(v) for k, v in neighbours.items()}
        # Smallest first, so overlapping FIRs resolve to the more specific one.
        self._by_area = sorted(ids, key=lambda i: firs[i].area)

    @classmethod
    def from_json(cls, data: dict, shared: dict[str, str] | None = None) -> Airspace:
        """shared: FIR -> the FIR whose controller also works it. Those are merged into one
        sector under the second id: one controller, no handoffs across the old border."""
        firs = {f["id"]: _polygon(f["points"]) for f in data["firs"]}
        tmas = {t["id"]: _polygon(t["points"]) for t in data["tmas"]}
        borders: list[list[Point]] = []
        for part, into in (shared or {}).items():
            if part not in firs or into not in firs:
                continue
            a, b = firs.pop(part), firs[into]
            line = a.boundary.intersection(b.boundary.buffer(1e-3))
            for seg in getattr(line, "geoms", [line]):
                if seg.length > 0:
                    borders.append([tuple(c) for c in seg.coords])
            merged = unary_union([a.buffer(1e-4), b.buffer(1e-4)]).buffer(-1e-4)
            firs[into] = merged.simplify(1e-3)
        return cls(firs, tmas, inner_borders=borders)

    def fir_at(self, x: float, y: float) -> str | None:
        p = ShapelyPoint(x, y)
        for fir in self._by_area:
            if self.firs[fir].covers(p):
                return fir
        return None

    def neighbours(self, fir: str) -> frozenset[str]:
        return self._neighbours.get(fir, frozenset())

    def distance_to_boundary(self, fir: str, x: float, y: float) -> float:
        return self.firs[fir].exterior.distance(ShapelyPoint(x, y))

    @staticmethod
    def project_path(path: list[Point], distance_nm: float) -> Point | None:
        """Extend the last leg of a track by distance_nm. None if it isn't moving."""
        if len(path) < 2:
            return None
        (x0, y0), (x1, y1) = path[-2], path[-1]
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length == 0:
            return None
        return (x1 + dx / length * distance_nm, y1 + dy / length * distance_nm)

    def fir_ahead(self, current_fir: str, path: list[Point], lookahead_nm: float) -> str | None:
        """FIR the track is heading into within lookahead_nm, UNICOM if outside every FIR,
        None if it stays in current_fir or isn't moving."""
        ahead = self.project_path(path, lookahead_nm)
        if ahead is None:
            return None
        fir = self.fir_at(*ahead)
        if fir == current_fir:
            return None
        return fir or UNICOM
