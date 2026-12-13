"""The overlay's websocket connection to the relay (spec 11.2, 12).

Runs an asyncio loop on a background thread. The UI calls `send(msg)` from any
thread and drains `events` (a queue.Queue of dicts) on a timer. Besides the relay's
own messages, the client puts status events in the same queue:

  {"type": "_status", "state": "connecting" | "online" | "offline" | "auth_failed" | "stopped"}

The login token goes in the Authorization header (never the URL). When the socket
drops it reconnects with backoff (1 s doubling to 30 s) and, if the user was on a
station, sends the same `connect` again so the relay hands the station back.
A refused token (close code 4401) or a `kicked` message stops reconnecting.
"""
from __future__ import annotations

import asyncio
import json
import queue
import threading

import websockets

HEARTBEAT_S = 20.0
MAX_BACKOFF_S = 30.0
AUTH_REFUSED = 4401


def ws_url(relay_url: str) -> str:
    url = relay_url.rstrip("/")
    if url.startswith("https://"):
        return "wss://" + url[len("https://"):] + "/ws"
    if url.startswith("http://"):
        return "ws://" + url[len("http://"):] + "/ws"
    return url + "/ws"


class RelayClient:
    def __init__(self, relay_url: str, token: str, first_backoff_s: float = 1.0):
        self.url = ws_url(relay_url)
        self.token = token
        self.events: queue.Queue[dict] = queue.Queue()
        self.resume_msg: dict | None = None  # `connect` to re-send after a reconnect
        self.online = False
        self._first_backoff = first_backoff_s
        self._loop: asyncio.AbstractEventLoop | None = None
        self._outbox: asyncio.Queue | None = None
        self._stop = False
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    # --- called from the UI thread ----------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="relay-client", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def send(self, msg: dict) -> None:
        if msg.get("type") == "connect":
            self.resume_msg = msg
        elif msg.get("type") == "disconnect":
            self.resume_msg = None
        if self._loop is not None and self._outbox is not None:
            self._loop.call_soon_threadsafe(self._outbox.put_nowait, msg)

    def stop(self) -> None:
        self._stop = True
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake_and_stop)
        if self._thread is not None:
            self._thread.join(5)

    # --- background thread ------------------------------------------------------

    def _wake_and_stop(self) -> None:
        for task in asyncio.all_tasks(self._loop):
            task.cancel()

    def _status(self, state: str) -> None:
        self.events.put({"type": "_status", "state": state})

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._outbox = asyncio.Queue()
        self._ready.set()
        try:
            self._loop.run_until_complete(self._main())
        except asyncio.CancelledError:
            pass
        finally:
            self._status("stopped")
            self._loop.close()

    async def _main(self) -> None:
        backoff = self._first_backoff
        while not self._stop:
            self._status("connecting")
            try:
                async with websockets.connect(self.url, additional_headers={"Authorization": f"Bearer {self.token}"},
                                              open_timeout=10) as ws:
                    backoff = self._first_backoff
                    self.online = True
                    self._status("online")
                    # Drop anything queued while offline except the newest of each kind of state message.
                    while not self._outbox.empty():
                        self._outbox.get_nowait()
                    if self.resume_msg is not None:
                        await ws.send(json.dumps(self.resume_msg))
                    if await self._session(ws) == "stop":
                        return
            except websockets.InvalidStatus as e:
                if e.response.status_code in (401, 403):
                    self.online = False
                    self._status("auth_failed")
                    return
            except websockets.ConnectionClosed as e:
                if e.rcvd is not None and e.rcvd.code == AUTH_REFUSED:
                    self.online = False
                    self._status("auth_failed")
                    return
            except (OSError, asyncio.TimeoutError, websockets.InvalidHandshake):
                pass
            self.online = False
            if self._stop:
                return
            self._status("offline")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_S)

    async def _session(self, ws) -> str | None:
        async def reader():
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                self.events.put(msg)
                if msg.get("type") == "kicked":
                    self._stop = True
                    self.resume_msg = None
                    return "stop"
            return None

        async def writer():
            while True:
                msg = await self._outbox.get()
                await ws.send(json.dumps(msg))

        async def heartbeat():
            while True:
                await asyncio.sleep(HEARTBEAT_S)
                await ws.send(json.dumps({"type": "heartbeat"}))

        tasks = [asyncio.create_task(reader()), asyncio.create_task(writer()), asyncio.create_task(heartbeat())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
        for t in done:
            if t.exception() is not None:
                raise t.exception()
            if t.result() == "stop":
                return "stop"
        return None
