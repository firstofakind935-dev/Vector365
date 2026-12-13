"""Shared tag ownership and handoff rules (spec section 6). Pure functions: each
returns a new Tag or raises TagError with a short code the relay sends back."""
from __future__ import annotations

from dataclasses import dataclass, replace

from .roles import Role

HANDOFF_TIMEOUT_S = 30.0
UNICOM = "UNICOM"


class TagError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Actor:
    discord_id: str
    role: Role
    station: str | None  # connected station callsign, None for observers/unattached supervisors


@dataclass(frozen=True)
class Tag:
    id: str
    callsign: str
    x: float
    y: float
    owner: str | None = None
    offer_to: str | None = None
    offer_at: float | None = None
    last_seen: float = 0.0
    last_seen_by: str | None = None
    walloped: bool = False
    heading: int | None = None   # assigned heading (vectoring), 1-360; None = own navigation


def _clean(callsign: str) -> str:
    cleaned = " ".join(callsign.split()).upper()
    if not cleaned:
        raise TagError("bad_callsign")
    return cleaned


def _require_staff(actor: Actor) -> None:
    if actor.role not in (Role.CONTROLLER, Role.SUPERVISOR):
        raise TagError("forbidden")
    if actor.role is Role.CONTROLLER and not actor.station:
        raise TagError("not_connected")


def _require_station(actor: Actor) -> str:
    _require_staff(actor)
    if not actor.station:
        raise TagError("not_connected")
    return actor.station


def _require_manage(actor: Actor, tag: Tag) -> None:
    """Owner, supervisor, or any connected controller when the tag is unassumed."""
    _require_staff(actor)
    if actor.role is Role.SUPERVISOR:
        return
    if tag.owner is not None and tag.owner != actor.station:
        raise TagError("not_owner")


def create_tag(actor: Actor, tag_id: str, callsign: str, x: float, y: float, now: float) -> Tag:
    _require_staff(actor)
    return Tag(tag_id, _clean(callsign), x, y, last_seen=now, last_seen_by=actor.discord_id)


def edit_callsign(actor: Actor, tag: Tag, callsign: str) -> Tag:
    _require_manage(actor, tag)
    return replace(tag, callsign=_clean(callsign))


def remove_tag(actor: Actor, tag: Tag) -> None:
    _require_manage(actor, tag)


def assume(actor: Actor, tag: Tag) -> Tag:
    station = _require_station(actor)
    if tag.owner is not None:
        raise TagError("already_owned")
    return replace(tag, owner=station, offer_to=None, offer_at=None)


def release(actor: Actor, tag: Tag) -> Tag:
    _require_manage(actor, tag)
    return replace(tag, owner=None, offer_to=None, offer_at=None, heading=None)


def assign_heading(actor: Actor, tag: Tag, heading: int | None) -> Tag:
    """Vector an aircraft: set (or with None, clear) its assigned heading. 0 means 360."""
    _require_manage(actor, tag)
    if heading is not None:
        if not 0 <= heading <= 360:
            raise TagError("bad_heading")
        heading = heading or 360
    return replace(tag, heading=heading)


def offer_handoff(actor: Actor, tag: Tag, to_station: str, now: float) -> Tag:
    _require_manage(actor, tag)
    if tag.owner is None:
        raise TagError("not_owned")
    target = to_station.strip().upper()
    if target == UNICOM:
        return replace(tag, owner=None, offer_to=None, offer_at=None, heading=None)
    if not target or target == tag.owner:
        raise TagError("bad_target")
    return replace(tag, offer_to=target, offer_at=now)


def _require_offered_to(actor: Actor, tag: Tag) -> str:
    _require_staff(actor)
    if not actor.station or tag.offer_to != actor.station:
        raise TagError("not_offered_to_you")
    return actor.station


def accept_handoff(actor: Actor, tag: Tag, now: float) -> Tag:
    station = _require_offered_to(actor, tag)
    if tag.offer_at is not None and now - tag.offer_at > HANDOFF_TIMEOUT_S:
        raise TagError("offer_expired")
    return replace(tag, owner=station, offer_to=None, offer_at=None)


def refuse_handoff(actor: Actor, tag: Tag) -> Tag:
    _require_offered_to(actor, tag)
    return replace(tag, offer_to=None, offer_at=None)


def expire_offers(tags: list[Tag], now: float) -> list[Tag]:
    """Tags whose offer timed out, with the offer cleared (owner unchanged)."""
    return [
        replace(t, offer_to=None, offer_at=None)
        for t in tags
        if t.offer_to is not None and t.offer_at is not None and now - t.offer_at > HANDOFF_TIMEOUT_S
    ]
