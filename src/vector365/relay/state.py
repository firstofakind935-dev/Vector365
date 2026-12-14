"""In-memory relay state and rules (spec sections 6, 9, 10, 11).

No networking here. Every public method returns the messages to send as
Out(to, msg, close), where `to` is a connection id or one of:
  "all"              every connected session (callsign set, socket open)
  "supervisors"      connected sessions with the supervisor role
  "non_supervisors"  every other connected session
Use recipients(to) to turn that into connection ids.

Messages sent to overlays:
  hello            {discord_id, name, username, role}             on socket open
  snapshot         {you, sessions, tags, wallops, flight_plans, profiles, active_profile, unicom_frequency}
  session.joined / session.updated   {session}
  session.left     {callsign}
  tags.updated     {tags: [tag]}
  tags.dropped     {tag_ids: [id]}
  sightings.result {matches: {local_id: tag_id}}
  wallop.new / wallop.updated        {wallop}                     supervisors only
  fp.updated       {plan}                                         pilot identity for supervisors only
  profile.changed  {profile_id}
  you.updated      {hidden}                                       my supervisor visibility changed
  kicked           {reason}                                       then the socket is closed
  error            {code, message}
"""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Callable

from vector365.shared.flightplan import FlightPlan, normalise_callsign
from vector365.shared.matching import match_sightings
from vector365.shared.roles import Role, allowed
from vector365.shared.stations import Kind, parse_callsign, validate_connect
from vector365.shared.tags import (
    UNICOM,
    Actor,
    Tag,
    TagError,
    accept_handoff,
    assign_heading,
    assume,
    create_tag,
    edit_callsign,
    expire_offers,
    offer_handoff,
    refuse_handoff,
    release,
    remove_tag,
)
from vector365.shared.world import World

from .identity import Identity

TAG_DROP_S = 10.0
SESSION_GRACE_S = 120.0
FP_EXPIRY_S = 4 * 3600.0

Refused = TagError  # same "short error code" exception for every refused action

ERROR_MESSAGES = {
    "not_connected": "Connect to a station first.",
    "already_connected": "You are already connected.",
    "bad_callsign": "That callsign isn't valid.",
    "role_not_allowed": "Your role can't use that callsign.",
    "no_atc_role": "You need the ATC role to control a station. Connect with a _SUP callsign instead.",
    "unknown_airport": "Unknown airport.",
    "no_such_station": "That airport doesn't have that position.",
    "callsign_taken": "Someone already holds that callsign.",
    "callsign_in_use": "There's already a tag with that callsign.",
    "forbidden": "Your role can't do that.",
    "no_such_tag": "That tag no longer exists.",
    "no_such_wallop": "That wallop no longer exists.",
    "no_such_session": "Nobody is connected with that callsign.",
    "already_owned": "Someone already owns that aircraft.",
    "not_owner": "You don't own that aircraft.",
    "not_owned": "Assume the aircraft first.",
    "bad_target": "That station isn't online.",
    "not_offered_to_you": "That handoff isn't for you.",
    "offer_expired": "That handoff offer timed out.",
    "already_resolved": "That wallop is already resolved.",
    "bad_profile": "Unknown rules profile.",
}


@dataclass(frozen=True)
class Out:
    to: str
    msg: dict
    close: bool = False


def _error(sid: str, code: str) -> Out:
    return Out(sid, {"type": "error", "code": code, "message": ERROR_MESSAGES.get(code, code)})


@dataclass
class Session:
    sid: str
    identity: Identity
    callsign: str | None = None
    frequency: str = ""
    hidden: bool = False
    connected_at: float = 0.0
    disconnected_at: float | None = None
    matches: dict[str, str] = field(default_factory=dict)   # this overlay's local_id -> tag_id

    @property
    def station(self) -> str | None:
        if self.callsign and parse_callsign(self.callsign).kind is Kind.STATION:
            return self.callsign
        return None

    @property
    def is_supervisor(self) -> bool:
        return self.identity.role is Role.SUPERVISOR

    def actor(self) -> Actor:
        return Actor(self.identity.discord_id, self.identity.role, self.station)

    @property
    def on_sup_callsign(self) -> bool:
        return bool(self.callsign) and parse_callsign(self.callsign).kind is Kind.SUPERVISOR

    def public(self) -> dict | None:
        """How everyone else sees this session, or None if they don't see it at all.
        A supervisor shows as SUP while online (sup=True, also on a station). Hidden, they
        aren't listed until they take a station, and then show as a plain controller."""
        role = self.identity.role
        if self.hidden and role is Role.SUPERVISOR:
            if not self.station:
                return None
            role = Role.CONTROLLER
        return {"callsign": self.callsign, "frequency": self.frequency, "name": self.identity.display_name,
                "role": str(role), "sup": role is Role.SUPERVISOR}


@dataclass
class Wallop:
    id: str
    callsign: str
    reason: str
    station: str
    fir: str | None
    reporter_name: str
    reporter_username: str
    pilot_name: str | None
    pilot_username: str | None
    pilot_roblox: str | None
    created_at: float
    status: str = "open"  # open | acknowledged | resolved
    handled_by: str | None = None

    @property
    def is_open(self) -> bool:
        return self.status != "resolved"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StoredPlan:
    plan: FlightPlan
    pilot_name: str | None
    pilot_username: str | None
    posted_at: float

    def to_dict(self, include_identity: bool) -> dict:
        d = asdict(self.plan)
        d["key"] = self.plan.key
        d["posted_at"] = self.posted_at
        if include_identity:
            d["pilot_name"] = self.pilot_name
            d["pilot_username"] = self.pilot_username
        else:
            d.pop("roblox")
            d.pop("discord_id")
        return d


def _tag_dict(tag: Tag) -> dict:
    return asdict(tag)


class RelayState:
    def __init__(self, world: World, profiles: dict, clock: Callable[[], float] = time.time,
                 new_id: Callable[[], str] | None = None):
        self.world = world
        self.profiles = {p["id"]: p for p in profiles["profiles"]}
        self.active_profile = profiles["active"]
        self.clock = clock
        self._new_id = new_id or (lambda: uuid.uuid4().hex[:12])
        self._known_airports = set(world.airports)
        self.sessions: dict[str, Session] = {}
        self.tags: dict[str, Tag] = {}
        self.wallops: dict[str, Wallop] = {}
        self.plans: dict[str, StoredPlan] = {}

    # --- recipients ----------------------------------------------------------

    def _live(self) -> list[Session]:
        return [s for s in self.sessions.values() if s.callsign and s.disconnected_at is None]

    def recipients(self, to: str) -> list[str]:
        if to == "all":
            return [s.sid for s in self._live()]
        if to == "supervisors":
            return [s.sid for s in self._live() if s.is_supervisor]
        if to == "non_supervisors":
            return [s.sid for s in self._live() if not s.is_supervisor]
        return [to]

    # --- connection lifecycle ------------------------------------------------

    def open(self, sid: str, identity: Identity) -> list[Out]:
        self.sessions[sid] = Session(sid, identity)
        return [Out(sid, {"type": "hello", "discord_id": identity.discord_id, "name": identity.display_name,
                          "username": identity.username, "role": str(identity.role)})]

    def close(self, sid: str) -> list[Out]:
        """The socket dropped. A connected station is kept for SESSION_GRACE_S."""
        session = self.sessions.get(sid)
        if session is None:
            return []
        if session.callsign is None:
            del self.sessions[sid]
        else:
            session.disconnected_at = self.clock()
        return []

    def handle(self, sid: str, msg) -> list[Out]:
        session = self.sessions[sid]
        if msg.type != "connect" and session.callsign is None:
            return [_error(sid, "not_connected")]
        handler = getattr(self, "_on_" + msg.type.replace(".", "_"))
        try:
            return handler(session, msg)
        except TagError as e:
            return [_error(sid, e.code)]

    def tick(self) -> list[Out]:
        now = self.clock()
        outs: list[Out] = []
        dropped = [t.id for t in self.tags.values() if now - t.last_seen > TAG_DROP_S]
        for tag_id in dropped:
            del self.tags[tag_id]
        if dropped:
            outs.append(Out("all", {"type": "tags.dropped", "tag_ids": dropped}))
        expired = expire_offers(list(self.tags.values()), now)
        outs += self._store_tags(expired)
        for session in list(self.sessions.values()):
            if session.disconnected_at is not None and now - session.disconnected_at > SESSION_GRACE_S:
                outs += self._end_session(session, keep_socket=False)
        for key in [k for k, p in self.plans.items() if now - p.posted_at > FP_EXPIRY_S]:
            del self.plans[key]
        return outs

    # --- helpers -------------------------------------------------------------

    def _store_tags(self, tags: list[Tag]) -> list[Out]:
        for tag in tags:
            self.tags[tag.id] = tag
        if not tags:
            return []
        return [Out("all", {"type": "tags.updated", "tags": [_tag_dict(t) for t in tags]})]

    def _get_tag(self, tag_id: str) -> Tag:
        if tag_id not in self.tags:
            raise Refused("no_such_tag")
        return self.tags[tag_id]

    def _require(self, session: Session, action: str) -> None:
        if not allowed(session.identity.role, action):
            raise Refused("forbidden")

    def _callsign_in_use(self, callsign: str, except_id: str | None = None) -> bool:
        key = normalise_callsign(callsign)
        return any(normalise_callsign(t.callsign) == key and t.id != except_id for t in self.tags.values())

    def _has_open_wallop(self, callsign: str) -> bool:
        key = normalise_callsign(callsign)
        return any(w.is_open and normalise_callsign(w.callsign) == key for w in self.wallops.values())

    def _end_session(self, session: Session, keep_socket: bool) -> list[Out]:
        """Free the session's station: announce it and release its tags."""
        outs: list[Out] = []
        station = session.station
        if session.callsign and session.public() is not None:
            outs.append(Out("all", {"type": "session.left", "callsign": session.callsign}))
        if station:
            changed = []
            for tag in self.tags.values():
                if tag.owner == station:
                    changed.append(replace(tag, owner=None, offer_to=None, offer_at=None, heading=None))
                elif tag.offer_to == station:
                    changed.append(replace(tag, offer_to=None, offer_at=None))
            outs += self._store_tags(changed)
        if keep_socket:
            self.sessions[session.sid] = Session(session.sid, session.identity)
        else:
            self.sessions.pop(session.sid, None)
        return outs

    def _snapshot(self, session: Session) -> dict:
        sup = session.is_supervisor
        you = {"callsign": session.callsign, "frequency": session.frequency, "name": session.identity.display_name,
               "role": str(session.identity.role), "sup": session.is_supervisor, "hidden": session.hidden,
               "discord_id": session.identity.discord_id}
        return {
            "type": "snapshot",
            "you": you,
            "sessions": [p for s in self.sessions.values() if s.callsign and (p := s.public()) is not None],
            "tags": [_tag_dict(t) for t in self.tags.values()],
            "wallops": [w.to_dict() for w in self.wallops.values() if w.is_open] if sup else [],
            "flight_plans": [p.to_dict(sup) for p in self.plans.values()],
            "profiles": list(self.profiles.values()),
            "active_profile": self.active_profile,
            "unicom_frequency": self.world.unicom_frequency,
        }

    # --- message handlers ----------------------------------------------------

    def _on_connect(self, session: Session, msg) -> list[Out]:
        """Take a callsign. A supervisor online as SUP may move straight to a station (or
        re-send SUP to change hidden); anyone else must disconnect first."""
        switching = session.on_sup_callsign and session.is_supervisor
        if session.callsign and not switching:
            raise Refused("already_connected")
        callsign = msg.callsign.strip().upper()
        me = session.identity.discord_id
        taken = {s.callsign for s in self.sessions.values()
                 if s is not session and s.callsign and s.identity.discord_id != me}
        code = validate_connect(session.identity.role, callsign, self._known_airports, taken,
                                self.world.unavailable_stations, session.identity.can_control)
        if code:
            raise Refused(code)
        outs: list[Out] = []
        if switching and session.public() is not None:
            outs.append(Out("all", {"type": "session.left", "callsign": session.callsign}))
        replaced = False
        for other in list(self.sessions.values()):
            if other is not session and other.callsign == callsign and other.identity.discord_id == me:
                if other.disconnected_at is None:
                    outs.append(Out(other.sid, {"type": "kicked", "reason": "replaced"}, close=True))
                del self.sessions[other.sid]
                replaced = True
        session.callsign = callsign
        session.frequency = msg.frequency.strip()
        session.hidden = msg.hidden and session.is_supervisor
        session.connected_at = self.clock()
        session.disconnected_at = None
        outs.append(Out(session.sid, self._snapshot(session)))
        if (public := session.public()) is not None:
            outs.append(Out("all", {"type": "session.updated" if replaced else "session.joined",
                                    "session": public}))
        return outs

    def _on_disconnect(self, session: Session, msg) -> list[Out]:
        return self._end_session(session, keep_socket=True)

    def _on_heartbeat(self, session: Session, msg) -> list[Out]:
        return []

    def _on_sightings(self, session: Session, msg) -> list[Out]:
        self._require(session, "sightings")
        now = self.clock()
        matches = match_sightings({t.id: (t.x, t.y) for t in self.tags.values()},
                                  [(s.local_id, s.x, s.y) for s in msg.items], keep=session.matches)
        session.matches = dict(matches)
        by_local = {s.local_id: s for s in msg.items}
        moved = [replace(self.tags[tag_id], x=by_local[local].x, y=by_local[local].y, last_seen=now,
                         last_seen_by=session.identity.discord_id)
                 for local, tag_id in matches.items()]
        return [Out(session.sid, {"type": "sightings.result", "matches": matches})] + self._store_tags(moved)

    def _on_tag_create(self, session: Session, msg) -> list[Out]:
        if self._callsign_in_use(msg.callsign):
            raise Refused("callsign_in_use")
        tag = create_tag(session.actor(), self._new_id(), msg.callsign, msg.x, msg.y, self.clock())
        tag = replace(tag, walloped=self._has_open_wallop(tag.callsign))
        session.matches[msg.local_id] = tag.id
        return ([Out(session.sid, {"type": "sightings.result", "matches": {msg.local_id: tag.id}})]
                + self._store_tags([tag]))

    def _on_tag_edit(self, session: Session, msg) -> list[Out]:
        tag = edit_callsign(session.actor(), self._get_tag(msg.tag_id), msg.callsign)
        if self._callsign_in_use(tag.callsign, except_id=tag.id):
            raise Refused("callsign_in_use")
        return self._store_tags([replace(tag, walloped=self._has_open_wallop(tag.callsign))])

    def _on_tag_remove(self, session: Session, msg) -> list[Out]:
        remove_tag(session.actor(), self._get_tag(msg.tag_id))
        del self.tags[msg.tag_id]
        return [Out("all", {"type": "tags.dropped", "tag_ids": [msg.tag_id]})]

    def _on_assume(self, session: Session, msg) -> list[Out]:
        return self._store_tags([assume(session.actor(), self._get_tag(msg.tag_id))])

    def _on_release(self, session: Session, msg) -> list[Out]:
        return self._store_tags([release(session.actor(), self._get_tag(msg.tag_id))])

    def _on_heading_assign(self, session: Session, msg) -> list[Out]:
        return self._store_tags([assign_heading(session.actor(), self._get_tag(msg.tag_id), msg.heading)])

    def _on_handoff_offer(self, session: Session, msg) -> list[Out]:
        tag = self._get_tag(msg.tag_id)
        target = msg.to_station.strip().upper()
        if target != UNICOM and target not in {s.station for s in self._live() if s.station}:
            raise Refused("bad_target")
        return self._store_tags([offer_handoff(session.actor(), tag, target, self.clock())])

    def _on_handoff_accept(self, session: Session, msg) -> list[Out]:
        return self._store_tags([accept_handoff(session.actor(), self._get_tag(msg.tag_id), self.clock())])

    def _on_handoff_refuse(self, session: Session, msg) -> list[Out]:
        return self._store_tags([refuse_handoff(session.actor(), self._get_tag(msg.tag_id))])

    def _on_wallop_create(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.create")
        tag = self._get_tag(msg.tag_id)
        plan = self.plans.get(normalise_callsign(tag.callsign))
        wallop = Wallop(
            id=self._new_id(), callsign=tag.callsign, reason=msg.reason.strip(),
            station=session.callsign, fir=self.world.airspace.fir_at(tag.x, tag.y),
            reporter_name=session.identity.display_name, reporter_username=session.identity.username,
            pilot_name=plan.pilot_name if plan else None,
            pilot_username=plan.pilot_username if plan else None,
            pilot_roblox=(plan.plan.roblox or None) if plan else None,
            created_at=self.clock(),
        )
        self.wallops[wallop.id] = wallop
        return ([Out("supervisors", {"type": "wallop.new", "wallop": wallop.to_dict()})]
                + self._store_tags([replace(tag, walloped=True)]))

    def _get_wallop(self, wallop_id: str) -> Wallop:
        if wallop_id not in self.wallops:
            raise Refused("no_such_wallop")
        return self.wallops[wallop_id]

    def _on_wallop_ack(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.ack")
        wallop = self._get_wallop(msg.wallop_id)
        if not wallop.is_open:
            raise Refused("already_resolved")
        wallop.status = "acknowledged"
        wallop.handled_by = session.identity.display_name
        return [Out("supervisors", {"type": "wallop.updated", "wallop": wallop.to_dict()})]

    def _on_wallop_resolve(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.resolve")
        wallop = self._get_wallop(msg.wallop_id)
        if not wallop.is_open:
            raise Refused("already_resolved")
        wallop.status = "resolved"
        wallop.handled_by = session.identity.display_name
        outs = [Out("supervisors", {"type": "wallop.updated", "wallop": wallop.to_dict()})]
        if not self._has_open_wallop(wallop.callsign):
            key = normalise_callsign(wallop.callsign)
            outs += self._store_tags([replace(t, walloped=False) for t in self.tags.values()
                                      if normalise_callsign(t.callsign) == key and t.walloped])
        return outs

    def _on_visibility_set(self, session: Session, msg) -> list[Out]:
        """Hide/show supervisor status now: others see them join, leave or change."""
        self._require(session, "visibility.set")
        before = session.public()
        session.hidden = msg.hidden
        after = session.public()
        outs = [Out(session.sid, {"type": "you.updated", "hidden": session.hidden})]
        if before is not None and after is None:
            outs.append(Out("all", {"type": "session.left", "callsign": session.callsign}))
        elif after is not None and after != before:
            outs.append(Out("all", {"type": "session.joined" if before is None else "session.updated",
                                    "session": after}))
        return outs

    def _on_profile_set(self, session: Session, msg) -> list[Out]:
        self._require(session, "profile.set")
        if msg.profile_id not in self.profiles:
            raise Refused("bad_profile")
        self.active_profile = msg.profile_id
        return [Out("all", {"type": "profile.changed", "profile_id": msg.profile_id})]

    def _on_force_disconnect(self, session: Session, msg) -> list[Out]:
        self._require(session, "force_disconnect")
        callsign = msg.callsign.strip().upper()
        target = next((s for s in self.sessions.values() if s.callsign == callsign), None)
        if target is None:
            raise Refused("no_such_session")
        outs = [Out(target.sid, {"type": "kicked", "reason": "forced"}, close=True)]
        return outs + self._end_session(target, keep_socket=False)

    # --- events from outside the sockets -------------------------------------

    def upsert_flight_plan(self, plan: FlightPlan, pilot_name: str | None, pilot_username: str | None) -> list[Out]:
        stored = StoredPlan(plan, pilot_name, pilot_username, self.clock())
        self.plans[plan.key] = stored
        return [Out("supervisors", {"type": "fp.updated", "plan": stored.to_dict(True)}),
                Out("non_supervisors", {"type": "fp.updated", "plan": stored.to_dict(False)})]

    def update_role(self, discord_id: str, role: Role, can_control: bool = True) -> list[Out]:
        outs: list[Out] = []
        for session in [s for s in self.sessions.values() if s.identity.discord_id == discord_id]:
            if (session.identity.role, session.identity.can_control) == (role, can_control):
                continue
            session.identity = replace(session.identity, role=role, can_control=can_control)
            if not session.callsign:
                continue
            if validate_connect(role, session.callsign, self._known_airports, set(),
                                can_control=can_control) is not None:
                outs.append(Out(session.sid, {"type": "kicked", "reason": "role_removed"}, close=True))
                outs += self._end_session(session, keep_socket=False)
            else:
                session.hidden = session.hidden and session.is_supervisor
                if (public := session.public()) is not None:
                    outs.append(Out("all", {"type": "session.updated", "session": public}))
        return outs

    def connected_discord_ids(self) -> set[str]:
        return {s.identity.discord_id for s in self.sessions.values()}
