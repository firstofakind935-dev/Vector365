"""Discord login and signed session tokens (spec 4.1).

Flow: the overlay opens  GET /auth/login?port=N  in the browser -> Discord asks the
user to approve -> Discord redirects to  /auth/callback  -> we read the user's roles
in the community server and redirect to the overlay's own listener at
http://127.0.0.1:N/callback?token=...  The token is an HMAC-signed identity, valid
for 7 days, so it survives relay restarts.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Callable, Protocol
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, RedirectResponse

from vector365.shared.roles import Role

from .config import Settings
from .identity import Identity

TOKEN_TTL_S = 7 * 86400
STATE_TTL_S = 600
DISCORD_API = "https://discord.com/api/v10"
DISCORD_AUTHORIZE = "https://discord.com/oauth2/authorize"
SCOPES = "identify guilds.members.read"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class TokenSigner:
    def __init__(self, secret: str, clock: Callable[[], float] = time.time):
        self._key = secret.encode()
        self._clock = clock

    def _seal(self, payload: dict) -> str:
        body = _b64(json.dumps(payload, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def _open(self, token: str) -> dict | None:
        try:
            body, sig = token.split(".")
            expected = _b64(hmac.new(self._key, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, expected):
                return None
            payload = json.loads(_unb64(body))
        except (ValueError, json.JSONDecodeError):
            return None
        if payload.get("exp", 0) < self._clock():
            return None
        return payload

    def sign(self, identity: Identity) -> str:
        return self._seal({"id": identity.discord_id, "name": identity.display_name, "user": identity.username,
                           "role": str(identity.role), "ctl": identity.can_control,
                           "exp": self._clock() + TOKEN_TTL_S})

    def verify(self, token: str) -> Identity | None:
        p = self._open(token)
        if p is None or "id" not in p:
            return None
        try:
            return Identity(p["id"], p["name"], p["user"], Role(p["role"]), bool(p.get("ctl", True)))
        except (KeyError, ValueError):
            return None

    def sign_state(self, port: int) -> str:
        return self._seal({"port": port, "n": secrets.token_hex(8), "exp": self._clock() + STATE_TTL_S})

    def verify_state(self, state: str) -> int | None:
        p = self._open(state)
        return p.get("port") if p else None


def access_from_member(member: dict, settings: Settings) -> tuple[Role, bool] | None:
    """(role, may take a station) from the member's Discord roles, or None if they have no
    vector365 role. Supervisor wins over ATC; a supervisor only controls with the ATC role
    too. With no observer roles configured, any server member may observe."""
    roles = set(member.get("roles", []))
    atc = bool(roles & settings.controller_role_ids)
    if roles & settings.supervisor_role_ids:
        return Role.SUPERVISOR, atc
    if atc:
        return Role.CONTROLLER, True
    if not settings.observer_role_ids or roles & settings.observer_role_ids:
        return Role.OBSERVER, False
    return None


def role_from_member(member: dict, settings: Settings) -> Role | None:
    access = access_from_member(member, settings)
    return access[0] if access else None


def identity_from_member(member: dict, role: Role, can_control: bool = True) -> Identity:
    user = member["user"]
    name = member.get("nick") or user.get("global_name") or user["username"]
    return Identity(str(user["id"]), name, user["username"], role, can_control)


class DiscordApi(Protocol):
    async def exchange_code(self, code: str, redirect_uri: str) -> str: ...
    async def member_via_user(self, access_token: str, guild_id: str) -> dict | None: ...
    async def member_via_bot(self, guild_id: str, user_id: str) -> dict | None: ...


class HttpDiscordApi:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def exchange_code(self, code: str, redirect_uri: str) -> str:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{DISCORD_API}/oauth2/token",
                data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri},
                auth=(self._settings.discord_client_id, self._settings.discord_client_secret),
            )
            resp.raise_for_status()
            return resp.json()["access_token"]

    async def member_via_user(self, access_token: str, guild_id: str) -> dict | None:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{DISCORD_API}/users/@me/guilds/{guild_id}/member",
                                    headers={"Authorization": f"Bearer {access_token}"})
            if resp.status_code in (403, 404):
                return None
            resp.raise_for_status()
            return resp.json()

    async def member_via_bot(self, guild_id: str, user_id: str) -> dict | None:
        """None if the user isn't in the server. Raises on other errors (caller skips the refresh)."""
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(f"{DISCORD_API}/guilds/{guild_id}/members/{user_id}",
                                    headers={"Authorization": f"Bot {self._settings.bot_token}"})
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()


def _page(title: str, text: str, status: int) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><title>{title}</title><h2>{title}</h2><p>{text}</p>", status_code=status)


def auth_router(settings: Settings, signer: TokenSigner, discord: DiscordApi) -> APIRouter:
    router = APIRouter()

    @router.get("/auth/login")
    async def login(port: int = Query(ge=1024, le=65535)):
        query = urlencode({"client_id": settings.discord_client_id, "response_type": "code",
                           "redirect_uri": settings.redirect_uri, "scope": SCOPES,
                           "state": signer.sign_state(port), "prompt": "none"})
        return RedirectResponse(f"{DISCORD_AUTHORIZE}?{query}")

    @router.get("/auth/callback")
    async def callback(code: str, state: str):
        port = signer.verify_state(state)
        if port is None:
            return _page("Login expired", "Close this tab and log in again from vector365.", 400)
        access = await discord.exchange_code(code, settings.redirect_uri)
        member = await discord.member_via_user(access, settings.discord_guild_id)
        if member is None:
            return _page("Not a member", "You need to be in the community Discord server to use vector365.", 403)
        access = access_from_member(member, settings)
        if access is None:
            return _page("No access", "Your Discord roles don't include vector365 access (ATC, supervisor "
                         "or observer). Ask a supervisor.", 403)
        identity = identity_from_member(member, *access)
        token = signer.sign(identity)
        return RedirectResponse(f"http://127.0.0.1:{port}/callback?{urlencode({'token': token})}")

    @router.get("/auth/dev-token")
    async def dev_token(discord_id: str, name: str, role: Role, can_control: bool = True):
        if not settings.dev_auth:
            raise HTTPException(status_code=404)
        return {"token": signer.sign(Identity(discord_id, name, name, role, can_control))}

    return router
