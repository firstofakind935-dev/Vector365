# vector365 — Design

Date: 2026-12-05
Status: Approved in brainstorming, awaiting written-spec review

## 1. Purpose

vector365 is a free, standalone overlay for ATC24 controllers, supervisors and observers in the Roblox game *Pilot Training Flight Simulator* (PTFS). It grows the idea behind Vector24 (a heading/vector drawing overlay) into a shared radar-style tool:

- Tag red aircraft blips on the in-game map with callsigns, and share tags live with everyone using vector365.
- Assume, hand off and release aircraft between stations, with automatic handoff prompts at sector boundaries.
- Show FIR/TMA sector lines, staffed sectors, and an ATC list of relevant stations using top-down coverage.
- Let controllers wallop (report) aircraft to supervisors.
- Show pilots' flight plans, read from the community's Discord flight-plan channel.

There is no game API. Aircraft are known only where someone running vector365 can see them on their screen.

vector365 is a stepping stone and completely separate from AutoATC: it has no runtime dependency on AutoATC. Some data files are copied in (see §8).

## 2. Users and roles

Roles are decided by Discord roles in the community server (mapping in relay config).

| Role | Who | Can do |
|---|---|---|
| Observer | Any member of the server | See everything (tags, sectors, ATC list, flight plans without pilot identity). Overlay passively sends sightings that keep existing tags alive. Cannot create, edit, assume, hand off or wallop. |
| Controller | Has the controller role | Connect to a station; create tags; assume/release/hand off tags they own; accept/refuse handoffs offered to their station; wallop; edit/remove own tags. |
| Supervisor | Has the supervisor role | Everything a controller can do on any tag, plus: receive/acknowledge/resolve wallops; see pilot Discord + Roblox identity; switch the active rules profile; force a station off. Can connect openly as supervisor or hidden (listed as an observer, powers kept). |

## 3. Architecture

Two Python programs in this repository, plus copied data.

```
vector365/
  overlay/      PyQt6 desktop overlay (Windows first)
  relay/        FastAPI + websocket service, Discord login, flight-plan bot
  shared/       code used by both: grid maths, coverage rules, FP parser, message schemas
  data/         copied/derived data files (see §8)
  tests/
  docs/
```

### 3.1 Overlay app

- **Stack:** Python 3.12, PyQt6 (window and drawing), `mss` (screen capture), `numpy` (image processing), `shapely` (sector geometry), `websockets` client.
- **Window:** transparent, borderless, always on top, click-through by default. Holding **Ctrl** makes it take mouse input (tagging, right-click menu, vector tool, line-up). A slim top bar is always clickable: status, station, alerts, wallop list (supervisors), ATC list toggle, Re-centre.
- **Distribution:** PyInstaller in folder mode, wrapped in an Inno Setup installer `vector365-setup.exe`. Python is bundled privately in the app folder. Nothing is installed system-wide. Admin rights are not required (per-user install).
- **Requires** PTFS in windowed or borderless-windowed mode. Exclusive fullscreen cannot be overlaid.

### 3.2 Relay

- **Stack:** Python 3.12, FastAPI + uvicorn (HTTP and websockets), `discord.py` (flight-plan bot), `shapely`.
- **Hosting:** a single instance on Railway (or any host running a Python web service).
- **State:** in memory only. A restart clears everything and clients reconnect.
- **Responsibilities:** Discord login, role mapping, sessions/stations, tags and sighting matching, handoffs, wallops, flight plans, rules profiles, permission checks, logging who sent each update.

## 4. Login and connecting

### 4.1 Discord login

1. On first launch, or when the saved token is missing/expired, the overlay opens the relay's `/login` URL in the browser.
2. The relay runs Discord OAuth2 with scopes `identify` and `guilds.members.read`, reads the user's roles in the configured guild, and maps them to Observer / Controller / Supervisor. Highest role wins. Non-members are refused.
3. The relay redirects to a `http://127.0.0.1:<port>/callback` listener in the overlay with a session token. The overlay saves it in the user's app data folder.
4. Tokens are valid for 7 days. The relay re-reads roles every 15 minutes for connected users. Losing the controller role while on a station disconnects you from it.

### 4.2 Connect box

- **Callsign field** with autocomplete: `<ICAO>_<POS>` where POS is `DEL`, `GND`, `TWR`, `DEP`, `APP` or `CTR`, for example `IRFD_TWR`. Observers use `<anything>_OBS`. Supervisors may use `<anything>_SUP` or a station callsign.
- **Frequency** auto-fills from airport data and can be edited.
- **Hide supervisor status** checkbox, only for supervisors. When ticked, the user is listed under OBS as an observer while keeping supervisor powers.
- **Connect** button. No other options.
- The relay refuses station callsigns the role doesn't allow, unknown airports, and a callsign someone else already holds.

## 5. Map alignment and tracking (overlay)

### 5.1 Coordinate system

All shared positions use the **world grid in nautical miles** (x east, y south, origin at the north-west corner), the same grid as `data/gameFrame.json`'s `gridFromGame`. The overlay keeps a similarity transform (scale, rotation ≈ 0, translation) between screen pixels in the map area and grid nm.

### 5.2 First line-up

- On connect, the overlay draws the station's saved reference view (coastline + sector lines) as an outline. Supervisors and observers choose any airport to line up on.
- The user holds Ctrl and drags/scales the outline over the in-game map, then presses **Lock**. This sets the initial transform.
- The user also confirms the **map area** rectangle (where the in-game map is on screen) so the game's buttons and HUD are excluded.
- The line-up and map area are saved per station and reused next time.

### 5.3 Following pans and zooms

- About 10 times per second, capture the map area in greyscale at reduced resolution.
- Estimate translation and scale between consecutive frames with Fourier–Mellin (log-polar phase correlation) in `numpy`. Update the transform.
- About every 3 seconds, register the current frame against a render of the calibrated coastline at the current transform, and correct accumulated drift.
- If correlation confidence drops below a threshold (fast jump, map closed or covered), set state **Lost alignment**: hide tags and sector lines, stop sending sightings, show "Lost alignment, press Re-centre". **Re-centre** restores the saved line-up view, and the user returns the in-game map to it.

### 5.4 Blip detection

- About 5 times per second on the full-colour capture of the map area.
- Red mask: high saturation, with R well above G and B (thresholds in `overlay/config.toml`) to exclude brownish terrain. The player's own green icon is ignored.
- Connected components on the mask. Keep blobs within the aircraft-icon size range. The blob centroid is the blip position, converted to grid nm.

### 5.5 Local tracking

- Associate blips frame to frame by nearest neighbour within a maximum jump distance, giving local track IDs.
- If two tagged tracks merge into one blob, both tags show `?` and the overlay asks the controller to reassign once they separate. It never guesses.
- About once per second, send `sightings` (local track ID + grid position for every blip in view) to the relay. The relay replies with which tag, if any, each local track matches.

### 5.6 Drawing layers (back to front)

1. Sector lines: 24SPY FIR shapes (normal weight) and TMA shapes (thin). Your own FIR is emphasised. Staffed FIRs are highlighted and labelled with station and frequency. Unstaffed ones are labelled UNICOM.
2. Runway extended centrelines for the connected airport.
3. Vector tool: Ctrl + drag from a point shows a line with live heading (°, 3 digits, grid north) and distance (nm), like Vector24.
4. Tags: callsign label next to the blip, coloured by state (yours / other owner / unassumed / handoff offered to you / `?`).
5. Flashing: handoff offered to you, and walloped aircraft (flashing on supervisor overlays whenever in view).

Everything is stored in grid coordinates and re-projected every frame, so it moves with the map.

## 6. Shared tags, ownership and handoffs

### 6.1 Tag lifecycle

- **Create:** a controller or supervisor Ctrl + clicks an untagged blip and types a callsign. Callsigns are uppercased; matching ignores spaces (`MOBIUS 1` = `MOBIUS1`).
- **Keep alive:** the relay matches each incoming sighting to the nearest tag within **1.5 nm** and updates that tag's position. Sightings from any role (observer included) keep tags alive. Newest report wins.
- **Drop:** if no sighting matches a tag for **10 seconds**, the relay drops it and broadcasts `tag.dropped`. The next controller can re-tag the aircraft.
- Sightings that match no tag are ignored by the relay. Untagged blips appear only on the overlay that sees them.

### 6.2 Ownership states

| State | Meaning |
|---|---|
| Unassumed | Tagged, nobody owns it |
| Assumed | Owned by one station. Only the owner or a supervisor can hand it off, release it, edit or remove it |
| Handoff offered | Offered by the owner to another station. Flashes on the receiver's overlay |
| Accepted | Receiver becomes owner |
| Refused / timed out (30 s) | Stays with the original owner |
| Released / to UNICOM | Back to unassumed. Stays tagged while anyone sees it |

### 6.3 Right-click menu

Ctrl + right-click on a blip:

- **Flight plan** (view)
- **Assume** / **Release**
- **Handoff →** relevant stations (§7) with frequency, or **UNICOM** with the unicom frequency
- **Wallop**
- **Edit tag** / **Remove tag** (owner or supervisor)

### 6.4 Automatic handoff prompt

For aircraft assumed by an APP, DEP or CTR station: when the tag comes within **2 nm** (configurable) of the station's FIR boundary, heading outward, the overlay opens the handoff menu with a suggestion preselected:

- The FIR the aircraft is heading into, found from its last few positions.
- That FIR's covering station (its top staffed station among CTR/APP/DEP), or UNICOM if none.

Handoffs between positions inside the same FIR (for example DEP → APP by altitude) are left to the controller. vector365 does not know aircraft altitude.

## 7. Stations, coverage and the ATC list

### 7.1 Position stack and FIR membership

- Stack, bottom to top: **DEL → GND → TWR → DEP → APP → CTR**.
- DEL/GND/TWR belong to an airport. DEP/APP/CTR belong to the airport's controlling FIR, using `data/station_map.json` (copied from AutoATC's `StationMap.js`). For example, IMLR's APP/CTR are IRFD's. Airports mapped to `UNICOM` have no TRACON.

### 7.2 Top-down coverage

An unstaffed position is covered by the nearest staffed position above it in the same airport/FIR stack. If nothing above is staffed, it's uncovered (UNICOM).

### 7.3 Relevant stations

Each position has neighbour positions:

| Position | Neighbours |
|---|---|
| DEL | GND, APP |
| GND | DEL, TWR |
| TWR | GND, APP |
| DEP / APP | TWR, CTR, plus each neighbouring FIR's top station |
| CTR | the highest staffed station below it in its own FIR, plus each neighbouring FIR's top station |

A station's relevant list is the union of the neighbours of every position it covers. Each neighbour is replaced by the station covering it, then duplicates and the station itself are removed. A neighbouring FIR with no staffed CTR/APP/DEP is listed as `UNICOM <freq>`.

Neighbouring FIRs are FIR shapes that share an edge (shapely `touches`/`intersects` with a small buffer), computed once at startup.

Worked examples (IRFD):

| Online | GND sees | DEL sees |
|---|---|---|
| DEL, GND, TWR, APP, CTR | DEL, TWR | GND, APP |
| GND, TWR, CTR | TWR, CTR | – |
| DEL, GND, CTR | DEL, CTR | GND, CTR |

IBTH CTR with IBTH TWR, IPPH APP and IRFD CTR online, IBTH APP off, ISKP empty: sees IRFD_CTR, IPPH_APP, IBTH_TWR, ISKP UNICOM.

### 7.4 ATC list window

- **Columns:** Callsign · Frequency · Name (Discord display name).
- **Filters:** Relevant (default), All ATC, OBS, DEL, GND, TWR, APP, CTR.
- **Order:** top-down: CTR at the top, then APP, DEP, TWR, GND, DEL at the bottom. In All ATC, grouped by FIR, each group in that order. Your own station is highlighted.
- The same coverage logic drives the handoff menu and sector highlighting.

## 8. Data

Copied into `data/` and converted to JSON at build time by scripts in `tools/`:

| File | Source | Notes |
|---|---|---|
| `game_frame.json` | AutoATC `data/gameFrame.json` | Grid transforms. The user owns AutoATC |
| `airports.json` | AutoATC `data/charts/*.json` + 24SPY airport positions | ICAO, name, position (grid nm), runways, frequencies |
| `frequencies.json` | AutoATC `data/frequencies.json` | Station frequencies and the UNICOM frequency |
| `station_map.json` | AutoATC 365radar `StationMap.js` | Airport → controlling FIR |
| `coast.json` | AutoATC 365radar `coast.svg`, converted to grid nm | For line-up and drift correction |
| `sectors.json` | 24SPY FIR/TMA outlines (via AutoATC `spy24Data.js`), converted to grid nm | The primary `FIR` shape is used for IBTH and ISKP. `FIR2` shapes are kept in the file but not used |
| `rules_profiles.json` | New | Ships with one `Default` profile (name + altitude-split text shown as a reminder). Admins edit it |

**Licensing:**
- The 24SPY data is used under its licence: attribution to Tiago Murteira (tiaguinho_2009), non-commercial only, and a notice that it was modified. `data/24SPY-NOTICE.md` carries the full licence and the list of changes, and the overlay's About box credits it. vector365 stays free.
- Nothing is copied from 24Radar-derived (GPLv3) files such as `fixes.js` or `worldMapAnchors.js`.

## 9. Flight plans

- The relay runs a Discord bot in the configured flight-plan channel (needs the Message Content intent).
- **Parser** (in `shared/`, used by the relay):
  - Reads `Key: Value` lines.
  - Keys are case-insensitive, whitespace around `:` is optional, and trailing spaces are trimmed.
  - Known keys: Discord, Roblox, Callsign, Aircraft Type, Stand, Departing, Arriving, FL, Flight Rules, Route. Unknown lines are ignored and missing fields are left blank.
  - `<@id>` in Discord is resolved to the pilot's display name and username.
  - Messages without a Callsign line are ignored.
- Plans are stored by normalised callsign (uppercase, no spaces). A newer post or an edit replaces the plan. Plans expire after **4 hours**.
- **Visibility:** pilot Discord and Roblox identity are shown to supervisors only. Everyone else sees the other fields.
- Posts that look like flight plans (have a Callsign) but fail to parse other fields are logged on the relay.

## 10. Wallops

- A controller selects **Wallop** on a tag and may enter a short reason.
- The report contains: callsign, reporting station, sector (FIR), reason, time, reporting controller's Discord display name and username, and the pilot's Discord and Roblox names from the flight plan if one exists.
- Supervisors get it in the wallop list in the top bar, with an alert. The aircraft flashes on supervisor overlays whenever it's in view.
- Statuses: open → acknowledged → resolved. Reports stay until a supervisor resolves them, even if the tag drops. If the callsign is re-tagged while the wallop is open, the tag is marked walloped again.
- No Discord channel posting in this version.

## 11. Relay data and protocol

### 11.1 In-memory state

- **Session:** Discord ID, display name, username, role, hidden-supervisor flag, callsign/station, frequency, connected time, last heartbeat.
- **Tag:** id, callsign, grid x/y, owner station or none, handoff offer (to station, offered at), last seen, last seen by, walloped flag.
- **Wallop:** id, callsign, reason, station, FIR, reporter (Discord display name and username), pilot identity, created at, status, handled by.
- **Flight plan:** normalised callsign, fields, pilot Discord ID/name/username, Roblox name, posted at.
- **Rules profiles:** loaded from file, plus the active profile ID.

### 11.2 Messages (JSON over a websocket at `/ws`, authenticated with the session token)

- **From overlay to relay:**
  - `connect` (callsign, frequency, hidden) / `disconnect`
  - `heartbeat`
  - `sightings` (list of {local_id, x, y})
  - `tag.create` (local_id, callsign) / `tag.edit` / `tag.remove`
  - `assume` / `release`
  - `handoff.offer` (tag, to_station) / `handoff.accept` / `handoff.refuse`
  - `wallop.create` (tag, reason) / `wallop.ack` / `wallop.resolve`
  - `profile.set`
  - `force_disconnect` (station)
- **From relay to overlay:**
  - `snapshot` (on connect)
  - `sightings.result` (local_id → tag_id)
  - `tag.updated` / `tag.dropped`
  - `session.joined` / `session.left` / `session.updated`
  - `handoff.incoming` / `handoff.resolved`
  - `wallop.new` / `wallop.updated` (supervisors only)
  - `fp.updated`
  - `profile.changed`
  - `error` (code, message)

All schemas are defined once in `shared/messages.py` (pydantic models) and used by both programs. The relay checks every action against the sender's role and state and logs each with the sender's Discord ID.

## 12. Error handling

| Situation | Behaviour |
|---|---|
| Relay connection lost | The overlay keeps drawing its own blips and sectors, greys out shared tags, shows "Disconnected, reconnecting…", and retries with backoff up to 30 s. On reconnect it gets a fresh snapshot. After 2 minutes away the relay frees the station, and the user reconnects from the connect box |
| Relay restart | Clients reconnect automatically. Tags, wallops and flight plans are lost (accepted for this version) |
| Lost alignment | Tags and sectors hidden, no sightings sent, Re-centre prompt (§5.3) |
| Token expired / role removed | Back to Discord login. Disconnected from the station if the controller role is lost |
| Unreadable flight-plan post | Skipped, logged on the relay |
| Disallowed or stale action | Relay `error`. The overlay shows a short notice |
| Screen capture fails | "Run PTFS in windowed or borderless mode" |

## 13. Testing

- **Unit tests (pytest), in `shared/`:**
  - Grid ↔ pixel transforms
  - Coverage and relevant-station rules, including every example in §7.3
  - FIR neighbour detection
  - Flight-plan parser, using the two real posts from the brainstorming session plus messy variants
  - Tag ownership/handoff state machine
  - Role permission table
- **Image tests:**
  - Blip detection against saved real screenshots
  - Pan/zoom estimation against screenshot pairs with known offset and scale
  - Screenshots with red aircraft must be captured from the game by the user and saved in `tests/fixtures/`
- **Relay integration tests:** several fake websocket clients against a local relay, with Discord auth stubbed. They play through tag → assume → handoff → drop → re-tag, plus wallop, flight-plan lookup and permission refusals.
- **Manual checks in game:** line-up, scrubbing and zooming, and a handoff between two controllers on separate machines.

## 14. Out of scope for this version

- Altitude, speed or flight strips (controllers ask pilots)
- Altitude-based handoff prompts inside a FIR
- Persisting anything across relay restarts
- Posting wallops or events to Discord channels
- macOS/Linux builds
- Any connection to AutoATC at runtime
