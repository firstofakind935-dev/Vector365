import pytest

from vector365.shared.roles import Role
from vector365.shared.tags import (
    HANDOFF_TIMEOUT_S,
    Actor,
    TagError,
    accept_handoff,
    assign_heading,
    assume,
    create_tag,
    edit_callsign,
    expire_offers,
    offer_handoff,
    refuse_handoff,
    release,
    remove_tag,
)

TWR = Actor("1", Role.CONTROLLER, "IRFD_TWR")
APP = Actor("2", Role.CONTROLLER, "IRFD_APP")
SUP = Actor("3", Role.SUPERVISOR, None)
OBS = Actor("4", Role.OBSERVER, None)
OFFLINE = Actor("5", Role.CONTROLLER, None)


def new_tag(actor=TWR):
    return create_tag(actor, "t1", " dal68 ", 1.0, 2.0, now=100.0)


def code(exc):
    return exc.value.code


def test_create_uppercases_and_is_unassumed():
    tag = new_tag()
    assert (tag.callsign, tag.owner, tag.last_seen, tag.last_seen_by) == ("DAL68", None, 100.0, "1")


def test_observer_and_offline_controller_cannot_create():
    with pytest.raises(TagError) as e:
        new_tag(OBS)
    assert code(e) == "forbidden"
    with pytest.raises(TagError) as e:
        new_tag(OFFLINE)
    assert code(e) == "not_connected"


def test_supervisor_can_create_without_station():
    assert new_tag(SUP).callsign == "DAL68"


def test_blank_callsign_rejected():
    with pytest.raises(TagError) as e:
        create_tag(TWR, "t1", "   ", 0, 0, now=0)
    assert code(e) == "bad_callsign"


def test_assume_and_already_owned():
    tag = assume(TWR, new_tag())
    assert tag.owner == "IRFD_TWR"
    with pytest.raises(TagError) as e:
        assume(APP, tag)
    assert code(e) == "already_owned"


def test_supervisor_without_station_cannot_assume():
    with pytest.raises(TagError) as e:
        assume(SUP, new_tag())
    assert code(e) == "not_connected"


def test_full_handoff_accept():
    tag = assume(TWR, new_tag())
    tag = offer_handoff(TWR, tag, "irfd_app", now=200.0)
    assert (tag.offer_to, tag.offer_at) == ("IRFD_APP", 200.0)
    tag = accept_handoff(APP, tag, now=210.0)
    assert (tag.owner, tag.offer_to, tag.offer_at) == ("IRFD_APP", None, None)


def test_refuse_keeps_owner():
    tag = offer_handoff(TWR, assume(TWR, new_tag()), "IRFD_APP", now=200.0)
    tag = refuse_handoff(APP, tag)
    assert (tag.owner, tag.offer_to) == ("IRFD_TWR", None)


def test_only_target_can_accept_or_refuse():
    tag = offer_handoff(TWR, assume(TWR, new_tag()), "IRFD_APP", now=200.0)
    for fn in (lambda: accept_handoff(TWR, tag, now=201.0), lambda: refuse_handoff(SUP, tag)):
        with pytest.raises(TagError) as e:
            fn()
        assert code(e) == "not_offered_to_you"


def test_accept_after_timeout_fails():
    tag = offer_handoff(TWR, assume(TWR, new_tag()), "IRFD_APP", now=200.0)
    with pytest.raises(TagError) as e:
        accept_handoff(APP, tag, now=200.0 + HANDOFF_TIMEOUT_S + 1)
    assert code(e) == "offer_expired"


def test_expire_offers_returns_changed_tags_only():
    old = offer_handoff(TWR, assume(TWR, new_tag()), "IRFD_APP", now=100.0)
    fresh = offer_handoff(TWR, assume(TWR, create_tag(TWR, "t2", "X", 0, 0, now=0)), "IRFD_APP", now=125.0)
    changed = expire_offers([old, fresh], now=135.0)
    assert [t.id for t in changed] == ["t1"]
    assert changed[0].offer_to is None and changed[0].owner == "IRFD_TWR"


def test_offer_to_unicom_releases():
    tag = offer_handoff(TWR, assume(TWR, new_tag()), "UNICOM", now=200.0)
    assert (tag.owner, tag.offer_to) == (None, None)


def test_non_owner_cannot_offer_release_edit_or_remove():
    tag = assume(TWR, new_tag())
    for fn in (lambda: offer_handoff(APP, tag, "IBTH_CTR", now=1.0), lambda: release(APP, tag),
               lambda: edit_callsign(APP, tag, "X"), lambda: remove_tag(APP, tag)):
        with pytest.raises(TagError) as e:
            fn()
        assert code(e) == "not_owner"


def test_cannot_offer_to_yourself():
    with pytest.raises(TagError) as e:
        offer_handoff(TWR, assume(TWR, new_tag()), "IRFD_TWR", now=1.0)
    assert code(e) == "bad_target"


def test_supervisor_can_manage_any_tag():
    tag = assume(TWR, new_tag())
    assert edit_callsign(SUP, tag, "swa1").callsign == "SWA1"
    assert release(SUP, tag).owner is None
    assert offer_handoff(SUP, tag, "IRFD_APP", now=1.0).offer_to == "IRFD_APP"
    remove_tag(SUP, tag)  # no exception


def test_any_controller_may_edit_unassumed_tag():
    assert edit_callsign(APP, new_tag(), "dal69").callsign == "DAL69"


def test_offer_requires_owned_tag():
    with pytest.raises(TagError) as e:
        offer_handoff(TWR, new_tag(), "IRFD_APP", now=1.0)
    assert code(e) == "not_owned"


# --- vectoring (assigned headings) -------------------------------------------

def test_owner_assigns_and_clears_heading():
    tag = assume(TWR, new_tag())
    assert tag.heading is None
    tag = assign_heading(TWR, tag, 270)
    assert tag.heading == 270
    assert assign_heading(TWR, tag, None).heading is None


def test_heading_zero_means_north_and_bad_values_refused():
    tag = assume(TWR, new_tag())
    assert assign_heading(TWR, tag, 0).heading == 360
    for bad in (-5, 361, 720):
        with pytest.raises(TagError) as e:
            assign_heading(TWR, tag, bad)
        assert code(e) == "bad_heading"


def test_only_owner_or_supervisor_vectors_an_owned_tag():
    tag = assume(TWR, new_tag())
    with pytest.raises(TagError) as e:
        assign_heading(APP, tag, 90)
    assert code(e) == "not_owner"
    assert assign_heading(SUP, tag, 90).heading == 90
    with pytest.raises(TagError):
        assign_heading(OBS, tag, 90)


def test_heading_survives_handoff_and_clears_on_release():
    tag = assign_heading(TWR, assume(TWR, new_tag()), 180)
    tag = accept_handoff(APP, offer_handoff(TWR, tag, "IRFD_APP", now=1.0), now=2.0)
    assert tag.heading == 180          # the new controller sees the last vector
    assert release(APP, tag).heading is None
