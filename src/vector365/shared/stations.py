"""Station callsigns, top-down coverage and relevant stations (spec section 7)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, IntEnum

from .roles import Role


class Pos(IntEnum):
    DEL = 0
    APRON = 1   # only some airports have one (ISAU, the carriers); otherwise GND works the apron
    GND = 2
    TWR = 3
    DEP = 4
    APP = 5
    CTR = 6


AIRPORT_POSITIONS = (Pos.DEL, Pos.APRON, Pos.GND, Pos.TWR)
FIR_POSITIONS = (Pos.DEP, Pos.APP, Pos.CTR)


class Kind(Enum):
    STATION = "station"
    OBSERVER = "observer"
    SUPERVISOR = "supervisor"


@dataclass(frozen=True)
class Callsign:
    raw: str
    kind: Kind
    icao: str | None = None
    pos: Pos | None = None


_PREFIX = re.compile(r"^[A-Z0-9]+$")


def parse_callsign(text: str) -> Callsign:
    raw = text.strip().upper()
    prefix, sep, suffix = raw.rpartition("_")
    if not sep or not prefix or not _PREFIX.match(prefix):
        raise ValueError(f"bad callsign: {text!r}")
    if suffix == "OBS":
        return Callsign(raw, Kind.OBSERVER)
    if suffix == "SUP":
        return Callsign(raw, Kind.SUPERVISOR)
    if suffix in Pos.__members__:
        return Callsign(raw, Kind.STATION, prefix, Pos[suffix])
    raise ValueError(f"bad callsign: {text!r}")


@dataclass(frozen=True)
class Slot:
    scope: str  # airport ICAO for DEL/GND/TWR, FIR id for DEP/APP/CTR
    pos: Pos


@dataclass(frozen=True)
class Entry:
    """One line of a relevant-stations list: a staffed station, or UNICOM for an empty FIR."""

    callsign: str | None = None
    unicom_fir: str | None = None

    @property
    def label(self) -> str:
        return self.callsign if self.callsign else f"UNICOM {self.unicom_fir}"


_NEIGHBOUR_FIRS = "NEIGHBOUR_FIRS"
_BELOW = "BELOW"
NEIGHBOURS: dict[Pos, tuple] = {
    Pos.DEL: (Pos.GND, Pos.APP),
    Pos.APRON: (Pos.GND, Pos.TWR),
    Pos.GND: (Pos.DEL, Pos.APRON, Pos.TWR),
    Pos.TWR: (Pos.GND, Pos.APP),
    Pos.DEP: (Pos.TWR, Pos.CTR, _NEIGHBOUR_FIRS),
    Pos.APP: (Pos.TWR, Pos.CTR, _NEIGHBOUR_FIRS),
    Pos.CTR: (_BELOW, _NEIGHBOUR_FIRS),
}


class Coverage:
    def __init__(self, airport_fir: dict[str, str | None], fir_neighbours: dict[str, frozenset[str]],
                 online: list[str]):
        self.airport_fir = airport_fir
        self.fir_neighbours = fir_neighbours
        self.slots: dict[Slot, str] = {}
        for raw in online:
            cs = parse_callsign(raw)
            if cs.kind is Kind.STATION:
                self.slots.setdefault(self.slot_of(cs), cs.raw)

    def slot_of(self, cs: Callsign) -> Slot:
        if cs.pos in AIRPORT_POSITIONS:
            return Slot(cs.icao, cs.pos)
        return Slot(self.airport_fir.get(cs.icao) or cs.icao, cs.pos)

    def stack(self, airport: str) -> list[Slot]:
        slots = [Slot(airport, p) for p in AIRPORT_POSITIONS]
        fir = self.airport_fir.get(airport)
        if fir:
            slots += [Slot(fir, p) for p in FIR_POSITIONS]
        return slots

    def _covering_in(self, stack: list[Slot], index: int) -> str | None:
        """Who works stack[index]: that station, else the next one up. An apron controller
        only ever works the apron (an empty DEL falls to GND, never to APRON)."""
        asked = stack[index].pos
        for slot in stack[index:]:
            if slot.pos is Pos.APRON and asked is not Pos.APRON:
                continue
            if slot in self.slots:
                return self.slots[slot]
        return None

    def covering(self, airport: str, pos: Pos) -> str | None:
        stack = self.stack(airport)
        for i, slot in enumerate(stack):
            if slot.pos is pos:
                return self._covering_in(stack, i)
        return None

    def top_station(self, fir: str) -> str | None:
        for pos in (Pos.CTR, Pos.APP, Pos.DEP):
            if Slot(fir, pos) in self.slots:
                return self.slots[Slot(fir, pos)]
        return None

    def relevant(self, callsign: str) -> list[Entry]:
        me = parse_callsign(callsign)
        if me.kind is not Kind.STATION or self.slots.get(self.slot_of(me)) != me.raw:
            raise ValueError(f"{callsign} is not an online station")
        my_slot = self.slot_of(me)
        # FIR-level stations use their FIR's own airport (FIR id == airport ICAO) as the stack.
        stack = self.stack(me.icao if me.pos in AIRPORT_POSITIONS else my_slot.scope)
        my_index = stack.index(my_slot)
        fir = stack[-1].scope if len(stack) > len(AIRPORT_POSITIONS) else None

        stations: set[str] = set()
        unicoms: set[str] = set()
        for i in range(my_index + 1):
            if self._covering_in(stack, i) != me.raw:
                continue
            for role in NEIGHBOURS[stack[i].pos]:
                if role == _NEIGHBOUR_FIRS:
                    for n in self.fir_neighbours.get(fir, ()):
                        top = self.top_station(n)
                        if top:
                            stations.add(top)
                        else:
                            unicoms.add(n)
                elif role == _BELOW:
                    for j in range(i - 1, -1, -1):
                        if stack[j] in self.slots:
                            stations.add(self.slots[stack[j]])
                            break
                else:
                    for j, slot in enumerate(stack):
                        if slot.pos is role:
                            c = self._covering_in(stack, j)
                            if c:
                                stations.add(c)
        stations.discard(me.raw)
        ordered = sorted(stations, key=lambda s: (-parse_callsign(s).pos, s))
        return [Entry(callsign=s) for s in ordered] + [Entry(unicom_fir=f) for f in sorted(unicoms)]


def sort_top_down(callsigns: list[str], airport_fir: dict[str, str | None]) -> list[str]:
    """Group by FIR (then airport for FIR-less ones), CTR at the top, DEL at the bottom."""
    def key(raw: str):
        cs = parse_callsign(raw)
        group = airport_fir.get(cs.icao) or cs.icao
        return (group, -cs.pos, cs.raw)
    return sorted(callsigns, key=key)


def validate_connect(role: Role, callsign: str, known_airports: set[str], taken: set[str],
                     unavailable: frozenset[str] = frozenset(), can_control: bool = True) -> str | None:
    """Error code if this role may not connect with this callsign, else None.
    unavailable: stations that don't exist at an otherwise known airport (e.g. ILKL_GND).
    can_control: False for a supervisor without the ATC role (no stations)."""
    try:
        cs = parse_callsign(callsign)
    except ValueError:
        return "bad_callsign"
    if cs.kind is Kind.STATION:
        if role not in (Role.CONTROLLER, Role.SUPERVISOR):
            return "role_not_allowed"
        if not can_control:
            return "no_atc_role"
        if cs.icao not in known_airports:
            return "unknown_airport"
        if cs.raw in unavailable:
            return "no_such_station"
    elif cs.kind is Kind.SUPERVISOR and role is not Role.SUPERVISOR:
        return "role_not_allowed"
    if cs.raw in taken:
        return "callsign_taken"
    return None
