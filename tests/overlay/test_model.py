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


def test_supervisors_show_as_sup_rows_and_tags(world):
    sup_only = session("SAMSUP_SUP", name="Sam", role="supervisor") | {"sup": True}
    sup_ctr = session("IRFD_CTR", "124.850", name="Kim", role="supervisor") | {"sup": True}
    s = state(world, sessions=[sup_only, sup_ctr, session("SOME_OBS", role="observer")])
    rows = s.atc_rows("All ATC")
    assert [(r.callsign, r.name, r.sup) for r in rows[:2]] == [("SUP", "Sam", True), ("IRFD_CTR", "Kim", True)]
    assert rows[0].frequency == ""
    assert [r.callsign for r in s.atc_rows("Relevant")][0] == "SUP"
    assert [r.callsign for r in s.atc_rows("OBS")] == ["SOME_OBS"]


def test_my_sup_callsign_and_state(world):
    s = ClientState(world)
    s.apply({"type": "hello", "discord_id": "1", "name": "Sam", "username": "sam.sup_99", "role": "supervisor"})
    assert s.sup_callsign == "SAMSUP99_SUP" and not s.on_sup
    s.apply(snapshot("SAMSUP99_SUP", role="supervisor"))
    assert s.on_sup and s.station is None
    assert state(world, "IRFD_TWR", role="supervisor").on_sup is False
