# Flight Plans on Aircraft Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Controllers attach Discord flight plans to aircraft from the right-click menu; the plan travels with the tag (Assume / Transfer / Accept / Release), can be edited in the app, shows on the nametag, and leaves the list on Release or after 5 idle hours.

**Architecture:** The relay owns the link: `Tag.plan_key` points at a `StoredPlan` (by normalised callsign). New relay messages `fp.attach` and `fp.edit`; `release` also removes the plan; plans expire 5 hours after their last activity. Pure rules live in `shared/` (parser, tag permissions); the overlay's `ClientState` derives plan lists, permissions and tag text; Qt panels only display and report choices.

**Tech Stack:** Python 3.12, pydantic 2 (messages), FastAPI relay (unchanged transport), PyQt6 overlay, pytest.

**Spec:** `docs/superpowers/specs/2026-12-13-vector365-flight-plans-on-aircraft-design.md`

**Commits:** the user playtests every change and then says when to commit (main branch only). Do **not** commit after each task. The last task is the playtest checklist; commit only when the user says so.

**Running tests (Windows, repo root):**
- Fast, one file: `.venv/Scripts/python.exe -m pytest tests/shared/test_flightplan.py -q -p no:cacheprovider`
- Everything, in two halves (a full single run sometimes stalls in a relay test, a known unrelated issue):
  - `.venv/Scripts/python.exe -m pytest tests/overlay tests/shared tests/tools tests/test_smoke.py -q -p no:cacheprovider`
  - `.venv/Scripts/python.exe -m pytest tests/relay -q -p no:cacheprovider`

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `src/vector365/shared/flightplan.py` | modify | `remarks` field, RMK/RMKS/Remarks keys, `EDITABLE_FIELDS` |
| `src/vector365/shared/tags.py` | modify | `Tag.plan_key`; supervisor takeover in `assume`; `attach_plan`; `require_plan_edit`; release/edit detach |
| `src/vector365/shared/messages.py` | modify | `FpAttach`, `FpEdit` |
| `src/vector365/relay/state.py` | modify | plan store: `updated_at`, `app_edited`, Discord/app merge, 5 h idle expiry, attach/edit handlers, release removes plan, `fp.removed` |
| `src/vector365/overlay/model.py` | modify | `TagView.plan_key`, `fp.removed`, plan lists, permissions, `tag_lines` |
| `src/vector365/overlay/menu.py` | modify | new menu order (FLP, Assume/Transfer/Release/Accept), "transfer" wording |
| `src/vector365/overlay/ui/canvas.py` | modify | `DrawTag.detail` (second line), `DrawTag.highlight` (pulsing ring) |
| `src/vector365/overlay/ui/panels.py` | modify | `PlanPicker`, editable `FlightPlanDialog`, `FlpListWindow`, FLP top-bar button, RMKS row |
| `src/vector365/overlay/app.py` | modify | wire actions `fp.pick` / `plan`, FLP list window, tag text + highlight |
| tests | modify/add | `tests/shared/test_flightplan.py`, `tests/shared/test_tags.py`, `tests/relay/test_state.py`, `tests/overlay/test_model.py`, `tests/overlay/test_projection_menu.py`, `tests/overlay/test_app.py` |

---

### Task 1: RMKS in the flight-plan parser

**Files:**
- Modify: `src/vector365/shared/flightplan.py`
- Test: `tests/shared/test_flightplan.py`

- [ ] **Step 1: Write the failing test** (append to `tests/shared/test_flightplan.py`)

```python
def test_remarks_from_rmk_rmks_or_remarks_lines():
    for key in ("RMK", "RMKS", "Remarks"):
        plan = parse_flight_plan(f"Callsign: DAL68\n{key}: student pilot, first flight")
        assert plan.remarks == "student pilot, first flight", key
    assert parse_flight_plan("Callsign: DAL68").remarks == ""


def test_editable_fields_exclude_callsign_and_identity():
    from vector365.shared.flightplan import EDITABLE_FIELDS
    assert EDITABLE_FIELDS == ("aircraft_type", "stand", "departing", "arriving", "flight_level",
                               "flight_rules", "route", "remarks")
```

- [ ] **Step 2: Run it to see it fail**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_flightplan.py -q -p no:cacheprovider`
Expected: FAIL (`FlightPlan` has no `remarks`, `EDITABLE_FIELDS` missing).

- [ ] **Step 3: Implement** in `src/vector365/shared/flightplan.py`

Add three keys to `_KEYS` (after `"route": "route",`):

```python
    "remarks": "remarks",
    "rmk": "remarks",
    "rmks": "remarks",
```

Add `remarks` to `FlightPlan` after `route`:

```python
    route: str = ""
    remarks: str = ""
    roblox: str = ""
```

Add after `normalise_callsign`:

```python
# Fields a controller may change in the app (spec "flight plans on aircraft" 4.2). Never the
# callsign or the pilot's identity.
EDITABLE_FIELDS = ("aircraft_type", "stand", "departing", "arriving", "flight_level",
                   "flight_rules", "route", "remarks")
```

- [ ] **Step 4: Run the test again**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_flightplan.py -q -p no:cacheprovider`
Expected: all pass.

---

### Task 2: Tag rules — plan link, supervisor takeover, edit permission

**Files:**
- Modify: `src/vector365/shared/tags.py`
- Test: `tests/shared/test_tags.py`

- [ ] **Step 1: Look at the existing test helpers** at the top of `tests/shared/test_tags.py` (actors such as `TWR`, `APP`, `SUP` and a tag factory). Use the same names in the new tests; if the file names them differently, rename in the snippet below to match.

- [ ] **Step 2: Write the failing tests** (append to `tests/shared/test_tags.py`)

```python
from vector365.shared.tags import attach_plan, require_plan_edit


def _actor(role, station):
    from vector365.shared.roles import Role
    from vector365.shared.tags import Actor
    return Actor("x", Role[role.upper()], station)


def test_supervisor_assume_takes_over_from_another_station():
    from vector365.shared.tags import Tag, TagError, assume
    owned = Tag("t1", "DAL68", 0, 0, owner="IRFD_APP")
    sup = _actor("supervisor", "IRFD_CTR")
    assert assume(sup, owned).owner == "IRFD_CTR"
    with pytest.raises(TagError) as e:
        assume(_actor("controller", "IRFD_TWR"), owned)
    assert e.value.code == "already_owned"


def test_attach_plan_sets_callsign_and_key_for_who_may_manage():
    from vector365.shared.tags import Tag, TagError
    t = Tag("t1", "UNKNOWN", 0, 0)
    got = attach_plan(_actor("controller", "IRFD_TWR"), t, "DAL68", "dal 68")
    assert (got.callsign, got.plan_key) == ("DAL 68", "DAL68")
    with pytest.raises(TagError):
        attach_plan(_actor("controller", "IRFD_TWR"), Tag("t1", "X", 0, 0, owner="IRFD_APP"), "DAL68", "DAL68")
    with pytest.raises(TagError):
        attach_plan(_actor("observer", None), t, "DAL68", "DAL68")


def test_release_and_callsign_edit_detach_the_plan():
    from vector365.shared.tags import Tag, edit_callsign, release
    t = Tag("t1", "DAL68", 0, 0, owner="IRFD_TWR", plan_key="DAL68")
    twr = _actor("controller", "IRFD_TWR")
    assert release(twr, t).plan_key is None
    assert edit_callsign(twr, t, "DAL69").plan_key is None


def test_only_the_owner_or_a_supervisor_may_edit_a_plan():
    from vector365.shared.tags import Tag, TagError
    owned = Tag("t1", "DAL68", 0, 0, owner="IRFD_TWR", plan_key="DAL68")
    require_plan_edit(_actor("controller", "IRFD_TWR"), owned)
    require_plan_edit(_actor("supervisor", None), None)              # unattached plan: supervisors only
    for actor, tag in ((_actor("controller", "IRFD_APP"), owned),
                       (_actor("controller", "IRFD_TWR"), None),
                       (_actor("controller", "IRFD_TWR"), Tag("t2", "BAW1", 0, 0, plan_key="BAW1"))):
        with pytest.raises(TagError):
            require_plan_edit(actor, tag)
```

(If `pytest` isn't imported at the top of the file yet, add `import pytest`.)

- [ ] **Step 3: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_tags.py -q -p no:cacheprovider`
Expected: FAIL (`attach_plan`, `require_plan_edit`, `plan_key` don't exist; supervisor assume raises).

- [ ] **Step 4: Implement** in `src/vector365/shared/tags.py`

Add the field to `Tag` (after `heading`):

```python
    heading: int | None = None   # assigned heading (vectoring), 1-360; None = own navigation
    plan_key: str | None = None  # attached flight plan (normalised callsign), None = no plan
```

Replace `edit_callsign`, `assume` and `release`:

```python
def edit_callsign(actor: Actor, tag: Tag, callsign: str) -> Tag:
    """A new callsign means a different flight: the attached plan comes off."""
    _require_manage(actor, tag)
    return replace(tag, callsign=_clean(callsign), plan_key=None)


def assume(actor: Actor, tag: Tag) -> Tag:
    """Take an unowned aircraft. A supervisor may also take one another station owns."""
    station = _require_station(actor)
    if tag.owner is not None and actor.role is not Role.SUPERVISOR:
        raise TagError("already_owned")
    return replace(tag, owner=station, offer_to=None, offer_at=None)


def release(actor: Actor, tag: Tag) -> Tag:
    """End of the flight: unassume, clear the vector and take the plan off (the relay also
    removes the plan from the list)."""
    _require_manage(actor, tag)
    return replace(tag, owner=None, offer_to=None, offer_at=None, heading=None, plan_key=None)
```

Add after `assign_heading`:

```python
def attach_plan(actor: Actor, tag: Tag, plan_key: str, callsign: str) -> Tag:
    """Put a flight plan on this aircraft: the tag takes the plan's callsign."""
    _require_manage(actor, tag)
    return replace(tag, callsign=_clean(callsign), plan_key=plan_key)


def require_plan_edit(actor: Actor, tag: Tag | None) -> None:
    """Edit a flight plan in the app: the controller who has its aircraft assumed, or a
    supervisor. A plan not on an assumed aircraft (tag None or unowned) is supervisors only."""
    _require_staff(actor)
    if actor.role is Role.SUPERVISOR:
        return
    if tag is None or tag.owner is None or tag.owner != actor.station:
        raise TagError("not_owner")
```

- [ ] **Step 5: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_tags.py -q -p no:cacheprovider`
Expected: all pass. If an older test asserted that a supervisor's `assume` on an owned tag raises, change it to expect the takeover (spec 6).

---

### Task 3: Relay messages `fp.attach` and `fp.edit`

**Files:**
- Modify: `src/vector365/shared/messages.py`
- Test: `tests/shared/test_messages.py`

- [ ] **Step 1: Write the failing test** (append to `tests/shared/test_messages.py`)

```python
def test_flight_plan_messages():
    from pydantic import ValidationError
    m = parse_incoming({"type": "fp.attach", "plan_key": "DAL68", "local_id": "b1", "x": 1.0, "y": 2.0})
    assert (m.plan_key, m.local_id, m.tag_id) == ("DAL68", "b1", None)
    m = parse_incoming({"type": "fp.attach", "plan_key": "DAL68", "tag_id": "t1"})
    assert m.tag_id == "t1" and m.x is None
    m = parse_incoming({"type": "fp.edit", "plan_key": "DAL68", "fields": {"remarks": "hello"}})
    assert m.fields == {"remarks": "hello"}
    with pytest.raises(ValidationError):
        parse_incoming({"type": "fp.edit", "plan_key": "DAL68", "fields": {"route": "x" * 301}})
```

(Add `import pytest` / `from vector365.shared.messages import parse_incoming` at the top if the file doesn't have them.)

- [ ] **Step 2: Run to see it fail**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_messages.py -q -p no:cacheprovider`
Expected: FAIL (validation error: unknown type).

- [ ] **Step 3: Implement** in `src/vector365/shared/messages.py`

Add after `ForceDisconnect`:

```python
class FpAttach(_Msg):
    """Put a flight plan on an aircraft: an existing tag (tag_id), or an untagged aircraft
    (local_id with its grid position), which gets tagged with the plan's callsign."""
    type: Literal["fp.attach"]
    plan_key: str = Field(max_length=32)
    tag_id: str | None = None
    local_id: str | None = Field(None, max_length=32)
    x: float | None = None
    y: float | None = None


class FpEdit(_Msg):
    """Change flight-plan fields in the app (never written back to Discord)."""
    type: Literal["fp.edit"]
    plan_key: str = Field(max_length=32)
    fields: dict[str, Annotated[str, Field(max_length=300)]] = Field(max_length=8)
```

Add both to the `Incoming` union:

```python
Incoming = Annotated[
    Union[Connect, Disconnect, Heartbeat, Sightings, TagCreate, TagEdit, TagRemove, Assume, Release,
          HeadingAssign, HandoffOffer, HandoffAccept, HandoffRefuse, WallopCreate, WallopAck, WallopResolve,
          ProfileSet, ForceDisconnect, FpAttach, FpEdit],
    Field(discriminator="type"),
]
```

- [ ] **Step 4: Run the test**

Run: `.venv/Scripts/python.exe -m pytest tests/shared/test_messages.py -q -p no:cacheprovider`
Expected: all pass.

---

### Task 4: Relay plan store — activity, 5 h idle expiry, Discord/app merge, attached tag

**Files:**
- Modify: `src/vector365/relay/state.py`
- Test: `tests/relay/test_state.py`

- [ ] **Step 1: Write the failing tests** (append to `tests/relay/test_state.py`; `FP_TEXT`, `join`, `only`, `send`, `make_tag` already exist there)

```python
# --- flight plans on aircraft ---------------------------------------------------

FP_FULL = "Callsign: DAL68\nAircraft Type: A359\nArriving: ITKO\nFL: 350\nRoute: DCT"


def test_plan_expires_after_five_idle_hours_not_five_hours_after_posting(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    assert FP_EXPIRY_S == 5 * 3600
    clock.t += FP_EXPIRY_S - 10
    send(st, "c1", type="fp.edit", plan_key="DAL68", fields={})   # refused (not owner), no activity
    st.plans["DAL68"].updated_at = clock.t                         # stand-in for activity
    clock.t += 20
    st.tick()
    assert "DAL68" in st.plans
    clock.t += FP_EXPIRY_S + 1
    outs = st.tick()
    assert "DAL68" not in st.plans
    assert only(outs, "fp.removed", to="all").msg["plan_key"] == "DAL68"


def test_discord_edit_keeps_app_edits_to_fields_the_post_leaves_out(st):
    join(st, "c3", SUP, "SAM_SUP")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    send(st, "c3", type="fp.edit", plan_key="DAL68", fields={"remarks": "unruly", "route": "VIA KENED"})
    st.upsert_flight_plan(parse_flight_plan("Callsign: DAL68\nAircraft Type: B738\nRoute: DCT ITKO"), None, None)
    plan = st.plans["DAL68"].plan
    assert (plan.aircraft_type, plan.route, plan.remarks) == ("B738", "DCT ITKO", "unruly")
    assert st.plans["DAL68"].app_edited == {"remarks"}


def test_plan_dict_says_which_tag_it_is_on(st):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    tag_id = make_tag(st, callsign="UNKNOWN")
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", tag_id=tag_id)
    assert only(outs, "fp.updated", to="non_supervisors").msg["plan"]["tag_id"] == tag_id
    snap = only(join(st, "c2", APP, "IRFD_APP"), "snapshot").msg
    assert snap["flight_plans"][0]["tag_id"] == tag_id and snap["flight_plans"][0]["remarks"] == ""
```

Also update the old expiry test name/body (`test_flight_plans_in_snapshot_and_expire`) — it still passes because nothing touches the plan; leave it.

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/relay/test_state.py -q -p no:cacheprovider -k "plan"`
Expected: FAIL (`updated_at`, `app_edited`, `fp.attach` missing; expiry still 4 h).

- [ ] **Step 3: Implement** in `src/vector365/relay/state.py`

Update the message list in the module docstring:

```
  fp.updated       {plan}          pilot identity for supervisors only; plan.tag_id = aircraft it's on
  fp.removed       {plan_key}      released or 5 h without activity
```

Change the constant:

```python
FP_EXPIRY_S = 5 * 3600.0   # a plan leaves the list after this long without activity
```

Add error messages to `ERROR_MESSAGES`:

```python
    "no_such_plan": "That flight plan is no longer available.",
    "plan_in_use": "That flight plan is already on another aircraft.",
    "bad_field": "That flight plan field can't be changed.",
    "bad_request": "That request was incomplete.",
```

Replace `StoredPlan`:

```python
@dataclass
class StoredPlan:
    plan: FlightPlan
    pilot_name: str | None
    pilot_username: str | None
    posted_at: float
    updated_at: float = 0.0                      # last activity: post, edit, attach, tag activity
    app_edited: frozenset[str] = frozenset()     # fields changed in the app (kept over Discord edits)

    def to_dict(self, include_identity: bool, tag_id: str | None = None) -> dict:
        d = asdict(self.plan)
        d.pop("app_edited", None)
        d["key"] = self.plan.key
        d["posted_at"] = self.posted_at
        d["updated_at"] = self.updated_at
        d["tag_id"] = tag_id
        if include_identity:
            d["pilot_name"] = self.pilot_name
            d["pilot_username"] = self.pilot_username
        else:
            d.pop("roblox")
            d.pop("discord_id")
        return d
```

Add helpers in the `# --- helpers` section:

```python
    def _plan_tag(self, key: str | None) -> Tag | None:
        if key is None:
            return None
        return next((t for t in self.tags.values() if t.plan_key == key), None)

    def _plan_outs(self, key: str | None) -> list[Out]:
        """fp.updated for this plan (identity for supervisors only), or nothing if it's gone."""
        stored = self.plans.get(key) if key else None
        if stored is None:
            return []
        tag = self._plan_tag(key)
        tag_id = tag.id if tag else None
        return [Out("supervisors", {"type": "fp.updated", "plan": stored.to_dict(True, tag_id)}),
                Out("non_supervisors", {"type": "fp.updated", "plan": stored.to_dict(False, tag_id)})]

    def _remove_plan(self, key: str | None) -> list[Out]:
        if key is None or key not in self.plans:
            return []
        del self.plans[key]
        return [Out("all", {"type": "fp.removed", "plan_key": key})]
```

In `_store_tags`, count any tag update as activity for its plan:

```python
    def _store_tags(self, tags: list[Tag]) -> list[Out]:
        now = self.clock()
        for tag in tags:
            self.tags[tag.id] = tag
            if tag.plan_key in self.plans:
                self.plans[tag.plan_key].updated_at = now
        if not tags:
            return []
        return [Out("all", {"type": "tags.updated", "tags": [_tag_dict(t) for t in tags]})]
```

In `tick`, replace the tag-drop block and the plan-expiry loop:

```python
        dropped = [t for t in self.tags.values() if now - t.last_seen > TAG_DROP_S]
        for tag in dropped:
            del self.tags[tag.id]
        if dropped:
            outs.append(Out("all", {"type": "tags.dropped", "tag_ids": [t.id for t in dropped]}))
            for tag in dropped:
                outs += self._plan_outs(tag.plan_key)   # the plan stays, now unattached
```

```python
        for key in [k for k, p in self.plans.items() if now - p.updated_at > FP_EXPIRY_S]:
            outs += self._remove_plan(key)
        return outs
```

In `_snapshot`, pass the tag id:

```python
            "flight_plans": [p.to_dict(sup, (t.id if (t := self._plan_tag(k)) else None))
                             for k, p in self.plans.items()],
```

Replace `upsert_flight_plan`:

```python
    def upsert_flight_plan(self, plan: FlightPlan, pilot_name: str | None, pilot_username: str | None) -> list[Out]:
        """A Discord post or edit. Fields in the post win; app edits to fields the post leaves
        blank are kept. A released or expired callsign simply comes back as a fresh plan."""
        now = self.clock()
        old = self.plans.get(plan.key)
        kept: set[str] = set()
        if old is not None:
            fields = asdict(plan)
            for name in old.app_edited:
                if not fields.get(name):
                    fields[name] = getattr(old.plan, name)
                    kept.add(name)
            plan = FlightPlan(**fields)
        self.plans[plan.key] = StoredPlan(plan, pilot_name, pilot_username, posted_at=now, updated_at=now,
                                          app_edited=frozenset(kept))
        return self._plan_outs(plan.key)
```

- [ ] **Step 4: Run the plan tests (attach test still fails until Task 5)**

Run: `.venv/Scripts/python.exe -m pytest tests/relay/test_state.py -q -p no:cacheprovider -k "expire or discord_edit or identity_only"`
Expected: pass. `test_plan_dict_says_which_tag_it_is_on` passes after Task 5.

---

### Task 5: Relay handlers — attach, edit, release closes the plan, detach on edit/remove

**Files:**
- Modify: `src/vector365/relay/state.py`
- Test: `tests/relay/test_state.py`

- [ ] **Step 1: Write the failing tests** (append)

```python
def test_attach_to_untagged_aircraft_tags_it_with_the_plan_callsign(st):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    tag_id = only(outs, "sightings.result").msg["matches"]["b1"]
    assert st.tags[tag_id].callsign == "DAL68" and st.tags[tag_id].plan_key == "DAL68"


def test_attach_refusals(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c4", OBS, "WES_OBS")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    assert error_code(send(st, "c1", type="fp.attach", plan_key="NOPE", local_id="b1", x=0, y=0)) == "no_such_plan"
    assert error_code(send(st, "c1", type="fp.attach", plan_key="DAL68")) == "bad_request"
    assert error_code(send(st, "c4", type="fp.attach", plan_key="DAL68", local_id="b1", x=0, y=0)) == "forbidden"
    send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    other = make_tag(st, callsign="UNKNOWN", local="L9")
    assert error_code(send(st, "c1", type="fp.attach", plan_key="DAL68", tag_id=other)) == "plan_in_use"


def test_change_plan_on_a_tag_detaches_the_old_one(st):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    st.upsert_flight_plan(parse_flight_plan("Callsign: BAW1"), None, None)
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    tag_id = only(outs, "sightings.result").msg["matches"]["b1"]
    outs = send(st, "c1", type="fp.attach", plan_key="BAW1", tag_id=tag_id)
    plans = {o.msg["plan"]["key"]: o.msg["plan"]["tag_id"] for o in outs
             if o.msg["type"] == "fp.updated" and o.to == "non_supervisors"}
    assert plans == {"DAL68": None, "BAW1": tag_id} and st.tags[tag_id].callsign == "BAW1"


def test_edit_plan_permissions_and_broadcast(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c2", APP, "IRFD_APP")
    join(st, "c3", SUP, "SAM_SUP")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    assert error_code(send(st, "c1", type="fp.edit", plan_key="DAL68", fields={"route": "X"})) == "not_owner"
    assert only(send(st, "c3", type="fp.edit", plan_key="DAL68", fields={"route": "X"}), "fp.updated",
                to="non_supervisors").msg["plan"]["route"] == "X"
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    tag_id = only(outs, "sightings.result").msg["matches"]["b1"]
    send(st, "c1", type="assume", tag_id=tag_id)
    assert error_code(send(st, "c2", type="fp.edit", plan_key="DAL68", fields={"route": "Y"})) == "not_owner"
    send(st, "c1", type="fp.edit", plan_key="DAL68", fields={"remarks": "  heavy  "})
    assert st.plans["DAL68"].plan.remarks == "heavy" and st.plans["DAL68"].app_edited == {"route", "remarks"}
    assert error_code(send(st, "c1", type="fp.edit", plan_key="DAL68", fields={"callsign": "X"})) == "bad_field"


def test_release_removes_the_plan_but_keeps_the_tag(st):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    tag_id = only(outs, "sightings.result").msg["matches"]["b1"]
    send(st, "c1", type="assume", tag_id=tag_id)
    outs = send(st, "c1", type="release", tag_id=tag_id)
    assert only(outs, "fp.removed", to="all").msg["plan_key"] == "DAL68"
    assert "DAL68" not in st.plans and st.tags[tag_id].owner is None and st.tags[tag_id].callsign == "DAL68"
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)   # re-posted: fresh and unattached
    assert only(st._plan_outs("DAL68"), "fp.updated", to="non_supervisors").msg["plan"]["tag_id"] is None


def test_supervisor_assume_takes_over(st):
    join(st, "c1", TWR, "IRFD_TWR")
    join(st, "c3", Identity("d5", "Sup Station", "supst", Role.SUPERVISOR), "IRFD_CTR")
    tag_id = make_tag(st)
    send(st, "c1", type="assume", tag_id=tag_id)
    send(st, "c3", type="assume", tag_id=tag_id)
    assert st.tags[tag_id].owner == "IRFD_CTR"


def test_tag_drop_and_callsign_edit_leave_the_plan_unattached(st, clock):
    join(st, "c1", TWR, "IRFD_TWR")
    st.upsert_flight_plan(parse_flight_plan(FP_FULL), None, None)
    outs = send(st, "c1", type="fp.attach", plan_key="DAL68", local_id="b1", x=20.0, y=21.0)
    tag_id = only(outs, "sightings.result").msg["matches"]["b1"]
    outs = send(st, "c1", type="tag.edit", tag_id=tag_id, callsign="DAL69")
    assert only(outs, "fp.updated", to="non_supervisors").msg["plan"]["tag_id"] is None
    send(st, "c1", type="fp.attach", plan_key="DAL68", tag_id=tag_id)
    clock.t += TAG_DROP_S + 1
    outs = st.tick()
    assert only(outs, "fp.updated", to="non_supervisors").msg["plan"]["tag_id"] is None
    assert "DAL68" in st.plans
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/relay/test_state.py -q -p no:cacheprovider -k "attach or edit_plan or release_removes or supervisor_assume or tag_drop_and"`
Expected: FAIL (`_on_fp_attach` missing, release doesn't remove the plan).

- [ ] **Step 3: Implement** in `src/vector365/relay/state.py`

Import the new rules and fields (extend the existing imports):

```python
from vector365.shared.flightplan import EDITABLE_FIELDS, FlightPlan, normalise_callsign
```

and add `attach_plan, require_plan_edit` to the `from vector365.shared.tags import (...)` list.

Replace `_on_tag_edit`, `_on_tag_remove` and `_on_release`:

```python
    def _on_tag_edit(self, session: Session, msg) -> list[Out]:
        old = self._get_tag(msg.tag_id)
        tag = edit_callsign(session.actor(), old, msg.callsign)
        if self._callsign_in_use(tag.callsign, except_id=tag.id):
            raise Refused("callsign_in_use")
        outs = self._store_tags([replace(tag, walloped=self._has_open_wallop(tag.callsign))])
        return outs + self._plan_outs(old.plan_key)

    def _on_tag_remove(self, session: Session, msg) -> list[Out]:
        tag = self._get_tag(msg.tag_id)
        remove_tag(session.actor(), tag)
        del self.tags[msg.tag_id]
        return [Out("all", {"type": "tags.dropped", "tag_ids": [msg.tag_id]})] + self._plan_outs(tag.plan_key)

    def _on_release(self, session: Session, msg) -> list[Out]:
        """End of the flight: unassume and take its flight plan off the list (not off Discord)."""
        old = self._get_tag(msg.tag_id)
        outs = self._store_tags([release(session.actor(), old)])
        return outs + self._remove_plan(old.plan_key)
```

Add the two handlers after `_on_force_disconnect`:

```python
    def _get_plan(self, key: str) -> StoredPlan:
        stored = self.plans.get(normalise_callsign(key))
        if stored is None:
            raise Refused("no_such_plan")
        return stored

    def _on_fp_attach(self, session: Session, msg) -> list[Out]:
        stored = self._get_plan(msg.plan_key)
        key = stored.plan.key
        holder = self._plan_tag(key)
        actor = session.actor()
        if msg.tag_id is not None:
            old = self._get_tag(msg.tag_id)
            if holder is not None and holder.id != old.id:
                raise Refused("plan_in_use")
            tag = attach_plan(actor, old, key, stored.plan.callsign)
            if self._callsign_in_use(tag.callsign, except_id=tag.id):
                raise Refused("callsign_in_use")
            outs = self._store_tags([replace(tag, walloped=self._has_open_wallop(tag.callsign))])
            if old.plan_key != key:
                outs += self._plan_outs(old.plan_key)
            return outs + self._plan_outs(key)
        if msg.local_id is None or msg.x is None or msg.y is None:
            raise Refused("bad_request")
        self._require(session, "tag.create")
        if holder is not None:
            raise Refused("plan_in_use")
        if self._callsign_in_use(stored.plan.callsign):
            raise Refused("callsign_in_use")
        tag = create_tag(actor, self._new_id(), stored.plan.callsign, msg.x, msg.y, self.clock())
        tag = replace(tag, plan_key=key, walloped=self._has_open_wallop(tag.callsign))
        return ([Out(session.sid, {"type": "sightings.result", "matches": {msg.local_id: tag.id}})]
                + self._store_tags([tag]) + self._plan_outs(key))

    def _on_fp_edit(self, session: Session, msg) -> list[Out]:
        stored = self._get_plan(msg.plan_key)
        key = stored.plan.key
        require_plan_edit(session.actor(), self._plan_tag(key))
        if not set(msg.fields) <= set(EDITABLE_FIELDS):
            raise Refused("bad_field")
        fields = {name: value.strip() for name, value in msg.fields.items()}
        stored.plan = replace(stored.plan, **fields)
        stored.app_edited = stored.app_edited | frozenset(fields)
        stored.updated_at = self.clock()
        return self._plan_outs(key)
```

Check `allowed(role, "tag.create")` exists in `shared/roles.py` (it's what `create_tag` callers rely on for observers). If `_require` with `"tag.create"` isn't a known action there, drop that line: `create_tag` already refuses observers through `_require_staff` (code `forbidden`).

- [ ] **Step 4: Run the relay tests**

Run: `.venv/Scripts/python.exe -m pytest tests/relay -q -p no:cacheprovider`
Expected: all pass (including Task 4's `test_plan_dict_says_which_tag_it_is_on`).

---

### Task 6: Overlay state — plan lists, permissions, tag text

**Files:**
- Modify: `src/vector365/overlay/model.py`
- Test: `tests/overlay/test_model.py`

- [ ] **Step 1: Write the failing tests** (append to `tests/overlay/test_model.py`)

```python
def plan(key, tag_id=None, posted_at=0.0, **fields):
    return {"key": key, "callsign": key, "tag_id": tag_id, "posted_at": posted_at, "updated_at": posted_at,
            "aircraft_type": "", "arriving": "", "flight_level": "", "remarks": "", **fields}


def test_plan_lists_unattached_first_newest_first(world):
    s = state(world, plans=[plan("A1", posted_at=1), plan("B2", tag_id="t1", posted_at=5), plan("C3", posted_at=3)])
    assert [p["key"] for p in s.unattached_plans()] == ["C3", "A1"]
    assert [p["key"] for p in s.plan_list()] == ["C3", "A1", "B2"]
    s.apply({"type": "fp.removed", "plan_key": "C3"})
    assert [p["key"] for p in s.unattached_plans()] == ["A1"]


def test_plan_edit_permission_follows_the_aircraft_owner(world):
    t1 = tag("t1", "DAL68", owner="IRFD_TWR") | {"plan_key": "DAL68"}
    t2 = tag("t2", "BAW1", owner="IRFD_APP") | {"plan_key": "BAW1"}
    plans = [plan("DAL68", "t1"), plan("BAW1", "t2"), plan("UAL2")]
    s = state(world, tags=[t1, t2], plans=plans)
    assert [s.can_edit_plan(s.plans[k]) for k in ("DAL68", "BAW1", "UAL2")] == [True, False, False]
    sup = state(world, "BOSS_SUP", role="supervisor", tags=[t1, t2], plans=plans)
    assert all(sup.can_edit_plan(p) for p in sup.plans.values())


def test_tag_lines_show_type_remarks_destination_level_heading(world):
    t1 = tag("t1", "DAL68") | {"plan_key": "DAL68", "heading": 270}
    s = state(world, tags=[t1, tag("t2", "BAW1")],
              plans=[plan("DAL68", "t1", aircraft_type="B738", arriving="ITKO", flight_level="350", remarks="x")])
    assert s.tag_lines(s.tag_view("t1")) == ("DAL68 B738 *", "ITKO 350 H270")
    assert s.tag_lines(s.tag_view("t2")) == ("BAW1", "")
    assert s.plan_of(s.tag_view("t1"))["key"] == "DAL68" and s.plan_of(s.tag_view("t2")) is None
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_model.py -q -p no:cacheprovider`
Expected: FAIL (`unattached_plans`, `plan_list`, `can_edit_plan`, `tag_lines`, `plan_of`, `fp.removed` missing).

- [ ] **Step 3: Implement** in `src/vector365/overlay/model.py`

Add the field to `TagView` (after `heading`):

```python
    heading: int | None = None   # assigned heading (vectoring)
    plan_key: str | None = None  # attached flight plan
```

In `tag_view`, pass it:

```python
        return TagView(t["id"], t["callsign"], t["x"], t["y"], state, t["owner"], t["offer_to"],
                       t["walloped"], t.get("heading"), t.get("plan_key"))
```

Add the handler after `_on_fp_updated`:

```python
    def _on_fp_removed(self, msg):
        self.plans.pop(msg["plan_key"], None)
```

Add after `plan_for`:

```python
    def plan_of(self, tag: TagView) -> dict | None:
        """The flight plan attached to this aircraft, if any."""
        return self.plans.get(tag.plan_key) if tag.plan_key else None

    def unattached_plans(self) -> list[dict]:
        """Plans not on any aircraft, newest first (the FLP picker)."""
        free = [p for p in self.plans.values() if not p.get("tag_id")]
        return sorted(free, key=lambda p: p.get("posted_at", 0), reverse=True)

    def plan_list(self) -> list[dict]:
        """The FLP list: unattached plans first, then attached ones, newest first in each."""
        on = sorted((p for p in self.plans.values() if p.get("tag_id")),
                    key=lambda p: p.get("posted_at", 0), reverse=True)
        return self.unattached_plans() + on

    def can_edit_plan(self, plan: dict) -> bool:
        """The controller who has its aircraft assumed, or a supervisor (the relay's rule)."""
        if not (self.is_staff and self.connected):
            return False
        if self.is_supervisor:
            return True
        t = self.tags.get(plan.get("tag_id") or "")
        return bool(t and t["owner"] and t["owner"] == self.station)

    def can_change_plan(self, tag: TagView) -> bool:
        """Attach (or swap) a plan on this aircraft: whoever may manage it; swapping an
        attached plan needs the same right as editing it."""
        current = self.plan_of(tag)
        return self.can_edit_plan(current) if current else self.can_vector(tag)

    def tag_lines(self, tag: TagView) -> tuple[str, str]:
        """Nametag text: 'DAL68 B738 *' and 'ITKO 350 H270' (missing parts left out)."""
        plan = self.plan_of(tag) or {}
        first = " ".join(filter(None, [tag.callsign, plan.get("aircraft_type"),
                                        "*" if plan.get("remarks") else ""]))
        heading = f"H{tag.heading:03d}" if tag.heading is not None else ""
        second = " ".join(filter(None, [plan.get("arriving"), plan.get("flight_level"), heading]))
        return first, second
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_model.py -q -p no:cacheprovider`
Expected: all pass.

---

### Task 7: Right-click menu — FLP, Assume / Transfer / Release / Accept

**Files:**
- Modify: `src/vector365/overlay/menu.py`
- Test: `tests/overlay/test_projection_menu.py`

- [ ] **Step 1: Update and add tests** in `tests/overlay/test_projection_menu.py`

Replace the menu tests from `test_untagged_blip_offers_tagging_to_staff_only` through `test_observer_sees_only_flight_plan` with:

```python
def test_untagged_blip_offers_flp_then_manual_tag(world):
    assert actions(build_menu(state(world), None, "b1")) == ["fp.pick", "tag.create"]
    assert build_menu(state(world, "ME_OBS", role="observer"), None, "b1") == []


def test_unassumed_tag(world):
    s = state(world, tags=[tag("t1", "DAL68")])
    assert actions(build_menu(s, s.tag_view("t1"), "b1")) == ["assume", "plan", "vector", "wallop"]


def test_my_tag_has_transfer_then_release(world):
    s = state(world, sessions=[session("IRFD_APP", "120.400")], tags=[tag("t1", "DAL68", owner="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b1", suggested="IRFD_APP")
    assert actions(items) == ["Transfer →", "release", "plan", "vector", "wallop", "tag.edit", "tag.remove"]
    assert [(c.arg, c.default) for c in items[0].children] == [("IRFD_APP", True), ("UNICOM", False)]


def test_someone_elses_tag(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan", "wallop"]


def test_supervisor_can_take_over_someone_elses_tag(world):
    s = state(world, "IRFD_CTR", role="supervisor", tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == [
        "assume", "Transfer →", "release", "plan", "vector", "wallop", "tag.edit", "tag.remove"]


def test_offered_to_me_and_uncertain(world):
    s = state(world, tags=[tag("t1", "DAL68", owner="IRFD_APP", offer_to="IRFD_TWR")])
    items = build_menu(s, s.tag_view("t1"), "b4", uncertain=True)
    assert actions(items) == ["accept", "refuse", "plan", "confirm", "wallop"]
    assert items[3].arg == "b4"


def test_observer_sees_only_flight_plan(world):
    s = state(world, "ME_OBS", role="observer", tags=[tag("t1", "DAL68", owner="IRFD_APP")])
    assert actions(build_menu(s, s.tag_view("t1"))) == ["plan"]
```

In `test_handoff_prompt_suggests_neighbour_or_unicom` add one assertion after the first `items = ...` line:

```python
    assert items[0].label.startswith("DAL68 leaving: transfer to ")
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_projection_menu.py -q -p no:cacheprovider`
Expected: FAIL (old order, no `fp.pick`, "Handoff →").

- [ ] **Step 3: Implement** — replace `build_menu` and the prompt label in `src/vector365/overlay/menu.py`

Update the docstring's action list:

```
  fp.pick (arg: local track id)   tag.create   plan   assume   release   handoff (arg: station)
  accept   refuse   wallop   tag.edit   tag.remove   confirm (local track id)
  vector (start vectoring the tag)   heading.clear
```

```python
def build_menu(state: ClientState, tag: TagView | None, local_id: str | None = None,
               uncertain: bool = False, suggested: str | None = None) -> list[MenuItem]:
    items: list[MenuItem] = []
    if tag is None:
        if state.is_staff and state.connected and local_id is not None:
            items.append(MenuItem("FLP…", "fp.pick", local_id))
            items.append(MenuItem("Tag aircraft…", "tag.create", local_id))
        return items

    me = state.station
    sup = state.is_supervisor
    if tag.state == "offered_to_me":
        items.append(MenuItem("Accept", "accept", tag.id))
        items.append(MenuItem("Refuse", "refuse", tag.id))
    elif tag.owner is None:
        if me:
            items.append(MenuItem("Assume", "assume", tag.id))
    elif tag.owner == me or sup:
        if sup and me and tag.owner != me:
            items.append(MenuItem("Assume", "assume", tag.id))   # supervisor takes it over
        transfer = MenuItem("Transfer →")
        for choice in state.handoff_choices():
            if choice.station == tag.owner:
                continue
            transfer.children.append(MenuItem(choice.label, "handoff", choice.station,
                                              default=choice.station == suggested))
        items.append(transfer)
        items.append(MenuItem("Release", "release", tag.id))
    items.append(MenuItem(f"FLP  {tag.callsign}", "plan", tag.id))
    if uncertain and local_id is not None:
        items.append(MenuItem(f"Confirm this is {tag.callsign}", "confirm", local_id))
    if state.can_vector(tag):
        items.append(MenuItem("Vector…", "vector", tag.id))
        if tag.heading is not None:
            items.append(MenuItem(f"Clear heading (H{tag.heading:03d})", "heading.clear", tag.id))
    if state.is_staff and state.connected:
        items.append(MenuItem("Wallop…", "wallop", tag.id))
    if state.can_manage(tag):
        items.append(MenuItem("Edit tag…", "tag.edit", tag.id))
        items.append(MenuItem("Remove tag", "tag.remove", tag.id))
    return items
```

In `handoff_prompt`, change the first item's label:

```python
    items = [MenuItem(f"{tag.callsign} leaving: transfer to {suggestion.label}?", "handoff", suggestion.station,
                      default=True)]
```

- [ ] **Step 4: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_projection_menu.py -q -p no:cacheprovider`
Expected: all pass.

---

### Task 8: Nametag second line and transfer highlight on the canvas

**Files:**
- Modify: `src/vector365/overlay/ui/canvas.py`
- Test: `tests/overlay/test_app.py`

- [ ] **Step 1: Write the failing test** (append to `tests/overlay/test_app.py`)

```python
def test_canvas_draws_second_tag_line_and_transfer_highlight(qapp, world):
    canvas = OverlayCanvas(world)
    canvas.resize(400, 400)
    proj = Projection.centred((0, 0, 400, 400), 1.0, (20.79, 21.21), 16.0)

    def grab(tag):
        canvas.set_scene(Scene(projection=proj, show_sectors=False, show_navaids=False, tags=[tag]))
        return canvas.grab().toImage()

    def painted(image, xs, ys):
        return any(image.pixelColor(x, y).alpha() > 0 for x in xs for y in ys)

    plain = grab(DrawTag(200, 200, "DAL68", "mine"))
    two = grab(DrawTag(200, 200, "DAL68 B738", "mine", detail="ITKO 350"))
    assert not painted(plain, range(218, 260), range(188, 198)) and painted(two, range(218, 260), range(188, 198))
    lit = grab(DrawTag(200, 200, "DAL68", "offered_to_me", highlight=True))
    assert painted(lit, range(186, 189), range(198, 203))          # ring left of the 16 px box
    assert not painted(plain, range(186, 189), range(198, 203))
```

- [ ] **Step 2: Run to see it fail**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider -k second_tag_line`
Expected: FAIL (`DrawTag` has no `detail` / `highlight`).

- [ ] **Step 3: Implement** in `src/vector365/overlay/ui/canvas.py`

Add a colour next to the others:

```python
HIGHLIGHT = QColor(80, 200, 255, 230)     # being transferred to me: ring until accepted/refused
```

Extend `DrawTag`:

```python
@dataclass
class DrawTag:
    x: float
    y: float
    label: str                   # first line: "DAL68 B738 *"
    colour: str = "unassumed"
    flash: bool = False
    walloped: bool = False
    heading: int | None = None   # assigned heading: dashed line (its "H270" text is part of detail)
    detail: str = ""             # second line: "ITKO 350 H270"
    highlight: bool = False      # pulsing ring: this aircraft is being transferred to me
```

In `_paint_tags`, replace the block from `p.drawText(QPointF(t.x + 18, t.y - 18), t.label)` to the end of the loop:

```python
            p.drawText(QPointF(t.x + 18, t.y - 18), t.label)
            if t.detail:
                p.drawText(QPointF(t.x + 18, t.y - 4), t.detail)
            if t.highlight:
                p.setPen(QPen(HIGHLIGHT, 2))
                p.drawEllipse(QPointF(t.x, t.y), 13 if s.flash_on else 16, 13 if s.flash_on else 16)
            if t.heading is not None:
                p.setPen(QPen(colour, 1.5, Qt.PenStyle.DashLine))
                length = heading_line_px(proj.nm_per_px)
                p.drawLine(QPointF(t.x, t.y), QPointF(*heading_end(t.x, t.y, t.heading, length)))
```

(The old code drew `f"H{t.heading:03d}"` itself; that text now comes in `detail` from `ClientState.tag_lines`.)

- [ ] **Step 4: Run the canvas tests**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider -k canvas`
Expected: all pass.

---

### Task 9: Panels — FLP picker, editable plan window, FLP list, top-bar button

**Files:**
- Modify: `src/vector365/overlay/ui/panels.py`
- Test: `tests/overlay/test_app.py`

- [ ] **Step 1: Write the failing tests** (append to `tests/overlay/test_app.py`)

```python
def _plan(key, tag_id=None, posted_at=0.0, **fields):
    return {"key": key, "callsign": key, "tag_id": tag_id, "posted_at": posted_at, "updated_at": posted_at,
            "aircraft_type": "", "stand": "", "departing": "", "arriving": "", "flight_level": "",
            "flight_rules": "", "route": "", "remarks": "", **fields}


def test_plan_picker_filters_by_callsign_and_returns_the_key(qapp):
    from PyQt6.QtTest import QTest
    from vector365.overlay.ui.panels import PlanPicker
    dlg = PlanPicker([_plan("DAL68", departing="IRFD", arriving="ITKO"), _plan("BAW1")])
    assert dlg.table.rowCount() == 2
    QTest.keyClicks(dlg.search, "dal")
    assert dlg.table.rowCount() == 1 and dlg.table.item(0, 0).text() == "DAL68"
    dlg.table.selectRow(0)
    dlg.choose()
    assert dlg.chosen == "DAL68"


def test_plan_window_edits_only_what_changed_and_only_when_allowed(qapp):
    from vector365.overlay.ui.panels import FlightPlanDialog
    p = _plan("DAL68", aircraft_type="B738", remarks="")
    ro = FlightPlanDialog(p, "DAL68", editable=False, can_change=False)
    assert ro.inputs == {} and not ro.save_btn.isVisible()
    rw = FlightPlanDialog(p, "DAL68", editable=True, can_change=True)
    rw.inputs["remarks"].setText("heavy")
    rw.inputs["aircraft_type"].setText("B738")
    assert rw.edits() == {"remarks": "heavy"}
    rw.change_plan()
    assert rw.change_requested


def test_flp_list_window_rows_and_open(qapp, world):
    from tests.overlay.test_model import state as model_state
    from vector365.overlay.ui.panels import FlpListWindow
    s = model_state(world, plans=[_plan("A1", posted_at=1), _plan("B2", tag_id="t1", posted_at=5)],
                    tags=[{"id": "t1", "callsign": "B2", "x": 0, "y": 0, "owner": "IRFD_TWR", "offer_to": None,
                           "offer_at": None, "last_seen": 0, "last_seen_by": None, "walloped": False,
                           "plan_key": "B2"}])
    w = FlpListWindow(s)
    w.refresh()
    assert [w.table.item(r, 0).text() for r in range(w.table.rowCount())] == ["A1", "B2"]
    assert w.table.item(1, 7).text() == "IRFD_TWR"
    opened = []
    w.open_plan.connect(opened.append)
    w.table.selectRow(1)
    w._open()
    assert opened == ["B2"]
```

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider -k "picker or plan_window or flp_list"`
Expected: FAIL (classes missing, `FlightPlanDialog` signature differs).

- [ ] **Step 3: Implement** in `src/vector365/overlay/ui/panels.py`

Update the module docstring's first line to mention the FLP list:

```python
"""The overlay's small windows: top bar, connect box, ATC list, wallops, flight plans and
the FLP list (spec 3.1, 4.2, 6.3, 7.4, 9, 10; flight plans on aircraft 4). They only read
`ClientState` and report what the user chose through signals or callbacks; the app sends
the relay messages.
"""
```

Add the import:

```python
from vector365.shared.flightplan import EDITABLE_FIELDS, normalise_callsign
```

Top bar: add a signal and button. In `TopBar`'s class body next to `wallops_clicked = pyqtSignal()`:

```python
    flp_clicked = pyqtSignal()
```

In `TopBar.__init__` after `self.wallops_btn = QPushButton("Wallops")`:

```python
        self.flp_btn = QPushButton("FLP")
```

Add `self.flp_btn` to the row (right after `self.atc_btn` in the `for w in (...)` that adds buttons), connect it next to the other buttons:

```python
        self.flp_btn.clicked.connect(self.flp_clicked)
```

and add `self.flp_btn` to the tuple in `set_lineup_mode` so it hides while lining up:

```python
        for w in (self.connect_btn, self.atc_btn, self.flp_btn, self.lineup_btn, self.recentre_btn,
                  self.sectors_btn, self.navaids_btn):
            w.setVisible(mode is None)
```

Replace `PLAN_FIELDS`, `plan_text` and `FlightPlanDialog`, and add the picker and list:

```python
PLAN_FIELDS = [("callsign", "Callsign"), ("aircraft_type", "Aircraft"), ("departing", "Departing"),
               ("arriving", "Arriving"), ("flight_level", "FL"), ("flight_rules", "Rules"), ("stand", "Stand"),
               ("route", "Route"), ("remarks", "RMKS"), ("pilot_name", "Pilot (Discord)"),
               ("pilot_username", "Discord user"), ("roblox", "Roblox")]
_LABELS = dict(PLAN_FIELDS)


def plan_text(plan: dict | None, callsign: str) -> list[tuple[str, str]]:
    if not plan:
        return [("", f"No flight plan attached to {callsign}.")]
    return [(label, str(plan[key])) for key, label in PLAN_FIELDS if plan.get(key)]


def _route(plan: dict) -> str:
    dep, arr = plan.get("departing") or "?", plan.get("arriving") or "?"
    return f"{dep} → {arr}"


class PlanPicker(QDialog):
    """FLP…: pick one of the recent flight plans (newest first), filtered by callsign."""

    def __init__(self, plans: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("FLP — choose the flight plan")
        self.setStyleSheet(STYLE)
        self.resize(420, 320)
        self.plans = plans
        self.chosen: str | None = None
        col = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Callsign…")
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Callsign", "Type", "Dep → Arr"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        col.addWidget(self.search)
        col.addWidget(self.table)
        col.addWidget(buttons)
        self._keys: list[str] = []
        self.search.textChanged.connect(self._fill)
        self.table.cellDoubleClicked.connect(lambda *_: self.choose())
        buttons.accepted.connect(self.choose)
        buttons.rejected.connect(self.reject)
        self._fill("")

    def _fill(self, text: str) -> None:
        needle = normalise_callsign(text)
        rows = [p for p in self.plans if needle in p["key"]]
        self._keys = [p["key"] for p in rows]
        self.table.setRowCount(len(rows))
        for i, p in enumerate(rows):
            for j, value in enumerate((p["callsign"], p.get("aircraft_type", ""), _route(p))):
                self.table.setItem(i, j, QTableWidgetItem(value))
        if rows:
            self.table.selectRow(0)

    def choose(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._keys):
            self.chosen = self._keys[row]
            self.accept()


class FlightPlanDialog(QDialog):
    """One flight plan. Editable (Save) for the controller who has the aircraft assumed and
    supervisors; "Change plan…" swaps which plan is on the aircraft."""

    def __init__(self, plan: dict | None, callsign: str, editable: bool = False, can_change: bool = False,
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"FLP — {callsign}")
        self.setStyleSheet(STYLE)
        self.plan = plan or {}
        self.inputs: dict[str, QLineEdit] = {}
        self.change_requested = False
        form = QFormLayout(self)
        if not plan:
            form.addRow("", QLabel(f"No flight plan attached to {callsign}."))
        for key, label in PLAN_FIELDS:
            if not plan:
                break
            if editable and key in EDITABLE_FIELDS:
                box = QLineEdit(str(plan.get(key) or ""))
                self.inputs[key] = box
                form.addRow(label, box)
            elif plan.get(key):
                v = QLabel(str(plan[key]))
                v.setWordWrap(True)
                v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                form.addRow(label, v)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.save_btn = buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_btn.setVisible(bool(self.inputs))
        self.change_btn = buttons.addButton("Change plan…" if plan else "Attach plan…",
                                            QDialogButtonBox.ButtonRole.ActionRole)
        self.change_btn.setVisible(can_change)
        self.change_btn.clicked.connect(self.change_plan)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def edits(self) -> dict[str, str]:
        """Only the fields that changed."""
        return {k: box.text().strip() for k, box in self.inputs.items()
                if box.text().strip() != str(self.plan.get(k) or "")}

    def change_plan(self) -> None:
        self.change_requested = True
        self.accept()


class FlpListWindow(QWidget):
    """Every available flight plan: unattached first, then the ones on aircraft (with owner)."""
    open_plan = pyqtSignal(str)

    COLUMNS = ["Callsign", "Type", "Dep → Arr", "FL", "Rules", "Route", "RMKS", "Aircraft / owner"]

    def __init__(self, state: ClientState, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.Tool)
        self.state = state
        self.setWindowTitle("FLP")
        self.setStyleSheet(STYLE)
        self.resize(760, 320)
        col = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Callsign…")
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        col.addWidget(self.search)
        col.addWidget(self.table)
        self._keys: list[str] = []
        self.search.textChanged.connect(lambda _: self.refresh())
        self.table.cellDoubleClicked.connect(lambda *_: self._open())

    def refresh(self) -> None:
        needle = normalise_callsign(self.search.text())
        rows = [p for p in self.state.plan_list() if needle in p["key"]]
        self._keys = [p["key"] for p in rows]
        self.table.setRowCount(len(rows))
        for i, p in enumerate(rows):
            t = self.state.tags.get(p.get("tag_id") or "")
            holder = (t["owner"] or "unassumed") if t else ""
            values = [p["callsign"], p.get("aircraft_type", ""), _route(p), p.get("flight_level", ""),
                      p.get("flight_rules", ""), p.get("route", ""), p.get("remarks", ""), holder]
            for j, value in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(value or "")))
        self.table.resizeColumnsToContents()

    def _open(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._keys):
            self.open_plan.emit(self._keys[row])
```

Remove `_LABELS` if nothing ends up using it.

- [ ] **Step 4: Run the panel tests**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider -k "picker or plan_window or flp_list"`
Expected: all pass.

---

### Task 10: Wire it into the app

**Files:**
- Modify: `src/vector365/overlay/app.py`
- Test: `tests/overlay/test_app.py`

- [ ] **Step 1: Write the failing test** (append to `tests/overlay/test_app.py`; uses the live-relay `overlay` fixture)

```python
def test_flight_plan_attach_edit_and_release_through_the_overlay(qapp, overlay, relay, monkeypatch):
    from vector365.overlay.ui import panels
    from vector365.shared.flightplan import parse_flight_plan
    app = overlay
    pump(qapp, lambda: app.state.me is not None)
    app.send({"type": "connect", "callsign": "IRFD_TWR", "frequency": "121.000"})
    pump(qapp, lambda: app.state.connected)
    line_up(app)
    relay.post_flight_plan(parse_flight_plan("Callsign: DAL68\nAircraft Type: B738\nArriving: ITKO\nFL: 350"))
    pump(qapp, lambda: "DAL68" in app.state.plans)
    pump(qapp, lambda: app.worker.latest is not None and len(app.worker.latest.sightings) == 2)
    lid = app.worker.latest.sightings[0][0]
    track = next(t for t in app.worker.latest.tracks if t.id == lid)

    class Pick:                       # stands in for the picker dialog: choose DAL68
        def __init__(self, plans, parent=None):
            self.chosen = "DAL68"
        def exec(self):
            return 1
    monkeypatch.setattr("vector365.overlay.app.PlanPicker", Pick)
    monkeypatch.setattr("vector365.overlay.app.protect", lambda w: None)
    app.do_action("fp.pick", lid, None, track)
    pump(qapp, lambda: app.state.tag_for_local(lid) is not None)
    tv = app.state.tag_for_local(lid)
    assert tv.callsign == "DAL68" and tv.plan_key == "DAL68"
    assert {t.label: t.detail for t in app.build_scene().tags} == {"DAL68 B738": "ITKO 350"}

    app.do_action("assume", None, tv, track)
    pump(qapp, lambda: app.state.tag_view(tv.id).state == "mine")
    app.send({"type": "fp.edit", "plan_key": "DAL68", "fields": {"remarks": "heavy"}})
    pump(qapp, lambda: app.state.plans["DAL68"].get("remarks") == "heavy")
    assert [t.label for t in app.build_scene().tags] == ["DAL68 B738 *"]

    app.do_action("release", None, app.state.tag_view(tv.id), track)
    pump(qapp, lambda: "DAL68" not in app.state.plans)
    assert app.state.tag_view(tv.id).owner is None
```

The live relay fixture is in `tests/overlay/live_relay.py`. Add a helper method there so tests can feed a Discord post into the running relay (find the class that holds the started app / `Hub`; it already starts uvicorn on a free port):

```python
    def post_flight_plan(self, plan) -> None:
        """Feed a parsed Discord flight-plan post into the running relay, as the bot would."""
        import asyncio
        hub = self.app.state.hub
        asyncio.run_coroutine_threadsafe(hub.run(hub.state.upsert_flight_plan, plan, None, None),
                                         self.loop).result(5)
```

Read `live_relay.py` first: use whatever attribute names it has for the FastAPI app and the server's event loop (the relay app stores the hub on `app.state.hub`, see `relay/app.py`). If the server loop isn't kept, keep it when the server starts (e.g. `self.loop = asyncio.get_running_loop()` inside the server thread's startup) and use that.

Also check the track list attribute on `EngineResult` (`app.worker.latest`): this plan assumes `.tracks` with objects having `.id`; if it's named differently, use the name `app.hit` uses.

- [ ] **Step 2: Run to see it fail**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider -k through_the_overlay`
Expected: the new test FAILs (`fp.pick` not handled, `detail` empty).

- [ ] **Step 3: Implement** in `src/vector365/overlay/app.py`

Import the new panels (extend the `from .ui.panels import (...)` list):

```python
    FlpListWindow,
    PlanPicker,
```

Create the window and wire the button (next to `self.wallops = WallopWindow(...)` and the other `tb.` connections):

```python
        self.flps = FlpListWindow(self.state, self.canvas)
```

```python
        tb.flp_clicked.connect(lambda: self._toggle(self.flps))
        self.flps.open_plan.connect(self.open_plan)
```

Add `self.flps` to the windows passed to `protect` in `start()`:

```python
        for w in (self.topbar, self.atc, self.wallops, self.flps):
            protect(w)
```

Refresh it with the other panels in `_refresh_panels`:

```python
        if self.flps.isVisible():
            self.flps.refresh()
```

In `build_scene`, use the plan text and the highlight for both tag kinds. Replace the local-tag `DrawTag(...)`:

```python
                line1, line2 = self.state.tag_lines(tv)
                scene.tags.append(DrawTag(x, y, line1 + ("?" if unsure else ""), colour,
                                          walloped=self.state.is_supervisor and (
                                              tv.walloped or tv.callsign.replace(" ", "").upper() in walloped),
                                          heading=tv.heading, detail=line2,
                                          highlight=tv.state == "offered_to_me"))
```

and the remote-tag one:

```python
                    line1, line2 = self.state.tag_lines(tv)
                    scene.tags.append(DrawTag(x, y, line1, "remote" if online else "offline",
                                              heading=tv.heading, detail=line2,
                                              highlight=tv.state == "offered_to_me"))
```

In `do_action`, replace the `"plan"` branch and add `"fp.pick"`:

```python
        elif action == "fp.pick":
            self.pick_plan(tv, track)
        elif action == "plan":
            self.open_plan_for_tag(tv, track)
```

Add these methods after `do_action`:

```python
    def _track_pos(self, track) -> tuple[float, float] | None:
        result = self.worker.latest
        return next(((gx, gy) for lid, gx, gy in (result.sightings if result else []) if lid == track.id), None)

    def pick_plan(self, tv, track) -> None:
        """FLP…: choose a recent plan and put it on this aircraft (tagging it if untagged)."""
        dlg = PlanPicker(self.state.unattached_plans(), self.canvas)
        protect(dlg)
        if not dlg.exec() or not dlg.chosen:
            return
        if tv is not None:
            self.send({"type": "fp.attach", "plan_key": dlg.chosen, "tag_id": tv.id})
            return
        pos = self._track_pos(track) if track is not None else None
        if pos is None:
            self.notice("That aircraft moved out of view.")
            return
        self.send({"type": "fp.attach", "plan_key": dlg.chosen, "local_id": track.id, "x": pos[0], "y": pos[1]})

    def open_plan_for_tag(self, tv, track) -> None:
        plan = self.state.plan_of(tv)
        dlg = FlightPlanDialog(plan, tv.callsign, editable=bool(plan and self.state.can_edit_plan(plan)),
                               can_change=self.state.can_change_plan(tv), parent=self.canvas)
        protect(dlg)
        if not dlg.exec():
            return
        if dlg.change_requested:
            self.pick_plan(tv, track)
        elif plan and dlg.edits():
            self.send({"type": "fp.edit", "plan_key": plan["key"], "fields": dlg.edits()})

    def open_plan(self, key: str) -> None:
        """A row in the FLP list."""
        plan = self.state.plans.get(key)
        if plan is None:
            return
        dlg = FlightPlanDialog(plan, plan["callsign"], editable=self.state.can_edit_plan(plan),
                               parent=self.canvas)
        protect(dlg)
        if dlg.exec() and dlg.edits():
            self.send({"type": "fp.edit", "plan_key": key, "fields": dlg.edits()})
```

Simplify the existing `"tag.create"` branch to use `_track_pos(track)` instead of its inline `next(...)`.

- [ ] **Step 4: Run the app tests**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay/test_app.py -q -p no:cacheprovider`
Expected: all pass. If `test_tag_assume_and_handoff_through_the_overlay` checks `labels == {"DAL68": "unassumed"}`, it still passes (no plan: first line is just the callsign).

---

### Task 11: Spec touch-up, full test run, playtest

**Files:**
- Modify: `docs/superpowers/specs/2026-12-13-vector365-flight-plans-on-aircraft-design.md`

- [ ] **Step 1: Bring spec 7.1 in line with the build**: the relay deletes a plan on release (no `released` flag). Replace the `StoredPlan` bullet with:

```markdown
- `StoredPlan` gains `remarks` (on `FlightPlan`), `updated_at` (replaces expiry from `posted_at`) and `app_edited` (fields changed in the app, for the Discord-merge rule in 5). Release and timeout delete the plan; a new Discord post creates it again.
```

- [ ] **Step 2: Run all tests (two halves)**

Run: `.venv/Scripts/python.exe -m pytest tests/overlay tests/shared tests/tools tests/test_smoke.py -q -p no:cacheprovider`
Run: `.venv/Scripts/python.exe -m pytest tests/relay -q -p no:cacheprovider`
Expected: all pass (1 skip for the live mouse-pointer test is fine).

- [ ] **Step 3: Restart relay and overlay for the user** (stop the running ones they started through the app first), then hand over this playtest checklist:
  - Post a plan in the Discord FP channel (or ask for a dev-feed); Ctrl+right-click an untagged aircraft → FLP… → pick it → tag shows `CALLSIGN TYPE` / `DEST FL`.
  - Assume → menu shows Transfer → and Release; Transfer to a second controller → their aircraft pulses with a ring until Accept.
  - Open FLP from the menu: owner can edit and Save; another controller sees it read-only; RMKS shows `*` on the tag.
  - FLP button on the top bar lists plans, unattached first; double-click opens the plan.
  - Release → plan disappears from the FLP list, tag stays unowned.
  - Supervisor connected on a station: Assume on someone else's aircraft takes it over.

- [ ] **Step 4: Wait for the user to say "commit"**, then commit everything in one commit on `main` and push.
