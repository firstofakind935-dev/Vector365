"""Match one overlay's sightings to live tags by distance (spec 6.1)."""
from __future__ import annotations

import math

MATCH_RADIUS_NM = 1.5


def match_sightings(tags: dict[str, tuple[float, float]], sightings: list[tuple[str, float, float]],
                    radius_nm: float = MATCH_RADIUS_NM) -> dict[str, str]:
    """Return {sighting local_id: tag_id}. Closest pairs are matched first; each tag and
    each sighting is used at most once."""
    pairs = []
    for local_id, sx, sy in sightings:
        for tag_id, (tx, ty) in tags.items():
            d = math.hypot(sx - tx, sy - ty)
            if d <= radius_nm + 1e-9:
                pairs.append((d, local_id, tag_id))
    pairs.sort()
    result: dict[str, str] = {}
    used_tags: set[str] = set()
    for _, local_id, tag_id in pairs:
        if local_id in result or tag_id in used_tags:
            continue
        result[local_id] = tag_id
        used_tags.add(tag_id)
    return result
