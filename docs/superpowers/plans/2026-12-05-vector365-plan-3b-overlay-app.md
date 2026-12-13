# vector365 Plan 3b — Overlay App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The desktop overlay: Discord login, relay connection, connect box, ATC list, line-up and Re-centre, drawing of sectors, tags and the vector tool, the Ctrl+right-click menu, automatic handoff prompts, wallops and flight plans (spec sections 3.1, 4, 5.2, 5.6, 6, 7.4, 9, 10, 12).

**Architecture:** Plain-Python logic (`settings`, `login`, `client`, `model`, `handoff`, `projection`, `menu`, `capture`) is unit-tested without a screen. The PyQt6 layer (`ui/canvas.py`, `ui/panels.py`, `app.py`) only reads that logic and sends relay messages. An offscreen end-to-end test drives the real app against a real local relay with a fake screen capture.

**Tech Stack:** Python 3.12, PyQt6, websockets, mss, numpy/scipy (Plan 3a), pytest.

**Git:** commit only when the user says so after playtesting (project rule).

**Decisions made while building:**
- Line-up step 1: drag a box over the in-game map. Step 2: click airports where they are on the in-game map (own airport, then the farthest in the FIR). Two fix position and scale (least squares, no rotation); one keeps the current scale. A click that doesn't fit the others is refused. Drag and scroll still fine-tune. Then Lock.
- During line-up the overlay takes the mouse without Ctrl; outside line-up Ctrl is needed.
- No runway centrelines: the game already draws approach lines.
- Sector lines default on for DEP/APP/CTR, observers and supervisors, and off for DEL/GND/TWR. A top-bar toggle changes it.
- Primary monitor only for now.
- Speed (measured on the real Roblox window, 1104x1056 map): 25 updates/s, tracking ~26 ms per frame (was 10 updates/s). The vision changes are in Task 5.
- The coastline outline and drift correction come in Plan 3c.

**Playtest (two PowerShell windows):**

```powershell
$env:RELAY_DEV_AUTH = "1"; .venv\Scripts\python -m vector365.relay
```

```powershell
.venv\Scripts\python -m vector365.overlay --relay http://127.0.0.1:8000 --dev Tom controller
```

---

### Task 1: Settings, Discord login listener and relay client

**Files:**
- Create: `src/vector365/overlay/settings.py`
- Create: `src/vector365/overlay/login.py`
- Create: `src/vector365/overlay/client.py`
- Test: `tests/overlay/live_relay.py`
- Test: `tests/overlay/test_client.py`

Settings live in %APPDATA%ector365\settings.json. Login opens the relay's /auth/login?port=N and catches the token on a one-shot 127.0.0.1 listener. The websocket client runs on its own thread, sends the token in the Authorization header, reconnects with backoff up to 30 s and re-sends `connect` so the station comes back. A refused token (4401) or `kicked` stops it.

- [ ] **Step 1: Write the failing tests**

`tests/overlay/live_relay.py`:

```python
"""A real relay (dev auth) on a free local port, run by uvicorn on a thread."""
import socket
import threading
import time

import pytest
import uvicorn

from vector365.relay.app import create_app
from vector365.relay.config import Settings as RelaySettings

DEV = RelaySettings(
    session_secret="test", public_url="http://127.0.0.1:8000", discord_client_id="", discord_client_secret="",
    discord_guild_id="", controller_role_ids=frozenset(), supervisor_role_ids=frozenset(), bot_token="",
    fp_channel_id="", dev_auth=True,
)


class LiveRelay:
    def __init__(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.start()

    def start(self):
        self.server = uvicorn.Server(uvicorn.Config(create_app(DEV, background=False), host="127.0.0.1",
                                                    port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started:
            assert time.time() < deadline, "relay didn't start"
            time.sleep(0.05)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)


@pytest.fixture
def relay():
    r = LiveRelay()
    yield r
    r.stop()



def wait_event(client, type_, timeout=5.0, **match):
    """Next event of this type (and matching fields) from a RelayClient's queue."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = client.events.get(timeout=0.1)
        except Exception:
            continue
        if msg["type"] == type_ and all(msg.get(k) == v for k, v in match.items()):
            return msg
    raise AssertionError(f"no {type_} {match}")
```

`tests/overlay/test_client.py`:

```python
"""Login listener, settings and the relay client against a real local relay."""
import urllib.error
import urllib.request

import pytest

from tests.overlay.live_relay import relay, wait_event  # noqa: F401 (pytest fixture)
from vector365.overlay.client import RelayClient, ws_url
from vector365.overlay.login import LoginListener, dev_login
from vector365.overlay.settings import Lineup, Settings
from vector365.shared.grid import Similarity

# --- settings -------------------------------------------------------------------

def test_settings_round_trip(tmp_path, monkeypatch):
    monkeypatch.delenv("VECTOR365_RELAY", raising=False)
    path = tmp_path / "settings.json"
    s = Settings(token="abc", last_callsign="IRFD_TWR")
    s.lineups["IRFD_TWR"] = Lineup((10, 20, 800, 600), Lineup.matrix_of(Similarity(0.05, 0, 3, 4)))
    s.save(path)
    back = Settings.load(path)
    assert back.token == "abc" and back.last_callsign == "IRFD_TWR"
    assert back.lineups["IRFD_TWR"].area == (10, 20, 800, 600)
    assert back.lineups["IRFD_TWR"].screen_to_grid == Similarity(0.05, 0, 3, 4)


def test_unreadable_settings_start_fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("VECTOR365_RELAY", "https://relay.example/")
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    s = Settings.load(path)
    assert s.token == "" and s.relay_url == "https://relay.example"


def test_ws_url():
    assert ws_url("https://r.example/") == "wss://r.example/ws"
    assert ws_url("http://127.0.0.1:8000") == "ws://127.0.0.1:8000/ws"


# --- login ----------------------------------------------------------------------

def test_login_listener_receives_token():
    listener = LoginListener()
    try:
        assert listener.login_url("https://r.example/") == f"https://r.example/auth/login?port={listener.port}"
        with urllib.request.urlopen(f"http://127.0.0.1:{listener.port}/callback?token=tok123") as resp:
            assert b"Logged in" in resp.read()
        assert listener.wait(2) == "tok123" and listener.done
    finally:
        listener.close()


def test_login_listener_ignores_other_paths():
    listener = LoginListener()
    try:
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{listener.port}/favicon.ico")
        assert not listener.done
    finally:
        listener.close()


# --- relay client ---------------------------------------------------------------

def test_client_connects_and_gets_snapshot(relay):
    client = RelayClient(relay.url, dev_login(relay.url, "Tom", "controller"))
    client.start()
    try:
        wait_event(client, "_status", state="online")
        assert wait_event(client, "hello")["role"] == "controller"
        client.send({"type": "connect", "callsign": "IRFD_TWR", "frequency": "121.000"})
        snap = wait_event(client, "snapshot")
        assert snap["you"]["callsign"] == "IRFD_TWR"
    finally:
        client.stop()


def test_bad_token_reports_auth_failed(relay):
    client = RelayClient(relay.url, "garbage")
    client.start()
    try:
        wait_event(client, "_status", state="auth_failed")
    finally:
        client.stop()


def test_client_reconnects_and_resumes_station(relay):
    client = RelayClient(relay.url, dev_login(relay.url, "Tom", "controller"), first_backoff_s=0.2)
    client.start()
    try:
        wait_event(client, "_status", state="online")
        client.send({"type": "connect", "callsign": "IRFD_TWR"})
        wait_event(client, "snapshot")
        relay.stop()
        wait_event(client, "_status", state="offline")
        relay.start()
        wait_event(client, "_status", state="online", timeout=10)
        snap = wait_event(client, "snapshot", timeout=10)
        assert snap["you"]["callsign"] == "IRFD_TWR"
    finally:
        client.stop()


def test_kicked_stops_reconnecting(relay):
    tok = dev_login(relay.url, "Tom", "controller")
    first = RelayClient(relay.url, tok)
    first.start()
    second = RelayClient(relay.url, tok)
    try:
        wait_event(first, "_status", state="online")
        first.send({"type": "connect", "callsign": "IRFD_TWR"})
        wait_event(first, "snapshot")
        second.start()
        wait_event(second, "_status", state="online")
        second.send({"type": "connect", "callsign": "IRFD_TWR"})  # same person, second machine
        wait_event(second, "snapshot")
        assert wait_event(first, "kicked")["reason"] == "replaced"
        wait_event(first, "_status", state="stopped")
    finally:
        first.stop()
        second.stop()
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_client.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/settings.py`:

```python
"""The overlay's saved settings: relay address, login token and per-station line-ups.

Stored as JSON in the user's app data folder (%APPDATA%\\vector365\\settings.json).
VECTOR365_HOME overrides the folder (tests, portable use); VECTOR365_RELAY overrides
the relay address.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from vector365.shared.grid import Similarity

DEFAULT_RELAY = "http://127.0.0.1:8000"


def app_dir() -> Path:
    home = os.environ.get("VECTOR365_HOME")
    if home:
        return Path(home)
    return Path(os.environ.get("APPDATA") or Path.home()) / "vector365"


@dataclass
class Lineup:
    """Where the in-game map sits on screen and the locked reference view.

    area:   (x, y, w, h) of the map area in screen (logical) pixels
    matrix: capture pixel -> grid nm, as [[a, -b, tx], [b, a, ty]]
    """
    area: tuple[int, int, int, int]
    matrix: list[list[float]]

    @property
    def screen_to_grid(self) -> Similarity:
        return Similarity.from_matrix(self.matrix)

    @staticmethod
    def matrix_of(s: Similarity) -> list[list[float]]:
        return [[s.a, -s.b, s.tx], [s.b, s.a, s.ty]]


@dataclass
class Settings:
    relay_url: str = DEFAULT_RELAY
    token: str = ""
    last_callsign: str = ""
    last_frequency: str = ""
    handoff_nm: float = 2.0
    lineups: dict[str, Lineup] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        path = path or app_dir() / "settings.json"
        s = cls()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                s = cls(
                    relay_url=data.get("relay_url", DEFAULT_RELAY),
                    token=data.get("token", ""),
                    last_callsign=data.get("last_callsign", ""),
                    last_frequency=data.get("last_frequency", ""),
                    handoff_nm=float(data.get("handoff_nm", 2.0)),
                    lineups={k: Lineup(tuple(v["area"]), v["matrix"]) for k, v in data.get("lineups", {}).items()},
                )
            except (ValueError, KeyError, TypeError):
                s = cls()  # unreadable file: start fresh rather than refuse to launch
        env_relay = os.environ.get("VECTOR365_RELAY")
        if env_relay:
            s.relay_url = env_relay
        s.relay_url = s.relay_url.rstrip("/")
        return s

    def save(self, path: Path | None = None) -> None:
        path = path or app_dir() / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data["lineups"] = {k: {"area": list(v.area), "matrix": v.matrix} for k, v in self.lineups.items()}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(path)
```

`src/vector365/overlay/login.py`:

```python
"""Discord login from the overlay (spec 4.1).

`LoginListener` opens a one-shot HTTP listener on 127.0.0.1 at a free port. The
browser goes to the relay's /auth/login?port=N; after Discord, the relay redirects
the browser to http://127.0.0.1:N/callback?token=... and the listener hands the
token back. `dev_login` asks a dev-mode relay for a token directly (playtesting).
"""
from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

_DONE_PAGE = (b"<!doctype html><meta charset=utf-8><title>vector365</title>"
              b"<body style='font-family:sans-serif;background:#1e1f22;color:#eee;text-align:center;padding-top:15%'>"
              b"<h2>Logged in to vector365</h2><p>You can close this tab and go back to the overlay.</p>")


class LoginListener:
    def __init__(self) -> None:
        self.token: str | None = None
        self._got = threading.Event()
        listener = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (http.server API)
                url = urllib.parse.urlparse(self.path)
                token = urllib.parse.parse_qs(url.query).get("token", [""])[0]
                if url.path != "/callback" or not token:
                    self.send_response(404)
                    self.end_headers()
                    return
                listener.token = token
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_DONE_PAGE)
                listener._got.set()

            def log_message(self, *args):  # keep the token out of the console
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def login_url(self, relay_url: str) -> str:
        return f"{relay_url.rstrip('/')}/auth/login?port={self.port}"

    def open_browser(self, relay_url: str) -> None:
        webbrowser.open(self.login_url(relay_url))

    def wait(self, timeout: float | None = None) -> str | None:
        self._got.wait(timeout)
        return self.token

    @property
    def done(self) -> bool:
        return self._got.is_set()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def dev_login(relay_url: str, name: str, role: str, discord_id: str | None = None) -> str:
    """Token from a relay started with RELAY_DEV_AUTH=1. Raises OSError if unavailable."""
    query = urllib.parse.urlencode({"discord_id": discord_id or f"dev-{name.lower()}", "name": name, "role": role})
    with urllib.request.urlopen(f"{relay_url.rstrip('/')}/auth/dev-token?{query}", timeout=5) as resp:
        return json.load(resp)["token"]
```

`src/vector365/overlay/client.py`:

```python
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
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_client.py -q`
Expected: all pass

### Task 2: Client state, handoff watcher and vector tool

**Files:**
- Create: `src/vector365/overlay/model.py`
- Create: `src/vector365/overlay/handoff.py`
- Test: `tests/overlay/test_model.py`

`ClientState` folds in relay messages and answers the UI's questions: tag colour state, who may manage a tag, handoff targets (relevant stations then UNICOM), the ATC list per filter, FIR labels. `HandoffWatcher` prompts once when an assumed tag is within 2 nm of the station's FIR edge heading out.

- [ ] **Step 1: Write the failing tests**

`tests/overlay/test_model.py`:

```python
import pytest

from vector365.overlay.handoff import HandoffWatcher, heading_distance
from vector365.overlay.model import ClientState
from vector365.shared.world import World


@pytest.fixture(scope="module")
def world():
    return World.load()


def tag(id_, callsign, x=20.0, y=21.0, owner=None, offer_to=None, walloped=False):
    return {"id": id_, "callsign": callsign, "x": x, "y": y, "owner": owner, "offer_to": offer_to,
            "offer_at": None, "last_seen": 0.0, "last_seen_by": None, "walloped": walloped}


def session(callsign, freq="", name="Someone", role="controller"):
    return {"callsign": callsign, "frequency": freq, "name": name, "role": role}


def snapshot(callsign, role="controller", sessions=(), tags=(), wallops=(), plans=()):
    return {"type": "snapshot", "you": session(callsign, role=role) | {"hidden": False, "discord_id": "1"},
            "sessions": [session(callsign, role=role), *sessions], "tags": list(tags), "wallops": list(wallops),
            "flight_plans": list(plans), "profiles": [{"id": "default"}], "active_profile": "default",
            "unicom_frequency": "122.800"}


def state(world, callsign="IRFD_TWR", **kw):
    s = ClientState(world)
    s.apply({"type": "hello", "discord_id": "1", "name": "Me", "role": kw.get("role", "controller")})
    s.apply(snapshot(callsign, **kw))
    return s


def test_tag_states(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_TWR"), tag("t2", "BAW1", owner="IRFD_APP"),
                           tag("t3", "UAL2"), tag("t4", "SWA3", owner="IRFD_APP", offer_to="IRFD_TWR"),
                           tag("t5", "AAL4", owner="IRFD_TWR", offer_to="IRFD_APP")])
    assert [s.tag_view(t).state for t in ("t1", "t2", "t3", "t4", "t5")] == [
        "mine", "other", "unassumed", "offered_to_me", "offered_by_me"]
    assert s.can_manage(s.tag_view("t1")) and not s.can_manage(s.tag_view("t2"))


def test_supervisor_can_manage_anything(world):
    s = state(world, "BOSS_SUP", role="supervisor", tags=[tag("t2", "BAW1", owner="IRFD_APP")])
    assert s.station is None and s.can_manage(s.tag_view("t2"))


def test_sightings_result_and_drop(world):
    s = state(world, tags=[tag("t1", "DAL68")])
    s.apply({"type": "sightings.result", "matches": {"b1": "t1"}})
    assert s.tag_for_local("b1").callsign == "DAL68"
    s.apply({"type": "sightings.result", "matches": {"b7": "t1"}})   # local id changed: old one released
    assert s.tag_for_local("b1") is None and s.tag_for_local("b7").id == "t1"
    s.apply({"type": "tags.dropped", "tag_ids": ["t1"]})
    assert s.tag_for_local("b7") is None and "t1" not in s.tags


def test_sessions_and_handoff_choices(world):
    s = state(world, sessions=[session("IRFD_APP", "120.400"), session("IRFD_GND", "118.100"),
                               session("SOME_OBS", role="observer")])
    labels = [c.station for c in s.handoff_choices()]
    assert labels == ["IRFD_APP", "IRFD_GND", "UNICOM"]
    assert s.handoff_choices()[-1].label == "UNICOM  122.800"
    s.apply({"type": "session.left", "callsign": "IRFD_APP"})
    assert [c.station for c in s.handoff_choices()] == ["IRFD_GND", "UNICOM"]


def test_atc_list_top_down_with_my_station_highlighted(world):
    s = state(world, sessions=[session("IRFD_CTR", "124.850"), session("IRFD_DEL"), session("IPPH_TWR"),
                               session("SOME_OBS", role="observer")])
    rows = s.atc_rows("Relevant")
    # TWR also covers the empty GND, whose neighbour is DEL
    assert [r.callsign for r in rows] == ["IRFD_CTR", "IRFD_TWR", "IRFD_DEL"]
    assert rows[1].mine
    all_rows = [r.callsign for r in s.atc_rows("All ATC")]
    assert all_rows.index("IRFD_CTR") < all_rows.index("IRFD_TWR") < all_rows.index("IRFD_DEL")
    assert [r.callsign for r in s.atc_rows("OBS")] == ["SOME_OBS"]
    assert [r.callsign for r in s.atc_rows("TWR")] == ["IPPH_TWR", "IRFD_TWR"]


def test_ctr_sees_unicom_for_empty_neighbours(world):
    s = state(world, "IRFD_CTR", sessions=[session("ISAU_CTR", "125.000")])
    rows = [r.callsign for r in s.atc_rows("Relevant")]
    assert rows[0] == "IRFD_CTR" and "ISAU_CTR" in rows and "UNICOM ILAR" in rows
    assert s.suggest_target("ISAU").station == "ISAU_CTR"
    assert s.suggest_target("ILAR").station == "UNICOM"
    assert s.station_fir == "IRFD"


def test_wallops_and_notices(world):
    s = state(world, "BOSS_SUP", role="supervisor")
    w = {"id": "w1", "callsign": "DAL68", "station": "IRFD_TWR", "status": "open"}
    s.apply({"type": "wallop.new", "wallop": w})
    assert s.new_wallops == 1 and "DAL68" in s.notices[-1] and s.walloped_callsigns() == {"DAL68"}
    s.apply({"type": "wallop.updated", "wallop": w | {"status": "resolved"}})
    assert s.wallops == {}
    s.apply({"type": "error", "code": "not_owner", "message": "You don't own that aircraft."})
    assert s.notices[-1] == "You don't own that aircraft."


def test_flight_plan_lookup_ignores_spaces(world):
    s = state(world, plans=[{"key": "MOBIUS1", "callsign": "MOBIUS 1", "route": "DCT"}])
    assert s.plan_for("mobius1")["route"] == "DCT"
    s.apply({"type": "fp.updated", "plan": {"key": "DAL68", "callsign": "DAL68"}})
    assert s.plan_for("DAL 68") is not None


def test_kicked_disconnects(world):
    s = state(world)
    s.apply({"type": "kicked", "reason": "replaced"})
    assert not s.connected and "somewhere else" in s.notices[-1]


# --- handoff watcher -------------------------------------------------------------

def test_prompt_when_heading_out_of_fir(world):
    w = HandoffWatcher(world.airspace, threshold_nm=2.0)
    # IRFD's west edge at y=21.21 is about x=12.24; ISAU is beyond it.
    assert w.update("IRFD", [("t1", "DAL68", 16.0, 21.2)]) == []
    assert w.update("IRFD", [("t1", "DAL68", 15.0, 21.2)]) == []      # still > 2 nm from the edge
    prompts = w.update("IRFD", [("t1", "DAL68", 14.0, 21.2)])
    assert [(p.tag_id, p.fir_ahead) for p in prompts] == [("t1", "ISAU")]
    assert w.update("IRFD", [("t1", "DAL68", 13.5, 21.2)]) == []      # only once


def test_no_prompt_when_heading_inward(world):
    w = HandoffWatcher(world.airspace, threshold_nm=2.0)
    w.update("IRFD", [("t1", "DAL68", 13.0, 21.2)])
    assert w.update("IRFD", [("t1", "DAL68", 13.6, 21.2)]) == []


def test_no_prompt_without_fir(world):
    w = HandoffWatcher(world.airspace)
    assert w.update(None, [("t1", "DAL68", 13.0, 21.2)]) == []


def test_heading_distance():
    assert heading_distance((0, 0), (0, -5)) == ("360", 5.0)   # north (y is south)
    assert heading_distance((0, 0), (3, 0))[0] == "090"
    assert heading_distance((0, 0), (0, 2))[0] == "180"
    assert heading_distance((0, 0), (-1, 0))[0] == "270"
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_model.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/model.py`:

```python
"""What the overlay knows from the relay, and the rules for showing it (spec 6, 7, 10).

`ClientState.apply(msg)` folds in every relay message. Everything here is plain
Python with no Qt, so the UI only reads from it. Coverage (ATC list, handoff menu,
sector labels) comes from the shared `Coverage` rules with the online sessions.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from vector365.shared.flightplan import normalise_callsign
from vector365.shared.stations import Coverage, Kind, Pos, parse_callsign, sort_top_down
from vector365.shared.tags import UNICOM
from vector365.shared.world import World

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


@dataclass
class ListRow:
    callsign: str
    frequency: str
    name: str
    mine: bool = False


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
        self.me = {"discord_id": msg["discord_id"], "name": msg["name"], "role": msg["role"]}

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
                       t["walloped"])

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
            return ListRow(cs, self.frequency_of(cs), s.get("name", ""), cs == mine)

        stations = self.online_stations()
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
        if filter_name == "All ATC":
            return [row(cs) for cs in sort_top_down(stations, self.world.airport_fir)]
        if filter_name == "OBS":
            others = [cs for cs in self.sessions if cs not in stations]
            return [row(cs) for cs in sorted(others)]
        pos = Pos[filter_name]
        same = [cs for cs in stations if parse_callsign(cs).pos is pos
                or (pos is Pos.APP and parse_callsign(cs).pos is Pos.DEP)]
        return [row(cs) for cs in sort_top_down(same, self.world.airport_fir)]

    def fir_label(self, fir: str) -> tuple[str, bool]:
        """Label for a FIR on the map and whether it's staffed."""
        top = self.coverage().top_station(fir)
        if top:
            return f"{top} {self.frequency_of(top)}", True
        return f"{fir} UNICOM {self.unicom_frequency}", False

    # --- wallops ----------------------------------------------------------------

    def walloped_callsigns(self) -> set[str]:
        return {normalise_callsign(w["callsign"]) for w in self.wallops.values() if w["status"] != "resolved"}
```

`src/vector365/overlay/handoff.py`:

```python
"""Automatic handoff prompt (spec 6.4) and the vector tool's maths (spec 5.6).

`HandoffWatcher.update(tags, now)` gets my assumed tags each frame. When one comes
within `threshold_nm` of my FIR's edge and its last positions point outward, it
returns a prompt with the FIR it's heading into (or UNICOM). Each tag is prompted
once per approach; it re-arms after moving back inside by a margin.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from shapely.geometry import Point as _Pt

from vector365.shared.airspace import Airspace

HISTORY = 6           # positions kept per tag
MIN_MOVE_NM = 0.05    # ignore jitter: need this much movement across the history
REARM_MARGIN_NM = 1.0


@dataclass(frozen=True)
class Prompt:
    tag_id: str
    callsign: str
    fir_ahead: str    # a FIR id or "UNICOM"


class HandoffWatcher:
    def __init__(self, airspace: Airspace, threshold_nm: float = 2.0, lookahead_nm: float | None = None):
        self.airspace = airspace
        self.threshold_nm = threshold_nm
        self.lookahead_nm = lookahead_nm if lookahead_nm is not None else threshold_nm + 1.0
        self._paths: dict[str, deque] = {}
        self._prompted: set[str] = set()

    def reset(self) -> None:
        self._paths.clear()
        self._prompted.clear()

    def update(self, my_fir: str | None, my_tags: list[tuple[str, str, float, float]]) -> list[Prompt]:
        """my_tags: (tag_id, callsign, x, y) for tags my station owns."""
        if not my_fir or my_fir not in self.airspace.firs:
            self.reset()
            return []
        prompts: list[Prompt] = []
        seen = set()
        for tag_id, callsign, x, y in my_tags:
            seen.add(tag_id)
            path = self._paths.setdefault(tag_id, deque(maxlen=HISTORY))
            if not path or path[-1] != (x, y):
                path.append((x, y))
            inside = self.airspace.firs[my_fir].covers(_Pt(x, y))
            dist = self.airspace.distance_to_boundary(my_fir, x, y)
            if tag_id in self._prompted:
                if inside and dist > self.threshold_nm + REARM_MARGIN_NM:
                    self._prompted.discard(tag_id)
                continue
            if dist > self.threshold_nm and inside:
                continue
            if len(path) < 2 or math.dist(path[0], path[-1]) < MIN_MOVE_NM:
                continue
            # Use the whole short history as the direction, so one noisy fix doesn't decide it.
            ahead = self.airspace.fir_ahead(my_fir, [path[0], path[-1]], self.lookahead_nm + dist)
            if ahead is None:
                continue
            self._prompted.add(tag_id)
            prompts.append(Prompt(tag_id, callsign, ahead))
        for gone in set(self._paths) - seen:
            del self._paths[gone]
            self._prompted.discard(gone)
        return prompts


def heading_distance(a: tuple[float, float], b: tuple[float, float]) -> tuple[str, float]:
    """Vector tool readout from grid point a to b: 3-digit heading (grid north, y is south) and nm."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    dist = math.hypot(dx, dy)
    hdg = math.degrees(math.atan2(dx, -dy)) % 360
    hdg_int = round(hdg) % 360 or 360
    return f"{hdg_int:03d}", dist
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_model.py -q`
Expected: all pass

### Task 3: Projection, airport-click fit and right-click menu

**Files:**
- Create: `src/vector365/overlay/projection.py`
- Create: `src/vector365/overlay/menu.py`
- Test: `tests/overlay/test_projection_menu.py`

`Projection` maps capture pixels (physical) to logical window pixels and grid nm, including display scaling, does the line-up pan/zoom, and fits the view from clicked airports (`Projection.fit`). `build_menu` decides the Ctrl+right-click entries for each role and tag state.

- [ ] **Step 1: Write the failing tests**

`tests/overlay/test_projection_menu.py`:

```python
import pytest

from tests.overlay.test_model import session, state, tag, world  # noqa: F401 (fixture)
from vector365.overlay.menu import build_menu, handoff_prompt
from vector365.overlay.projection import Projection
from vector365.shared.grid import Similarity

# --- projection --------------------------------------------------------------------


def test_capture_and_logical_agree_with_dpi_scaling():
    # map area at logical (100, 50); 1.5x display scaling; capture pixel -> grid is 0.02 nm/px
    proj = Projection(Similarity(0.02, 0, 10.0, 20.0), (100, 50, 400, 300), dpr=1.5)
    # logical (100, 50) is capture pixel (0, 0)
    assert proj.to_grid((100, 50)) == pytest.approx((10.0, 20.0))
    # logical (200, 50) is capture pixel (150, 0)
    assert proj.to_grid((200, 50)) == pytest.approx((13.0, 20.0))
    assert proj.to_screen((13.0, 20.0)) == pytest.approx((200, 50))
    assert proj.capture_to_screen((150, 0)) == pytest.approx((200, 50))
    assert proj.nm_per_px == pytest.approx(0.03)


def test_centred_puts_point_in_middle_with_span():
    proj = Projection.centred((0, 0, 800, 600), 1.25, (20.0, 21.0), span_nm=16.0)
    assert proj.to_grid((400, 300)) == pytest.approx((20.0, 21.0))
    assert proj.to_grid((800, 300))[0] - proj.to_grid((0, 300))[0] == pytest.approx(16.0)


def test_pan_moves_outline_with_the_mouse():
    proj = Projection.centred((0, 0, 800, 600), 1.0, (20.0, 21.0), 16.0)
    g = proj.to_grid((300, 200))
    moved = proj.panned(25, -10)
    assert moved.to_screen(g) == pytest.approx((325, 190))


def test_zoom_keeps_point_under_cursor():
    proj = Projection.centred((0, 0, 800, 600), 1.0, (20.0, 21.0), 16.0)
    g = proj.to_grid((500, 100))
    z = proj.zoomed(1.5, (500, 100))
    assert z.to_grid((500, 100)) == pytest.approx(g)
    assert z.nm_per_px == pytest.approx(proj.nm_per_px / 1.5)


def test_contains():
    proj = Projection(Similarity.identity(), (100, 100, 50, 50))
    assert proj.contains((120, 120)) and not proj.contains((10, 120))


# --- right-click menu --------------------------------------------------------------

def actions(items):
    return [i.action or i.label for i in items]


def test_untagged_blip_offers_tagging_to_staff_only(world):
    assert actions(build_menu(state(world), None, "b1")) == ["tag.create"]
    assert build_menu(state(world, "ME_OBS", role="observer"), None, "b1") == []


def test_unassumed_tag(world):
    s = state(world, tags=[tag("t1", "DAL68")])
    assert actions(build_menu(s, s.tag_view("t1"), "b1")) == ["plan", "assume", "wallop"]


def test_my_tag_has_handoff_list(world):
    s = state(world, sessions=[session("IRFD_APP", "120.400")], tags=[tag("t1", "DAL68", owner="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b1", suggested="IRFD_APP")
    assert actions(items) == ["plan", "Handoff →", "release", "wallop", "tag.edit", "tag.remove"]
    handoff = items[1].children
    assert [(c.arg, c.default) for c in handoff] == [("IRFD_APP", True), ("UNICOM", False)]


def test_someone_elses_tag(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan", "wallop"]


def test_offered_to_me_and_uncertain(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP", offer_to="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b4", uncertain=True)
    assert actions(items) == ["plan", "confirm", "accept", "refuse", "wallop"]
    assert items[1].arg == "b4"


def test_observer_sees_only_flight_plan(world):
    s = state(world, "ME_OBS", role="observer", tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan"]


def test_handoff_prompt_suggests_neighbour_or_unicom(world):
    s = state(world, "IRFD_CTR", sessions=[session("ISAU_CTR", "125.000")],
              tags=[tag("t1", "DAL68", owner="IRFD_CTR")])
    items = handoff_prompt(s, s.tag_view("t1"), "ISAU")
    assert items[0].default and items[0].arg == "ISAU_CTR" and "125.000" in items[0].label
    assert "UNICOM" in [i.arg for i in items]
    items = handoff_prompt(s, s.tag_view("t1"), "ILAR")
    assert items[0].arg == "UNICOM" and "122.800" in items[0].label


# --- line-up by clicking airports -------------------------------------------------

def test_two_airports_fix_scale_and_position():
    guess = Projection.centred((100, 50, 800, 600), 1.25, (0.0, 0.0), 50.0)
    # true view: 0.04 nm per logical px; airport A (20, 21) at (300, 200), B (27, 8) at (475, -125)
    pairs = [((300, 200), (20.0, 21.0)), ((475, -125), (27.0, 8.0))]
    fit = Projection.fit((100, 50, 800, 600), 1.25, pairs, guess)
    assert fit.to_grid((300, 200)) == pytest.approx((20.0, 21.0))
    assert fit.to_grid((475, -125)) == pytest.approx((27.0, 8.0))
    assert fit.nm_per_px == pytest.approx(0.04)
    assert fit.capture_to_grid.b == 0   # never rotated


def test_more_airports_average_out_click_error():
    true = Similarity(0.04, 0, 8.0, 13.0)
    airports = [(20.0, 21.0), (27.0, 8.0), (14.0, 25.0), (30.0, 18.0)]
    errors = [(2, -1), (-1, 2), (1, 1), (-2, -2)]
    pairs = [((p[0] + e[0], p[1] + e[1]), g) for g, e in zip(airports, errors)
             for p in [true.inverse().apply(g)]]
    fit = Projection.fit((0, 0, 800, 600), 1.0, pairs, Projection.centred((0, 0, 800, 600), 1.0, (0, 0), 50))
    for g in airports:
        # each click is up to ~2 px (0.09 nm) off; the fit is no worse than one click
        assert fit.to_grid(true.inverse().apply(g)) == pytest.approx(g, abs=0.08)


def test_one_airport_keeps_scale_and_moves_outline():
    guess = Projection.centred((0, 0, 800, 600), 1.0, (0.0, 0.0), 16.0)
    fit = Projection.fit((0, 0, 800, 600), 1.0, [((250, 320), (20.0, 21.0))], guess)
    assert fit.to_grid((250, 320)) == pytest.approx((20.0, 21.0))
    assert fit.nm_per_px == pytest.approx(guess.nm_per_px)


def test_bad_clicks_keep_the_guess():
    guess = Projection.centred((0, 0, 800, 600), 1.0, (0.0, 0.0), 16.0)
    same_spot = [((100, 100), (20.0, 21.0)), ((100, 100), (27.0, 8.0))]
    assert Projection.fit((0, 0, 800, 600), 1.0, same_spot, guess) is guess
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_projection_menu.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/projection.py`:

```python
"""Screen <-> grid for drawing and line-up (spec 5.1, 5.2).

The vision engine works in *capture pixels* (physical pixels of the map area, origin
at its top-left). The window draws in *logical* (Qt) pixels. With the map area at
(ax, ay) logical and a display scale `dpr`:

    capture pixel p = (L - (ax, ay)) * dpr

`Projection` holds the capture->grid transform plus the area, and gives the
logical<->grid mapping used for painting, hit-testing and line-up pan/zoom.
"""
from __future__ import annotations

from dataclasses import dataclass

from vector365.shared.grid import Point, Similarity


@dataclass(frozen=True)
class Projection:
    capture_to_grid: Similarity
    area: tuple[int, int, int, int]   # x, y, w, h (logical)
    dpr: float = 1.0

    @property
    def logical_to_capture(self) -> Similarity:
        ax, ay = self.area[0], self.area[1]
        return Similarity(self.dpr, 0.0, -ax * self.dpr, -ay * self.dpr)

    @property
    def logical_to_grid(self) -> Similarity:
        return self.logical_to_capture.then(self.capture_to_grid)

    def to_grid(self, logical: Point) -> Point:
        return self.logical_to_grid.apply(logical)

    def to_screen(self, grid: Point) -> Point:
        return self.logical_to_grid.inverse().apply(grid)

    def capture_to_screen(self, p: Point) -> Point:
        return self.logical_to_capture.inverse().apply(p)

    @property
    def nm_per_px(self) -> float:
        return self.logical_to_grid.scale

    def contains(self, logical: Point, margin: float = 0.0) -> bool:
        x, y, w, h = self.area
        return x - margin <= logical[0] <= x + w + margin and y - margin <= logical[1] <= y + h + margin

    def _with_logical(self, logical_to_grid: Similarity) -> Projection:
        return Projection(self.logical_to_capture.inverse().then(logical_to_grid), self.area, self.dpr)

    def panned(self, dx: float, dy: float) -> Projection:
        """The outline was dragged by (dx, dy) logical pixels."""
        return self._with_logical(Similarity(1.0, 0.0, -dx, -dy).then(self.logical_to_grid))

    def zoomed(self, factor: float, about: Point) -> Projection:
        """The outline grew by `factor` around a logical point (mouse wheel)."""
        cx, cy = about
        grow = Similarity(factor, 0.0, cx * (1 - factor), cy * (1 - factor))
        return self._with_logical(grow.inverse().then(self.logical_to_grid))

    @classmethod
    def fit(cls, area: tuple[int, int, int, int], dpr: float, pairs: list[tuple[Point, Point]],
            fallback: Projection) -> Projection:
        """Line-up from clicked airports: pairs of (logical click, airport grid position).

        Two or more airports fix scale and position (least squares, no rotation: the
        in-game map is always north-up). With one airport the fallback's scale is kept
        and the outline is moved so that airport sits under the click.
        """
        if not pairs:
            return fallback
        if len(pairs) == 1:
            (lx, ly), (gx, gy) = pairs[0]
            k = fallback.logical_to_grid.scale
        else:
            n = len(pairs)
            mlx = sum(p[0][0] for p in pairs) / n
            mly = sum(p[0][1] for p in pairs) / n
            mgx = sum(p[1][0] for p in pairs) / n
            mgy = sum(p[1][1] for p in pairs) / n
            num = sum((l[0] - mlx) * (g[0] - mgx) + (l[1] - mly) * (g[1] - mgy) for l, g in pairs)
            den = sum((l[0] - mlx) ** 2 + (l[1] - mly) ** 2 for l, _ in pairs)
            if den == 0 or num <= 0:   # clicks on one spot, or mirrored: can't trust them
                return fallback
            k = num / den
            (lx, ly), (gx, gy) = (mlx, mly), (mgx, mgy)
        logical = Similarity(k, 0.0, gx - k * lx, gy - k * ly)
        return cls(Similarity.identity(), area, dpr)._with_logical(logical)

    @classmethod
    def centred(cls, area: tuple[int, int, int, int], dpr: float, centre: Point, span_nm: float) -> Projection:
        """A starting outline: `centre` (grid) in the middle of the area, `span_nm` across its width."""
        x, y, w, h = area
        k = span_nm / max(w, 1)
        logical = Similarity(k, 0.0, centre[0] - (x + w / 2) * k, centre[1] - (y + h / 2) * k)
        return cls(Similarity(1.0, 0.0, 0.0, 0.0), area, dpr)._with_logical(logical)
```

`src/vector365/overlay/menu.py`:

```python
"""What the Ctrl + right-click menu offers for a blip or tag (spec 6.3).

Pure: returns MenuItem trees; the Qt layer turns them into a QMenu and calls back
with (action, arg). Actions:

  tag.create   plan   assume   release   handoff (arg: station)   accept   refuse
  wallop       tag.edit   tag.remove   confirm (local track id)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .model import ClientState, TagView


@dataclass
class MenuItem:
    label: str
    action: str = ""
    arg: str | None = None
    children: list[MenuItem] = field(default_factory=list)
    default: bool = False   # preselected (automatic handoff suggestion)


def build_menu(state: ClientState, tag: TagView | None, local_id: str | None = None,
               uncertain: bool = False, suggested: str | None = None) -> list[MenuItem]:
    items: list[MenuItem] = []
    if tag is None:
        if state.is_staff and state.connected and local_id is not None:
            items.append(MenuItem("Tag aircraft…", "tag.create", local_id))
        return items

    items.append(MenuItem(f"Flight plan  {tag.callsign}", "plan", tag.id))
    if uncertain and local_id is not None:
        items.append(MenuItem(f"Confirm this is {tag.callsign}", "confirm", local_id))
    me = state.station
    if tag.state == "offered_to_me":
        items.append(MenuItem("Accept handoff", "accept", tag.id))
        items.append(MenuItem("Refuse handoff", "refuse", tag.id))
    if me and tag.owner is None:
        items.append(MenuItem("Assume", "assume", tag.id))
    manage = state.can_manage(tag)
    if manage and tag.owner is not None:
        handoff = MenuItem("Handoff →")
        for choice in state.handoff_choices():
            if choice.station == tag.owner:
                continue
            handoff.children.append(MenuItem(choice.label, "handoff", choice.station,
                                             default=choice.station == suggested))
        items.append(handoff)
        items.append(MenuItem("Release", "release", tag.id))
    if state.is_staff and state.connected:
        items.append(MenuItem("Wallop…", "wallop", tag.id))
    if manage:
        items.append(MenuItem("Edit tag…", "tag.edit", tag.id))
        items.append(MenuItem("Remove tag", "tag.remove", tag.id))
    return items


def handoff_prompt(state: ClientState, tag: TagView, fir_ahead: str) -> list[MenuItem]:
    """The automatic prompt: the handoff list with the suggested target first and preselected."""
    suggestion = state.suggest_target(fir_ahead)
    items = [MenuItem(f"{tag.callsign} leaving: hand off to {suggestion.label}?", "handoff", suggestion.station,
                      default=True)]
    for choice in state.handoff_choices():
        if choice.station not in (suggestion.station, tag.owner):
            items.append(MenuItem(choice.label, "handoff", choice.station))
    return items
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_projection_menu.py -q`
Expected: all pass

### Task 4: Windows helpers, canvas, panels, capture loop and the app

**Files:**
- Create: `src/vector365/overlay/ui/win32.py`
- Create: `src/vector365/overlay/gamewin.py`
- Create: `src/vector365/overlay/ui/canvas.py`
- Create: `src/vector365/overlay/ui/panels.py`
- Create: `src/vector365/overlay/capture.py`
- Create: `src/vector365/overlay/app.py`
- Create: `src/vector365/overlay/__main__.py`
- Test: `tests/overlay/test_app.py`
- Test: `tests/overlay/win32_windows.py`
- Test: `tests/overlay/test_gamewin.py`

The canvas is a full-screen transparent always-on-top window, click-through unless Ctrl is held (or during line-up), and excluded from screen capture. While it takes input it is covered with a near-invisible layer (alpha 1), because Windows sends clicks on fully transparent pixels to the window underneath. The top bar, panels, dialogs and menus are owned by the canvas so it can never cover them. Capture is a normal screen grab while nothing covers the map. While another app's window covers it, the copy comes straight from the game window (PrintWindow with PW_RENDERFULLCONTENT; blank frames are skipped). PrintWindow makes the game redraw for the copy and it flickers white meanwhile (measured: 58 of 103 copies blank), which is why it's only used while covered. A grab thread and a processing thread overlap, up to 30 frames a second. The overlay is owned by the game window (not always-on-top), so other apps opened over the game cover it too. The canvas is the whole screen during line-up and just the map area afterwards, and only repaints when something changed. The app sends sightings once a second while lined up, rebuilds the scene 30 times a second and opens menus and dialogs.

- [ ] **Step 1: Write the failing tests**

`tests/overlay/test_app.py`:

```python
"""The whole overlay app, offscreen: real relay, real vision engine, fake screen capture
(the real minimap screenshot with painted aircraft)."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from tests.overlay.conftest import paint_plane  # noqa: E402
from tests.overlay.live_relay import relay, wait_event  # noqa: E402,F401
from vector365.overlay.app import OverlayApp  # noqa: E402
from vector365.overlay.client import RelayClient  # noqa: E402
from vector365.overlay.login import dev_login  # noqa: E402
from vector365.overlay.projection import Projection  # noqa: E402
from vector365.overlay.settings import Settings  # noqa: E402
from vector365.overlay.ui.canvas import OverlayCanvas, Scene, DrawTag  # noqa: E402
from vector365.shared.grid import Similarity  # noqa: E402
from vector365.shared.world import World  # noqa: E402

NM = 0.05
SIZE = 400
# Put the capture over IRFD: grid = image pixel * NM + OFFSET
OFFSET = (20.79 - 420 * NM, 21.21 - 380 * NM)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def world():
    return World.load()


class FakeScreen:
    def __init__(self, minimap):
        self.minimap = minimap
        self.cam = (300, 250)
        self.planes = [(420, 380), (560, 470)]
        self.noise = False   # map covered / jumped: frames the tracker can't follow

    def grab(self, rect):
        if self.noise:
            return np.random.default_rng().integers(0, 255, (rect[3], rect[2], 3), dtype=np.uint8)
        img = self.minimap.copy()
        for x, y in self.planes:
            paint_plane(img, x, y)
        cx, cy = self.cam
        return img[cy:cy + rect[3], cx:cx + rect[2]].copy()


def pump(qapp, cond, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


@pytest.fixture
def overlay(qapp, world, relay, minimap, tmp_path, monkeypatch):
    monkeypatch.setenv("VECTOR365_HOME", str(tmp_path))
    monkeypatch.delenv("VECTOR365_RELAY", raising=False)
    settings = Settings(relay_url=relay.url)
    screen = FakeScreen(minimap)
    app = OverlayApp(qapp, settings, world, dev_login(relay.url, "Tom", "controller"),
                     grabber_factory=lambda: screen.grab)
    app.auto_connect_dialog = False
    app.find_game = lambda: None   # never touch a real game window from tests
    app.start()
    app.screen = screen
    yield app
    app.quit()


def line_up(app):
    app.start_lineup()
    app.on_area_selected(0, 0, SIZE, SIZE)
    assert app.mode == "align"
    cam = app.screen.cam
    app.canvas.align_projection = Projection(
        Similarity(NM, 0, cam[0] * NM + OFFSET[0], cam[1] * NM + OFFSET[1]), (0, 0, SIZE, SIZE), app.dpr)
    app.lock_lineup()
    assert app.mode == "normal" and app.lineup_key in app.settings.lineups


def test_tag_assume_and_handoff_through_the_overlay(qapp, overlay, relay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR", "frequency": "121.000"})
    pump(qapp, lambda: app.state.connected)
    assert app.topbar.station.text() == "IRFD_TWR"
    line_up(app)
    assert "IRFD_TWR" in app.settings.lineups   # saved per station

    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    scene = app.build_scene()
    assert len(scene.blips) == 2 and scene.banner is None

    # tag the aircraft at image pixel (420, 380): IRFD's airport position
    lid, gx, gy = min(app.worker.latest.sightings, key=lambda s: abs(s[1] - 20.79) + abs(s[2] - 21.21))
    assert (gx, gy) == pytest.approx((20.79, 21.21), abs=0.1)
    app.send({"type": "tag.create", "local_id": lid, "callsign": "DAL68", "x": gx, "y": gy})
    pump(qapp, lambda: app.state.tag_for_local(lid) is not None)
    tv = app.state.tag_for_local(lid)
    labels = {t.label: t.colour for t in app.build_scene().tags}
    assert labels == {"DAL68": "unassumed"}

    # Ctrl+click hit test finds it at its screen position
    sx, sy = app.projection().to_screen((gx, gy))
    track, hit_tag = app.hit(sx + 3, sy - 2)
    assert track.id == lid and hit_tag.id == tv.id

    app.do_action("assume", None, tv, track)
    pump(qapp, lambda: app.state.tag_view(tv.id).state == "mine")

    # Approach connects on another machine; the handoff goes to them
    other = RelayClient(relay.url, dev_login(relay.url, "Ann", "controller"))
    other.start()
    try:
        wait_event(other, "_status", state="online")
        other.send({"type": "connect", "callsign": "IRFD_APP"})
        pump(qapp, lambda: "IRFD_APP" in app.state.sessions)
        assert [c.station for c in app.state.handoff_choices()][0] == "IRFD_APP"
        app.do_action("handoff", "IRFD_APP", app.state.tag_view(tv.id), track)
        pump(qapp, lambda: app.state.tag_view(tv.id).state == "offered_by_me")
    finally:
        other.stop()


def test_pan_keeps_tag_on_the_aircraft(qapp, overlay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR"})
    pump(qapp, lambda: app.state.connected)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    before = sorted((round(x, 1), round(y, 1)) for _, x, y in app.worker.latest.sightings)
    app.screen.cam = (315, 258)   # the user drags the in-game map a little
    time.sleep(0.5)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    after = sorted((round(x, 1), round(y, 1)) for _, x, y in app.worker.latest.sightings)
    assert [c for p in after for c in p] == pytest.approx([c for p in before for c in p], abs=0.1)


def test_garbage_frame_shows_lost_banner_and_recentre_recovers(qapp, overlay):
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    line_up(app)
    pump(qapp, lambda: app.worker.latest is not None)
    app.screen.noise = True
    pump(qapp, lambda: app.worker.view.lost)
    assert "Lost alignment" in app.build_scene().banner
    app.screen.noise = False
    app.recentre()
    pump(qapp, lambda: not app.worker.view.lost and app.build_scene().banner is None)


def test_canvas_paints_tags_and_sectors(qapp, world):
    canvas = OverlayCanvas(world)
    canvas.resize(400, 400)
    proj = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 16.0)
    canvas.set_scene(Scene(projection=proj, my_fir="IRFD", fir_labels={"IRFD": ("IRFD_CTR 124.850", True)},
                           tags=[DrawTag(200, 200, "DAL68", "mine")], blips=[(100, 100)]))
    img = canvas.grab().toImage()
    lit = sum(1 for x in range(0, 400, 4) for y in range(0, 400, 4) if img.pixelColor(x, y).alpha() > 0)
    assert lit > 20
    # line-up mode draws the airport outline instead
    canvas.align_projection = proj
    canvas.set_scene(Scene(mode="align"))
    assert canvas.grab().toImage().pixelColor(200, 200) is not None


def test_canvas_catches_the_mouse_only_when_interactive(qapp, world):
    """Windows sends clicks on fully transparent pixels to the window underneath, so while
    the overlay should take input (Ctrl or line-up) every pixel must have some alpha."""
    canvas = OverlayCanvas(world)
    canvas.resize(200, 200)
    canvas.set_scene(Scene())
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() == 0
    canvas.set_interactive(True)
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() > 0
    canvas.set_scene(Scene(mode="area"))
    assert canvas.grab().toImage().pixelColor(5, 5).alpha() > 0
    canvas.set_interactive(False)
    canvas.set_scene(Scene())
    assert canvas.grab().toImage().pixelColor(100, 100).alpha() == 0


def test_bar_and_panels_are_owned_by_the_overlay(overlay):
    """Clicking the full-screen overlay raises it; owned windows always stay above their owner,
    so the overlay can never cover the top bar (Lock, Re-centre…) or the panels."""
    for w in (overlay.topbar, overlay.atc, overlay.wallops):
        assert w.isWindow() and w.parentWidget() is overlay.canvas


def test_line_up_by_clicking_airports(qapp, overlay):
    """Draw the box, click two airports where they are on the map, Lock: aircraft land on
    the right grid positions."""
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_APP"})
    pump(qapp, lambda: app.state.connected)
    app.start_lineup()
    app.on_area_selected(0, 0, SIZE, SIZE)
    order = app._airport_order()
    assert order[0] == "IRFD" and app.world.airport_fir[order[1]] == "IRFD"   # my FIR's airports first
    assert app.topbar.airport_box.currentText() == "IRFD"

    # where the airports really are on this capture (grid = (cam + pixel) * NM + OFFSET)
    cam = app.screen.cam
    def screen_of(icao):
        a = app.world.airports[icao]
        return ((a.x - OFFSET[0]) / NM - cam[0], (a.y - OFFSET[1]) / NM - cam[1])
    second = app.topbar.airport_box.currentText
    app.on_click(*screen_of("IRFD"), "left")
    nxt = second()
    assert nxt != "IRFD" and nxt == order[1]
    app.on_click(*screen_of(nxt), "left")
    scene = app.build_scene()
    assert [p[2] for p in scene.placed] == ["IRFD", nxt]
    app.lock_lineup()
    assert app.mode == "normal" and "IRFD_APP" in app.settings.lineups

    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    got = sorted((round(x, 2), round(y, 2)) for _, x, y in app.worker.latest.sightings)
    want = sorted((round(px * NM + OFFSET[0], 2), round(py * NM + OFFSET[1], 2)) for px, py in app.screen.planes)
    assert [c for p in got for c in p] == pytest.approx([c for p in want for c in p], abs=0.05)


def test_no_runway_centrelines_drawn(qapp, world):
    """The game already draws approach lines; the overlay mustn't add its own."""
    assert not hasattr(OverlayCanvas, "_paint_centrelines")
    assert "airport" not in Scene.__dataclass_fields__
```

`tests/overlay/win32_windows.py`:

```python
"""Plain Win32 test windows (solid colour, borderless) for the game-window tests.

Made with the Windows API directly: Tk was flaky inside the full test session
(intermittent "couldn't read file .../tk8.6/scrlbar.tcl" on start-up).
"""
import ctypes
import time
from ctypes import wintypes

u = ctypes.windll.user32
g = ctypes.windll.gdi32
k = ctypes.windll.kernel32

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.DefWindowProcW.restype = ctypes.c_ssize_t
u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                              wintypes.HINSTANCE, wintypes.LPVOID]
u.CreateWindowExW.restype = wintypes.HWND
u.DestroyWindow.argtypes = [wintypes.HWND]
u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
u.UpdateWindow.argtypes = [wintypes.HWND]
g.CreateSolidBrush.argtypes = [wintypes.COLORREF]
g.CreateSolidBrush.restype = wintypes.HBRUSH
k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
k.GetModuleHandleW.restype = wintypes.HMODULE


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


_proc = WNDPROC(lambda hwnd, msg, wp, lp: u.DefWindowProcW(hwnd, msg, wp, lp))
_classes: set[str] = set()
WS_POPUP, WS_VISIBLE = 0x80000000, 0x10000000
WS_EX_TOOLWINDOW = 0x80


def _class_for(rgb: tuple[int, int, int]) -> str:
    name = "v365test_%02x%02x%02x" % rgb
    if name not in _classes:
        wc = WNDCLASSW()
        wc.lpfnWndProc = _proc
        wc.hInstance = k.GetModuleHandleW(None)
        wc.hbrBackground = g.CreateSolidBrush(rgb[0] | rgb[1] << 8 | rgb[2] << 16)
        wc.lpszClassName = name
        u.RegisterClassW(ctypes.byref(wc))
        _classes.add(name)
    return name


def pump(seconds: float = 0.3) -> None:
    msg = wintypes.MSG()
    end = time.time() + seconds
    while time.time() < end:
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.01)


def solid_window(rgb: tuple[int, int, int], x: int, y: int, w: int, h: int, ex_style: int = 0) -> int:
    hwnd = u.CreateWindowExW(WS_EX_TOOLWINDOW | ex_style, _class_for(rgb), "v365 test", WS_POPUP | WS_VISIBLE,
                             x, y, w, h, None, None, k.GetModuleHandleW(None), None)
    u.UpdateWindow(hwnd)
    return hwnd


def destroy(hwnd: int) -> None:
    u.DestroyWindow(hwnd)
```

`tests/overlay/test_gamewin.py`:

```python
"""Game-window capture and z-order, with small Tk windows standing in for the game."""
import ctypes
import sys
import time

import numpy as np
import pytest

from vector365.overlay import gamewin
from vector365.overlay.capture import CaptureWorker, game_grabber
from vector365.overlay.vision.engine import VisionEngine
from vector365.overlay.vision.view import ViewModel

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x8


@pytest.fixture
def windows():
    from tests.overlay import win32_windows as w32
    made = []

    def window(rgb, x, y, w=300, h=200, ex_style=0):
        # Always-on-top, so whatever else is open on the desktop can't sit above the test
        # windows (newer ones still stack above older ones).
        hwnd = w32.solid_window(rgb, x, y, w, h, ex_style | 0x8)
        made.append(hwnd)
        return hwnd
    yield window, w32.pump
    for hwnd in made:
        w32.destroy(hwnd)


def client_of(hwnd):
    return gamewin.client_rect(hwnd)


def test_grabs_the_game_window_even_when_covered(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)               # green "game"
    pump()
    cx, cy, w, h = client_of(game_hwnd)
    window((192, 32, 32), 150, 150, 500, 400)                 # red window opened on top
    pump()
    rect = (cx + 50, cy + 40, 120, 80)
    img = gamewin.WindowGrabber(game_hwnd).grab(rect)
    assert img is not None and img.shape == (80, 120, 3)
    r, g, b = (int(v) for v in img.reshape(-1, 3).mean(axis=0))
    assert g > 150 and r < 80, f"saw {(r, g, b)}, expected the green game, not the red cover"


def test_rect_outside_the_game_gives_none(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)
    pump()
    cx, cy, w, h = client_of(game_hwnd)
    assert gamewin.WindowGrabber(game_hwnd).grab((cx + w - 10, cy, 50, 50)) is None


def test_game_grabber_falls_back_to_the_screen():
    screen_calls = []
    def screen_factory():
        def grab(rect):
            screen_calls.append(rect)
            return np.zeros((rect[3], rect[2], 3), np.uint8)
        return grab
    grab = game_grabber(find_game=lambda: None, screen_factory=screen_factory)
    assert grab((0, 0, 40, 30)).shape == (30, 40, 3) and screen_calls == [(0, 0, 40, 30)]


def test_overlay_sits_just_above_the_game_not_above_everything(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)
    overlay_hwnd = window((0, 0, 0), 220, 220, 100, 100)
    u = ctypes.windll.user32
    u.GetWindow.restype = ctypes.c_void_p
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    gamewin.attach_overlay(overlay_hwnd, None)
    pump(0.1)
    assert u.GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST      # no game: on top of everything
    gamewin.attach_overlay(overlay_hwnd, game_hwnd)
    pump(0.1)
    assert u.GetWindow(overlay_hwnd, GW_OWNER) == game_hwnd                     # owned by the game
    assert not u.GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST  # but not above other apps
    gamewin.attach_overlay(overlay_hwnd, None)
    pump(0.1)
    assert not u.GetWindow(overlay_hwnd, GW_OWNER)


def test_find_game_window_by_exe():
    assert gamewin.find_game_window("no-such-game.exe") is None


def test_worker_overlaps_grab_and_processing(minimap):
    """Grabbing the next frame runs while the current one is tracked: with a 25 ms grab
    and ~20 ms of tracking, frames arrive about every 25 ms, not every 45 ms."""
    def factory():
        def grab(rect):
            time.sleep(0.025)
            return minimap[100:100 + rect[3], 100:100 + rect[2]]
        return grab
    worker = CaptureWorker(VisionEngine(ViewModel()), fps=200, grabber_factory=factory)
    worker.set_area((0, 0, 600, 500))
    seen = []
    worker.start()
    try:
        end = time.time() + 1.5
        last = None
        while time.time() < end:
            if worker.latest is not last:
                last = worker.latest
                seen.append(time.perf_counter())
            time.sleep(0.002)
    finally:
        worker.stop()
    gaps = np.diff(seen[2:])
    assert len(gaps) > 10
    assert np.median(gaps) < 0.04, f"median frame gap {np.median(gaps) * 1000:.0f} ms"


def test_minimised_game_skips_frames():
    def factory():
        return lambda rect: None   # what game_grabber returns while the game is minimised
    worker = CaptureWorker(VisionEngine(ViewModel()), grabber_factory=factory)
    worker.set_area((0, 0, 100, 100))
    worker.start()
    time.sleep(0.3)
    worker.stop()
    assert worker.latest is None and worker.error is None


def test_blank_game_frame_is_skipped_not_tracked(monkeypatch):
    """PrintWindow sometimes returns an all-white frame; that must not reach the tracker
    (or fall through to a screen grab of whatever covers the game)."""
    class BlankGame:
        hwnd = 1
        def grab(self, rect):
            return None          # what WindowGrabber returns for a blank frame
        def covers(self, rect):
            return True
        def close(self):
            pass
    monkeypatch.setattr(gamewin, "WindowGrabber", lambda hwnd: BlankGame())
    monkeypatch.setattr(gamewin, "is_minimised", lambda hwnd: False)
    screen_calls = []
    grab = game_grabber(find_game=lambda: 1, screen_factory=lambda: (lambda r: screen_calls.append(r)),
                        is_covered=lambda hwnd, rect: True)
    assert grab((0, 0, 10, 10)) is None and screen_calls == []


def test_is_covered_only_by_real_windows_over_the_map(windows):
    window, pump = windows
    game = window((32, 192, 64), 200, 200, 400, 300)
    pump()
    rect = (250, 250, 200, 150)
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((200, 200, 200), 900, 900, 100, 100)                      # opened elsewhere on screen
    pump()
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((0, 0, 0), 150, 150, 600, 500, ex_style=0x20 | 0x80000)  # click-through overlay (like NVIDIA's)
    pump()
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((192, 32, 32), 300, 280, 200, 200)                        # a real window over the map
    pump()
    assert gamewin.is_covered(game, rect, ignore_pid=0)
    assert not gamewin.is_covered(game, rect)                        # our own windows never count


def test_game_capture_only_while_covered(monkeypatch):
    """Copying from the game window makes it flicker, so it's only used while covered."""
    game_calls, screen_calls = [], []

    class Game:
        hwnd = 1
        def grab(self, rect):
            game_calls.append(rect)
            return np.ones((rect[3], rect[2], 3), np.uint8)
        def covers(self, rect):
            return True
        def close(self):
            pass
    monkeypatch.setattr(gamewin, "WindowGrabber", lambda hwnd: Game())
    monkeypatch.setattr(gamewin, "is_minimised", lambda hwnd: False)
    monkeypatch.setattr("vector365.overlay.capture.COVER_RECHECK_S", -1.0)   # recheck on every grab
    covered = {"now": False}
    grab = game_grabber(find_game=lambda: 1,
                        screen_factory=lambda: (lambda r: screen_calls.append(r) or np.zeros((r[3], r[2], 3), np.uint8)),
                        is_covered=lambda hwnd, rect: covered["now"])
    grab((0, 0, 8, 8))
    assert screen_calls and not game_calls
    covered["now"] = True
    grab((0, 0, 8, 8))
    assert game_calls == [(0, 0, 8, 8)]
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_app.py tests/overlay/test_gamewin.py -q`
Expected: FAIL (module not found)

- [ ] **Step 3: Implement**

`src/vector365/overlay/ui/win32.py`:

```python
"""Windows-only window tricks, as no-ops elsewhere (spec 3.1).

- click_through(hwnd, on): WS_EX_TRANSPARENT lets clicks fall through to the game.
- exclude_from_capture(hwnd): our own drawings never appear in our screen captures
  (SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+), so tags and
  sector lines can't confuse the blip detector or the pan/zoom tracker.
- ctrl_down(): is either Ctrl key held right now (works while the game has focus).
"""
from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WDA_EXCLUDEFROMCAPTURE = 0x00000011
VK_CONTROL = 0x11

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.GetAsyncKeyState.restype = ctypes.c_short


def _set_ex(hwnd: int, add: int = 0, remove: int = 0) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new = (style | add) & ~remove
    if new != style:
        _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new)


def make_overlay(hwnd: int) -> None:
    """Layered, never takes focus from the game, not in the taskbar/alt-tab."""
    _set_ex(hwnd, add=WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)


def click_through(hwnd: int, on: bool) -> None:
    if on:
        _set_ex(hwnd, add=WS_EX_TRANSPARENT | WS_EX_LAYERED)
    else:
        _set_ex(hwnd, remove=WS_EX_TRANSPARENT)


def exclude_from_capture(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))


def ctrl_down() -> bool:
    if not IS_WINDOWS:
        return False
    return bool(_user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
```

`src/vector365/overlay/gamewin.py`:

```python
"""Work with the game's own window instead of the whole screen (Windows only).

- find_game_window(): the Roblox player window (biggest visible window of RobloxPlayerBeta.exe).
- WindowGrabber: captures part of that window with PrintWindow(PW_RENDERFULLCONTENT), which
  works even when other windows cover the game, so tracking isn't lost when you open
  something on top of it. PrintWindow makes the game redraw for the copy and the game
  flickers white while it does, so it's only used while something covers the map
  (`is_covered`); otherwise a normal screen grab is used.
- attach_overlay(): makes the overlay *owned* by the game window instead of always-on-top.
  Windows keeps an owned window just above its owner, so the overlay sits on the game but
  anything you open on top of the game also covers the overlay, and it hides with the game.

Everything returns None / does nothing on other platforms or when the game isn't running.
"""
from __future__ import annotations

import ctypes
import os
import sys

import numpy as np

GAME_EXE = "robloxplayerbeta.exe"
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    _u = ctypes.windll.user32
    _g = ctypes.windll.gdi32
    _k = ctypes.windll.kernel32
    _ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u.EnumWindows.argtypes = [_ENUM, wintypes.LPARAM]
    _u.IsWindowVisible.argtypes = [wintypes.HWND]
    _u.IsWindow.argtypes = [wintypes.HWND]
    _u.IsIconic.argtypes = [wintypes.HWND]
    _u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u.GetDC.argtypes = [wintypes.HWND]
    _u.GetDC.restype = wintypes.HDC
    _u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
    _g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _g.CreateCompatibleDC.restype = wintypes.HDC
    _g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _g.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _g.SelectObject.restype = wintypes.HGDIOBJ
    _g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _g.DeleteDC.argtypes = [wintypes.HDC]
    _g.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                          ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.UINT]
    _k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k.OpenProcess.restype = wintypes.HANDLE
    _k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD)]
    _k.CloseHandle.argtypes = [wintypes.HANDLE]
    _k.GetCurrentProcessId.restype = wintypes.DWORD
    _u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _u.GetWindow.restype = wintypes.HWND
    _u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _dwm = ctypes.windll.dwmapi
    _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    class _BMI(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

PW_CLIENTONLY_FULLCONTENT = 0x1 | 0x2
SRCCOPY = 0x00CC0020
GWLP_HWNDPARENT = -8
HWND_NOTOPMOST = -2
HWND_TOPMOST = -1
SWP_NOSIZE_NOMOVE_NOACTIVATE = 0x0001 | 0x0002 | 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _exe_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = _k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not _k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value).lower()
    finally:
        _k.CloseHandle(handle)


def client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """The window's drawing area on screen, physical pixels: (x, y, w, h)."""
    if not IS_WINDOWS or not hwnd or not _u.IsWindow(hwnd):
        return None
    rc = wintypes.RECT()
    _u.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    _u.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right, rc.bottom


def find_game_window(exe: str = GAME_EXE) -> int | None:
    """Biggest visible top-level window belonging to the game's process."""
    if not IS_WINDOWS:
        return None
    found: list[tuple[int, int]] = []

    def visit(hwnd, _):
        if _u.IsWindowVisible(hwnd) and _exe_name(hwnd) == exe:
            r = client_rect(hwnd)
            if r and r[2] * r[3] > 0:
                found.append((r[2] * r[3], hwnd))
        return True

    _u.EnumWindows(_ENUM(visit), 0)
    return max(found)[1] if found else None


GW_HWNDPREV = 3
GWL_EXSTYLE_ = -20
WS_EX_TRANSPARENT_ = 0x20
DWMWA_CLOAKED = 14


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def is_covered(game_hwnd: int, rect: tuple[int, int, int, int], ignore_pid: int | None = None) -> bool:
    """Is any other app's window above the game and overlapping this screen rect?

    Ignored: our own windows (left out of captures anyway), hidden / minimised / cloaked
    windows, and click-through ones (WS_EX_TRANSPARENT: game and GPU overlays such as the
    NVIDIA one, which are see-through and sit over everything).
    """
    if not IS_WINDOWS or not game_hwnd:
        return False
    me = _k.GetCurrentProcessId() if ignore_pid is None else ignore_pid
    x, y, w, h = rect
    hwnd = _u.GetWindow(game_hwnd, GW_HWNDPREV)
    while hwnd:
        if (_u.IsWindowVisible(hwnd) and not _u.IsIconic(hwnd) and _pid(hwnd) != me
                and not _u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE_) & WS_EX_TRANSPARENT_):
            cloaked = wintypes.DWORD()
            _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if not cloaked.value:
                r = wintypes.RECT()
                _u.GetWindowRect(hwnd, ctypes.byref(r))
                if r.left < x + w and r.right > x and r.top < y + h and r.bottom > y:
                    return True
        hwnd = _u.GetWindow(hwnd, GW_HWNDPREV)
    return False


def is_minimised(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and _u.IsIconic(hwnd))


def attach_overlay(overlay_hwnd: int, game_hwnd: int | None) -> None:
    """Own the overlay by the game window (sits just above it), or go back to always-on-top."""
    if not IS_WINDOWS or not overlay_hwnd:
        return
    if game_hwnd:
        _u.SetWindowLongPtrW(overlay_hwnd, GWLP_HWNDPARENT, game_hwnd)
        _u.SetWindowPos(overlay_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)
    else:
        _u.SetWindowLongPtrW(overlay_hwnd, GWLP_HWNDPARENT, 0)
        _u.SetWindowPos(overlay_hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)


class WindowGrabber:
    """Capture a screen rectangle *from the game window's own content* (works when covered).

    grab(rect) takes the rect in physical screen pixels (like a screen grab) and returns an
    RGB view, or None if the window is gone, minimised or the rect isn't inside it.
    """

    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self._size: tuple[int, int] | None = None
        self._crop: tuple[int, int] | None = None
        self._dc = self._mem = self._bmp = self._crop_dc = self._crop_bmp = None

    def _ensure(self, w: int, h: int, cw: int, ch: int) -> None:
        if self._size == (w, h) and self._crop == (cw, ch):
            return
        self.close()
        self._dc = _u.GetDC(self.hwnd)
        self._mem = _g.CreateCompatibleDC(self._dc)
        self._bmp = _g.CreateCompatibleBitmap(self._dc, w, h)
        _g.SelectObject(self._mem, self._bmp)
        self._crop_dc = _g.CreateCompatibleDC(self._dc)
        self._crop_bmp = _g.CreateCompatibleBitmap(self._dc, cw, ch)
        _g.SelectObject(self._crop_dc, self._crop_bmp)
        self._size, self._crop = (w, h), (cw, ch)

    def covers(self, rect: tuple[int, int, int, int]) -> bool:
        """Is this screen rect inside the game window's drawing area?"""
        client = client_rect(self.hwnd)
        if client is None:
            return False
        cx, cy, w, h = client
        x, y, cw, ch = rect
        return x >= cx and y >= cy and x + cw <= cx + w and y + ch <= cy + h

    def grab(self, rect: tuple[int, int, int, int]) -> np.ndarray | None:
        if not IS_WINDOWS or is_minimised(self.hwnd):
            return None
        client = client_rect(self.hwnd)
        if client is None:
            return None
        cx, cy, w, h = client
        x, y, cw, ch = rect
        ox, oy = x - cx, y - cy                     # rect relative to the window's drawing area
        if ox < 0 or oy < 0 or ox + cw > w or oy + ch > h or cw <= 0 or ch <= 0:
            return None
        self._ensure(w, h, cw, ch)
        if not _u.PrintWindow(self.hwnd, self._mem, PW_CLIENTONLY_FULLCONTENT):
            return None
        _g.BitBlt(self._crop_dc, 0, 0, cw, ch, self._mem, ox, oy, SRCCOPY)
        out = np.empty((ch, cw, 4), np.uint8)
        bmi = _BMI(ctypes.sizeof(_BMI), cw, -ch, 1, 32, 0, 0, 0, 0, 0, 0)
        if not _g.GetDIBits(self._crop_dc, self._crop_bmp, 0, ch, out.ctypes.data, ctypes.byref(bmi), 0):
            return None
        sample = out[::16, ::16, :3]
        if int(sample.max()) == int(sample.min()):
            # PrintWindow now and then hands back a blank (all-white) frame instead of the game.
            # Treat it as "no new frame": feeding it to the tracker would lose the alignment.
            return None
        return out[..., 2::-1]                      # BGRA -> RGB (a view, no copy)

    def close(self) -> None:
        if self._bmp:
            _g.DeleteObject(self._bmp)
        if self._crop_bmp:
            _g.DeleteObject(self._crop_bmp)
        if self._mem:
            _g.DeleteDC(self._mem)
        if self._crop_dc:
            _g.DeleteDC(self._crop_dc)
        if self._dc:
            _u.ReleaseDC(self.hwnd, self._dc)
        self._dc = self._mem = self._bmp = self._crop_dc = self._crop_bmp = None
        self._size = self._crop = None
```

`src/vector365/overlay/ui/canvas.py`:

```python
"""The full-screen transparent overlay that draws over the in-game map (spec 3.1, 5.6).

It paints a `Scene` that the app rebuilds about 30 times a second. Layers, back to
front: sector lines and labels, untagged blip boxes, tags,
the vector tool, then line-up helpers and banners.

Everything is in *screen* (logical) coordinates: the window can be the whole screen
(line-up) or just the map area (normal use, much cheaper to repaint), and painting and
mouse positions are translated by the window's position.

Mouse input only arrives while the window isn't click-through (Ctrl held, or during
line-up). Signals:
  clicked(x, y, button)        a short Ctrl+click ("left" / "right") at logical x, y
  area_selected(x, y, w, h)    the map-area rectangle drawn during line-up
  projection_changed()         the line-up outline was dragged or zoomed
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from vector365.shared.world import World

from ..handoff import heading_distance
from ..projection import Projection

DRAG_THRESHOLD_PX = 4
# Windows only sends the mouse to pixels of a transparent window that have some alpha.
# While the overlay should take input, it's covered with this near-invisible layer.
CATCH_MOUSE = QColor(0, 0, 0, 1)
AREA_TINT = QColor(0, 0, 0, 60)   # line-up step 1: obvious that the overlay is waiting for a box

COLOURS = {
    "mine": QColor(90, 255, 140),
    "other": QColor(235, 235, 235),
    "unassumed": QColor(240, 215, 110),
    "offered_to_me": QColor(255, 90, 255),
    "offered_by_me": QColor(110, 220, 255),
    "uncertain": QColor(255, 165, 60),
    "remote": QColor(180, 180, 180),
    "offline": QColor(130, 130, 130),
}
SECTOR = QColor(120, 200, 255, 150)
SECTOR_MINE = QColor(120, 220, 255, 230)
SECTOR_STAFFED = QColor(120, 255, 170, 190)
TMA = QColor(120, 200, 255, 90)
OUTLINE = QColor(255, 255, 255, 220)
BLIP_BOX = QColor(255, 255, 255, 140)
PLACED = QColor(90, 255, 140)
NEXT_AIRPORT = QColor(255, 215, 90)


@dataclass
class DrawTag:
    x: float
    y: float
    label: str
    colour: str = "unassumed"
    flash: bool = False
    walloped: bool = False


@dataclass
class Scene:
    mode: str = "normal"                       # normal | area | align
    projection: Projection | None = None
    lost: bool = False
    show_sectors: bool = True
    my_fir: str | None = None
    fir_labels: dict[str, tuple[str, bool]] = field(default_factory=dict)
    placed: list[tuple[float, float, str]] = field(default_factory=list)   # line-up: clicked airports
    next_airport: str | None = None            # line-up: the airport the next click places
    tags: list[DrawTag] = field(default_factory=list)
    blips: list[tuple[float, float]] = field(default_factory=list)
    banner: str | None = None
    flash_on: bool = True


class OverlayCanvas(QWidget):
    clicked = pyqtSignal(float, float, str)
    area_selected = pyqtSignal(int, int, int, int)
    projection_changed = pyqtSignal()

    def __init__(self, world: World, parent=None):
        super().__init__(parent)
        self.world = world
        self.scene = Scene()
        self.align_projection: Projection | None = None
        self._press: QPointF | None = None
        self._press_button = ""
        self._drag_now: QPointF | None = None
        self._dragging = False
        self.interactive = False
        self._firs = {k: list(p.exterior.coords) for k, p in world.airspace.firs.items()}
        self._fir_anchor = {k: p.representative_point().coords[0] for k, p in world.airspace.firs.items()}
        self._tmas = {k: list(p.exterior.coords) for k, p in world.airspace.tmas.items()}
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(False)

    # --- drawing ----------------------------------------------------------------

    def set_scene(self, scene: Scene) -> None:
        self.scene = scene
        self.update()

    def set_interactive(self, on: bool) -> None:
        """Take the mouse (Ctrl held or line-up) or let it fall through to the game."""
        if on != self.interactive:
            self.interactive = on
            self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
            self.update()

    def _projection(self) -> Projection | None:
        if self.scene.mode == "align":
            return self.align_projection
        return self.scene.projection

    def paintEvent(self, event):  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.scene
        proj = self._projection()
        font = QFont("Segoe UI", 9)
        font.setBold(True)
        p.setFont(font)
        p.translate(-self.x(), -self.y())   # draw in screen coordinates

        if self.interactive:
            p.fillRect(QRectF(self.geometry()), AREA_TINT if s.mode == "area" else CATCH_MOUSE)
        if s.mode == "area" or (s.mode == "align" and proj is not None):
            self._paint_area_frame(p, proj)
        if proj is not None and s.mode == "align":
            self._paint_sectors(p, proj, labels=False, outline=True)
            self._paint_airports(p, proj)
        if s.mode == "align":
            self._paint_placed(p)
        elif proj is not None and not s.lost and s.mode == "normal":
            p.setClipRect(QRectF(*proj.area))
            if s.show_sectors:
                self._paint_sectors(p, proj, labels=True, outline=False)
            self._paint_blips(p)
            self._paint_tags(p)
            self._paint_vector(p, proj)
            p.setClipping(False)
        if s.mode == "area" and self._press is not None and self._drag_now is not None:
            p.setPen(QPen(OUTLINE, 2, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(self._press, self._drag_now).normalized())
        if s.banner:
            self._paint_banner(p, s.banner, proj)
        p.end()

    def _poly(self, proj: Projection, coords) -> QPolygonF:
        m = proj.logical_to_grid.inverse()
        return QPolygonF([QPointF(*m.apply(c)) for c in coords])

    def _paint_sectors(self, p: QPainter, proj: Projection, labels: bool, outline: bool) -> None:
        s = self.scene
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(TMA, 1, Qt.PenStyle.DashLine))
        for coords in self._tmas.values():
            p.drawPolygon(self._poly(proj, coords))
        for fir, coords in self._firs.items():
            staffed = s.fir_labels.get(fir, ("", False))[1]
            if outline:
                pen = QPen(OUTLINE, 1.5)
            elif fir == s.my_fir:
                pen = QPen(SECTOR_MINE, 3)
            else:
                pen = QPen(SECTOR_STAFFED if staffed else SECTOR, 1.5)
            p.setPen(pen)
            p.drawPolygon(self._poly(proj, coords))
        if labels:
            for fir, (text, staffed) in s.fir_labels.items():
                if fir not in self._fir_anchor:
                    continue
                x, y = proj.to_screen(self._fir_anchor[fir])
                p.setPen(SECTOR_STAFFED if staffed else SECTOR)
                p.drawText(QPointF(x - 40, y), text)

    def _paint_airports(self, p: QPainter, proj: Projection) -> None:
        for icao, a in self.world.airports.items():
            x, y = proj.to_screen((a.x, a.y))
            p.setPen(QPen(OUTLINE, 2))
            p.drawEllipse(QPointF(x, y), 4, 4)
            p.drawText(QPointF(x + 6, y - 6), icao)
            if icao == self.scene.next_airport:
                p.setPen(QPen(NEXT_AIRPORT, 2))
                p.drawEllipse(QPointF(x, y), 10, 10)

    def _paint_placed(self, p: QPainter) -> None:
        """Where the user clicked each airport on the in-game map."""
        p.setPen(QPen(PLACED, 2))
        for x, y, icao in self.scene.placed:
            p.drawLine(QPointF(x - 8, y), QPointF(x + 8, y))
            p.drawLine(QPointF(x, y - 8), QPointF(x, y + 8))
            p.drawText(QPointF(x + 8, y + 16), icao)

    def _paint_blips(self, p: QPainter) -> None:
        p.setPen(QPen(BLIP_BOX, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x, y in self.scene.blips:
            p.drawRect(QRectF(x - 7, y - 7, 14, 14))

    def _paint_tags(self, p: QPainter) -> None:
        s = self.scene
        for t in s.tags:
            colour = COLOURS.get(t.colour, COLOURS["other"])
            if (t.flash or t.walloped) and not s.flash_on:
                continue
            p.setPen(QPen(colour, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(t.x - 8, t.y - 8, 16, 16))
            if t.walloped:
                p.setPen(QPen(QColor(255, 230, 0), 2))
                p.drawEllipse(QPointF(t.x, t.y), 13, 13)
            p.setPen(QPen(colour, 1))
            p.drawLine(QPointF(t.x + 8, t.y - 8), QPointF(t.x + 16, t.y - 16))
            p.drawText(QPointF(t.x + 18, t.y - 18), t.label)

    def _paint_vector(self, p: QPainter, proj: Projection) -> None:
        if not (self._dragging and self.scene.mode == "normal" and self._press_button == "left"):
            return
        a, b = self._press, self._drag_now
        p.setPen(QPen(QColor(255, 255, 255), 1.5))
        p.drawLine(a, b)
        hdg, dist = heading_distance(proj.to_grid((a.x(), a.y())), proj.to_grid((b.x(), b.y())))
        p.drawText(QPointF(b.x() + 10, b.y() + 4), f"{hdg}°  {dist:.1f} nm")

    def _paint_area_frame(self, p: QPainter, proj: Projection | None) -> None:
        if proj is None:
            return
        p.setPen(QPen(QColor(255, 255, 255, 160), 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(*proj.area))

    def _paint_banner(self, p: QPainter, text: str, proj: Projection | None) -> None:
        if proj is not None:
            x, y, w, _ = proj.area
        else:
            x, y, w = self.x(), self.y() + 60, self.width()
        rect = QRectF(x + w / 2 - 260, y + 20, 520, 34)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 24, 210))
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(QColor(255, 255, 255))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    # --- mouse ------------------------------------------------------------------

    def mousePressEvent(self, e):  # noqa: N802
        self._press = e.globalPosition()
        self._drag_now = e.globalPosition()
        self._press_button = "right" if e.button() == Qt.MouseButton.RightButton else "left"
        self._dragging = False

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._press is None:
            return
        prev = self._drag_now
        self._drag_now = e.globalPosition()
        if not self._dragging:
            moved = self._drag_now - self._press
            self._dragging = abs(moved.x()) + abs(moved.y()) > DRAG_THRESHOLD_PX
        if self._dragging and self.scene.mode == "align" and self.align_projection is not None:
            d = self._drag_now - prev
            self.align_projection = self.align_projection.panned(d.x(), d.y())
            self.projection_changed.emit()
        self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._press is None:
            return
        start, end = self._press, e.globalPosition()
        was_drag, button = self._dragging, self._press_button
        self._press = self._drag_now = None
        self._dragging = False
        if self.scene.mode == "area" and was_drag:
            r = QRectF(start, end).normalized()
            if r.width() > 50 and r.height() > 50:
                self.area_selected.emit(int(r.x()), int(r.y()), int(r.width()), int(r.height()))
        elif not was_drag:
            self.clicked.emit(end.x(), end.y(), button)
        self.update()

    def wheelEvent(self, e):  # noqa: N802
        if self.scene.mode != "align" or self.align_projection is None:
            return
        steps = e.angleDelta().y() / 120
        factor = 1.1 ** steps
        pos = e.globalPosition()
        self.align_projection = self.align_projection.zoomed(factor, (pos.x(), pos.y()))
        self.projection_changed.emit()
        self.update()
```

`src/vector365/overlay/ui/panels.py`:

```python
"""The overlay's small windows: top bar, connect box, ATC list, wallops, flight plan
(spec 3.1, 4.2, 6.3, 7.4, 9, 10). They only read `ClientState` and report what the
user chose through signals or callbacks; the app sends the relay messages.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vector365.shared.stations import Kind, Pos, parse_callsign
from vector365.shared.world import World

from ..menu import MenuItem
from ..model import FILTERS, ClientState

STYLE = """
QWidget { background: #1e1f22; color: #e8e8e8; font-family: 'Segoe UI'; font-size: 9pt; }
QPushButton { background: #2b2d31; border: 1px solid #3a3c42; padding: 3px 9px; border-radius: 3px; }
QPushButton:hover { background: #35373c; }
QPushButton:checked { background: #3d5a80; }
QLineEdit, QComboBox { background: #2b2d31; border: 1px solid #3a3c42; padding: 3px; }
QTableWidget { gridline-color: #2b2d31; }
QHeaderView::section { background: #2b2d31; border: none; padding: 3px; }
QMenu { background: #1e1f22; border: 1px solid #3a3c42; }
QMenu::item:selected { background: #3d5a80; }
"""


def station_options(world: World) -> list[str]:
    """Autocomplete list for the connect box: every airport x position, plus OBS/SUP examples."""
    out = []
    for icao in sorted(world.airports):
        fir = world.airport_fir.get(icao)
        for pos in Pos:
            if pos in (Pos.DEP, Pos.APP, Pos.CTR) and fir != icao and not world.frequency(f"{icao}_{pos.name}"):
                continue
            out.append(f"{icao}_{pos.name}")
    return out


def default_frequency(world: World, callsign: str) -> str:
    try:
        cs = parse_callsign(callsign)
    except ValueError:
        return ""
    if cs.kind is not Kind.STATION:
        return ""
    return world.frequency(cs.raw) or ""


class TopBar(QWidget):
    """Slim always-clickable bar: status, station, notices and buttons."""
    connect_clicked = pyqtSignal()
    atc_clicked = pyqtSignal()
    wallops_clicked = pyqtSignal()
    lineup_clicked = pyqtSignal()
    recentre_clicked = pyqtSignal()
    sectors_toggled = pyqtSignal(bool)
    lock_clicked = pyqtSignal()
    cancel_clicked = pyqtSignal()
    airport_chosen = pyqtSignal(str)
    quit_clicked = pyqtSignal()

    def __init__(self, world: World, parent: QWidget | None = None):
        # Owned by the overlay canvas (parent), so Windows always keeps it above the overlay.
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setStyleSheet(STYLE)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        title = QLabel("vector365")
        title.setStyleSheet("font-weight: bold; color: #7fc8ff;")
        self.status = QLabel("Offline")
        self.station = QLabel("")
        self.station.setStyleSheet("font-weight: bold;")
        self.notice = QLabel("")
        self.notice.setStyleSheet("color: #ffd27f;")
        self.connect_btn = QPushButton("Connect")
        self.atc_btn = QPushButton("ATC")
        self.wallops_btn = QPushButton("Wallops")
        self.sectors_btn = QPushButton("Sectors")
        self.sectors_btn.setCheckable(True)
        self.sectors_btn.setChecked(True)
        self.lineup_btn = QPushButton("Line up")
        self.recentre_btn = QPushButton("Re-centre")
        self.airport_box = QComboBox()
        self.airport_box.addItems(sorted(world.airports))
        self.lock_btn = QPushButton("Lock")
        self.lock_btn.setStyleSheet("background: #2f6b3d;")
        self.cancel_btn = QPushButton("Cancel")
        quit_btn = QPushButton("✕")
        for w in (title, self.status, self.station, self.notice):
            row.addWidget(w)
        row.addStretch(1)
        for w in (self.airport_box, self.lock_btn, self.cancel_btn, self.connect_btn, self.atc_btn,
                  self.wallops_btn, self.sectors_btn, self.lineup_btn, self.recentre_btn, quit_btn):
            row.addWidget(w)
        self.connect_btn.clicked.connect(self.connect_clicked)
        self.atc_btn.clicked.connect(self.atc_clicked)
        self.wallops_btn.clicked.connect(self.wallops_clicked)
        self.lineup_btn.clicked.connect(self.lineup_clicked)
        self.recentre_btn.clicked.connect(self.recentre_clicked)
        self.sectors_btn.toggled.connect(self.sectors_toggled)
        self.lock_btn.clicked.connect(self.lock_clicked)
        self.cancel_btn.clicked.connect(self.cancel_clicked)
        self.airport_box.textActivated.connect(self.airport_chosen)
        quit_btn.clicked.connect(self.quit_clicked)
        self.set_lineup_mode(None)
        self.set_supervisor(False)
        self._drag: QPoint | None = None

    def set_lineup_mode(self, mode: str | None) -> None:
        aligning = mode == "align"
        self.lock_btn.setVisible(aligning)
        self.airport_box.setVisible(aligning)
        self.cancel_btn.setVisible(mode is not None)
        for w in (self.connect_btn, self.atc_btn, self.lineup_btn, self.recentre_btn, self.sectors_btn):
            w.setVisible(mode is None)

    def set_supervisor(self, sup: bool) -> None:
        self.wallops_btn.setVisible(sup and not self.lock_btn.isVisible())

    def set_wallop_count(self, n: int, unseen: int) -> None:
        self.wallops_btn.setText(f"Wallops ({n})" + (" ●" if unseen else ""))
        self.wallops_btn.setStyleSheet("background: #7a2e2e;" if unseen else "")

    # drag the bar around by its empty space
    def mousePressEvent(self, e):  # noqa: N802
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):  # noqa: N802
        self._drag = None


class ConnectDialog(QDialog):
    """IVAO-style connect box: callsign (autocomplete), frequency, hide supervisor status."""

    def __init__(self, world: World, role: str, callsign: str = "", frequency: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("vector365 — Connect")
        self.setStyleSheet(STYLE)
        self.world = world
        form = QFormLayout(self)
        self.callsign = QLineEdit(callsign)
        self.callsign.setPlaceholderText("e.g. IRFD_TWR, NAME_OBS" + (", NAME_SUP" if role == "supervisor" else ""))
        completer = QCompleter(station_options(world), self)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.callsign.setCompleter(completer)
        self.frequency = QLineEdit(frequency or default_frequency(world, callsign))
        self.hidden = QCheckBox("Hide supervisor status")
        self.hidden.setVisible(role == "supervisor")
        form.addRow("Callsign", self.callsign)
        form.addRow("Frequency", self.frequency)
        form.addRow("", self.hidden)
        buttons = QDialogButtonBox()
        connect = buttons.addButton("Connect", QDialogButtonBox.ButtonRole.AcceptRole)
        connect.setDefault(True)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.callsign.textEdited.connect(self._callsign_changed)
        self.callsign.textChanged.connect(lambda _: self._callsign_changed(self.callsign.text(), autocomplete=True))
        self._freq_touched = bool(frequency)
        self.frequency.textEdited.connect(lambda _: setattr(self, "_freq_touched", True))

    def _callsign_changed(self, text: str, autocomplete: bool = False) -> None:
        upper = text.upper()
        if upper != text and not autocomplete:
            pos = self.callsign.cursorPosition()
            self.callsign.setText(upper)
            self.callsign.setCursorPosition(pos)
        if not self._freq_touched:
            self.frequency.setText(default_frequency(self.world, upper))

    def message(self) -> dict:
        return {"type": "connect", "callsign": self.callsign.text().strip().upper(),
                "frequency": self.frequency.text().strip(), "hidden": self.hidden.isChecked()}


class AtcListWindow(QWidget):
    """Callsign · Frequency · Name with filters, top-down (spec 7.4)."""

    def __init__(self, state: ClientState, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.Tool)
        self.state = state
        self.setWindowTitle("ATC")
        self.setStyleSheet(STYLE)
        self.resize(340, 300)
        col = QVBoxLayout(self)
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Callsign", "Frequency", "Name"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        col.addWidget(self.filter)
        col.addWidget(self.table)
        self.filter.currentTextChanged.connect(lambda _: self.refresh())

    def refresh(self) -> None:
        rows = self.state.atc_rows(self.filter.currentText())
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, text in enumerate((r.callsign, r.frequency, r.name)):
                item = QTableWidgetItem(text)
                if r.mine:
                    item.setBackground(QColor(61, 90, 128))
                    f = QFont()
                    f.setBold(True)
                    item.setFont(f)
                self.table.setItem(i, j, item)


class WallopWindow(QWidget):
    """Supervisor wallop list with Acknowledge / Resolve (spec 10)."""
    ack = pyqtSignal(str)
    resolve = pyqtSignal(str)

    def __init__(self, state: ClientState, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.Tool)
        self.state = state
        self.setWindowTitle("Wallops")
        self.setStyleSheet(STYLE)
        self.resize(720, 260)
        col = QVBoxLayout(self)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Time", "Callsign", "Station", "Sector", "Reason", "Reported by",
                                              "Pilot (Discord / Roblox)", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        buttons = QHBoxLayout()
        ack_btn, resolve_btn = QPushButton("Acknowledge"), QPushButton("Resolve")
        buttons.addStretch(1)
        buttons.addWidget(ack_btn)
        buttons.addWidget(resolve_btn)
        col.addWidget(self.table)
        col.addLayout(buttons)
        ack_btn.clicked.connect(lambda: self._emit(self.ack))
        resolve_btn.clicked.connect(lambda: self._emit(self.resolve))
        self._ids: list[str] = []

    def _emit(self, signal) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._ids):
            signal.emit(self._ids[row])

    def refresh(self) -> None:
        wallops = sorted(self.state.wallops.values(), key=lambda w: w.get("created_at", 0), reverse=True)
        self._ids = [w["id"] for w in wallops]
        self.table.setRowCount(len(wallops))
        for i, w in enumerate(wallops):
            pilot = " / ".join(filter(None, [w.get("pilot_name") or w.get("pilot_username"),
                                             w.get("pilot_roblox")])) or "—"
            reporter = f"{w.get('reporter_name', '')} (@{w.get('reporter_username', '')})"
            values = [time.strftime("%H:%M", time.localtime(w.get("created_at", 0))), w["callsign"],
                      w.get("station", ""), w.get("fir") or "—", w.get("reason", ""), reporter, pilot,
                      w["status"] + (f" by {w['handled_by']}" if w.get("handled_by") else "")]
            for j, text in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(text)))
        self.table.resizeColumnsToContents()


PLAN_FIELDS = [("callsign", "Callsign"), ("aircraft_type", "Aircraft"), ("departing", "Departing"),
               ("arriving", "Arriving"), ("flight_level", "FL"), ("flight_rules", "Rules"), ("stand", "Stand"),
               ("route", "Route"), ("pilot_name", "Pilot (Discord)"), ("pilot_username", "Discord user"),
               ("roblox", "Roblox")]


def plan_text(plan: dict | None, callsign: str) -> list[tuple[str, str]]:
    if not plan:
        return [("", f"No flight plan filed for {callsign}.")]
    return [(label, str(plan[key])) for key, label in PLAN_FIELDS if plan.get(key)]


class FlightPlanDialog(QDialog):
    def __init__(self, plan: dict | None, callsign: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Flight plan — {callsign}")
        self.setStyleSheet(STYLE)
        form = QFormLayout(self)
        for label, value in plan_text(plan, callsign):
            v = QLabel(value)
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, v)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        form.addRow(close)


def to_qmenu(items: list[MenuItem], on_action, parent=None) -> QMenu:
    """MenuItem tree -> QMenu. on_action(action, arg) is called when one is chosen."""
    menu = QMenu(parent)
    menu.setStyleSheet(STYLE)
    _fill(menu, items, on_action)
    return menu


def _fill(menu: QMenu, items: list[MenuItem], on_action) -> None:
    for item in items:
        if item.children:
            sub = menu.addMenu(item.label)
            _fill(sub, item.children, on_action)
            if any(c.default for c in item.children):
                menu.setActiveAction(sub.menuAction())
            continue
        act = QAction(item.label, menu)
        act.triggered.connect(lambda _=False, a=item.action, g=item.arg: on_action(a, g))
        if item.default:
            f = act.font()
            f.setBold(True)
            act.setFont(f)
        menu.addAction(act)
        if item.default:
            menu.setActiveAction(act)
```

`src/vector365/overlay/capture.py`:

```python
"""Background capture loop: grab the map area, run the vision engine (spec 5.3-5.5).

Two threads, so grabbing the next frame overlaps with tracking the current one:
  grab thread     captures the map area: a normal screen grab, or, while another window
                  covers the map, a copy straight from the game window (so windows opened
                  on top don't get in the way; it makes the game flicker, hence only then)
  process thread  runs the vision engine on the newest frame, up to 30 times a second
The grab thread stays at most one frame ahead. The UI reads `latest` (the newest
EngineResult) and calls lock_view / unlock / recentre / confirm, serialised with the
engine by one lock. If capture fails, `error` explains why.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

from vector365.shared.grid import Similarity

from . import gamewin
from .vision.engine import EngineResult, VisionEngine

Rect = tuple[int, int, int, int]   # x, y, w, h in physical screen pixels
Grabber = Callable[[Rect], "np.ndarray | None"]   # None: nothing to see right now (game minimised)

CAPTURE_ERROR = "Can't capture the screen. Run PTFS in windowed or borderless mode."
GAME_RECHECK_S = 2.0
COVER_RECHECK_S = 0.25


def mss_grabber() -> Grabber:
    import mss
    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()

    def grab(rect: Rect) -> np.ndarray:
        x, y, w, h = rect
        shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
        return np.asarray(shot)[..., 2::-1]   # BGRA -> RGB
    return grab


def game_grabber(find_game: Callable[[], int | None] = gamewin.find_game_window,
                 screen_factory: Callable[[], Grabber] = mss_grabber,
                 is_covered: Callable[[int, Rect], bool] = gamewin.is_covered) -> Grabber:
    """Screen grab normally; straight from the game window only while something covers the map."""
    screen = screen_factory()
    state = {"hwnd": None, "grabber": None, "checked": -1e9, "covered": False, "cover_checked": -1e9}

    def grab(rect: Rect) -> np.ndarray | None:
        now = time.monotonic()
        if now - state["checked"] > GAME_RECHECK_S:
            state["checked"] = now
            hwnd = find_game()
            if hwnd != state["hwnd"]:
                if state["grabber"] is not None:
                    state["grabber"].close()
                state["hwnd"] = hwnd
                state["grabber"] = gamewin.WindowGrabber(hwnd) if hwnd else None
        g = state["grabber"]
        if g is not None:
            if gamewin.is_minimised(g.hwnd):
                return None
            if now - state["cover_checked"] > COVER_RECHECK_S:
                state["cover_checked"] = now
                state["covered"] = is_covered(g.hwnd, rect)
            if not state["covered"]:
                return screen(rect)   # nothing in the way: don't touch the game (no flicker)
            img = g.grab(rect)
            if img is not None:
                return img
            if g.covers(rect):
                return None   # a blank frame from the game: skip it rather than grab the screen
        return screen(rect)
    return grab


class CaptureWorker:
    def __init__(self, engine: VisionEngine, fps: float = 30.0, grabber_factory: Callable[[], Grabber] = game_grabber):
        self.engine = engine
        self.period = 1.0 / fps
        self._factory = grabber_factory
        self._lock = threading.Lock()
        self._cond = threading.Condition()
        self._slot: tuple[Rect, np.ndarray | None, str | None] | None = None
        self._rect: Rect | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.latest: EngineResult | None = None
        self.error: str | None = None
        self.frame_ms = 0.0

    # --- UI thread ---------------------------------------------------------------

    def start(self) -> None:
        self._threads = [threading.Thread(target=self._grab_loop, name="capture-grab", daemon=True),
                         threading.Thread(target=self._process_loop, name="capture-process", daemon=True)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            t.join(3)

    def set_area(self, rect: Rect | None) -> None:
        with self._lock:
            if rect != self._rect:
                self._rect = rect
                self.engine.recentre()   # new size: forget the previous frame and tracks
                self.latest = None

    def lock_view(self, capture_to_grid: Similarity) -> None:
        with self._lock:
            self.engine.view.lock(capture_to_grid)
            self.engine.recentre()

    def unlock(self) -> None:
        with self._lock:
            self.engine.view.unlock()
            self.latest = None

    def recentre(self) -> None:
        with self._lock:
            self.engine.recentre()

    def confirm(self, local_id: str) -> None:
        with self._lock:
            self.engine.tracker.confirm(local_id)

    @property
    def view(self):
        return self.engine.view

    # --- capture threads ---------------------------------------------------------

    def _grab_loop(self) -> None:
        grab: Grabber | None = None
        while not self._stop.is_set():
            started = time.perf_counter()
            rect = self._rect
            if rect is None:
                self._stop.wait(0.05)
                continue
            try:
                if grab is None:
                    grab = self._factory()
                img, err = grab(rect), None
            except Exception:   # noqa: BLE001 - any capture failure means "can't see the game"
                img, err, grab = None, CAPTURE_ERROR, None
            with self._cond:
                while self._slot is not None and not self._stop.is_set():   # stay one frame ahead at most
                    self._cond.wait(0.1)
                self._slot = (rect, img, err)
                self._cond.notify_all()
            self._stop.wait(max(0.0, self.period - (time.perf_counter() - started)))

    def _process_loop(self) -> None:
        while not self._stop.is_set():
            with self._cond:
                while self._slot is None and not self._stop.is_set():
                    self._cond.wait(0.1)
                slot, self._slot = self._slot, None
                self._cond.notify_all()
            if slot is None:
                continue
            rect, img, err = slot
            self.error = err
            if img is None:
                continue
            started = time.perf_counter()
            with self._lock:
                if rect == self._rect:
                    self.latest = self.engine.process(img)
            self.frame_ms = (time.perf_counter() - started) * 1000
```

`src/vector365/overlay/app.py`:

```python
"""The overlay app: wires login, relay client, capture loop, model and windows together.

Timers on the Qt thread:
  30 ms   Ctrl key -> click-through on/off
  16 ms   rebuild the Scene and repaint
  50 ms   drain relay events into ClientState
  1 s     send sightings (only while lined up and not lost)
  500 ms  handoff watcher + flashing
  2 s     find the game window and sit just above it (not above everything)
"""
from __future__ import annotations

import math

from PyQt6.QtCore import QObject, QPoint, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QDialog, QInputDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from vector365.shared.stations import Kind, Pos, parse_callsign
from vector365.shared.world import World

from . import gamewin
from .capture import CaptureWorker
from .client import RelayClient
from .handoff import HandoffWatcher
from .login import LoginListener
from .menu import build_menu, handoff_prompt
from .model import ClientState
from .projection import Projection
from .settings import Lineup, Settings
from .ui import win32
from .ui.canvas import DrawTag, OverlayCanvas, Scene
from .ui.panels import (
    STYLE,
    AtcListWindow,
    ConnectDialog,
    FlightPlanDialog,
    TopBar,
    WallopWindow,
    to_qmenu,
)
from .vision.engine import VisionEngine
from .vision.view import ViewModel

HIT_RADIUS_PX = 14
NOTICE_MS = 6000
FREE_LINEUP = "free"   # line-up key for observers / supervisors without a station


def protect(widget: QWidget) -> None:
    """Keep a window out of our own screen captures."""
    win32.exclude_from_capture(int(widget.winId()))


class LoginDialog(QDialog):
    """Waits for the Discord login to come back through the local listener."""

    def __init__(self, relay_url: str):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("vector365 — Log in")
        self.setStyleSheet(STYLE)
        self.relay_url = relay_url
        self.listener = LoginListener()
        self.token: str | None = None
        col = QVBoxLayout(self)
        col.addWidget(QLabel("Log in with Discord in your browser to use vector365.\n"
                             "This window closes by itself when you're done."))
        again = QPushButton("Open the browser again")
        again.clicked.connect(lambda: self.listener.open_browser(self.relay_url))
        col.addWidget(again)
        self._timer = QTimer(self, interval=200, timeout=self._poll)
        self._timer.start()
        self.listener.open_browser(relay_url)

    def _poll(self) -> None:
        if self.listener.done:
            self.token = self.listener.token
            self.accept()

    def done(self, result: int) -> None:  # noqa: A003 - QDialog API
        self._timer.stop()
        self.listener.close()
        super().done(result)


class OverlayApp(QObject):
    def __init__(self, qapp: QApplication, settings: Settings, world: World, token: str,
                 relogin=None, grabber_factory=None):
        super().__init__()
        self.qapp = qapp
        self.settings = settings
        self.world = world
        self.token = token
        self.relogin = relogin   # callable returning a fresh token (or None to quit)
        self.state = ClientState(world)
        self.watcher = HandoffWatcher(world.airspace, settings.handoff_nm)
        engine = VisionEngine(ViewModel())
        self.worker = CaptureWorker(engine, **({"grabber_factory": grabber_factory} if grabber_factory else {}))
        self.client: RelayClient | None = None
        self.relay_status = "connecting"
        self.mode = "normal"            # normal | area | align
        self.show_sectors = True
        self.flash_on = True
        self.area: tuple[int, int, int, int] | None = None
        self._notice_until = 0
        self._last_wallop_seen = 0
        self._menu = None
        self.placed: dict[str, tuple[float, float]] = {}   # line-up: airport -> clicked logical point
        self._painted = None
        self._ui_version = 0
        self.game_hwnd: int | None = None
        self.find_game = gamewin.find_game_window
        self.auto_connect_dialog = True   # open the connect box when the relay says hello

        screen = qapp.primaryScreen()
        self.dpr = screen.devicePixelRatio()
        self.canvas = OverlayCanvas(world)
        self.canvas.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                                   | Qt.WindowType.Tool)
        self.canvas.setGeometry(screen.geometry())
        # The bar and panels are owned by the canvas: Windows keeps owned windows above their
        # owner, so the full-screen overlay can never cover them (and swallow their clicks).
        self.topbar = TopBar(world, self.canvas)
        self.atc = AtcListWindow(self.state, self.canvas)
        self.wallops = WallopWindow(self.state, self.canvas)

        self.canvas.clicked.connect(self.on_click)
        self.canvas.area_selected.connect(self.on_area_selected)
        tb = self.topbar
        tb.connect_clicked.connect(self.on_connect_clicked)
        tb.atc_clicked.connect(lambda: self._toggle(self.atc))
        tb.wallops_clicked.connect(self.on_wallops_clicked)
        tb.lineup_clicked.connect(self.start_lineup)
        tb.recentre_clicked.connect(self.recentre)
        tb.sectors_toggled.connect(self._set_sectors)
        tb.lock_clicked.connect(self.lock_lineup)
        tb.cancel_clicked.connect(self.cancel_lineup)
        tb.airport_chosen.connect(self.choose_airport)
        tb.quit_clicked.connect(self.quit)
        self.wallops.ack.connect(lambda wid: self.send({"type": "wallop.ack", "wallop_id": wid}))
        self.wallops.resolve.connect(lambda wid: self.send({"type": "wallop.resolve", "wallop_id": wid}))

        self._timers = []
        for ms, fn in ((30, self._poll_ctrl), (16, self._repaint), (50, self._drain), (1000, self._send_sightings),
                       (500, self._slow_tick), (2000, self._follow_game)):
            t = QTimer(self, interval=ms, timeout=fn)
            self._timers.append(t)

    # --- lifecycle ---------------------------------------------------------------

    def start(self) -> None:
        self.canvas.show()
        hwnd = int(self.canvas.winId())
        win32.make_overlay(hwnd)
        win32.exclude_from_capture(hwnd)
        win32.click_through(hwnd, True)
        self.topbar.show()
        geo = self.qapp.primaryScreen().geometry()
        self.topbar.adjustSize()
        self.topbar.move(geo.x() + (geo.width() - self.topbar.width()) // 2, geo.y())
        for w in (self.topbar, self.atc, self.wallops):
            protect(w)
        self.apply_lineup(self.settings.lineups.get(self.lineup_key) or self.settings.lineups.get(FREE_LINEUP))
        self._follow_game()
        self.worker.start()
        self._start_client()
        for t in self._timers:
            t.start()

    def _follow_game(self) -> None:
        """Sit just above the game window (owned by it) so other apps opened on top of the
        game also cover the overlay. Without the game, stay on top of everything."""
        hwnd = self.find_game()
        if hwnd != self.game_hwnd:
            self.game_hwnd = hwnd
            gamewin.attach_overlay(int(self.canvas.winId()), hwnd)

    def _start_client(self) -> None:
        self.client = RelayClient(self.settings.relay_url, self.token)
        self.client.start()

    def quit(self) -> None:
        for t in self._timers:
            t.stop()
        if self.client:
            if self.state.connected:
                self.client.send({"type": "disconnect"})
            self.client.stop()
        self.worker.stop()
        self.settings.save()
        self.qapp.quit()

    def send(self, msg: dict) -> None:
        if self.client is not None:
            self.client.send(msg)

    def notice(self, text: str) -> None:
        self.topbar.notice.setText(text)
        self._notice_until = NOTICE_MS // 500
        self.topbar.adjustSize()

    # --- relay events ------------------------------------------------------------

    def _drain(self) -> None:
        if self.client is None:
            return
        changed = False
        while not self.client.events.empty():
            msg = self.client.events.get_nowait()
            changed = True
            if msg["type"] == "_status":
                self._on_status(msg["state"])
                continue
            was_connected = self.state.connected
            self.state.apply(msg)
            if (msg["type"] == "hello" and self.auto_connect_dialog and not self.state.connected
                    and not self.client.resume_msg):
                QTimer.singleShot(0, self.on_connect_clicked)
            elif msg["type"] == "snapshot" and not was_connected:
                self._on_connected()
            elif msg["type"] == "kicked":
                self._on_left_station()
        if self.state.notices:
            self.notice(self.state.notices[-1])
            self.state.notices.clear()
        if changed:
            self.touch()
            self._refresh_panels()

    def _on_status(self, status: str) -> None:
        self.relay_status = status
        text = {"connecting": "Connecting…", "online": "Online", "offline": "Disconnected, reconnecting…",
                "auth_failed": "Login expired", "stopped": "Offline"}.get(status, status)
        self.topbar.status.setText(text)
        if status == "auth_failed":
            self.settings.token = ""
            self.settings.save()
            token = self.relogin() if self.relogin else None
            if not token:
                self.quit()
                return
            self.token = token
            self.settings.token = token
            self.settings.save()
            self._start_client()

    def _on_connected(self) -> None:
        cs = self.state.callsign
        self.topbar.station.setText(cs or "")
        self.topbar.connect_btn.setText("Disconnect")
        self.topbar.set_supervisor(self.state.is_supervisor)
        pos = self._my_pos()
        self._set_sectors(pos is None or pos in (Pos.DEP, Pos.APP, Pos.CTR))
        self.topbar.sectors_btn.setChecked(self.show_sectors)
        lineup = self.settings.lineups.get(self.lineup_key)
        if lineup is not None:
            self.apply_lineup(lineup)
        elif self.area is None:
            self.notice("Press Line up to align vector365 with the in-game map.")
        self.watcher.reset()

    def _on_left_station(self) -> None:
        self.state.disconnected()
        self.topbar.station.setText("")
        self.topbar.connect_btn.setText("Connect")
        self.topbar.set_supervisor(False)
        self.watcher.reset()

    def _refresh_panels(self) -> None:
        if self.atc.isVisible():
            self.atc.refresh()
        if self.state.is_supervisor:
            self.topbar.set_wallop_count(len(self.state.wallops), self.state.new_wallops)
            if self.wallops.isVisible():
                self.wallops.refresh()

    # --- top bar actions ---------------------------------------------------------

    def on_connect_clicked(self) -> None:
        if self.state.connected:
            self.send({"type": "disconnect"})
            self._on_left_station()
            return
        role = self.state.role or "observer"
        dlg = ConnectDialog(self.world, role, self.settings.last_callsign, self.settings.last_frequency,
                            parent=self.canvas)
        protect(dlg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            msg = dlg.message()
            self.settings.last_callsign, self.settings.last_frequency = msg["callsign"], msg["frequency"]
            self.settings.save()
            self.send(msg)

    def on_wallops_clicked(self) -> None:
        self.state.new_wallops = 0
        self.topbar.set_wallop_count(len(self.state.wallops), 0)
        self.wallops.refresh()
        self._toggle(self.wallops)

    def _toggle(self, w: QWidget) -> None:
        if w.isVisible():
            w.hide()
        else:
            if hasattr(w, "refresh"):
                w.refresh()
            w.show()
            protect(w)

    def _set_sectors(self, on: bool) -> None:
        self.show_sectors = on

    # --- line-up (spec 5.2) ------------------------------------------------------

    @property
    def lineup_key(self) -> str:
        return self.state.station or (self.settings.last_callsign if self._is_station(self.settings.last_callsign)
                                      and not self.state.connected else FREE_LINEUP)

    @staticmethod
    def _is_station(cs: str) -> bool:
        try:
            return parse_callsign(cs).kind is Kind.STATION
        except ValueError:
            return False

    def _my_pos(self) -> Pos | None:
        st = self.state.station
        return parse_callsign(st).pos if st else None

    def _home_airport(self) -> str:
        cs = self.state.station or self.settings.last_callsign
        if self._is_station(cs) and parse_callsign(cs).icao in self.world.airports:
            return parse_callsign(cs).icao
        return self.topbar.airport_box.currentText() or "IRFD"

    def _physical(self, area) -> tuple[int, int, int, int]:
        return tuple(int(round(v * self.dpr)) for v in area)

    def apply_lineup(self, lineup: Lineup | None) -> None:
        if lineup is None:
            return
        self.area = tuple(lineup.area)
        self.worker.set_area(self._physical(self.area))
        self.worker.lock_view(lineup.screen_to_grid)

    def start_lineup(self) -> None:
        self.mode = "area"
        self.worker.unlock()
        self.topbar.set_lineup_mode("area")
        self.notice("Drag a box over the in-game map (leave out the game's buttons).")

    def on_area_selected(self, x: int, y: int, w: int, h: int) -> None:
        if self.mode != "area":
            return
        area = (x, y, w, h)
        saved = self.settings.lineups.get(self.lineup_key)
        if saved is not None and tuple(saved.area) == area:
            self.canvas.align_projection = Projection(saved.screen_to_grid, area, self.dpr)
        else:
            self.canvas.align_projection = self._centred(area, self._home_airport(), 14.0)
        self.placed = {}
        self.mode = "align"
        self.topbar.set_lineup_mode("align")
        self.topbar.airport_box.setCurrentText(self._airport_order()[0])
        self._prompt_next_airport()

    def _centred(self, area, icao: str, span_nm: float) -> Projection:
        a = self.world.airports.get(icao) or next(iter(self.world.airports.values()))
        return Projection.centred(area, self.dpr, (a.x, a.y), span_nm)

    def _airport_order(self) -> list[str]:
        """Airports to click, best first: my own, then my FIR's farthest first (far-apart clicks
        pin the scale down; close ones magnify every pixel of click error), then the nearest others."""
        home = self._home_airport()
        fir = self.world.airport_fir.get(home)
        h = self.world.airports[home]
        def key(icao: str):
            a = self.world.airports[icao]
            dist = math.hypot(a.x - h.x, a.y - h.y)
            same_fir = self.world.airport_fir.get(icao) == fir
            return (icao != home, not same_fir, -dist if same_fir else dist)
        return sorted(self.world.airports, key=key)

    def choose_airport(self, icao: str) -> None:
        """The next click on the map places this airport."""
        self._prompt_next_airport()
        self.touch()

    def _prompt_next_airport(self) -> None:
        icao = self.topbar.airport_box.currentText()
        if len(self.placed) >= 2:
            self.notice(f"Placed {len(self.placed)} airports. Click {icao} too for accuracy, or Lock.")
        elif self.placed:
            self.notice(f"Now click {icao} on the in-game map (or scroll to fix the size), then Lock.")
        else:
            self.notice(f"Click {icao} on the in-game map. Pick another airport in the list if it isn't in view.")

    def place_airport(self, x: float, y: float) -> None:
        """The user clicked where the selected airport is on the in-game map."""
        proj = self.canvas.align_projection
        icao = self.topbar.airport_box.currentText()
        if proj is None or icao not in self.world.airports:
            return
        self.placed[icao] = (x, y)
        pairs = [(pt, (self.world.airports[i].x, self.world.airports[i].y)) for i, pt in self.placed.items()]
        fitted = Projection.fit(proj.area, self.dpr, pairs, proj)
        if len(pairs) >= 2 and fitted is proj:
            del self.placed[icao]
            self.notice(f"That click doesn't fit the airports already placed. Check it's {icao} and click again.")
            return
        self.canvas.align_projection = fitted
        nxt = next((i for i in self._airport_order() if i not in self.placed), icao)
        self.topbar.airport_box.setCurrentText(nxt)
        self._prompt_next_airport()
        self.touch()

    def lock_lineup(self) -> None:
        proj = self.canvas.align_projection
        if self.mode != "align" or proj is None:
            return
        lineup = Lineup(tuple(proj.area), Lineup.matrix_of(proj.capture_to_grid))
        self.settings.lineups[self.lineup_key] = lineup
        self.settings.save()
        self.apply_lineup(lineup)
        self._end_lineup()
        self.notice("Locked. Pan and zoom the in-game map as usual.")

    def cancel_lineup(self) -> None:
        self._end_lineup()
        self.apply_lineup(self.settings.lineups.get(self.lineup_key))

    def _end_lineup(self) -> None:
        self.mode = "normal"
        self.placed = {}
        self.canvas.align_projection = None
        self.topbar.set_lineup_mode(None)
        self.topbar.set_supervisor(self.state.is_supervisor)

    def recentre(self) -> None:
        if self.worker.view.reference is None:
            self.notice("Line up first.")
            return
        self.worker.recentre()
        self.notice("Re-centred on the saved view.")

    # --- per-frame ---------------------------------------------------------------

    def _poll_ctrl(self) -> None:
        interactive = self.mode != "normal" or win32.ctrl_down()
        self.canvas.set_interactive(interactive)
        win32.click_through(int(self.canvas.winId()), not interactive)

    def projection(self) -> Projection | None:
        view = self.worker.view
        if view.screen_to_grid is None or self.area is None:
            return None
        return Projection(view.screen_to_grid, self.area, self.dpr)

    def build_scene(self) -> Scene:
        proj = self.projection()
        result = self.worker.latest
        view = self.worker.view
        scene = Scene(mode=self.mode, projection=proj, lost=view.lost, show_sectors=self.show_sectors,
                      my_fir=self.state.station_fir, flash_on=self.flash_on)
        if self.state.connected:
            scene.fir_labels = {fir: self.state.fir_label(fir) for fir in self.world.airspace.firs}
        online = self.relay_status == "online" and self.state.connected
        walloped = self.state.walloped_callsigns() if self.state.is_supervisor else set()
        shown: set[str] = set()
        if proj is not None and result is not None and not result.lost:
            for t in result.tracks:
                if t.missed:
                    continue
                x, y = proj.capture_to_screen((t.x, t.y))
                tv = self.state.tag_for_local(t.id) if online else None
                if tv is None:
                    scene.blips.append((x, y))
                    continue
                shown.add(tv.id)
                unsure = t.uncertain or t.merged
                colour = "uncertain" if unsure else tv.state
                scene.tags.append(DrawTag(x, y, tv.callsign + ("?" if unsure else ""), colour,
                                          flash=tv.state == "offered_to_me",
                                          walloped=self.state.is_supervisor and (
                                              tv.walloped or tv.callsign.replace(" ", "").upper() in walloped)))
        if proj is not None and not view.lost and self.state.connected:
            for tag_id in self.state.tags:
                if tag_id in shown:
                    continue
                tv = self.state.tag_view(tag_id)
                x, y = proj.to_screen((tv.x, tv.y))
                if proj.contains((x, y)):
                    scene.tags.append(DrawTag(x, y, tv.callsign, "remote" if online else "offline",
                                              flash=tv.state == "offered_to_me"))
        if self.mode == "align":
            scene.placed = [(x, y, icao) for icao, (x, y) in self.placed.items()]
            scene.next_airport = self.topbar.airport_box.currentText()
        scene.banner = self._banner(proj, view)
        return scene

    def _banner(self, proj, view) -> str | None:
        if self.worker.error:
            return self.worker.error
        if self.mode != "normal":
            return None
        if proj is None:
            return "Press Line up to align vector365 with the in-game map"
        if view.lost:
            return "Lost alignment: put the map back on the saved view and press Re-centre"
        if self.relay_status == "offline":
            return "Disconnected, reconnecting…"
        return None

    def _repaint(self) -> None:
        """Repaint only when something on screen could have changed. Repainting the full-screen
        see-through window costs real time, and it competes with tracking for the CPU."""
        key = (id(self.worker.latest), self.flash_on, self.mode, self.canvas.interactive, self.area,
               self.worker.view.lost, self.worker.error, self.relay_status, self.show_sectors, self._ui_version)
        if key == self._painted:
            return
        self._painted = key
        self._place_canvas()
        self.canvas.set_scene(self.build_scene())

    def _place_canvas(self) -> None:
        """Whole screen while lining up (or before), just the map area otherwise."""
        screen = self.qapp.primaryScreen().geometry()
        if self.mode != "normal" or self.area is None:
            want = (screen.x(), screen.y(), screen.width(), screen.height())
        else:
            want = tuple(self.area)
        g = self.canvas.geometry()
        if (g.x(), g.y(), g.width(), g.height()) != want:
            self.canvas.setGeometry(*want)

    def touch(self) -> None:
        """Something the scene shows changed outside the tracked fields: repaint next tick."""
        self._ui_version += 1

    def _send_sightings(self) -> None:
        result = self.worker.latest
        if not self.state.connected or result is None or result.lost or not self.worker.view.active:
            return
        items = [{"local_id": lid, "x": x, "y": y} for lid, x, y in result.sightings][:500]
        if items:
            self.send({"type": "sightings", "items": items})

    def _slow_tick(self) -> None:
        self.flash_on = not self.flash_on
        if self._notice_until:
            self._notice_until -= 1
            if not self._notice_until:
                self.topbar.notice.setText("")
        self._watch_handoffs()

    def _watch_handoffs(self) -> None:
        me = self.state.station
        if not me:
            return
        mine = [(t["id"], t["callsign"], t["x"], t["y"]) for t in self.state.tags.values()
                if t["owner"] == me and not t["offer_to"]]
        for prompt in self.watcher.update(self.state.station_fir, mine):
            tv = self.state.tag_view(prompt.tag_id)
            if tv is None:
                continue
            self._popup(handoff_prompt(self.state, tv, prompt.fir_ahead), tv, None, self._tag_screen(tv))

    # --- clicks and menus (spec 6.1, 6.3) ----------------------------------------

    def _tag_screen(self, tv) -> QPoint:
        proj = self.projection()
        if proj is None:
            return self.canvas.geometry().center()
        x, y = proj.to_screen((tv.x, tv.y))
        return QPoint(int(x) + 20, int(y))

    def hit(self, x: float, y: float):
        """Nearest visible local track (or remote tag) under a click: (track, TagView)."""
        proj = self.projection()
        result = self.worker.latest
        if proj is None or result is None or self.worker.view.lost:
            return None, None
        best, best_d = None, HIT_RADIUS_PX
        for t in result.tracks:
            if t.missed:
                continue
            sx, sy = proj.capture_to_screen((t.x, t.y))
            d = math.hypot(sx - x, sy - y)
            if d <= best_d:
                best, best_d = t, d
        if best is not None:
            return best, self.state.tag_for_local(best.id)
        for tag_id in self.state.tags:
            tv = self.state.tag_view(tag_id)
            sx, sy = proj.to_screen((tv.x, tv.y))
            if math.hypot(sx - x, sy - y) <= HIT_RADIUS_PX:
                return None, tv
        return None, None

    def on_click(self, x: float, y: float, button: str) -> None:
        if self.mode == "align" and button == "left":
            self.place_airport(x, y)
            return
        if self.mode != "normal":
            return
        track, tv = self.hit(x, y)
        if track is None and tv is None:
            return
        if button == "left" and tv is None and track is not None:
            self.do_action("tag.create", track.id, None, track)
            return
        items = build_menu(self.state, tv, track.id if track else None, uncertain=bool(track and track.uncertain))
        self._popup(items, tv, track, QPoint(int(x), int(y)))

    def _popup(self, items, tv, track, at: QPoint) -> None:
        if not items:
            return
        menu = to_qmenu(items, lambda action, arg: self.do_action(action, arg, tv, track), self.canvas)
        protect(menu)
        self._menu = menu   # keep a reference while it's open
        menu.popup(at)   # `at` is already in screen coordinates

    def _ask(self, title: str, label: str, text: str = "") -> str | None:
        dlg = QInputDialog(self.canvas)
        dlg.setStyleSheet(STYLE)
        dlg.setWindowTitle(title)
        dlg.setLabelText(label)
        dlg.setTextValue(text)
        protect(dlg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return dlg.textValue().strip()

    def do_action(self, action: str, arg, tv, track) -> None:
        if action == "tag.create":
            if not (self.state.is_staff and self.state.connected) or track is None:
                return
            callsign = self._ask("Tag aircraft", "Callsign:")
            if callsign:
                result = self.worker.latest
                pos = next(((gx, gy) for lid, gx, gy in (result.sightings if result else []) if lid == track.id), None)
                if pos is None:
                    self.notice("That aircraft moved out of view.")
                    return
                self.send({"type": "tag.create", "local_id": track.id, "callsign": callsign.upper()[:16],
                           "x": pos[0], "y": pos[1]})
        elif action == "plan":
            dlg = FlightPlanDialog(self.state.plan_for(tv.callsign), tv.callsign, self.canvas)
            protect(dlg)
            dlg.exec()
        elif action == "confirm":
            self.worker.confirm(arg)
        elif action in ("assume", "release"):
            self.send({"type": action, "tag_id": tv.id})
        elif action == "accept":
            self.send({"type": "handoff.accept", "tag_id": tv.id})
        elif action == "refuse":
            self.send({"type": "handoff.refuse", "tag_id": tv.id})
        elif action == "handoff":
            self.send({"type": "handoff.offer", "tag_id": tv.id, "to_station": arg})
        elif action == "wallop":
            reason = self._ask(f"Wallop {tv.callsign}", "Reason (optional):")
            if reason is not None:
                self.send({"type": "wallop.create", "tag_id": tv.id, "reason": reason[:200]})
        elif action == "tag.edit":
            callsign = self._ask("Edit tag", "Callsign:", tv.callsign)
            if callsign:
                self.send({"type": "tag.edit", "tag_id": tv.id, "callsign": callsign.upper()[:16]})
        elif action == "tag.remove":
            self.send({"type": "tag.remove", "tag_id": tv.id})
```

`src/vector365/overlay/__main__.py`:

```python
"""Start the overlay.

    python -m vector365.overlay                       normal start (Discord login)
    python -m vector365.overlay --dev Tom controller  dev relay login (RELAY_DEV_AUTH=1 relays only)
    python -m vector365.overlay --relay http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import sys

from PyQt6.QtWidgets import QApplication, QMessageBox

from vector365.shared.world import World

from .app import LoginDialog, OverlayApp
from .login import dev_login
from .settings import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vector365")
    parser.add_argument("--relay", help="relay address, e.g. https://relay.example")
    parser.add_argument("--dev", nargs=2, metavar=("NAME", "ROLE"),
                        help="log in to a dev relay as NAME with ROLE (observer/controller/supervisor)")
    args = parser.parse_args(argv)

    qapp = QApplication(sys.argv[:1])
    qapp.setQuitOnLastWindowClosed(False)
    settings = Settings.load()
    if args.relay:
        settings.relay_url = args.relay.rstrip("/")

    def discord_login() -> str | None:
        dlg = LoginDialog(settings.relay_url)
        dlg.exec()
        return dlg.token

    def get_token() -> str | None:
        if args.dev:
            try:
                return dev_login(settings.relay_url, args.dev[0], args.dev[1])
            except OSError as e:
                QMessageBox.critical(None, "vector365", f"Couldn't get a dev login from {settings.relay_url}:\n{e}")
                return None
        return discord_login()

    token = settings.token if not args.dev and settings.token else get_token()
    if not token:
        return 1
    if not args.dev:
        settings.token = token
        settings.save()

    app = OverlayApp(qapp, settings, World.load(), token, relogin=get_token)
    app.start()
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python -m pytest tests/overlay/test_app.py tests/overlay/test_gamewin.py -q`
Expected: all pass

### Task 5: Vision speed-ups, dependencies, view unlock and full suite

Shrink the colour frame before converting to grey (block mean), score matches by the 3x3 energy around the correlation peak (sub-pixel shifts no longer look weak; thresholds 0.5 quick-accept / 0.25 minimum, measured: real matches ~1.0, noise <= 0.11), try the last zoom first and search +-30% at half size before the full range, build the red mask in uint8, and measure each blob inside its own bounding box.

`src/vector365/overlay/vision/viewtrack.py`:

```python
"""Measure how the in-game map moved between two captures: pan + zoom (spec 5.3).

Phase correlation finds the shift between two images. Zoom is found by trying a
range of scales (coarse, then refined) and keeping the one whose phase-correlation
peak is strongest. Rotation is ignored: the PTFS map is always north-up.

The result maps a pixel in the previous capture to the same map point in the
current one:   p_now = c + scale * (p_prev - c) + (dx, dy)   with c the capture centre.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from vector365.shared.grid import Similarity


def to_gray(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _block_mean(img: np.ndarray, k: int) -> np.ndarray:
    """Average k x k blocks (cheap, alias-free shrink)."""
    h, w = img.shape[0] // k * k, img.shape[1] // k * k
    if k <= 1:
        return img[:h, :w].astype(np.float32)
    v = img[:h, :w].astype(np.float32)
    return v.reshape(h // k, k, w // k, k, *img.shape[2:]).mean(axis=(1, 3))


@dataclass(frozen=True)
class Prepared:
    """A frame shrunk for tracking: small grey image, its scale factor and the full size."""
    small: np.ndarray
    factor: float
    full_shape: tuple[int, int]


def prepare_rgb(rgb: np.ndarray, work_size: int = 256) -> Prepared:
    """Shrink a colour capture straight to a ~work_size grey image (stride, then 2x2 mean)."""
    k = max(1, math.ceil(max(rgb.shape[:2]) / work_size))
    step = max(1, k // 2)
    small = to_gray(_block_mean(rgb[::step, ::step], max(1, k // step)))
    return Prepared(small, rgb.shape[0] / small.shape[0], rgb.shape[:2])


def prepare_gray(gray: np.ndarray, work_size: int = 256) -> Prepared:
    k = max(1, math.ceil(max(gray.shape) / work_size))
    small = _block_mean(gray, k)
    return Prepared(small, gray.shape[0] / small.shape[0], gray.shape[:2])


@dataclass(frozen=True)
class FrameDelta:
    scale: float
    dx: float
    dy: float
    cx: float
    cy: float
    confidence: float
    ok: bool

    def as_similarity(self) -> Similarity:
        """Previous-capture pixel -> current-capture pixel."""
        s = self.scale
        return Similarity(s, 0.0, self.cx - s * self.cx + self.dx, self.cy - s * self.cy + self.dy)


class FrameTracker:
    def __init__(self, work_size: int = 256, max_zoom: float = 1.6, coarse_steps: int = 21,
                 min_confidence: float = 0.25, quick_accept: float = 0.5):
        self.work_size = work_size
        self.min_confidence = min_confidence
        self.quick_accept = quick_accept
        lo, hi = math.log(1 / max_zoom), math.log(max_zoom)
        self.coarse = np.exp(np.linspace(lo, hi, coarse_steps))
        self.coarse_step = (hi - lo) / (coarse_steps - 1)
        # At 30 captures a second one frame rarely zooms more than ~30%: search that first,
        # same grid spacing, and only fall back to the full range if nothing matches.
        self.near = self.coarse[np.abs(np.log(self.coarse)) <= math.log(1.3) + 1e-9]
        self._window_cache: dict[tuple[int, int], np.ndarray] = {}
        self._last_zoom = 1.0   # zooms come in runs (scroll wheel): try the last one first

    # --- image preparation ---------------------------------------------------

    def _window(self, shape: tuple[int, int]) -> np.ndarray:
        if shape not in self._window_cache:
            self._window_cache[shape] = np.outer(np.hanning(shape[0]), np.hanning(shape[1])).astype(np.float32)
        return self._window_cache[shape]

    def _spectrum(self, img: np.ndarray) -> np.ndarray | None:
        centred = img - img.mean()
        if centred.std() < 1.0:  # featureless (e.g. open water): nothing to lock on to
            return None
        return np.fft.fft2(centred * self._window(img.shape))

    @staticmethod
    def _scaled(img: np.ndarray, scale: float) -> np.ndarray:
        """img zoomed by `scale` about its centre: out(p) = img(c + (p - c) / scale)."""
        c = (np.array(img.shape) - 1) / 2
        return ndimage.affine_transform(img, np.full(2, 1 / scale), offset=c - c / scale, order=1,
                                        mode="constant", cval=float(img.mean()))

    @staticmethod
    def _correlate(fa: np.ndarray, fb: np.ndarray) -> tuple[float, float, float]:
        """Shift d with b(x) ~ a(x - d), and the match strength.

        Strength is the correlation energy in the 3x3 around the peak, not the single peak
        value: a shift that lands between pixels splits the peak, which would otherwise look
        like a weak match. Measured on the real map: true matches ~1.0, noise and unrelated
        areas <= 0.11, a wrong zoom ~0.12."""
        cross = fb * np.conj(fa)
        cross /= np.abs(cross) + 1e-9
        surface = np.fft.ifft2(cross).real
        h, w = surface.shape
        py, px = np.unravel_index(int(np.argmax(surface)), surface.shape)
        peak = float(surface[py, px])
        rows = [(py - 1) % h, py, (py + 1) % h]
        cols = [(px - 1) % w, px, (px + 1) % w]
        strength = float(surface[np.ix_(rows, cols)].sum())

        def refine(c_m: float, c_0: float, c_p: float) -> float:
            denom = c_m - 2 * c_0 + c_p
            return 0.0 if abs(denom) < 1e-12 else 0.5 * (c_m - c_p) / denom

        dy = py + refine(surface[(py - 1) % h, px], peak, surface[(py + 1) % h, px])
        dx = px + refine(surface[py, (px - 1) % w], peak, surface[py, (px + 1) % w])
        if dy > h / 2:
            dy -= h
        if dx > w / 2:
            dx -= w
        return dx, dy, strength

    # --- public --------------------------------------------------------------

    def estimate(self, prev_gray: np.ndarray, cur_gray: np.ndarray) -> FrameDelta:
        return self.estimate_prepared(prepare_gray(prev_gray, self.work_size),
                                      prepare_gray(cur_gray, self.work_size))

    def estimate_prepared(self, prev: Prepared, cur: Prepared) -> FrameDelta:
        a, b, factor = prev.small, cur.small, prev.factor
        full_c = ((prev.full_shape[1] - 1) / 2, (prev.full_shape[0] - 1) / 2)
        if a.shape != b.shape:
            return FrameDelta(1.0, 0.0, 0.0, *full_c, confidence=0.0, ok=False)
        fb = self._spectrum(b)
        fa = self._spectrum(a)
        if fa is None or fb is None:
            return FrameDelta(1.0, 0.0, 0.0, *full_c, confidence=0.0, ok=False)

        def score(scale: float) -> tuple[float, float, float]:
            fs = fa if scale == 1.0 else self._spectrum(self._scaled(a, scale))
            if fs is None:
                return 0.0, 0.0, 0.0
            return self._correlate(fs, fb)

        def refine(scale: float, result, step: float, rounds: int):
            for _ in range(rounds):  # refine around the best scale on a log grid
                step /= 2
                for s in (scale * math.exp(-step), scale * math.exp(step)):
                    r = score(s)
                    if r[2] > result[2]:
                        scale, result = s, r
            return scale, result

        best_scale, best = 1.0, score(1.0)
        if best[2] < self.quick_accept:  # not a plain pan
            done = False
            if self._last_zoom != 1.0:   # still scrolling? the zoom step is usually the same
                r = score(self._last_zoom)
                if r[2] >= self.quick_accept:
                    best_scale, best = refine(self._last_zoom, r, self.coarse_step / 2, 2)
                    done = True
            if not done:
                best_scale = self._coarse_search(a, b, self.near)
                best_scale, best = refine(best_scale, score(best_scale), self.coarse_step, 4)
                if best[2] < self.min_confidence:   # a bigger jump: search the full range
                    wide = self._coarse_search(a, b, self.coarse)
                    wide_scale, wide_best = refine(wide, score(wide), self.coarse_step, 4)
                    if wide_best[2] > best[2]:
                        best_scale, best = wide_scale, wide_best
        self._last_zoom = best_scale if abs(math.log(best_scale)) > 1e-3 else 1.0
        dx, dy, peak = best
        ok = peak >= self.min_confidence
        return FrameDelta(best_scale, dx * factor, dy * factor, *full_c, confidence=peak, ok=ok)

    def _coarse_search(self, a: np.ndarray, b: np.ndarray, scales: np.ndarray) -> float:
        """Best zoom on the coarse grid, scored on half-size images (4x cheaper)."""
        a2, b2 = _block_mean(a, 2), _block_mean(b, 2)
        fb2 = self._spectrum(b2)
        best, best_peak = 1.0, -1.0
        for s in scales:
            fs = self._spectrum(self._scaled(a2, float(s)))
            if fs is None or fb2 is None:
                continue
            peak = self._correlate(fs, fb2)[2]
            if peak > best_peak:
                best, best_peak = float(s), peak
        return best
```
`src/vector365/overlay/vision/blips.py`:

```python
"""Find other aircraft (bright red icons) in a capture of the in-game map (spec 5.4).

Works on an RGB uint8 array (height x width x 3). Thresholds live in BlipConfig so they
can be tuned against real captures: the brownish terrain in PTFS is at most ~35 levels
redder than its green/blue, while aircraft icons are saturated red.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage


@dataclass(frozen=True)
class BlipConfig:
    min_red: int = 150        # red channel at least this bright
    min_dominance: int = 90   # red at least this much above both green and blue
    min_area: int = 6         # pixels; smaller blobs are noise
    max_area: int = 600       # pixels; bigger blobs aren't aircraft icons


@dataclass(frozen=True)
class Blip:
    x: float      # centroid, pixels in the capture
    y: float
    area: int     # pixel count (a much bigger area than usual can mean merged aircraft)


_EIGHT_CONNECTED = np.ones((3, 3), dtype=bool)


def red_mask(rgb: np.ndarray, cfg: BlipConfig) -> np.ndarray:
    # All in uint8 (no 16-bit copy of the frame). r - min_dominance wraps around when r is
    # small, but those pixels already fail r >= min_red (min_red >= min_dominance).
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mask = r >= cfg.min_red
    mask &= np.maximum(g, b) <= np.subtract(r, np.uint8(cfg.min_dominance), dtype=np.uint8)
    return mask


def detect_blips(rgb: np.ndarray, cfg: BlipConfig = BlipConfig()) -> list[Blip]:
    mask = red_mask(rgb, cfg)
    if not mask.any():
        return []
    labels, count = ndimage.label(mask, structure=_EIGHT_CONNECTED)
    # Measure each blob inside its own bounding box: ndimage.sum_labels / center_of_mass
    # scan the whole frame (40+ ms on a 1100 px map) even for one tiny blob.
    blips = []
    for i, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        ys, xs = np.nonzero(labels[box] == i)
        area = len(ys)
        if cfg.min_area <= area <= cfg.max_area:
            blips.append(Blip(float(xs.mean() + box[1].start), float(ys.mean() + box[0].start), area))
    return sorted(blips, key=lambda b: (b.y, b.x))
```
`src/vector365/overlay/vision/engine.py`:

```python
"""One step of the overlay's vision loop: capture in, sightings out.

process(rgb) measures the map's pan/zoom since the last capture, updates the view,
finds red blips, keeps their identities, and returns grid-position sightings ready
to send to the relay. While the view is lost (or not lined up yet) it sends nothing,
so a misaligned overlay can never push tags to wrong positions (spec 12).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from vector365.shared.grid import Similarity

from .blips import BlipConfig, detect_blips
from .tracker import LocalTracker, Track
from .view import ViewModel
from .viewtrack import FrameDelta, FrameTracker, Prepared, prepare_rgb


@dataclass
class EngineResult:
    lost: bool
    tracks: list[Track]
    sightings: list[tuple[str, float, float]]  # (local id, grid x, grid y)
    delta: FrameDelta | None


class VisionEngine:
    def __init__(self, view: ViewModel, blip_config: BlipConfig = BlipConfig(),
                 frame_tracker: FrameTracker | None = None, tracker: LocalTracker | None = None):
        self.view = view
        self.blip_config = blip_config
        self.frame_tracker = frame_tracker or FrameTracker()
        self.tracker = tracker or LocalTracker()
        self._prev: Prepared | None = None

    def recentre(self) -> None:
        """The user put the in-game map back on the saved view: restart from the reference."""
        self.view.recentre()
        self._prev = None
        self.tracker.reset()

    def process(self, rgb: np.ndarray) -> EngineResult:
        cur = prepare_rgb(rgb, self.frame_tracker.work_size)
        delta = None
        motion = Similarity.identity()
        if self._prev is not None and self._prev.full_shape == cur.full_shape:
            delta = self.frame_tracker.estimate_prepared(self._prev, cur)
            self.view.apply(delta)
            if delta.ok:
                motion = delta.as_similarity()
        self._prev = cur

        tracks = self.tracker.update(detect_blips(rgb, self.blip_config), motion)
        if not self.view.active:
            return EngineResult(True, tracks, [], delta)
        sightings = [(t.id, *self.view.to_grid((t.x, t.y))) for t in self.tracker.visible()]
        return EngineResult(False, tracks, sightings, delta)
```

- [ ] Add `websockets>=13` to the `overlay` extra in `pyproject.toml`.
- [ ] Add `ViewModel.unlock()` (clears `screen_to_grid` and `lost`) to `src/vector365/overlay/vision/view.py`.
- [ ] Run `.venv\Scripts\python -m pytest -q -p no:warnings`. Expected: all pass.
- [ ] Playtest in game: line-up, scrub and zoom, tag/assume/handoff between two machines.
