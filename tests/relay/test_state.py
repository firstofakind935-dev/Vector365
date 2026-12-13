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
    assert joined == {"callsign": "IRFD_TWR", "frequency": "121.000", "name": "Tower Tom", "role": "controller",
                      "sup": False}


def test_observer_cannot_take_station(st):
    assert error_code(join(st, "c4", OBS, "IRFD_TWR")) == "role_not_allowed"


def test_position_the_airport_does_not_have_is_refused(st):
    assert error_code(join(st, "c1", TWR, "ILKL_GND")) == "no_such_station"
    assert only(join(st, "c2", TWR, "ILKL_TWR"), "snapshot")


def test_duplicate_callsign_refused(st):
    join(st, "c1", TWR, "IRFD_TWR")
    assert error_code(join(st, "c2", APP, "IRFD_TWR")) == "callsign_taken"


def test_actions_need_connect_first(st):
    st.open("c1", TWR)
    assert error_code(send(st, "c1", type="assume", tag_id="x")) == "not_connected"


def test_cannot_connect_twice(st):
    join(st, "c1", TWR, "IRFD_TWR")
    assert error_code(send(st, "c1", type="connect", callsign="IRFD_GND")) == "already_connected"


def test_supervisor_online_as_sup_is_listed_with_sup_flag(st):
    outs = join(st, "c3", SUP, "SAMSUP_SUP")
    pub = only(outs, "session.joined").msg["session"]
    assert (pub["callsign"], pub["role"], pub["sup"]) == ("SAMSUP_SUP", "supervisor", True)


def test_hidden_supervisor_is_not_listed_until_they_control(st):
    join(st, "c1", TWR, "IRFD_TWR")
    outs = join(st, "c3", SUP, "SAMSUP_SUP", hidden=True)
    assert not [o for o in outs if o.msg["type"] == "session.joined"]
    you = only(outs, "snapshot").msg["you"]
    assert (you["callsign"], you["role"], you["hidden"]) == ("SAMSUP_SUP", "supervisor", True)
    snap = only(join(st, "c2", APP, "IRFD_APP"), "snapshot").msg
    assert [s["callsign"] for s in snap["sessions"]] == ["IRFD_TWR", "IRFD_APP"]
    assert not [o for o in send(st, "c3", type="disconnect") if o.msg["type"] == "session.left"]
    pub = only(send(st, "c3", type="connect", callsign="IRFD_CTR", hidden=True), "session.joined").msg["session"]
    assert (pub["role"], pub["sup"]) == ("controller", False)     # controls as plain ATC


def test_visible_supervisor_on_station_has_sup_tag(st):
    pub = only(join(st, "c3", SUP, "IRFD_CTR"), "session.joined").msg["session"]
    assert (pub["callsign"], pub["sup"]) == ("IRFD_CTR", True)


def test_supervisor_switches_from_sup_to_station_without_disconnecting(st):
    join(st, "c3", SUP, "SAMSUP_SUP")
    outs = send(st, "c3", type="connect", callsign="IRFD_CTR")
    assert only(outs, "session.left").msg["callsign"] == "SAMSUP_SUP"
    assert only(outs, "session.joined").msg["session"]["callsign"] == "IRFD_CTR"
    assert error_code(send(st, "c3", type="connect", callsign="IRFD_TWR")) == "already_connected"


def test_hello_carries_username(st):
    assert only(st.open("c3", SUP), "hello").msg["username"] == "samsup"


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


def test_assign_and_clear_heading(st):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    outs = send(st, "c1", type="heading.assign", tag_id=tag_id, heading=270)
    assert only(outs, "tags.updated").msg["tags"][0]["heading"] == 270
    outs = send(st, "c1", type="heading.assign", tag_id=tag_id, heading=None)
    assert only(outs, "tags.updated").msg["tags"][0]["heading"] is None


def test_controller_leaving_clears_their_vectors(st):
    join(st, "c1", TWR, "IRFD_TWR")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    send(st, "c1", type="heading.assign", tag_id=tag_id, heading=90)
    outs = send(st, "c1", type="disconnect")
    tag = only(outs, "tags.updated").msg["tags"][0]
    assert tag["owner"] is None and tag["heading"] is None


def test_heading_out_of_range_is_malformed():
    import pydantic

    with pytest.raises(pydantic.ValidationError):
        parse_incoming({"type": "heading.assign", "tag_id": "t1", "heading": 400})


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


def test_supervisor_without_atc_role_cannot_take_a_station(st):
    no_atc = Identity("d9", "Sup NoAtc", "supno", Role.SUPERVISOR, can_control=False)
    assert error_code(join(st, "c9", no_atc, "IRFD_TWR")) == "no_atc_role"
    assert only(join(st, "c10", no_atc, "SAM_SUP"), "snapshot")


def test_losing_atc_role_kicks_supervisor_off_station(st):
    join(st, "c3", SUP, "IRFD_TWR")
    outs = st.update_role("d3", Role.SUPERVISOR, can_control=False)
    assert only(outs, "kicked", to="c3").msg["reason"] == "role_removed"


def test_supervisor_hides_and_shows_without_reconnecting(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", SUP, "SAMSUP_SUP")
    outs = send(st, "c3", type="visibility.set", hidden=True)
    assert only(outs, "session.left", to="all").msg["callsign"] == "SAMSUP_SUP"
    assert only(outs, "you.updated", to="c3").msg["hidden"] is True
    outs = send(st, "c3", type="visibility.set", hidden=False)
    assert only(outs, "session.joined").msg["session"]["sup"] is True
    send(st, "c3", type="connect", callsign="IRFD_CTR")
    outs = send(st, "c3", type="visibility.set", hidden=True)   # on a station: now plain ATC
    assert only(outs, "session.updated").msg["session"]["sup"] is False
    assert error_code(send(st, "c1", type="visibility.set", hidden=True)) == "forbidden"
