# vector365 Plan 2 — Relay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The relay service: Discord login, one websocket per overlay, shared tags/ownership/handoffs, wallops, flight plans from the Discord channel and rules profiles. Everything is in memory (spec sections 3.2, 4.1, 6, 9–12).

**Architecture:** `vector365.relay.state.RelayState` holds all rules as pure logic and returns messages to send. `vector365.relay.app` wraps it in FastAPI with one lock (`Hub`) that serializes state changes and fans messages out to sockets. `auth.py` does Discord OAuth2 and signs tokens. `fpbot.py` reads the flight-plan channel.

**Tech Stack:** Python 3.12, FastAPI, uvicorn, pydantic 2, httpx, discord.py, pytest.

**Git:** commit only when the user says so after playtesting (project rule).

**Deviations from the spec, decided while building:**
- Tag changes are sent as `tags.updated` / `tags.dropped` lists. Handoff offers are visible through the tag's `offer_to` field, so there are no separate `handoff.incoming` / `handoff.resolved` messages.
- The login token goes in the websocket's `Authorization` header, not the URL, because uvicorn logs websocket URLs.
- All tags are sent to everyone (not filtered by view). Tag counts are small, and supervisors need all of them anyway.

**Running it locally (playtest):**

```powershell
$env:RELAY_DEV_AUTH = "1"; .venv\Scripts\python -m vector365.relay
```

```powershell
.venv\Scripts\python tools\relay_demo.py
```

---

### Task 1: Message schemas

Pydantic models for every overlay → relay message, with a discriminated union on `type`.

**Files:** `tests/shared/test_messages.py`, `src/vector365/shared/messages.py`

- [ ] **Step 1: Write the failing tests**

`tests/shared/test_messages.py`:

```python
import pytest
from pydantic import ValidationError

from vector365.shared.messages import (
    Connect,
    HandoffOffer,
    Sightings,
    TagCreate,
    WallopCreate,
    parse_incoming,
)


def test_parse_connect_defaults():
    msg = parse_incoming({"type": "connect", "callsign": "IRFD_TWR"})
    assert msg == Connect(type="connect", callsign="IRFD_TWR", frequency="", hidden=False)


def test_parse_sightings():
    msg = parse_incoming({"type": "sightings", "items": [{"local_id": "a", "x": 1, "y": 2.5}]})
    assert isinstance(msg, Sightings)
    assert msg.items[0].x == 1.0


def test_parse_from_json_text():
    msg = parse_incoming('{"type": "handoff.offer", "tag_id": "t1", "to_station": "IRFD_APP"}')
    assert msg == HandoffOffer(type="handoff.offer", tag_id="t1", to_station="IRFD_APP")


def test_tag_create_fields():
    msg = parse_incoming({"type": "tag.create", "local_id": "b", "callsign": "DAL68", "x": 3, "y": 4})
    assert isinstance(msg, TagCreate)


@pytest.mark.parametrize("bad", [
    {"type": "nope"},
    {"type": "connect"},
    {"type": "connect", "callsign": "X_OBS", "extra": 1},
    {"type": "sightings", "items": [{"local_id": "a", "x": "far"}]},
    {"callsign": "IRFD_TWR"},
])
def test_rejects_bad_messages(bad):
    with pytest.raises(ValidationError):
        parse_incoming(bad)


def test_wallop_reason_length_limited():
    WallopCreate(type="wallop.create", tag_id="t", reason="x" * 200)
    with pytest.raises(ValidationError):
        WallopCreate(type="wallop.create", tag_id="t", reason="x" * 201)
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/Scripts/python -m pytest tests/shared/test_messages.py -q`
Expected: FAIL (`ModuleNotFoundError`, module not written yet)

- [ ] **Step 3: Implement**

`src/vector365/shared/messages.py`:

```python
"""Messages an overlay sends to the relay (spec 11.2), validated with pydantic.

Messages from the relay to overlays are plain JSON objects with a "type" field;
their shapes are documented next to the functions that build them in
vector365.relay.state.
"""
from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Msg(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Connect(_Msg):
    type: Literal["connect"]
    callsign: str = Field(max_length=32)
    frequency: str = Field("", max_length=16)
    hidden: bool = False


class Disconnect(_Msg):
    type: Literal["disconnect"]


class Heartbeat(_Msg):
    type: Literal["heartbeat"]


class Sighting(_Msg):
    local_id: str = Field(max_length=32)
    x: float
    y: float


class Sightings(_Msg):
    type: Literal["sightings"]
    items: list[Sighting] = Field(max_length=500)


class TagCreate(_Msg):
    type: Literal["tag.create"]
    local_id: str = Field(max_length=32)
    callsign: str = Field(max_length=16)
    x: float
    y: float


class TagEdit(_Msg):
    type: Literal["tag.edit"]
    tag_id: str
    callsign: str = Field(max_length=16)


class TagRemove(_Msg):
    type: Literal["tag.remove"]
    tag_id: str


class Assume(_Msg):
    type: Literal["assume"]
    tag_id: str


class Release(_Msg):
    type: Literal["release"]
    tag_id: str


class HandoffOffer(_Msg):
    type: Literal["handoff.offer"]
    tag_id: str
    to_station: str = Field(max_length=32)


class HandoffAccept(_Msg):
    type: Literal["handoff.accept"]
    tag_id: str


class HandoffRefuse(_Msg):
    type: Literal["handoff.refuse"]
    tag_id: str


class WallopCreate(_Msg):
    type: Literal["wallop.create"]
    tag_id: str
    reason: str = Field("", max_length=200)


class WallopAck(_Msg):
    type: Literal["wallop.ack"]
    wallop_id: str


class WallopResolve(_Msg):
    type: Literal["wallop.resolve"]
    wallop_id: str


class ProfileSet(_Msg):
    type: Literal["profile.set"]
    profile_id: str


class ForceDisconnect(_Msg):
    type: Literal["force_disconnect"]
    callsign: str


Incoming = Annotated[
    Union[Connect, Disconnect, Heartbeat, Sightings, TagCreate, TagEdit, TagRemove, Assume, Release,
          HandoffOffer, HandoffAccept, HandoffRefuse, WallopCreate, WallopAck, WallopResolve,
          ProfileSet, ForceDisconnect],
    Field(discriminator="type"),
]
_ADAPTER: TypeAdapter = TypeAdapter(Incoming)


def parse_incoming(data: dict | str | bytes):
    """Validate one incoming message. Raises pydantic.ValidationError if it's malformed."""
    if isinstance(data, (str, bytes)):
        return _ADAPTER.validate_json(data)
    return _ADAPTER.validate_python(data)
```

- [ ] **Step 4: Run to verify pass**

Run: `.venv/Scripts/python -m pytest tests/shared/test_messages.py -q`
Expected: 10 passed

### Task 2: Relay state: sessions, tags, handoffs, wallops, flight plans, profiles, timers

All relay rules as plain in-memory logic that returns `Out(to, msg, close)` messages, so it can be tested without sockets.

**Files:** `tests/relay/test_state.py`, `src/vector365/relay/identity.py`, `src/vector365/relay/state.py`, `src/vector365/data/rules_profiles.json`

- [ ] **Step 1: Write the failing tests**

`tests/relay/test_state.py`:

```python
import itertools

import pytest

from vector365.relay.identity import Identity
from vector365.relay.state import FP_EXPIRY_S, SESSION_GRACE_S, TAG_DROP_S, RelayState
from vector365.shared.flightplan import parse_flight_plan
from vector365.shared.messages import parse_incoming
from vector365.shared.roles import Role
from vector365.shared.tags import HANDOFF_TIMEOUT_S
from vector365.shared.world import World

PROFILES = {"profiles": [{"id": "default", "name": "Default", "splits": ""},
                         {"id": "event", "name": "Event", "splits": "DEP <= 4000"}], "active": "default"}

TWR = Identity("d1", "Tower Tom", "tomtwr", Role.CONTROLLER)
APP = Identity("d2", "Approach Amy", "amyapp", Role.CONTROLLER)
SUP = Identity("d3", "Super Sam", "samsup", Role.SUPERVISOR)
OBS = Identity("d4", "Watcher Wes", "wes", Role.OBSERVER)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(scope="module")
def world():
    return World.load()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def st(world, clock):
    counter = itertools.count(1)
    return RelayState(world, PROFILES, clock=clock, new_id=lambda: f"id{next(counter)}")


def send(st, sid, **msg):
    return st.handle(sid, parse_incoming(msg))


def join(st, sid, ident, callsign, **extra):
    st.open(sid, ident)
    return send(st, sid, type="connect", callsign=callsign, **extra)


def only(outs, type_, to=None):
    found = [o for o in outs if o.msg["type"] == type_ and (to is None or o.to == to)]
    assert len(found) == 1, (type_, to, [(o.to, o.msg["type"]) for o in outs])
    return found[0]


def error_code(outs):
    return only(outs, "error").msg["code"]


def make_tag(st, sid="c1", callsign="DAL68", x=50.0, y=20.0, local="L1"):
    outs = send(st, sid, type="tag.create", local_id=local, callsign=callsign, x=x, y=y)
    return only(outs, "sightings.result").msg["matches"][local]


# --- connecting -------------------------------------------------------------

def test_open_says_hello_with_role(st):
    outs = st.open("c1", TWR)
    hello = only(outs, "hello", to="c1").msg
    assert (hello["role"], hello["name"]) == ("controller", "Tower Tom")


def test_connect_sends_snapshot_and_announces(st):
    outs = join(st, "c1", TWR, "irfd_twr", frequency="121.000")
    snap = only(outs, "snapshot", to="c1").msg
    assert snap["you"]["callsign"] == "IRFD_TWR"
    assert snap["unicom_frequency"] == "122.800"
    assert snap["active_profile"] == "default"
    joined = only(outs, "session.joined", to="all").msg["session"]
    assert joined == {"callsign": "IRFD_TWR", "frequency": "121.000", "name": "Tower Tom", "role": "controller"}


def test_observer_cannot_take_station(st):
    assert error_code(join(st, "c4", OBS, "IRFD_TWR")) == "role_not_allowed"


def test_duplicate_callsign_refused(st):
    join(st, "c1", TWR, "IRFD_TWR")
    assert error_code(join(st, "c2", APP, "IRFD_TWR")) == "callsign_taken"


def test_actions_need_connect_first(st):
    st.open("c1", TWR)
    assert error_code(send(st, "c1", type="assume", tag_id="x")) == "not_connected"


def test_cannot_connect_twice(st):
    join(st, "c1", TWR, "IRFD_TWR")
    assert error_code(send(st, "c1", type="connect", callsign="IRFD_GND")) == "already_connected"


def test_hidden_supervisor_listed_as_observer(st):
    outs = join(st, "c3", SUP, "SAM_SUP", hidden=True)
    assert only(outs, "session.joined").msg["session"]["callsign"] == "SAM_OBS"
    assert only(outs, "session.joined").msg["session"]["role"] == "observer"
    assert only(outs, "snapshot").msg["you"]["role"] == "supervisor"


def test_recipients(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", SUP, "SAM_SUP")
    st.open("c9", OBS)  # not connected yet: gets no broadcasts
    assert sorted(st.recipients("all")) == ["c1", "c3"]
    assert st.recipients("supervisors") == ["c3"]
    assert st.recipients("non_supervisors") == ["c1"]
    assert st.recipients("c1") == ["c1"]


# --- tags and sightings -----------------------------------------------------

def test_controller_creates_tag(st):
    join(st, "c1", TWR, "IRFD_TWR")
    outs = send(st, "c1", type="tag.create", local_id="L1", callsign="dal68", x=50, y=20)
    tag_id = only(outs, "sightings.result", to="c1").msg["matches"]["L1"]
    tag = only(outs, "tags.updated", to="all").msg["tags"][0]
    assert (tag["id"], tag["callsign"], tag["owner"]) == (tag_id, "DAL68", None)


def test_duplicate_live_callsign_refused(st):
    join(st, "c1", TWR, "IRFD_TWR")
    make_tag(st)
    assert error_code(send(st, "c1", type="tag.create", local_id="L2", callsign="DAL 68", x=1, y=1)) == "callsign_in_use"


def test_observer_cannot_create_tag(st):
    join(st, "c4", OBS, "WES_OBS")
    assert error_code(send(st, "c4", type="tag.create", local_id="L", callsign="X", x=0, y=0)) == "forbidden"


def test_sightings_move_tag_and_keep_it_alive(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c4", OBS, "WES_OBS")
    tag_id = make_tag(st, x=50, y=20)
    clock.t += 8
    outs = send(st, "c4", type="sightings", items=[{"local_id": "o1", "x": 50.5, "y": 20.0},
                                                   {"local_id": "o2", "x": 90, "y": 90}])
    assert only(outs, "sightings.result", to="c4").msg["matches"] == {"o1": tag_id}
    moved = only(outs, "tags.updated").msg["tags"][0]
    assert (moved["x"], moved["last_seen_by"]) == (50.5, "d4")
    clock.t += 8  # 16 s after creation but only 8 s since last sighting
    assert not [o for o in st.tick() if o.msg["type"] == "tags.dropped"]


def test_tag_dropped_when_nobody_sees_it(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    clock.t += TAG_DROP_S + 0.1
    assert only(st.tick(), "tags.dropped", to="all").msg["tag_ids"] == [tag_id]
    assert tag_id not in st.tags


def test_unknown_tag(st):
    join(st, "c1", TWR, "IRFD_TWR")
    assert error_code(send(st, "c1", type="assume", tag_id="nope")) == "no_such_tag"


def test_edit_and_remove(st):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    outs = send(st, "c1", type="tag.edit", tag_id=tag_id, callsign="dal69")
    assert only(outs, "tags.updated").msg["tags"][0]["callsign"] == "DAL69"
    outs = send(st, "c1", type="tag.remove", tag_id=tag_id)
    assert only(outs, "tags.dropped").msg["tag_ids"] == [tag_id]


# --- ownership and handoffs -------------------------------------------------

def test_assume_offer_accept(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c2", APP, "IRFD_APP")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    outs = send(st, "c1", type="handoff.offer", tag_id=tag_id, to_station="irfd_app")
    assert only(outs, "tags.updated").msg["tags"][0]["offer_to"] == "IRFD_APP"
    outs = send(st, "c2", type="handoff.accept", tag_id=tag_id)
    assert only(outs, "tags.updated").msg["tags"][0]["owner"] == "IRFD_APP"


def test_offer_to_offline_station_refused_unicom_allowed(st):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    assert error_code(send(st, "c1", type="handoff.offer", tag_id=tag_id, to_station="IBTH_CTR")) == "bad_target"
    outs = send(st, "c1", type="handoff.offer", tag_id=tag_id, to_station="UNICOM")
    assert only(outs, "tags.updated").msg["tags"][0]["owner"] is None


def test_offer_expires_on_tick(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c2", APP, "IRFD_APP")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    send(st, "c1", type="handoff.offer", tag_id=tag_id, to_station="IRFD_APP")
    # keep the tag alive so only the offer expires
    clock.t += HANDOFF_TIMEOUT_S / 2
    send(st, "c1", type="sightings", items=[{"local_id": "a", "x": 50, "y": 20}])
    clock.t += HANDOFF_TIMEOUT_S / 2 + 1
    send(st, "c1", type="sightings", items=[{"local_id": "a", "x": 50, "y": 20}])
    tag = only(st.tick(), "tags.updated").msg["tags"][0]
    assert (tag["owner"], tag["offer_to"]) == ("IRFD_TWR", None)


def test_disconnect_releases_owned_tags_and_offers(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c2", APP, "IRFD_APP")
    owned = make_tag(st, callsign="AAA1", local="L1")
    offered = make_tag(st, callsign="BBB2", local="L2")
    send(st, "c1", type="assume", tag_id=owned)
    send(st, "c2", type="assume", tag_id=offered)
    send(st, "c2", type="handoff.offer", tag_id=offered, to_station="IRFD_TWR")
    outs = send(st, "c1", type="disconnect")
    assert only(outs, "session.left").msg["callsign"] == "IRFD_TWR"
    assert st.tags[owned].owner is None
    assert (st.tags[offered].owner, st.tags[offered].offer_to) == ("IRFD_APP", None)
    assert st.sessions["c1"].callsign is None  # socket stays open, can connect again


def test_dropped_connection_keeps_station_for_grace_period(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    st.close("c1")
    assert error_code(join(st, "c2", APP, "IRFD_TWR")) == "callsign_taken"
    # same person reconnects on a new socket: takes the station back, keeps ownership
    outs = join(st, "c5", TWR, "IRFD_TWR")
    assert only(outs, "session.updated").msg["session"]["callsign"] == "IRFD_TWR"
    assert "c1" not in st.sessions
    assert st.tags[tag_id].owner == "IRFD_TWR"


def test_grace_period_expiry_frees_station(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    st.close("c1")
    clock.t += SESSION_GRACE_S + 1
    assert only(st.tick(), "session.left").msg["callsign"] == "IRFD_TWR"
    assert "c1" not in st.sessions


# --- wallops ----------------------------------------------------------------

FP_TEXT = "Discord: <@99>\nRoblox: QuestShard\nCallsign: DAL68\nAircraft Type: A359"


def test_wallop_flow(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", SUP, "SAM_SUP")
    st.upsert_flight_plan(parse_flight_plan(FP_TEXT), "Quest", "questshard")
    tag_id = make_tag(st)
    outs = send(st, "c1", type="wallop.create", tag_id=tag_id, reason="not following instructions")
    w = only(outs, "wallop.new", to="supervisors").msg["wallop"]
    assert w["station"] == "IRFD_TWR"
    assert (w["reporter_name"], w["reporter_username"]) == ("Tower Tom", "tomtwr")
    assert (w["pilot_name"], w["pilot_username"], w["pilot_roblox"]) == ("Quest", "questshard", "QuestShard")
    assert w["fir"] == st.world.airspace.fir_at(50.0, 20.0)
    assert only(outs, "tags.updated").msg["tags"][0]["walloped"] is True

    outs = send(st, "c3", type="wallop.ack", wallop_id=w["id"])
    assert only(outs, "wallop.updated", to="supervisors").msg["wallop"]["status"] == "acknowledged"
    outs = send(st, "c3", type="wallop.resolve", wallop_id=w["id"])
    assert only(outs, "wallop.updated").msg["wallop"]["status"] == "resolved"
    assert only(outs, "tags.updated").msg["tags"][0]["walloped"] is False


def test_controller_cannot_handle_wallops(st):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    w_id = only(send(st, "c1", type="wallop.create", tag_id=tag_id), "wallop.new").msg["wallop"]["id"]
    assert error_code(send(st, "c1", type="wallop.resolve", wallop_id=w_id)) == "forbidden"


def test_open_wallop_survives_drop_and_retag_flashes_again(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    send(st, "c1", type="wallop.create", tag_id=tag_id)
    clock.t += TAG_DROP_S + 1
    st.tick()
    assert len(st.wallops) == 1
    outs = send(st, "c1", type="tag.create", local_id="L9", callsign="DAL 68", x=1, y=1)
    assert only(outs, "tags.updated").msg["tags"][0]["walloped"] is True


def test_wallops_in_snapshot_only_for_supervisors(st):
    join(st, "c1", TWR, "IRFD_TWR")
    send(st, "c1", type="wallop.create", tag_id=make_tag(st))
    assert only(join(st, "c2", APP, "IRFD_APP"), "snapshot").msg["wallops"] == []
    assert len(only(join(st, "c3", SUP, "SAM_SUP"), "snapshot").msg["wallops"]) == 1


# --- flight plans -----------------------------------------------------------

def test_flight_plan_identity_only_for_supervisors(st):
    outs = st.upsert_flight_plan(parse_flight_plan(FP_TEXT), "Quest", "questshard")
    sup = only(outs, "fp.updated", to="supervisors").msg["plan"]
    rest = only(outs, "fp.updated", to="non_supervisors").msg["plan"]
    assert (sup["pilot_name"], sup["roblox"], sup["discord_id"]) == ("Quest", "QuestShard", "99")
    assert "roblox" not in rest and "pilot_name" not in rest and "discord_id" not in rest
    assert rest["aircraft_type"] == "A359" and rest["key"] == "DAL68"


def test_flight_plans_in_snapshot_and_expire(st, clock):
    st.upsert_flight_plan(parse_flight_plan(FP_TEXT), None, None)
    snap = only(join(st, "c1", TWR, "IRFD_TWR"), "snapshot").msg
    assert [p["key"] for p in snap["flight_plans"]] == ["DAL68"]
    clock.t += FP_EXPIRY_S + 1
    st.tick()
    assert st.plans == {}


# --- supervisor tools -------------------------------------------------------

def test_profile_set(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", SUP, "SAM_SUP")
    assert error_code(send(st, "c1", type="profile.set", profile_id="event")) == "forbidden"
    assert error_code(send(st, "c3", type="profile.set", profile_id="nope")) == "bad_profile"
    outs = send(st, "c3", type="profile.set", profile_id="event")
    assert only(outs, "profile.changed", to="all").msg["profile_id"] == "event"


def test_force_disconnect(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", SUP, "SAM_SUP")
    assert error_code(send(st, "c1", type="force_disconnect", callsign="SAM_SUP")) == "forbidden"
    outs = send(st, "c3", type="force_disconnect", callsign="irfd_twr")
    kicked = only(outs, "kicked", to="c1")
    assert kicked.close and kicked.msg["reason"] == "forced"
    assert only(outs, "session.left").msg["callsign"] == "IRFD_TWR"
    assert "c1" not in st.sessions


def test_losing_controller_role_kicks_from_station(st):
    join(st, "c1", TWR, "IRFD_TWR")
    outs = st.update_role("d1", Role.OBSERVER)
    assert only(outs, "kicked", to="c1").msg["reason"] == "role_removed"
    assert only(outs, "session.left").msg["callsign"] == "IRFD_TWR"


def test_role_change_that_still_fits_keeps_session(st):
    join(st, "c1", TWR, "IRFD_TWR")
    outs = st.update_role("d1", Role.SUPERVISOR)
    assert not [o for o in outs if o.msg["type"] == "kicked"]
    assert st.sessions["c1"].identity.role is Role.SUPERVISOR
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/Scripts/python -m pytest tests/relay/test_state.py -q`
Expected: FAIL (`ModuleNotFoundError`, module not written yet)

- [ ] **Step 3: Implement**

`src/vector365/relay/identity.py`:

```python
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
```

- [ ] **Step 4: Implement**

`src/vector365/relay/state.py`:

```python
"""In-memory relay state and rules (spec sections 6, 9, 10, 11).

No networking here. Every public method returns the messages to send as
Out(to, msg, close), where `to` is a connection id or one of:
  "all"              every connected session (callsign set, socket open)
  "supervisors"      connected sessions with the supervisor role
  "non_supervisors"  every other connected session
Use recipients(to) to turn that into connection ids.

Messages sent to overlays:
  hello            {discord_id, name, role}                       on socket open
  snapshot         {you, sessions, tags, wallops, flight_plans, profiles, active_profile, unicom_frequency}
  session.joined / session.updated   {session}
  session.left     {callsign}
  tags.updated     {tags: [tag]}
  tags.dropped     {tag_ids: [id]}
  sightings.result {matches: {local_id: tag_id}}
  wallop.new / wallop.updated        {wallop}                     supervisors only
  fp.updated       {plan}                                         pilot identity for supervisors only
  profile.changed  {profile_id}
  kicked           {reason}                                       then the socket is closed
  error            {code, message}
"""
from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Callable

from vector365.shared.flightplan import FlightPlan, normalise_callsign
from vector365.shared.matching import match_sightings
from vector365.shared.roles import Role, allowed
from vector365.shared.stations import Kind, parse_callsign, validate_connect
from vector365.shared.tags import (
    UNICOM,
    Actor,
    Tag,
    TagError,
    accept_handoff,
    assume,
    create_tag,
    edit_callsign,
    expire_offers,
    offer_handoff,
    refuse_handoff,
    release,
    remove_tag,
)
from vector365.shared.world import World

from .identity import Identity

TAG_DROP_S = 10.0
SESSION_GRACE_S = 120.0
FP_EXPIRY_S = 4 * 3600.0

Refused = TagError  # same "short error code" exception for every refused action

ERROR_MESSAGES = {
    "not_connected": "Connect to a station first.",
    "already_connected": "You are already connected.",
    "bad_callsign": "That callsign isn't valid.",
    "role_not_allowed": "Your role can't use that callsign.",
    "unknown_airport": "Unknown airport.",
    "callsign_taken": "Someone already holds that callsign.",
    "callsign_in_use": "There's already a tag with that callsign.",
    "forbidden": "Your role can't do that.",
    "no_such_tag": "That tag no longer exists.",
    "no_such_wallop": "That wallop no longer exists.",
    "no_such_session": "Nobody is connected with that callsign.",
    "already_owned": "Someone already owns that aircraft.",
    "not_owner": "You don't own that aircraft.",
    "not_owned": "Assume the aircraft first.",
    "bad_target": "That station isn't online.",
    "not_offered_to_you": "That handoff isn't for you.",
    "offer_expired": "That handoff offer timed out.",
    "already_resolved": "That wallop is already resolved.",
    "bad_profile": "Unknown rules profile.",
}


@dataclass(frozen=True)
class Out:
    to: str
    msg: dict
    close: bool = False


def _error(sid: str, code: str) -> Out:
    return Out(sid, {"type": "error", "code": code, "message": ERROR_MESSAGES.get(code, code)})


@dataclass
class Session:
    sid: str
    identity: Identity
    callsign: str | None = None
    frequency: str = ""
    hidden: bool = False
    connected_at: float = 0.0
    disconnected_at: float | None = None

    @property
    def station(self) -> str | None:
        if self.callsign and parse_callsign(self.callsign).kind is Kind.STATION:
            return self.callsign
        return None

    @property
    def is_supervisor(self) -> bool:
        return self.identity.role is Role.SUPERVISOR

    def actor(self) -> Actor:
        return Actor(self.identity.discord_id, self.identity.role, self.station)

    def public(self) -> dict:
        """How everyone else sees this session (hidden supervisors look like observers)."""
        role, callsign = self.identity.role, self.callsign
        if self.hidden and role is Role.SUPERVISOR:
            role = Role.CONTROLLER if self.station else Role.OBSERVER
            if callsign and callsign.endswith("_SUP"):
                callsign = callsign[:-4] + "_OBS"
        return {"callsign": callsign, "frequency": self.frequency, "name": self.identity.display_name,
                "role": str(role)}


@dataclass
class Wallop:
    id: str
    callsign: str
    reason: str
    station: str
    fir: str | None
    reporter_name: str
    reporter_username: str
    pilot_name: str | None
    pilot_username: str | None
    pilot_roblox: str | None
    created_at: float
    status: str = "open"  # open | acknowledged | resolved
    handled_by: str | None = None

    @property
    def is_open(self) -> bool:
        return self.status != "resolved"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StoredPlan:
    plan: FlightPlan
    pilot_name: str | None
    pilot_username: str | None
    posted_at: float

    def to_dict(self, include_identity: bool) -> dict:
        d = asdict(self.plan)
        d["key"] = self.plan.key
        d["posted_at"] = self.posted_at
        if include_identity:
            d["pilot_name"] = self.pilot_name
            d["pilot_username"] = self.pilot_username
        else:
            d.pop("roblox")
            d.pop("discord_id")
        return d


def _tag_dict(tag: Tag) -> dict:
    return asdict(tag)


class RelayState:
    def __init__(self, world: World, profiles: dict, clock: Callable[[], float] = time.time,
                 new_id: Callable[[], str] | None = None):
        self.world = world
        self.profiles = {p["id"]: p for p in profiles["profiles"]}
        self.active_profile = profiles["active"]
        self.clock = clock
        self._new_id = new_id or (lambda: uuid.uuid4().hex[:12])
        self._known_airports = set(world.airports)
        self.sessions: dict[str, Session] = {}
        self.tags: dict[str, Tag] = {}
        self.wallops: dict[str, Wallop] = {}
        self.plans: dict[str, StoredPlan] = {}

    # --- recipients ----------------------------------------------------------

    def _live(self) -> list[Session]:
        return [s for s in self.sessions.values() if s.callsign and s.disconnected_at is None]

    def recipients(self, to: str) -> list[str]:
        if to == "all":
            return [s.sid for s in self._live()]
        if to == "supervisors":
            return [s.sid for s in self._live() if s.is_supervisor]
        if to == "non_supervisors":
            return [s.sid for s in self._live() if not s.is_supervisor]
        return [to]

    # --- connection lifecycle ------------------------------------------------

    def open(self, sid: str, identity: Identity) -> list[Out]:
        self.sessions[sid] = Session(sid, identity)
        return [Out(sid, {"type": "hello", "discord_id": identity.discord_id,
                          "name": identity.display_name, "role": str(identity.role)})]

    def close(self, sid: str) -> list[Out]:
        """The socket dropped. A connected station is kept for SESSION_GRACE_S."""
        session = self.sessions.get(sid)
        if session is None:
            return []
        if session.callsign is None:
            del self.sessions[sid]
        else:
            session.disconnected_at = self.clock()
        return []

    def handle(self, sid: str, msg) -> list[Out]:
        session = self.sessions[sid]
        if msg.type != "connect" and session.callsign is None:
            return [_error(sid, "not_connected")]
        handler = getattr(self, "_on_" + msg.type.replace(".", "_"))
        try:
            return handler(session, msg)
        except TagError as e:
            return [_error(sid, e.code)]

    def tick(self) -> list[Out]:
        now = self.clock()
        outs: list[Out] = []
        dropped = [t.id for t in self.tags.values() if now - t.last_seen > TAG_DROP_S]
        for tag_id in dropped:
            del self.tags[tag_id]
        if dropped:
            outs.append(Out("all", {"type": "tags.dropped", "tag_ids": dropped}))
        expired = expire_offers(list(self.tags.values()), now)
        outs += self._store_tags(expired)
        for session in list(self.sessions.values()):
            if session.disconnected_at is not None and now - session.disconnected_at > SESSION_GRACE_S:
                outs += self._end_session(session, keep_socket=False)
        for key in [k for k, p in self.plans.items() if now - p.posted_at > FP_EXPIRY_S]:
            del self.plans[key]
        return outs

    # --- helpers -------------------------------------------------------------

    def _store_tags(self, tags: list[Tag]) -> list[Out]:
        for tag in tags:
            self.tags[tag.id] = tag
        if not tags:
            return []
        return [Out("all", {"type": "tags.updated", "tags": [_tag_dict(t) for t in tags]})]

    def _get_tag(self, tag_id: str) -> Tag:
        if tag_id not in self.tags:
            raise Refused("no_such_tag")
        return self.tags[tag_id]

    def _require(self, session: Session, action: str) -> None:
        if not allowed(session.identity.role, action):
            raise Refused("forbidden")

    def _callsign_in_use(self, callsign: str, except_id: str | None = None) -> bool:
        key = normalise_callsign(callsign)
        return any(normalise_callsign(t.callsign) == key and t.id != except_id for t in self.tags.values())

    def _has_open_wallop(self, callsign: str) -> bool:
        key = normalise_callsign(callsign)
        return any(w.is_open and normalise_callsign(w.callsign) == key for w in self.wallops.values())

    def _end_session(self, session: Session, keep_socket: bool) -> list[Out]:
        """Free the session's station: announce it and release its tags."""
        outs: list[Out] = []
        station = session.station
        public_callsign = session.public()["callsign"]
        if session.callsign:
            outs.append(Out("all", {"type": "session.left", "callsign": public_callsign}))
        if station:
            changed = []
            for tag in self.tags.values():
                if tag.owner == station:
                    changed.append(replace(tag, owner=None, offer_to=None, offer_at=None))
                elif tag.offer_to == station:
                    changed.append(replace(tag, offer_to=None, offer_at=None))
            outs += self._store_tags(changed)
        if keep_socket:
            self.sessions[session.sid] = Session(session.sid, session.identity)
        else:
            self.sessions.pop(session.sid, None)
        return outs

    def _snapshot(self, session: Session) -> dict:
        sup = session.is_supervisor
        you = session.public() | {"role": str(session.identity.role), "hidden": session.hidden,
                                  "discord_id": session.identity.discord_id}
        return {
            "type": "snapshot",
            "you": you,
            "sessions": [s.public() for s in self.sessions.values() if s.callsign],
            "tags": [_tag_dict(t) for t in self.tags.values()],
            "wallops": [w.to_dict() for w in self.wallops.values() if w.is_open] if sup else [],
            "flight_plans": [p.to_dict(sup) for p in self.plans.values()],
            "profiles": list(self.profiles.values()),
            "active_profile": self.active_profile,
            "unicom_frequency": self.world.unicom_frequency,
        }

    # --- message handlers ----------------------------------------------------

    def _on_connect(self, session: Session, msg) -> list[Out]:
        if session.callsign:
            raise Refused("already_connected")
        callsign = msg.callsign.strip().upper()
        me = session.identity.discord_id
        taken = {s.callsign for s in self.sessions.values()
                 if s is not session and s.callsign and s.identity.discord_id != me}
        code = validate_connect(session.identity.role, callsign, self._known_airports, taken)
        if code:
            raise Refused(code)
        outs: list[Out] = []
        replaced = False
        for other in list(self.sessions.values()):
            if other is not session and other.callsign == callsign and other.identity.discord_id == me:
                if other.disconnected_at is None:
                    outs.append(Out(other.sid, {"type": "kicked", "reason": "replaced"}, close=True))
                del self.sessions[other.sid]
                replaced = True
        session.callsign = callsign
        session.frequency = msg.frequency.strip()
        session.hidden = msg.hidden and session.is_supervisor
        session.connected_at = self.clock()
        session.disconnected_at = None
        outs.append(Out(session.sid, self._snapshot(session)))
        outs.append(Out("all", {"type": "session.updated" if replaced else "session.joined",
                                "session": session.public()}))
        return outs

    def _on_disconnect(self, session: Session, msg) -> list[Out]:
        return self._end_session(session, keep_socket=True)

    def _on_heartbeat(self, session: Session, msg) -> list[Out]:
        return []

    def _on_sightings(self, session: Session, msg) -> list[Out]:
        self._require(session, "sightings")
        now = self.clock()
        matches = match_sightings({t.id: (t.x, t.y) for t in self.tags.values()},
                                  [(s.local_id, s.x, s.y) for s in msg.items])
        by_local = {s.local_id: s for s in msg.items}
        moved = [replace(self.tags[tag_id], x=by_local[local].x, y=by_local[local].y, last_seen=now,
                         last_seen_by=session.identity.discord_id)
                 for local, tag_id in matches.items()]
        return [Out(session.sid, {"type": "sightings.result", "matches": matches})] + self._store_tags(moved)

    def _on_tag_create(self, session: Session, msg) -> list[Out]:
        if self._callsign_in_use(msg.callsign):
            raise Refused("callsign_in_use")
        tag = create_tag(session.actor(), self._new_id(), msg.callsign, msg.x, msg.y, self.clock())
        tag = replace(tag, walloped=self._has_open_wallop(tag.callsign))
        return ([Out(session.sid, {"type": "sightings.result", "matches": {msg.local_id: tag.id}})]
                + self._store_tags([tag]))

    def _on_tag_edit(self, session: Session, msg) -> list[Out]:
        tag = edit_callsign(session.actor(), self._get_tag(msg.tag_id), msg.callsign)
        if self._callsign_in_use(tag.callsign, except_id=tag.id):
            raise Refused("callsign_in_use")
        return self._store_tags([replace(tag, walloped=self._has_open_wallop(tag.callsign))])

    def _on_tag_remove(self, session: Session, msg) -> list[Out]:
        remove_tag(session.actor(), self._get_tag(msg.tag_id))
        del self.tags[msg.tag_id]
        return [Out("all", {"type": "tags.dropped", "tag_ids": [msg.tag_id]})]

    def _on_assume(self, session: Session, msg) -> list[Out]:
        return self._store_tags([assume(session.actor(), self._get_tag(msg.tag_id))])

    def _on_release(self, session: Session, msg) -> list[Out]:
        return self._store_tags([release(session.actor(), self._get_tag(msg.tag_id))])

    def _on_handoff_offer(self, session: Session, msg) -> list[Out]:
        tag = self._get_tag(msg.tag_id)
        target = msg.to_station.strip().upper()
        if target != UNICOM and target not in {s.station for s in self._live() if s.station}:
            raise Refused("bad_target")
        return self._store_tags([offer_handoff(session.actor(), tag, target, self.clock())])

    def _on_handoff_accept(self, session: Session, msg) -> list[Out]:
        return self._store_tags([accept_handoff(session.actor(), self._get_tag(msg.tag_id), self.clock())])

    def _on_handoff_refuse(self, session: Session, msg) -> list[Out]:
        return self._store_tags([refuse_handoff(session.actor(), self._get_tag(msg.tag_id))])

    def _on_wallop_create(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.create")
        tag = self._get_tag(msg.tag_id)
        plan = self.plans.get(normalise_callsign(tag.callsign))
        wallop = Wallop(
            id=self._new_id(), callsign=tag.callsign, reason=msg.reason.strip(),
            station=session.callsign, fir=self.world.airspace.fir_at(tag.x, tag.y),
            reporter_name=session.identity.display_name, reporter_username=session.identity.username,
            pilot_name=plan.pilot_name if plan else None,
            pilot_username=plan.pilot_username if plan else None,
            pilot_roblox=(plan.plan.roblox or None) if plan else None,
            created_at=self.clock(),
        )
        self.wallops[wallop.id] = wallop
        return ([Out("supervisors", {"type": "wallop.new", "wallop": wallop.to_dict()})]
                + self._store_tags([replace(tag, walloped=True)]))

    def _get_wallop(self, wallop_id: str) -> Wallop:
        if wallop_id not in self.wallops:
            raise Refused("no_such_wallop")
        return self.wallops[wallop_id]

    def _on_wallop_ack(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.ack")
        wallop = self._get_wallop(msg.wallop_id)
        if not wallop.is_open:
            raise Refused("already_resolved")
        wallop.status = "acknowledged"
        wallop.handled_by = session.identity.display_name
        return [Out("supervisors", {"type": "wallop.updated", "wallop": wallop.to_dict()})]

    def _on_wallop_resolve(self, session: Session, msg) -> list[Out]:
        self._require(session, "wallop.resolve")
        wallop = self._get_wallop(msg.wallop_id)
        if not wallop.is_open:
            raise Refused("already_resolved")
        wallop.status = "resolved"
        wallop.handled_by = session.identity.display_name
        outs = [Out("supervisors", {"type": "wallop.updated", "wallop": wallop.to_dict()})]
        if not self._has_open_wallop(wallop.callsign):
            key = normalise_callsign(wallop.callsign)
            outs += self._store_tags([replace(t, walloped=False) for t in self.tags.values()
                                      if normalise_callsign(t.callsign) == key and t.walloped])
        return outs

    def _on_profile_set(self, session: Session, msg) -> list[Out]:
        self._require(session, "profile.set")
        if msg.profile_id not in self.profiles:
            raise Refused("bad_profile")
        self.active_profile = msg.profile_id
        return [Out("all", {"type": "profile.changed", "profile_id": msg.profile_id})]

    def _on_force_disconnect(self, session: Session, msg) -> list[Out]:
        self._require(session, "force_disconnect")
        callsign = msg.callsign.strip().upper()
        target = next((s for s in self.sessions.values() if s.callsign == callsign), None)
        if target is None:
            raise Refused("no_such_session")
        outs = [Out(target.sid, {"type": "kicked", "reason": "forced"}, close=True)]
        return outs + self._end_session(target, keep_socket=False)

    # --- events from outside the sockets -------------------------------------

    def upsert_flight_plan(self, plan: FlightPlan, pilot_name: str | None, pilot_username: str | None) -> list[Out]:
        stored = StoredPlan(plan, pilot_name, pilot_username, self.clock())
        self.plans[plan.key] = stored
        return [Out("supervisors", {"type": "fp.updated", "plan": stored.to_dict(True)}),
                Out("non_supervisors", {"type": "fp.updated", "plan": stored.to_dict(False)})]

    def update_role(self, discord_id: str, role: Role) -> list[Out]:
        outs: list[Out] = []
        for session in [s for s in self.sessions.values() if s.identity.discord_id == discord_id]:
            if session.identity.role is role:
                continue
            session.identity = replace(session.identity, role=role)
            if not session.callsign:
                continue
            if validate_connect(role, session.callsign, self._known_airports, set()) is not None:
                outs.append(Out(session.sid, {"type": "kicked", "reason": "role_removed"}, close=True))
                outs += self._end_session(session, keep_socket=False)
            else:
                session.hidden = session.hidden and session.is_supervisor
                outs.append(Out("all", {"type": "session.updated", "session": session.public()}))
        return outs

    def connected_discord_ids(self) -> set[str]:
        return {s.identity.discord_id for s in self.sessions.values()}
```

- [ ] **Step 5: Implement**

`src/vector365/data/rules_profiles.json`:

```json
{
 "profiles": [
  {"id": "default", "name": "Default", "splits": ""}
 ],
 "active": "default"
}
```

- [ ] **Step 6: Run to verify pass**

Run: `.venv/Scripts/python -m pytest tests/relay/test_state.py -q`
Expected: 31 passed

### Task 3: Settings, login tokens and Discord sign-in

HMAC-signed 7-day tokens, Discord OAuth2 login routes (`identify guilds.members.read`), role mapping from configured role ids, and a dev-only token route for local testing.

**Files:** `tests/relay/test_auth.py`, `src/vector365/relay/config.py`, `src/vector365/relay/auth.py`

- [ ] **Step 1: Write the failing tests**

`tests/relay/test_auth.py`:

```python
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vector365.relay.auth import TokenSigner, auth_router, identity_from_member, role_from_member
from vector365.relay.config import Settings
from vector365.relay.identity import Identity
from vector365.shared.roles import Role

SETTINGS = Settings(
    session_secret="test-secret", public_url="https://relay.example", discord_client_id="cid",
    discord_client_secret="csecret", discord_guild_id="g1", controller_role_ids=frozenset({"r-ctl"}),
    supervisor_role_ids=frozenset({"r-sup"}), bot_token="", fp_channel_id="", dev_auth=False,
)
MEMBER = {"nick": "Tom (TWR)", "roles": ["r-ctl", "other"],
          "user": {"id": "42", "username": "tomtwr", "global_name": "Tom"}}


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


# --- tokens -----------------------------------------------------------------

def test_token_round_trip():
    clock = Clock()
    signer = TokenSigner("s", clock=clock)
    ident = Identity("42", "Tom", "tomtwr", Role.CONTROLLER)
    assert signer.verify(signer.sign(ident)) == ident


def test_tampered_or_foreign_token_rejected():
    signer = TokenSigner("s")
    token = signer.sign(Identity("42", "Tom", "tomtwr", Role.CONTROLLER))
    body, sig = token.split(".")
    assert signer.verify(body + "." + sig[:-2] + "AA") is None
    assert TokenSigner("other-secret").verify(token) is None
    assert signer.verify("garbage") is None


def test_token_expires_after_seven_days():
    clock = Clock()
    signer = TokenSigner("s", clock=clock)
    token = signer.sign(Identity("42", "Tom", "tomtwr", Role.OBSERVER))
    clock.t += 7 * 86400 + 1
    assert signer.verify(token) is None


def test_state_round_trip_and_tamper():
    signer = TokenSigner("s")
    state = signer.sign_state(51234)
    assert signer.verify_state(state) == 51234
    assert signer.verify_state(state + "x") is None


# --- role mapping -----------------------------------------------------------

@pytest.mark.parametrize("roles,expected", [
    (["r-ctl"], Role.CONTROLLER),
    (["r-ctl", "r-sup"], Role.SUPERVISOR),
    ([], Role.OBSERVER),
])
def test_role_from_member(roles, expected):
    assert role_from_member({"roles": roles}, SETTINGS) is expected


def test_identity_prefers_server_nickname():
    ident = identity_from_member(MEMBER, Role.CONTROLLER)
    assert ident == Identity("42", "Tom (TWR)", "tomtwr", Role.CONTROLLER)
    no_nick = {**MEMBER, "nick": None}
    assert identity_from_member(no_nick, Role.CONTROLLER).display_name == "Tom"


# --- login routes -----------------------------------------------------------

class FakeDiscord:
    def __init__(self, member):
        self.member = member
        self.exchanged = []

    async def exchange_code(self, code, redirect_uri):
        self.exchanged.append((code, redirect_uri))
        return "user-access-token"

    async def member_via_user(self, access_token, guild_id):
        assert (access_token, guild_id) == ("user-access-token", "g1")
        return self.member

    async def member_via_bot(self, guild_id, user_id):
        return self.member


def client_for(member, settings=SETTINGS):
    signer = TokenSigner(settings.session_secret)
    app = FastAPI()
    discord = FakeDiscord(member)
    app.include_router(auth_router(settings, signer, discord))
    return TestClient(app), signer, discord


def test_login_redirects_to_discord_with_state():
    client, signer, _ = client_for(MEMBER)
    resp = client.get("/auth/login", params={"port": 51234}, follow_redirects=False)
    assert resp.status_code == 307
    url = urlparse(resp.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "discord.com"
    assert q["client_id"] == ["cid"]
    assert q["scope"] == ["identify guilds.members.read"]
    assert q["redirect_uri"] == ["https://relay.example/auth/callback"]
    assert signer.verify_state(q["state"][0]) == 51234


def test_callback_hands_token_to_local_app():
    client, signer, discord = client_for(MEMBER)
    state = signer.sign_state(51234)
    resp = client.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert resp.status_code == 307
    url = urlparse(resp.headers["location"])
    assert (url.scheme, url.netloc, url.path) == ("http", "127.0.0.1:51234", "/callback")
    ident = signer.verify(parse_qs(url.query)["token"][0])
    assert ident == Identity("42", "Tom (TWR)", "tomtwr", Role.CONTROLLER)
    assert discord.exchanged == [("abc", "https://relay.example/auth/callback")]


def test_callback_bad_state():
    client, _, _ = client_for(MEMBER)
    resp = client.get("/auth/callback", params={"code": "abc", "state": "forged"}, follow_redirects=False)
    assert resp.status_code == 400


def test_callback_not_in_server():
    client, signer, _ = client_for(None)
    resp = client.get("/auth/callback", params={"code": "abc", "state": signer.sign_state(5000)},
                      follow_redirects=False)
    assert resp.status_code == 403
    assert "server" in resp.text


def test_dev_token_only_when_enabled():
    client, _, _ = client_for(MEMBER)
    assert client.get("/auth/dev-token", params={"discord_id": "1", "name": "A", "role": "controller"}).status_code == 404
    dev = Settings(**{**SETTINGS.__dict__, "dev_auth": True})
    client, signer, _ = client_for(MEMBER, dev)
    resp = client.get("/auth/dev-token", params={"discord_id": "1", "name": "A", "role": "supervisor"})
    assert signer.verify(resp.json()["token"]) == Identity("1", "A", "A", Role.SUPERVISOR)
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/Scripts/python -m pytest tests/relay/test_auth.py -q`
Expected: FAIL (`ModuleNotFoundError`, module not written yet)

- [ ] **Step 3: Implement**

`src/vector365/relay/config.py`:

```python
"""Relay settings, read from environment variables.

  RELAY_SESSION_SECRET          long random string used to sign login tokens (required)
  RELAY_PUBLIC_URL              e.g. https://vector365-relay.up.railway.app (no trailing slash)
  DISCORD_CLIENT_ID             Discord application's OAuth2 client id
  DISCORD_CLIENT_SECRET         Discord application's OAuth2 client secret
  DISCORD_GUILD_ID              your community server's id
  DISCORD_CONTROLLER_ROLE_IDS   comma-separated role ids that count as Controller
  DISCORD_SUPERVISOR_ROLE_IDS   comma-separated role ids that count as Supervisor
  DISCORD_BOT_TOKEN             bot token (flight-plan reader + role refresh); optional
  DISCORD_FP_CHANNEL_ID         flight-plan channel id; optional
  RELAY_DEV_AUTH                "1" to enable /auth/dev-token for local testing (never in production)
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _ids(value: str) -> frozenset[str]:
    return frozenset(v.strip() for v in value.split(",") if v.strip())


@dataclass(frozen=True)
class Settings:
    session_secret: str
    public_url: str
    discord_client_id: str
    discord_client_secret: str
    discord_guild_id: str
    controller_role_ids: frozenset[str]
    supervisor_role_ids: frozenset[str]
    bot_token: str
    fp_channel_id: str
    dev_auth: bool

    @property
    def redirect_uri(self) -> str:
        return self.public_url.rstrip("/") + "/auth/callback"

    @classmethod
    def from_env(cls, env: dict | None = None) -> Settings:
        env = os.environ if env is None else env
        dev = env.get("RELAY_DEV_AUTH", "") == "1"
        secret = env.get("RELAY_SESSION_SECRET", "")
        if not secret:
            if not dev:
                raise RuntimeError("RELAY_SESSION_SECRET must be set")
            secret = "dev-only-secret"
        return cls(
            session_secret=secret,
            public_url=env.get("RELAY_PUBLIC_URL", "http://127.0.0.1:8000"),
            discord_client_id=env.get("DISCORD_CLIENT_ID", ""),
            discord_client_secret=env.get("DISCORD_CLIENT_SECRET", ""),
            discord_guild_id=env.get("DISCORD_GUILD_ID", ""),
            controller_role_ids=_ids(env.get("DISCORD_CONTROLLER_ROLE_IDS", "")),
            supervisor_role_ids=_ids(env.get("DISCORD_SUPERVISOR_ROLE_IDS", "")),
            bot_token=env.get("DISCORD_BOT_TOKEN", ""),
            fp_channel_id=env.get("DISCORD_FP_CHANNEL_ID", ""),
            dev_auth=dev,
        )
```

- [ ] **Step 4: Implement**

`src/vector365/relay/auth.py`:

```python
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
                           "role": str(identity.role), "exp": self._clock() + TOKEN_TTL_S})

    def verify(self, token: str) -> Identity | None:
        p = self._open(token)
        if p is None or "id" not in p:
            return None
        try:
            return Identity(p["id"], p["name"], p["user"], Role(p["role"]))
        except (KeyError, ValueError):
            return None

    def sign_state(self, port: int) -> str:
        return self._seal({"port": port, "n": secrets.token_hex(8), "exp": self._clock() + STATE_TTL_S})

    def verify_state(self, state: str) -> int | None:
        p = self._open(state)
        return p.get("port") if p else None


def role_from_member(member: dict, settings: Settings) -> Role:
    roles = set(member.get("roles", []))
    if roles & settings.supervisor_role_ids:
        return Role.SUPERVISOR
    if roles & settings.controller_role_ids:
        return Role.CONTROLLER
    return Role.OBSERVER


def identity_from_member(member: dict, role: Role) -> Identity:
    user = member["user"]
    name = member.get("nick") or user.get("global_name") or user["username"]
    return Identity(str(user["id"]), name, user["username"], role)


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
        identity = identity_from_member(member, role_from_member(member, settings))
        token = signer.sign(identity)
        return RedirectResponse(f"http://127.0.0.1:{port}/callback?{urlencode({'token': token})}")

    @router.get("/auth/dev-token")
    async def dev_token(discord_id: str, name: str, role: Role):
        if not settings.dev_auth:
            raise HTTPException(status_code=404)
        return {"token": signer.sign(Identity(discord_id, name, name, role))}

    return router
```

- [ ] **Step 5: Run to verify pass**

Run: `.venv/Scripts/python -m pytest tests/relay/test_auth.py -q`
Expected: 13 passed

### Task 4: Websocket app and flight-plan bot

FastAPI app: `/health`, auth routes, and `/ws`, where the token is sent as `Authorization: Bearer <token>`, never in the URL, so it can't leak into logs. Also a 1 s tick loop, a 15-minute role refresh, and the discord.py flight-plan reader.

**Files:** `tests/relay/test_app.py`, `src/vector365/relay/fpbot.py`, `src/vector365/relay/app.py`, `src/vector365/relay/__main__.py`

- [ ] **Step 1: Write the failing tests**

`tests/relay/test_app.py`:

```python
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vector365.relay.app import create_app
from vector365.relay.config import Settings
from vector365.relay.fpbot import plan_from_message

DEV = Settings(
    session_secret="test", public_url="http://127.0.0.1:8000", discord_client_id="", discord_client_secret="",
    discord_guild_id="", controller_role_ids=frozenset(), supervisor_role_ids=frozenset(), bot_token="",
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
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/Scripts/python -m pytest tests/relay/test_app.py -q`
Expected: FAIL (`ModuleNotFoundError`, module not written yet)

- [ ] **Step 3: Implement**

`src/vector365/relay/fpbot.py`:

```python
"""Discord bot that reads the flight-plan channel (spec section 9).

Needs the Message Content privileged intent turned on for the bot in the Discord
developer portal, and permission to read the flight-plan channel.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from vector365.shared.flightplan import FlightPlan, parse_flight_plan

if TYPE_CHECKING:
    from .app import Hub
    from .config import Settings

log = logging.getLogger("vector365.fpbot")


def plan_from_message(content: str, mentions: list) -> tuple[FlightPlan, str | None, str | None] | None:
    """Parse a post. Returns (plan, pilot display name, pilot username) or None if it isn't a flight plan.
    `mentions` are objects with .id, .display_name and .name (discord.py Members/Users)."""
    plan = parse_flight_plan(content)
    if plan is None:
        if "callsign" in content.lower():
            log.info("post mentions a callsign but couldn't be read as a flight plan: %r", content[:200])
        return None
    pilot = next((m for m in mentions if plan.discord_id and str(m.id) == plan.discord_id), None)
    return plan, (pilot.display_name if pilot else None), (pilot.name if pilot else None)


async def run_fp_bot(settings: Settings, hub: Hub) -> None:
    import discord  # imported here so the rest of the relay works without the bot configured

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    channel_id = int(settings.fp_channel_id)

    async def handle(message) -> None:
        if message.channel.id != channel_id or message.author == client.user:
            return
        parsed = plan_from_message(message.content, list(message.mentions))
        if parsed:
            await hub.run(hub.state.upsert_flight_plan, *parsed)

    @client.event
    async def on_message(message):
        await handle(message)

    @client.event
    async def on_message_edit(before, after):
        await handle(after)

    await client.start(settings.bot_token)
```

- [ ] **Step 4: Implement**

`src/vector365/relay/app.py`:

```python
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

from .auth import DiscordApi, HttpDiscordApi, TokenSigner, auth_router, role_from_member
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
                role = role_from_member(member, settings) if member else Role.OBSERVER
                await hub.run(state.update_role, discord_id, role)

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
```

- [ ] **Step 5: Implement**

`src/vector365/relay/__main__.py`:

```python
"""Run the relay:  python -m vector365.relay   (listens on $PORT, default 8000)."""
import logging
import os

import uvicorn

from .app import create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # access_log off: websocket URLs carry the login token, which must not end up in logs.
    uvicorn.run(create_app(), host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")),
                access_log=False)


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: Run to verify pass**

Run: `.venv/Scripts/python -m pytest tests/relay -q`
Expected: all relay tests pass

### Task 5: Demo script and dependencies

A script that plays a flight through a running relay, plus relay dependencies in `pyproject.toml`.

**Files:** `tools/relay_demo.py`

- [ ] **Step 1: Implement**

`tools/relay_demo.py`:

```python
"""Play through a flight against a running relay and print what each person receives.

1. Start a local relay in dev mode (PowerShell):
       $env:RELAY_DEV_AUTH = "1"; .venv\\Scripts\\python -m vector365.relay
2. In another terminal:
       .venv\\Scripts\\python tools\\relay_demo.py            (or pass a relay URL)

Three fake users connect: IRFD_TWR, IRFD_APP and a supervisor. Tower tags DAL68,
assumes it, hands it off to Approach, Approach accepts, Tower wallops it and the
supervisor resolves the wallop. Nothing here talks to Discord or the game.
"""
from __future__ import annotations

import asyncio
import json
import sys
import urllib.parse
import urllib.request

import websockets

RELAY = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
WS = RELAY.replace("http", "ws", 1) + "/ws"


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


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 2: Update `pyproject.toml` dependencies**

```toml
dependencies = ["shapely>=2.0", "pydantic>=2.7"]

[project.optional-dependencies]
relay = ["fastapi>=0.115", "uvicorn[standard]>=0.30", "httpx>=0.27", "discord.py>=2.4"]
dev = ["pytest>=8", "fastapi>=0.115", "uvicorn[standard]>=0.30", "httpx>=0.27", "discord.py>=2.4"]
```

Run: `.venv/Scripts/python -m pip install -e ".[dev]"`

- [ ] **Step 3: Full suite and live demo**

Run: `.venv/Scripts/python -m pytest -q` → all pass.
Start the dev relay and run `tools/relay_demo.py`. Expected: three users connect; DAL68 is tagged, assumed, handed off and accepted, then walloped and resolved; after about 10 s every user gets `tags.dropped`. The relay log contains no tokens.
