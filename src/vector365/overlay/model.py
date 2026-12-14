"""What the overlay knows from the relay, and the rules for showing it (spec 6, 7, 10).

`ClientState.apply(msg)` folds in every relay message. Everything here is plain
Python with no Qt, so the UI only reads from it. Coverage (ATC list, handoff menu,
sector labels) comes from the shared `Coverage` rules with the online sessions.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from vector365.shared.flightplan import normalise_callsign
from vector365.shared.stations import Coverage, Kind, Pos, parse_callsign, sort_top_down
from vector365.shared.tags import UNICOM
from vector365.shared.world import World

def _kind(callsign: str | None) -> Kind | None:
    try:
        return parse_callsign(callsign).kind if callsign else None
    except ValueError:
        return None


FILTERS = ("Relevant", "All ATC", "OBS", "DEL", "GND", "TWR", "APP", "CTR")


@dataclass
class TagView:
    """One tag as the overlay should draw it."""
    id: str
    callsign: str
    x: float
    y: float
    state: str  # mine | other | unassumed | offered_to_me | offered_by_me
    owner: str | None
    offer_to: str | None
    walloped: bool
    heading: int | None = None   # assigned heading (vectoring)


@dataclass
class ListRow:
    callsign: str
    frequency: str
    name: str
    mine: bool = False
    sup: bool = False   # a supervisor: shown as "SUP", or with a SUP tag on their station


@dataclass
class HandoffChoice:
    label: str        # shown in the menu, e.g. "IRFD_APP 120.400" or "UNICOM 122.800"
    station: str      # what to send as to_station ("UNICOM" for unicom)


@dataclass
class ClientState:
    world: World
    me: dict | None = None             # hello: discord_id, name, role
    you: dict | None = None            # snapshot "you": callsign, frequency, role, hidden
    sessions: dict[str, dict] = field(default_factory=dict)   # public callsign -> session
    tags: dict[str, dict] = field(default_factory=dict)
    wallops: dict[str, dict] = field(default_factory=dict)
    plans: dict[str, dict] = field(default_factory=dict)      # normalised callsign -> plan
    local_to_tag: dict[str, str] = field(default_factory=dict)
    unicom_frequency: str = ""
    profiles: list[dict] = field(default_factory=list)
    active_profile: str = ""
    notices: list[str] = field(default_factory=list)          # short messages for the top bar
    new_wallops: int = 0                                       # unseen wallop alerts

    # --- applying relay messages ------------------------------------------------

    def apply(self, msg: dict) -> None:
        handler = getattr(self, "_on_" + msg.get("type", "").replace(".", "_"), None)
        if handler is not None:
            handler(msg)

    def _on_hello(self, msg):
        self.me = {"discord_id": msg["discord_id"], "name": msg["name"], "role": msg["role"],
                   "username": msg.get("username", "")}

    def _on_snapshot(self, msg):
        self.you = msg["you"]
        self.sessions = {s["callsign"]: s for s in msg["sessions"]}
        self.tags = {t["id"]: t for t in msg["tags"]}
        self.wallops = {w["id"]: w for w in msg["wallops"]}
        self.plans = {p["key"]: p for p in msg["flight_plans"]}
        self.profiles = msg["profiles"]
        self.active_profile = msg["active_profile"]
        self.unicom_frequency = msg["unicom_frequency"]
        self.local_to_tag = {}

    def _on_session_joined(self, msg):
        self.sessions[msg["session"]["callsign"]] = msg["session"]

    _on_session_updated = _on_session_joined

    def _on_session_left(self, msg):
        self.sessions.pop(msg["callsign"], None)

    def _on_tags_updated(self, msg):
        for t in msg["tags"]:
            self.tags[t["id"]] = t

    def _on_tags_dropped(self, msg):
        gone = set(msg["tag_ids"])
        for tid in gone:
            self.tags.pop(tid, None)
        self.local_to_tag = {k: v for k, v in self.local_to_tag.items() if v not in gone}

    def _on_sightings_result(self, msg):
        # The relay answers for every local id it was sent; ids it didn't match lose their tag.
        for local_id, tag_id in msg["matches"].items():
            for other in [k for k, v in self.local_to_tag.items() if v == tag_id and k != local_id]:
                del self.local_to_tag[other]
            self.local_to_tag[local_id] = tag_id

    def _on_wallop_new(self, msg):
        self.wallops[msg["wallop"]["id"]] = msg["wallop"]
        self.new_wallops += 1
        self.notices.append(f"Wallop: {msg['wallop']['callsign']} from {msg['wallop']['station']}")

    def _on_wallop_updated(self, msg):
        w = msg["wallop"]
        if w["status"] == "resolved":
            self.wallops.pop(w["id"], None)
        else:
            self.wallops[w["id"]] = w

    def _on_fp_updated(self, msg):
        self.plans[msg["plan"]["key"]] = msg["plan"]

    def _on_profile_changed(self, msg):
        self.active_profile = msg["profile_id"]

    def _on_error(self, msg):
        self.notices.append(msg.get("message") or msg.get("code", "error"))

    def _on_you_updated(self, msg):
        if self.you is not None:
            self.you["hidden"] = msg["hidden"]

    def _on_kicked(self, msg):
        reasons = {"replaced": "You connected from somewhere else.", "forced": "A supervisor disconnected you.",
                   "role_removed": "Your controller role was removed."}
        self.notices.append(reasons.get(msg.get("reason"), "Disconnected by the relay."))
        self.you = None

    # --- who am I ---------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self.you is not None

    @property
    def callsign(self) -> str | None:
        return self.you["callsign"] if self.you else None

    @property
    def role(self) -> str | None:
        if self.you:
            return self.you["role"]
        return self.me["role"] if self.me else None

    @property
    def is_supervisor(self) -> bool:
        return self.role == "supervisor"

    @property
    def is_staff(self) -> bool:
        return self.role in ("controller", "supervisor")

    @property
    def station(self) -> str | None:
        cs = self.callsign
        if cs:
            try:
                if parse_callsign(cs).kind is Kind.STATION:
                    return cs
            except ValueError:
                return None
        return None

    @property
    def station_fir(self) -> str | None:
        """FIR of my station if it's DEP/APP/CTR (those get sector lines and handoff prompts)."""
        st = self.station
        if not st:
            return None
        cs = parse_callsign(st)
        if cs.pos not in (Pos.DEP, Pos.APP, Pos.CTR):
            return None
        return self.world.airport_fir.get(cs.icao)

    @property
    def sup_callsign(self) -> str:
        """The callsign a supervisor is online as when not controlling, from their username."""
        me = self.me or {}
        name = re.sub(r"[^A-Z0-9]", "", (me.get("username") or "").upper()) or f"U{me.get('discord_id', '')}"
        return f"{name}_SUP"

    @property
    def on_sup(self) -> bool:
        """Online as SUP (a supervisor not controlling a station)."""
        return _kind(self.callsign) is Kind.SUPERVISOR

    def disconnected(self) -> None:
        """We left the station (or the relay told us to)."""
        self.you = None
        self.local_to_tag = {}

    # --- tags -------------------------------------------------------------------

    def tag_view(self, tag_id: str) -> TagView | None:
        t = self.tags.get(tag_id)
        if t is None:
            return None
        me = self.station
        if me and t["offer_to"] == me:
            state = "offered_to_me"
        elif me and t["owner"] == me:
            state = "offered_by_me" if t["offer_to"] else "mine"
        elif t["owner"]:
            state = "other"
        else:
            state = "unassumed"
        return TagView(t["id"], t["callsign"], t["x"], t["y"], state, t["owner"], t["offer_to"],
                       t["walloped"], t.get("heading"))

    def tag_for_local(self, local_id: str) -> TagView | None:
        tag_id = self.local_to_tag.get(local_id)
        return self.tag_view(tag_id) if tag_id else None

    def plan_for(self, callsign: str) -> dict | None:
        return self.plans.get(normalise_callsign(callsign))

    def can_manage(self, tag: TagView) -> bool:
        """Owner or supervisor may hand off, release, edit or remove (spec 6.2)."""
        if self.is_supervisor:
            return True
        return tag.owner is not None and tag.owner == self.station

    def can_vector(self, tag: TagView) -> bool:
        """May assign headings: owner or supervisor, or any connected controller while the tag
        is unassumed (the relay's rule, shared.tags.assign_heading)."""
        if not (self.is_staff and self.connected):
            return False
        return self.is_supervisor or tag.owner is None or tag.owner == self.station

    # --- coverage, ATC list, handoff targets ------------------------------------

    def online_stations(self) -> list[str]:
        out = []
        for cs in self.sessions:
            try:
                if parse_callsign(cs).kind is Kind.STATION:
                    out.append(cs)
            except ValueError:
                continue
        return out

    def coverage(self) -> Coverage:
        return Coverage(self.world.airport_fir, self.world.fir_neighbours, self.online_stations())

    def _relevant(self, me: str):
        """Relevant entries for my station, or None if it isn't the one covering its slot."""
        try:
            return self.coverage().relevant(me)
        except ValueError:
            return None

    def frequency_of(self, callsign: str) -> str:
        s = self.sessions.get(callsign)
        if s and s.get("frequency"):
            return s["frequency"]
        return self.world.frequency(callsign) or ""

    def handoff_choices(self) -> list[HandoffChoice]:
        """Relevant stations top-down, then UNICOM (spec 6.3)."""
        choices: list[HandoffChoice] = []
        me = self.station
        relevant = self._relevant(me) if me else None
        if relevant is not None:
            for entry in relevant:
                if entry.callsign:
                    choices.append(HandoffChoice(f"{entry.callsign}  {self.frequency_of(entry.callsign)}",
                                                 entry.callsign))
        elif self.is_supervisor:
            for cs in sort_top_down(self.online_stations(), self.world.airport_fir):
                choices.append(HandoffChoice(f"{cs}  {self.frequency_of(cs)}", cs))
        choices.append(HandoffChoice(f"UNICOM  {self.unicom_frequency}", UNICOM))
        return choices

    def suggest_target(self, fir: str) -> HandoffChoice:
        """The covering station of a FIR (top staffed CTR/APP/DEP), or UNICOM (spec 6.4)."""
        if fir != UNICOM:
            top = self.coverage().top_station(fir)
            if top:
                return HandoffChoice(f"{top}  {self.frequency_of(top)}", top)
        return HandoffChoice(f"UNICOM  {self.unicom_frequency}", UNICOM)

    def atc_rows(self, filter_name: str = "Relevant") -> list[ListRow]:
        mine = self.callsign
        def row(cs: str) -> ListRow:
            s = self.sessions.get(cs, {})
            if _kind(cs) is Kind.SUPERVISOR:
                return ListRow("SUP", "", s.get("name", ""), cs == mine, True)
            return ListRow(cs, self.frequency_of(cs), s.get("name", ""), cs == mine, bool(s.get("sup")))

        stations = self.online_stations()
        sups = [row(cs) for cs in sorted(self.sessions, key=lambda c: self.sessions[c].get("name", ""))
                if _kind(cs) is Kind.SUPERVISOR]
        if filter_name in ("Relevant", "All ATC"):
            return sups + self._station_rows(filter_name, stations, row)
        if filter_name == "OBS":
            others = [cs for cs in self.sessions if cs not in stations and _kind(cs) is not Kind.SUPERVISOR]
            return [row(cs) for cs in sorted(others)]
        pos = Pos[filter_name]
        same = [cs for cs in stations if parse_callsign(cs).pos is pos
                or (pos is Pos.APP and parse_callsign(cs).pos is Pos.DEP)
                or (pos is Pos.GND and parse_callsign(cs).pos is Pos.APRON)]
        return [row(cs) for cs in sort_top_down(same, self.world.airport_fir)]

    def _station_rows(self, filter_name: str, stations: list[str], row) -> list[ListRow]:
        if filter_name == "Relevant":
            me = self.station
            relevant = self._relevant(me) if me else None
            if relevant is None:
                return [row(cs) for cs in sort_top_down(stations, self.world.airport_fir)]
            rows = [row(me)]
            for e in relevant:
                if e.callsign:
                    rows.append(row(e.callsign))
                else:
                    rows.append(ListRow(e.label, self.unicom_frequency, ""))
            # keep top-down order including my own station
            staffed = sorted([r for r in rows if not r.callsign.startswith("UNICOM")],
                             key=lambda r: -parse_callsign(r.callsign).pos)
            return staffed + [r for r in rows if r.callsign.startswith("UNICOM")]
        return [row(cs) for cs in sort_top_down(stations, self.world.airport_fir)]

    def fir_label(self, fir: str) -> tuple[str, bool]:
        """Label for a FIR on the map and whether it's staffed."""
        top = self.coverage().top_station(fir)
        if top:
            return f"{top} {self.frequency_of(top)}", True
        return f"{fir} UNICOM {self.unicom_frequency}", False

    # --- wallops ----------------------------------------------------------------

    def walloped_callsigns(self) -> set[str]:
        return {normalise_callsign(w["callsign"]) for w in self.wallops.values() if w["status"] != "resolved"}


def plan_summary(plan: dict | None) -> str:
    """The tag's second line from a filed flight plan: cruise level, departure, arrival,
    e.g. "FL350 IRFD-ITKO". Empty when there's no plan."""
    if not plan:
        return ""
    level = " ".join(str(plan.get("flight_level") or "").split()).upper()
    if level.isdigit() and len(level) <= 3:
        level = "FL" + level.zfill(3)
    dep = " ".join(str(plan.get("departing") or "").split())[:12]
    arr = " ".join(str(plan.get("arriving") or "").split())[:12]
    route = f"{dep or '?'}-{arr or '?'}" if dep or arr else ""
    return " ".join(part for part in (level[:8], route) if part)
