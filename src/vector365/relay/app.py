"""The relay web service: Discord login routes plus one websocket per overlay (spec 3.2)."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress
from importlib import resources
from typing import Callable

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from vector365.shared.messages import parse_incoming
from vector365.shared.roles import Role
from vector365.shared.world import World

from .auth import DiscordApi, HttpDiscordApi, TokenSigner, access_from_member, auth_router
from .config import Settings
from .state import Out, RelayState

log = logging.getLogger("vector365.relay")

TICK_S = 1.0
ROLE_REFRESH_S = 15 * 60.0


def load_profiles() -> dict:
    text = resources.files("vector365").joinpath("data", "rules_profiles.json").read_text(encoding="utf-8")
    return json.loads(text)


class Hub:
    """Owns the state and the open sockets. All state changes go through run() under one lock."""

    def __init__(self, state: RelayState):
        self.state = state
        self.sockets: dict[str, WebSocket] = {}
        self.lock = asyncio.Lock()

    async def dispatch(self, outs: list[Out]) -> None:
        for out in outs:
            for sid in self.state.recipients(out.to):
                ws = self.sockets.get(sid)
                if ws is not None:
                    with suppress(Exception):
                        await ws.send_json(out.msg)
            if out.close:
                ws = self.sockets.pop(out.to, None)
                if ws is not None:
                    with suppress(Exception):
                        await ws.close(code=4000)

    async def run(self, fn: Callable[..., list[Out]], *args) -> None:
        async with self.lock:
            await self.dispatch(fn(*args))


def create_app(settings: Settings | None = None, discord: DiscordApi | None = None,
               clock: Callable[[], float] = time.time, background: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    state = RelayState(World.load(), load_profiles(), clock=clock)
    signer = TokenSigner(settings.session_secret)
    discord = discord or HttpDiscordApi(settings)
    hub = Hub(state)

    async def tick_loop() -> None:
        while True:
            await asyncio.sleep(TICK_S)
            await hub.run(state.tick)

    async def role_refresh_loop() -> None:
        while True:
            await asyncio.sleep(ROLE_REFRESH_S)
            for discord_id in list(state.connected_discord_ids()):
                try:
                    member = await discord.member_via_bot(settings.discord_guild_id, discord_id)
                except Exception:  # Discord hiccup: keep the current role, try again next round
                    log.warning("role refresh failed for %s", discord_id, exc_info=True)
                    continue
                access = access_from_member(member, settings) if member else None
                role, can_control = access or (Role.OBSERVER, False)
                await hub.run(state.update_role, discord_id, role, can_control)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        if background:
            tasks.append(asyncio.create_task(tick_loop()))
            if settings.bot_token:
                tasks.append(asyncio.create_task(role_refresh_loop()))
                if settings.fp_channel_id:
                    from .fpbot import run_fp_bot
                    tasks.append(asyncio.create_task(run_fp_bot(settings, hub)))
        yield
        for task in tasks:
            task.cancel()

    app = FastAPI(title="vector365 relay", lifespan=lifespan)
    app.state.hub = hub
    app.include_router(auth_router(settings, signer, discord))

    @app.get("/health")
    async def health():
        return {"ok": True, "sessions": len(state.sessions), "tags": len(state.tags)}

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        # The token travels in a header ("Authorization: Bearer <token>"), never in the URL,
        # so it can't leak into server logs.
        auth = websocket.headers.get("authorization", "")
        identity = signer.verify(auth.removeprefix("Bearer ").strip()) if auth.startswith("Bearer ") else None
        if identity is None:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        sid = uuid.uuid4().hex
        async with hub.lock:
            hub.sockets[sid] = websocket
            await hub.dispatch(state.open(sid, identity))
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = parse_incoming(raw)
                except ValidationError:
                    await websocket.send_json({"type": "error", "code": "bad_message",
                                               "message": "The relay didn't understand that message."})
                    continue
                if sid not in state.sessions:  # kicked while this message was in flight
                    break
                await hub.run(state.handle, sid, msg)
        except WebSocketDisconnect:
            pass
        finally:
            async with hub.lock:
                hub.sockets.pop(sid, None)
                await hub.dispatch(state.close(sid))

    return app
