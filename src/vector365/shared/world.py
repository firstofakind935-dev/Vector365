"""Load vector365's data files into one object."""
from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources

from .airspace import Airspace
from .grid import Similarity


def _load(name: str):
    return json.loads(resources.files("vector365").joinpath("data", name).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Airport:
    icao: str
    name: str
    x: float
    y: float
    runways: tuple[tuple[str, int], ...]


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

    @classmethod
    def load(cls) -> World:
        airspace = Airspace.from_json(_load("sectors.json"))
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
        )

    def frequency(self, callsign: str) -> str | None:
        return self.frequencies.get(callsign.upper())
