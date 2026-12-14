"""The overlay's saved settings: relay address, login token and per-station line-ups.

Stored as JSON in the user's app data folder (%APPDATA%\\vector365\\settings.json).
VECTOR365_HOME overrides the folder (tests, portable use); VECTOR365_RELAY overrides
the relay address.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from vector365.shared.grid import Similarity

DEFAULT_RELAY = "https://vector365-production.up.railway.app"


def app_dir() -> Path:
    home = os.environ.get("VECTOR365_HOME")
    if home:
        return Path(home)
    return Path(os.environ.get("APPDATA") or Path.home()) / "vector365"


@dataclass
class Lineup:
    """Where the in-game map sits on screen and the locked reference view.

    area:   (x, y, w, h) of the map area in screen (logical) pixels
    matrix: capture pixel -> grid nm, as [[a, -b, tx], [b, a, ty]]
    """
    area: tuple[int, int, int, int]
    matrix: list[list[float]]

    @property
    def screen_to_grid(self) -> Similarity:
        return Similarity.from_matrix(self.matrix)

    @staticmethod
    def matrix_of(s: Similarity) -> list[list[float]]:
        return [[s.a, -s.b, s.tx], [s.b, s.a, s.ty]]


def box_key(area: tuple[int, int, int, int]) -> str:
    """Saved start zoom is per map box size: screens and windows differ between players."""
    return f"{int(area[2])}x{int(area[3])}"


@dataclass
class Settings:
    relay_url: str = DEFAULT_RELAY
    token: str = ""
    last_callsign: str = ""
    last_frequency: str = ""
    handoff_nm: float = 2.0
    hide_sup: bool = False   # supervisor: not listed as SUP until they take a station
    lineups: dict[str, Lineup] = field(default_factory=dict)
    spots: dict[str, tuple[float, float]] = field(default_factory=dict)   # station -> player spot (grid nm)
    spans: dict[str, float] = field(default_factory=dict)                 # map box "WxH" -> nm across at start zoom
    wheel_factor: float | None = None                                     # in-game zoom per wheel tick (learned)

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        path = path or app_dir() / "settings.json"
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                s = cls(
                    relay_url=data.get("relay_url", DEFAULT_RELAY),
                    token=data.get("token", ""),
                    last_callsign=data.get("last_callsign", ""),
                    last_frequency=data.get("last_frequency", ""),
                    handoff_nm=float(data.get("handoff_nm", 2.0)),
                    hide_sup=bool(data.get("hide_sup", False)),
                    lineups={k: Lineup(tuple(v["area"]), v["matrix"]) for k, v in data.get("lineups", {}).items()},
                    spots={k: (float(v[0]), float(v[1])) for k, v in data.get("spots", {}).items()},
                    spans={k: float(v) for k, v in data.get("spans", {}).items()},
                    wheel_factor=(float(data["wheel_factor"]) if data.get("wheel_factor") else None),
                )
            except (ValueError, KeyError, TypeError):
                s = cls()  # unreadable file: start fresh rather than refuse to launch
        env_relay = os.environ.get("VECTOR365_RELAY")
        if env_relay:
            s.relay_url = env_relay
        s.relay_url = s.relay_url.rstrip("/")
        return s

    def span_for(self, area: tuple[int, int, int, int] | None, tol: float = 0.03) -> float | None:
        """Start span for this map box, or for a saved box within `tol` of its size."""
        if area is None:
            return None
        exact = self.spans.get(box_key(area))
        if exact:
            return exact
        best = None
        for key, span in self.spans.items():
            try:
                w, h = (int(v) for v in key.split("x"))
            except ValueError:
                continue
            err = max(abs(w - area[2]) / max(area[2], 1), abs(h - area[3]) / max(area[3], 1))
            if err <= tol and (best is None or err < best[0]):
                best = (err, span)
        return best[1] if best else None

    def save(self, path: Path | None = None) -> None:
        path = path or app_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data["lineups"] = {k: {"area": list(v.area), "matrix": v.matrix} for k, v in self.lineups.items()}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
