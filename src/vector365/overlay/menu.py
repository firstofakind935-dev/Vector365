"""What the Ctrl + right-click menu offers for a blip or tag (spec 6.3).

Pure: returns MenuItem trees; the Qt layer turns them into a QMenu and calls back
with (action, arg). Actions:

  tag.create   plan   assume   release   handoff (arg: station)   accept   refuse
  wallop       tag.edit   tag.remove   confirm (local track id)
  vector (start vectoring the tag)   heading.clear
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .model import ClientState, TagView


@dataclass
class MenuItem:
    label: str
    action: str = ""
    arg: str | None = None
    children: list[MenuItem] = field(default_factory=list)
    default: bool = False   # preselected (automatic handoff suggestion)


def build_menu(state: ClientState, tag: TagView | None, local_id: str | None = None,
               uncertain: bool = False, suggested: str | None = None) -> list[MenuItem]:
    items: list[MenuItem] = []
    if tag is None:
        if state.is_staff and state.connected and local_id is not None:
            items.append(MenuItem("Tag aircraft…", "tag.create", local_id))
        return items

    items.append(MenuItem(f"Flight plan  {tag.callsign}", "plan", tag.id))
    if uncertain and local_id is not None:
        items.append(MenuItem(f"Confirm this is {tag.callsign}", "confirm", local_id))
    me = state.station
    if tag.state == "offered_to_me":
        items.append(MenuItem("Accept handoff", "accept", tag.id))
        items.append(MenuItem("Refuse handoff", "refuse", tag.id))
    if me and tag.owner is None:
        items.append(MenuItem("Assume", "assume", tag.id))
    manage = state.can_manage(tag)
    if manage and tag.owner is not None:
        handoff = MenuItem("Handoff →")
        for choice in state.handoff_choices():
            if choice.station == tag.owner:
                continue
            handoff.children.append(MenuItem(choice.label, "handoff", choice.station,
                                             default=choice.station == suggested))
        items.append(handoff)
        items.append(MenuItem("Release", "release", tag.id))
    if state.can_vector(tag):
        items.append(MenuItem("Vector…", "vector", tag.id))
        if tag.heading is not None:
            items.append(MenuItem(f"Clear heading (H{tag.heading:03d})", "heading.clear", tag.id))
    if state.is_staff and state.connected:
        items.append(MenuItem("Wallop…", "wallop", tag.id))
    if manage:
        items.append(MenuItem("Edit tag…", "tag.edit", tag.id))
        items.append(MenuItem("Remove tag", "tag.remove", tag.id))
    return items


def handoff_prompt(state: ClientState, tag: TagView, fir_ahead: str) -> list[MenuItem]:
    """The automatic prompt: the handoff list with the suggested target first and preselected."""
    suggestion = state.suggest_target(fir_ahead)
    items = [MenuItem(f"{tag.callsign} leaving: hand off to {suggestion.label}?", "handoff", suggestion.station,
                      default=True)]
    for choice in state.handoff_choices():
        if choice.station not in (suggestion.station, tag.owner):
            items.append(MenuItem(choice.label, "handoff", choice.station))
    return items
