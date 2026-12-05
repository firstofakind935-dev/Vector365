"""Who a connection belongs to, as established by Discord login."""
from __future__ import annotations

from dataclasses import dataclass

from vector365.shared.roles import Role


@dataclass(frozen=True)
class Identity:
    discord_id: str
    display_name: str
    username: str
    role: Role
