"""Vectoring: assigning a heading to an aircraft (double-click it, drag and let go or aim and click).

Pure helpers shared by the app and the canvas. Grid north is screen up (the line-up
projection has no rotation), so a heading turns into a screen direction directly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

HEADING_STEP = 5          # ATC assigns headings in 5 degree steps
# Length of the dashed assigned-heading line on a tag, in nm so it scales with the map zoom:
# the same as 24Scope's vector line, which runs from the Rockford FIR corner at (14.64, 24.27)
# to the coast of mainland Rockford on heading 075.
HEADING_LINE_NM = 0.95


def snap_heading(deg: float, step: int = HEADING_STEP) -> int:
    """Nearest assignable heading, 5..360 (north is 360, never 0)."""
    return round(deg / step) * step % 360 or 360


def bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Exact heading from grid point a to b in degrees, grid north (y grows south)."""
    return math.degrees(math.atan2(b[0] - a[0], -(b[1] - a[1]))) % 360


def heading_line_px(nm_per_px: float) -> float:
    """On-screen length of the assigned-heading line at the current map zoom."""
    return HEADING_LINE_NM / nm_per_px


def heading_end(x: float, y: float, heading: float, length: float) -> tuple[float, float]:
    """Screen point `length` px from (x, y) along `heading`."""
    r = math.radians(heading)
    return x + length * math.sin(r), y - length * math.cos(r)


@dataclass
class VectorAim:
    """What the canvas draws while vectoring: aircraft (or start point) to the cursor."""
    ox: float               # origin, screen px (follows the aircraft)
    oy: float
    cx: float               # cursor, screen px
    cy: float
    heading: int            # snapped heading to assign
    distance: float         # nm, origin to cursor
    callsign: str | None    # None for a free measuring vector
    can_assign: bool        # a click will send the heading to the relay
