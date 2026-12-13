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


class HeadingAssign(_Msg):
    type: Literal["heading.assign"]
    tag_id: str
    heading: int | None = Field(None, ge=0, le=360)   # None clears the vector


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


class VisibilitySet(_Msg):
    """Supervisor: hide or show their supervisor status, straight away."""
    type: Literal["visibility.set"]
    hidden: bool


Incoming = Annotated[
    Union[Connect, Disconnect, Heartbeat, Sightings, TagCreate, TagEdit, TagRemove, Assume, Release,
          HeadingAssign, HandoffOffer, HandoffAccept, HandoffRefuse, WallopCreate, WallopAck, WallopResolve,
          ProfileSet, ForceDisconnect, VisibilitySet],
    Field(discriminator="type"),
]
_ADAPTER: TypeAdapter = TypeAdapter(Incoming)


def parse_incoming(data: dict | str | bytes):
    """Validate one incoming message. Raises pydantic.ValidationError if it's malformed."""
    if isinstance(data, (str, bytes)):
        return _ADAPTER.validate_json(data)
    return _ADAPTER.validate_python(data)
