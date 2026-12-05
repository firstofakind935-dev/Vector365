"""Coordinate transforms.

Every shared position in vector365 is in the world grid: nautical miles, x east,
y south, origin at the north-west corner (the same grid as AutoATC's public radar
API). Screen pixels also grow right/down, so pixel <-> grid is a similarity
(uniform scale + rotation + translation) with no mirroring.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

WORLD_MAP_PX_PER_NM = 24.0

Point = tuple[float, float]


@dataclass(frozen=True)
class Similarity:
    """(x, y) -> (a*x - b*y + tx, b*x + a*y + ty)."""

    a: float
    b: float
    tx: float
    ty: float

    @classmethod
    def identity(cls) -> Similarity:
        return cls(1.0, 0.0, 0.0, 0.0)

    @classmethod
    def from_matrix(cls, m: list[list[float]]) -> Similarity:
        """From [[a, -b, tx], [b, a, ty]] (the layout used in game_frame.json)."""
        return cls(m[0][0], m[1][0], m[0][2], m[1][2])

    @classmethod
    def from_point_pairs(cls, src1: Point, dst1: Point, src2: Point, dst2: Point) -> Similarity:
        s1, s2 = complex(*src1), complex(*src2)
        d1, d2 = complex(*dst1), complex(*dst2)
        if s1 == s2:
            raise ValueError("source points must differ")
        m = (d2 - d1) / (s2 - s1)
        t = d1 - m * s1
        return cls(m.real, m.imag, t.real, t.imag)

    def apply(self, p: Point) -> Point:
        x, y = p
        return (self.a * x - self.b * y + self.tx, self.b * x + self.a * y + self.ty)

    def inverse(self) -> Similarity:
        inv = 1 / complex(self.a, self.b)
        t = -inv * complex(self.tx, self.ty)
        return Similarity(inv.real, inv.imag, t.real, t.imag)

    def then(self, other: Similarity) -> Similarity:
        """Apply self first, then other."""
        m1, m2 = complex(self.a, self.b), complex(other.a, other.b)
        m = m2 * m1
        t = m2 * complex(self.tx, self.ty) + complex(other.tx, other.ty)
        return Similarity(m.real, m.imag, t.real, t.imag)

    @property
    def scale(self) -> float:
        return math.hypot(self.a, self.b)


def world_map_px_to_grid(p: Point) -> Point:
    """365radar world-map.png pixels (24SPY data) -> grid nm."""
    return (p[0] / WORLD_MAP_PX_PER_NM, p[1] / WORLD_MAP_PX_PER_NM)
