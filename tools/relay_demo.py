"""Play through a flight on the relay and print what each person receives.

One command, from any folder (PowerShell):
    C:\\Users\\nilam\\vector365\\.venv\\Scripts\\python C:\\Users\\nilam\\vector365\\tools\\relay_demo.py

With no arguments it starts its own temporary relay in dev mode, runs the demo and
stops the relay again. To try a relay that's already running somewhere (for
example on Railway with RELAY_DEV_AUTH=1), pass its URL as the only argument.

Three fake users connect: IRFD_TWR, IRFD_APP and a supervisor. Tower tags DAL68,
assumes it, hands it off to Approach, Approach accepts, Tower wallops it and the
supervisor resolves the wallop. Nothing here talks to Discord or the game.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import websockets

RELAY = ""
WS = ""


def set_relay(url: str) -> None:
    global RELAY, WS
    RELAY = url.rstrip("/")
    WS = RELAY.replace("http", "ws", 1) + "/ws"


def start_local_relay() -> subprocess.Popen:
    """Start a dev-mode relay on a free local port with this same Python, and wait until it answers."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "RELAY_DEV_AUTH": "1", "HOST": "127.0.0.1", "PORT": str(port)}
    proc = subprocess.Popen([sys.executable, "-m", "vector365.relay"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    set_relay(f"http://127.0.0.1:{port}")
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("the local relay stopped straight away (is vector365 installed in this Python?)")
        try:
            urllib.request.urlopen(f"{RELAY}/health", timeout=1).close()
            print(f"Started a temporary dev relay at {RELAY}")
            return proc
        except OSError:
            time.sleep(0.3)
    proc.kill()
    raise RuntimeError("the local relay didn't start within 30 seconds")


def dev_token(discord_id: str, name: str, role: str) -> str:
    query = urllib.parse.urlencode({"discord_id": discord_id, "name": name, "role": role})
    with urllib.request.urlopen(f"{RELAY}/auth/dev-token?{query}") as resp:
        return json.load(resp)["token"]


def summary(msg: dict) -> str:
    t = msg["type"]
    if t == "tags.updated":
        return "; ".join(f"{x['callsign']} owner={x['owner']} offer_to={x['offer_to']} walloped={x['walloped']}"
                         for x in msg["tags"])
    if t in ("session.joined", "session.updated"):
        s = msg["session"]
        return f"{s['callsign']} ({s['role']}, {s['name']})"
    if t in ("wallop.new", "wallop.updated"):
        w = msg["wallop"]
        return f"{w['callsign']} by {w['station']} ({w['reporter_name']}) status={w['status']} reason={w['reason']!r}"
    if t == "snapshot":
        return f"{len(msg['sessions'])} online, {len(msg['tags'])} tags"
    rest = {k: v for k, v in msg.items() if k != "type"}
    return json.dumps(rest)


class User:
    def __init__(self, label: str, discord_id: str, name: str, role: str, callsign: str):
        self.label, self.callsign = label, callsign
        self.token = dev_token(discord_id, name, role)
        self.inbox: asyncio.Queue = asyncio.Queue()

    async def start(self):
        self.ws = await websockets.connect(WS, additional_headers={"Authorization": f"Bearer {self.token}"})
        asyncio.create_task(self._reader())
        await self.ws.send(json.dumps({"type": "connect", "callsign": self.callsign}))

    async def _reader(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            print(f"  [{self.label:>4}] {msg['type']:<16} {summary(msg)}")
            await self.inbox.put(msg)

    async def send(self, **msg):
        print(f"\n>>> {self.label} sends {msg['type']}")
        await self.ws.send(json.dumps(msg))

    async def wait_for(self, type_: str, timeout: float = 5) -> dict:
        while True:
            msg = await asyncio.wait_for(self.inbox.get(), timeout=timeout)
            if msg["type"] == type_:
                return msg


async def main():
    twr = User("TWR", "demo-1", "Tower Tom", "controller", "IRFD_TWR")
    app = User("APP", "demo-2", "Approach Amy", "controller", "IRFD_APP")
    sup = User("SUP", "demo-3", "Super Sam", "supervisor", "SAM_SUP")
    for user in (twr, app, sup):
        print(f"\n>>> {user.label} connects as {user.callsign}")
        await user.start()
        await user.wait_for("snapshot")
        await asyncio.sleep(0.2)

    await twr.send(type="tag.create", local_id="blip1", callsign="DAL68", x=21.0, y=21.4)
    tag_id = (await twr.wait_for("sightings.result"))["matches"]["blip1"]
    await asyncio.sleep(0.2)
    await twr.send(type="assume", tag_id=tag_id)
    await asyncio.sleep(0.2)
    await twr.send(type="handoff.offer", tag_id=tag_id, to_station="IRFD_APP")
    await asyncio.sleep(0.2)
    await app.send(type="handoff.accept", tag_id=tag_id)
    await asyncio.sleep(0.2)
    await twr.send(type="wallop.create", tag_id=tag_id, reason="demo: not following instructions")
    wallop_id = (await sup.wait_for("wallop.new"))["wallop"]["id"]
    await asyncio.sleep(0.2)
    await sup.send(type="wallop.resolve", wallop_id=wallop_id)
    await asyncio.sleep(0.5)
    print("\nNobody sends sightings, so the relay drops DAL68 after about 10 seconds...")
    await app.wait_for("tags.dropped", timeout=20)
    print("\nDemo finished.")


def run() -> int:
    relay_proc = None
    try:
        if len(sys.argv) > 1:
            set_relay(sys.argv[1])
        else:
            relay_proc = start_local_relay()
        asyncio.run(main())
        return 0
    except (urllib.error.URLError, OSError) as e:
        print(f"\nCouldn't reach the relay at {RELAY}: {e}")
        print("If you passed a URL, check the relay is running there with RELAY_DEV_AUTH=1.")
        return 1
    except RuntimeError as e:
        print(f"\nCouldn't start the demo: {e}")
        return 1
    finally:
        if relay_proc is not None:
            relay_proc.terminate()
            relay_proc.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(run())
