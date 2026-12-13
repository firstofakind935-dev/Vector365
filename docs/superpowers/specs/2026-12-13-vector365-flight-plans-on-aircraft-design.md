# vector365: flight plans on aircraft — design

Date: 2026-12-13. Builds on the main design (`2026-12-05-vector365-design.md`), sections 6 (tags), 9 (flight plans) and 11 (relay protocol). Where this document and the main design disagree, this one wins.

## 1. Goal

Controllers attach a pilot's flight plan to the aircraft on the map when the pilot calls up, instead of only reading plans in a separate view. The plan then travels with the aircraft from controller to controller until the last controller releases it.

There is **no automatic tagging**: a controller always chooses which plan belongs to which aircraft. Screen tracking (vision, tags following blips) is unchanged.

## 2. Terms

- **Plan:** a flight plan read from the Discord flight-plan channel (main design section 9), stored on the relay by normalised callsign.
- **Available plan:** a plan that is still on the FLP list: not released, not timed out. Attached plans are available too (they're shown with the aircraft they're on).
- **Attached:** a tag carries a plan's key; the tag's callsign is the plan's callsign.
- **Owner:** the station that has the tag assumed (existing tag `owner`).

## 3. Right-click menu (Ctrl + right-click an aircraft)

Top of the menu, in this order:

| Aircraft | Items |
|---|---|
| Untagged | **FLP…** (pick a plan, see 4.1) · Tag aircraft… (no-plan fallback, as today) |
| Tagged, not assumed | **Assume** · **FLP** |
| Tagged, assumed by me | **Transfer →** (available stations) · **Release** · **FLP** |
| Being transferred to me | **Accept** · Refuse · **FLP** |
| Tagged, assumed by another station, I'm a supervisor | **Assume** (takes it over) · **Transfer →** · **Release** · **FLP** |

Below those, unchanged: Vector… / Clear heading, Wallop…, Edit tag…, Remove tag (same permissions as today, supervisors always).

- **Transfer →** is today's "Handoff →" renamed; it replaces Assume once the aircraft is assumed. The automatic handoff prompt at FIR boundaries uses the same word ("transfer to …?").
- **Accept:** while an aircraft is being transferred to me, it is **highlighted** on my overlay (a pulsing ring around the tag box) until I accept or refuse, or the offer times out.

## 4. Flight plans in the overlay

### 4.1 FLP picker (untagged aircraft)

**FLP…** opens a small list of available plans that are not attached to an aircraft, newest first, with a callsign search box. Each row: callsign, type, departure → arrival. Picking a row tags the aircraft with that callsign and attaches the plan (one relay message, see 7). If a plan with that callsign is already attached to another tag, it isn't offered.

### 4.2 FLP window (tagged aircraft, or a row in the FLP list)

Shows the plan's fields: callsign, aircraft type, stand, departing, arriving, FL, flight rules, route, **RMKS**. Supervisors also see the pilot's Discord and Roblox names (as today).

- **Editable** (Save button enabled) for: the controller who has the aircraft assumed, and supervisors. A plan that is not on an assumed aircraft (unattached, or on an unassumed tag) is editable by supervisors only.
- Editable fields: aircraft type, stand, departing, arriving, FL, flight rules, route, RMKS. The callsign is not editable here (Edit tag… changes a tag's callsign; the plan is then detached).
- Saving sends the changes to the relay; every overlay sees them straight away. Discord is never written to.
- On a tagged aircraft with a plan attached, the window has **Change plan…**, which opens the picker (4.1) to attach a different plan (same permission as editing).
- On a tagged aircraft with no plan, the window shows the picker instead.

### 4.3 FLP list (top bar)

A new **FLP** button on the top bar opens a window with every available plan:

- Columns: callsign, type, dep → arr, FL, rules, route, RMKS, aircraft/owner (blank if not attached).
- Unattached plans first, then attached ones; newest first within each group. Search box filters by callsign.
- Double-clicking a row opens the FLP window (4.2) for that plan.

### 4.4 Tag on the map

```
DAL68 B738 *
ITKO 350 H270
```

- Line 1: callsign, aircraft type, and `*` when RMKS is not empty.
- Line 2: arrival ICAO, FL, and the assigned heading (if any). Missing fields are left out.
- A tag without a plan looks as it does today (callsign, heading).

## 5. Lifetime of a plan

- **Released:** Release (owner or supervisor) unassumes the aircraft **and** removes its plan from the available list. The tag stays on the map with its callsign (unowned) until it's no longer seen, as today. Discord is not touched.
- **Timeout:** a plan leaves the list after **5 hours with no updates** (replaces the 4 hours from posting). An update is: a Discord post or edit of that plan, an edit in the app, attaching it, or activity on the tag it's attached to (assume, transfer, accept, heading, or the aircraft being seen on screen).
- **Re-posted:** a new Discord post or an edit for a released or timed-out callsign makes it available again as a fresh plan (not attached).
- **Discord vs app edits:** a later Discord post or edit replaces the fields the post contains; app edits to fields the post doesn't contain (e.g. RMKS when the post has no remarks line) are kept.
- **Tag dropped** (aircraft not seen for 10 s, as today): the plan stays available and becomes unattached, so a controller can attach it again.

## 6. Permissions summary

| Action | Controller | Supervisor |
|---|---|---|
| Attach a plan (FLP…) | yes, to an untagged aircraft or a tag they may manage | always |
| Assume | unowned aircraft | any aircraft, including one another station owns (takes it over; the old owner's overlay updates) |
| Transfer, Release | owner | always |
| Edit a plan | owner of the aircraft it's attached to | always |
| Accept / Refuse | the station it's offered to | the station it's offered to |

Supervisors can do anything with any aircraft. Observers can open plans read-only (without pilot identity), as today.

## 7. Relay changes

### 7.1 State

- `Tag` gains `plan_key: str | None` (normalised callsign of the attached plan).
- `StoredPlan` gains `remarks` (on `FlightPlan`), `updated_at` (replaces expiry from `posted_at`), `released: bool`, and `app_edited: set[str]` (fields changed in the app, for the Discord-merge rule in 5).

### 7.2 Messages (overlay → relay)

| Message | Fields | Rule |
|---|---|---|
| `fp.attach` | `local_id` or `tag_id`, `plan_key`, `x`, `y` | Untagged (`local_id`): creates the tag with the plan's callsign and attaches. Tagged: attaches (or replaces) the plan. Refused if the plan is released or attached to another tag. |
| `fp.edit` | `plan_key`, `fields` | Owner of the attached tag, or supervisor. Unknown or callsign fields refused. |
| `release` | `tag_id` | Existing message; now also marks the attached plan released. |
| `assume` | `tag_id` | Existing; a supervisor may now assume an owned tag. |

Relay → overlay: `fp.updated` now carries `remarks`, `updated_at` and attached `tag_id`; new `fp.removed {plan_key}` when a plan is released or times out. Tags carry `plan_key`.

### 7.3 Parser

`parse_flight_plan` also reads `Remarks:` / `RMK:` / `RMKS:` lines into `remarks`.

## 8. Not in scope

- Automatic tagging or matching plans to aircraft.
- Writing anything back to Discord.
- Arrival/departure strip bays or ordering beyond the FLP list.
- Keeping plans across a relay restart (still lost, as in the main design).

## 9. Testing

- Shared/relay unit tests: attach (untagged and tagged), refused attaches, edit permissions (owner, other controller, supervisor, unattached plan), release closes the plan, 5-hour inactivity timeout, Discord re-post after release, Discord/app merge, supervisor assume of an owned tag, tag drop detaches.
- Parser tests for RMKS.
- Overlay tests: menu items per aircraft state (table in 3), FLP picker filtering, FLP window editability, FLP list ordering, tag text, transfer highlight.
- Playtest in game with two controllers and a supervisor before committing.
