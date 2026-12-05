"""Parse flight-plan posts from the Discord flight-plan channel (spec section 9)."""
from __future__ import annotations

import re
from dataclasses import dataclass

_KEYS = {
    "discord": "discord",
    "roblox": "roblox",
    "callsign": "callsign",
    "aircraft type": "aircraft_type",
    "aircraft": "aircraft_type",
    "stand": "stand",
    "departing": "departing",
    "departure": "departing",
    "arriving": "arriving",
    "arrival": "arriving",
    "fl": "flight_level",
    "flight level": "flight_level",
    "flight rules": "flight_rules",
    "rules": "flight_rules",
    "route": "route",
}
_MENTION = re.compile(r"<@!?(\d+)>")


def normalise_callsign(callsign: str) -> str:
    return "".join(callsign.split()).upper()


@dataclass(frozen=True)
class FlightPlan:
    callsign: str
    aircraft_type: str = ""
    stand: str = ""
    departing: str = ""
    arriving: str = ""
    flight_level: str = ""
    flight_rules: str = ""
    route: str = ""
    roblox: str = ""
    discord_id: str | None = None

    @property
    def key(self) -> str:
        return normalise_callsign(self.callsign)


def parse_flight_plan(text: str) -> FlightPlan | None:
    fields: dict[str, str] = {}
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if not sep:
            continue
        key = _KEYS.get(" ".join(name.strip(" *_").split()).lower())
        if key and key not in fields:
            fields[key] = value.strip(" *_\t")
    callsign = " ".join(fields.pop("callsign", "").split()).upper()
    if not callsign:
        return None
    mention = _MENTION.search(fields.pop("discord", ""))
    return FlightPlan(callsign=callsign, discord_id=mention.group(1) if mention else None, **fields)
