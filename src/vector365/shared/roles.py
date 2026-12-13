"""Roles and the permission table for actions that aren't about a specific tag."""
from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OBSERVER = "observer"
    CONTROLLER = "controller"
    SUPERVISOR = "supervisor"


_ALL = frozenset(Role)
_STAFF = frozenset({Role.CONTROLLER, Role.SUPERVISOR})
_SUP = frozenset({Role.SUPERVISOR})

PERMISSIONS: dict[str, frozenset[Role]] = {
    "sightings": _ALL,
    "tag.create": _STAFF,
    "wallop.create": _STAFF,
    "wallop.ack": _SUP,
    "wallop.resolve": _SUP,
    "wallop.view": _SUP,
    "profile.set": _SUP,
    "visibility.set": _SUP,
    "force_disconnect": _SUP,
    "pilot_identity.view": _SUP,
}


def allowed(role: Role, action: str) -> bool:
    return role in PERMISSIONS.get(action, frozenset())
