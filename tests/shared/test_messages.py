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
