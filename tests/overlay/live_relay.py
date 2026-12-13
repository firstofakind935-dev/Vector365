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
    discord_guild_id="", controller_role_ids=frozenset(), supervisor_role_ids=frozenset(),
    observer_role_ids=frozenset(), bot_token="",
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
