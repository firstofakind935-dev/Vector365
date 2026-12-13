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
