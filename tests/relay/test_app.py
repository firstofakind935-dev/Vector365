import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vector365.relay.app import create_app
from vector365.relay.config import Settings
from vector365.relay.fpbot import message_text, plan_from_message

DEV = Settings(
    session_secret="test", public_url="http://127.0.0.1:8000", discord_client_id="", discord_client_secret="",
    discord_guild_id="", controller_role_ids=frozenset(), supervisor_role_ids=frozenset(), observer_role_ids=frozenset(), bot_token="",
    fp_channel_id="", dev_auth=True,
)


@pytest.fixture
def client():
    with TestClient(create_app(DEV, background=False)) as c:
        yield c


def token(client, discord_id, name, role):
    return client.get("/auth/dev-token", params={"discord_id": discord_id, "name": name, "role": role}).json()["token"]


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def recv(ws, type_, limit=10):
    for _ in range(limit):
        msg = ws.receive_json()
        if msg["type"] == type_:
            return msg
    raise AssertionError(f"no {type_} message")


def connect(ws, callsign):
    recv(ws, "hello")
    ws.send_json({"type": "connect", "callsign": callsign})
    return recv(ws, "snapshot")


def test_health(client):
    assert client.get("/health").json()["ok"] is True


def test_token_in_url_is_not_accepted(client):
    tok = token(client, "1", "Tom", "controller")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws?token={tok}") as ws:
            ws.receive_json()


def test_bad_token_refused(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"Authorization": "Bearer nope"}) as ws:
            ws.receive_json()


def test_malformed_message_gets_error(client):
    with client.websocket_connect("/ws", headers=auth(token(client, '1', 'Tom', 'controller'))) as ws:
        recv(ws, "hello")
        ws.send_text('{"type": "launch"}')
        assert recv(ws, "error")["code"] == "bad_message"


def test_two_controllers_tag_and_hand_off(client):
    t1, t2 = token(client, "1", "Tom", "controller"), token(client, "2", "Amy", "controller")
    with client.websocket_connect("/ws", headers=auth(t1)) as a, client.websocket_connect("/ws", headers=auth(t2)) as b:
        connect(a, "IRFD_TWR")
        connect(b, "IRFD_APP")
        assert recv(a, "session.joined")["session"]["callsign"] == "IRFD_TWR"  # its own announcement
        assert recv(a, "session.joined")["session"]["callsign"] == "IRFD_APP"

        a.send_json({"type": "tag.create", "local_id": "L1", "callsign": "DAL68", "x": 50, "y": 20})
        tag_id = recv(a, "sightings.result")["matches"]["L1"]
        recv(a, "tags.updated")  # the new tag
        assert recv(b, "tags.updated")["tags"][0]["callsign"] == "DAL68"

        a.send_json({"type": "assume", "tag_id": tag_id})
        a.send_json({"type": "handoff.offer", "tag_id": tag_id, "to_station": "IRFD_APP"})
        recv(b, "tags.updated")  # assume
        assert recv(b, "tags.updated")["tags"][0]["offer_to"] == "IRFD_APP"

        b.send_json({"type": "handoff.accept", "tag_id": tag_id})
        assert recv(a, "tags.updated")["tags"][0]["owner"] == "IRFD_TWR"  # assume, still queued for a
        recv(a, "tags.updated")  # offer
        assert recv(a, "tags.updated")["tags"][0]["owner"] == "IRFD_APP"


def test_supervisor_force_disconnect_closes_socket(client):
    tc, ts = token(client, "1", "Tom", "controller"), token(client, "3", "Sam", "supervisor")
    with client.websocket_connect("/ws", headers=auth(tc)) as ctl, client.websocket_connect("/ws", headers=auth(ts)) as sup:
        connect(ctl, "IRFD_TWR")
        connect(sup, "SAM_SUP")
        sup.send_json({"type": "force_disconnect", "callsign": "IRFD_TWR"})
        assert recv(ctl, "kicked")["reason"] == "forced"
        with pytest.raises(WebSocketDisconnect):
            ctl.receive_json()
        assert recv(sup, "session.left")["callsign"] == "IRFD_TWR"


class Member:
    def __init__(self, id_, display_name, name):
        self.id, self.display_name, self.name = id_, display_name, name


def test_plan_from_message_resolves_pilot_mention():
    text = "Discord: <@99>\nRoblox: QuestShard\nCallsign: DAL68"
    plan, name, username = plan_from_message(text, [Member(5, "Other", "other"), Member(99, "Quest", "questshard")])
    assert (plan.key, name, username) == ("DAL68", "Quest", "questshard")


def test_plan_from_message_without_mention_or_callsign():
    plan, name, username = plan_from_message("Callsign: DAL68", [])
    assert (plan.key, name, username) == ("DAL68", None, None)
    assert plan_from_message("hello there", []) is None


def test_message_text_reads_embeds():
    embeds = [{"title": "Flight plan", "description": "Callsign: BAW12",
               "fields": [{"name": "Aircraft", "value": "A320"}, {"name": "Arriving", "value": "IRFD"}]}]
    text = message_text("", embeds)
    plan, _, _ = plan_from_message(text, [])
    assert (plan.key, plan.aircraft_type, plan.arriving) == ("BAW12", "A320", "IRFD")


def test_message_text_field_named_callsign():
    text = message_text("", [{"fields": [{"name": "Callsign", "value": "DAL 68"}]}])
    assert plan_from_message(text, [])[0].key == "DAL68"
