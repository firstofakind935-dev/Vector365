"""Load vector365's data files into one object."""
from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources

from .airspace import Airspace
from .grid import Similarity


# FIRs worked by another FIR's controller: ISKP and IBTH share one controller, so they are
# one sector (id IBTH) for coverage, labels and handoff prompts.
SHARED_CONTROL = {"ISKP": "IBTH"}


def _load(name: str):
    return json.loads(resources.files("vector365").joinpath("data", name).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Airport:
    icao: str
    name: str
    x: float
    y: float
    runways: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Navaid:
    ident: str
    kind: str        # "waypoint" | "vor"
    x: float
    y: float


@dataclass
class World:
    airspace: Airspace
    airports: dict[str, Airport]
    airport_fir: dict[str, str | None]
    fir_neighbours: dict[str, frozenset[str]]
    frequencies: dict[str, str]
    station_names: dict[str, str]
    unicom_frequency: str
    grid_from_game: Similarity
    navaids: tuple[Navaid, ...] = ()
    unavailable_stations: frozenset[str] = frozenset()   # e.g. ILKL_GND: Lukla only has a tower

    @classmethod
    def load(cls) -> World:
        airspace = Airspace.from_json(_load("sectors.json"), SHARED_CONTROL)
        airports = {
            a["icao"]: Airport(a["icao"], a["name"], a["x"], a["y"],
                               tuple((r["designator"], r["heading"]) for r in a["runways"]))
            for a in _load("airports.json")
        }
        stations = _load("stations.json")
        return cls(
            airspace=airspace,
            airports=airports,
            airport_fir={icao: airspace.fir_at(a.x, a.y) for icao, a in airports.items()},
            fir_neighbours={fir: airspace.neighbours(fir) for fir in airspace.firs},
            frequencies={s["callsign"]: s["frequency"] for s in stations["stations"]},
            station_names={s["callsign"]: s["name"] for s in stations["stations"]},
            unicom_frequency=stations["unicom_frequency"],
            grid_from_game=Similarity.from_matrix(_load("game_frame.json")["gridFromGame"]),
            unavailable_stations=frozenset(stations.get("unavailable", ())),
            navaids=tuple(Navaid(n["id"], n["type"], n["x"], n["y"]) for n in _load("navaids.json")),
        )

    def frequency(self, callsign: str) -> str | None:
        return self.frequencies.get(callsign.upper())
