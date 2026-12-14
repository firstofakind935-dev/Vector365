# vector365 — Auto line-up from the logon view (design)

Date: 2026-12-13. Status: draft for review.

## Problem

Lining up means dragging a box over the in-game map and then clicking two or three
airports. The user has to do it again whenever the overlay loses the view, for
example after zooming while the overlay was paused or the map was hidden.

PTFS gives us two fixed points we can use instead:

- **Start zoom.** After you log on, the map always opens at the same zoom.
- **Player centre.** The small map is always centred on the player. The big map
  stays wherever you panned it, but switching small → big centres it on the
  player again. The zoom is kept (no reset).
- No key re-centres the map. The "/" button only shows runway extension lines.

The player stands at a fixed spot for each position, for example the IRFD tower
cab. So once the overlay knows that spot and the start zoom, it can line up
without any clicks.

## Goals

1. **Auto line-up.** At logon, the overlay lines up by itself from the saved
   start zoom and the player spot for that station.
2. **Re-centre without clicks.** After small → big, Re-centre puts the centre
   back on the player spot and keeps the current zoom.
3. **Follow the mouse.** The overlay follows drag and scroll on the map at once,
   and the existing image tracking still corrects it.

## Not in scope

- Shipping a built-in table of player spots (option B). Spots are learned
  per user. Sharing them through the relay is a later step.
- Finding zoom and centre by matching island shapes (option C). Also later.

## Concepts

**Home view.** Saved in `settings.json` under `homes`:

- `spot`, per station callsign, for example `IRFD_TWR`. This is the grid point
  (nm) where the player stands.
- `spans`, per map box size: `start_span_nm`, how many nm the map box width
  covers at start zoom (see below).

**Screen sizes differ between players.** Each player's map box has its own
pixel size: a different monitor, window size or DPI scaling. So nothing measured
in pixels is shared between players or between box sizes:

- `spot` is in grid nm, so it is the same on every screen. It can be shared
  later through the relay.
- The start zoom is stored as `start_span_nm`: how many nm the map box width
  covers at start zoom. It is not stored as nm per pixel. This assumes the game
  scales the map with the box, so the span stays the same on any screen.
- At use time the overlay turns the span into a scale for the current box:
  `nm_per_px = start_span_nm / box_width_px`.
- Each player learns their own `start_span_nm` from their first line-up. It is
  saved per box size (`spans[(w, h)]`), so a resized window or another screen
  just needs one line-up again.

Playtest check: line up on two different window sizes and compare the spans. If
they match, one span works for everyone, so it can be shared and players don't
need to learn it. If they differ, keep it per box size as above.

## How the overlay learns the home view

This uses the existing manual line-up (box, then airport clicks, then Lock). The
Lock step gets two check boxes:

- [ ] **Map is at start zoom (I just logged on).** On Lock, save the fitted
  span (box width × fitted nm per px) as `spans[box size]`.
- [ ] **Map is centred on me (I just went small → big).** On Lock, save the
  grid point under the centre of the map area as `spot[station]`.

Both are off by default. Tick only what is true. The station is the current
`lineup_key`; the spot box is disabled for the free line-up (no station).

## Using the home view

**Auto line-up.** The top bar gets a **Start view** button. It is enabled when
the station has a saved box, a `spot` and a span for its box size. Clicking it locks
the view with centre = spot, scale = start zoom and rotation = none (the map is
north-up). Use it right after you log on in the game.

The overlay cannot see the game logon. So when you connect as a station that
has a full home view and no lined-up view is active, the overlay shows a notice:
"Map just opened? Click Start view." It never auto-locks without a click,
because a wrong guess would put every tag in the wrong place.

**Re-centre** (existing button):

- With a `spot` for the station: lock with centre = spot and the current
  tracked scale, then show "Centred on you. Switch the map small → big first if
  you panned."
- Without a spot: same as today (back to the saved reference view).

## Following the mouse

New `overlay/mousewatch.py` (Windows). It polls at the existing 30 ms
`_poll_ctrl` tick:

- **Drag.** Left button held with the cursor inside the map area → the cursor
  move since the last tick is a pan of the same size.
- **Scroll.** A `WH_MOUSE_LL` hook on its own thread counts wheel ticks while the
  cursor is over the map area. Each tick is a zoom about the cursor point, by a
  factor learned from image tracking: the median measured scale change of frames
  that had exactly one tick. The default is 1.25 until learned, and the learned
  value is saved in settings.
- **+ / − buttons.** Not watched. Image tracking already catches these zooms.

Mouse moves go to the `ViewModel` as a predicted delta before the next frame.
Image tracking still runs and its measurement wins. When a frame can't be
tracked (`lost`), the mouse prediction keeps the view going. The view is still
marked lost if no mouse input explains the change, the same as today.

Mouse watching runs only while the view is locked, the overlay is not
interactive (Ctrl not held), and screenshot mode is off.

## Errors and edge cases

| Case | Behaviour |
|---|---|
| Zoom changed while the overlay was off or paused | View is wrong. Fix: log on fresh, then Start view. Or line up again. |
| Station has no spot yet | Start view is disabled. The tooltip says to line up once with "centred on me" ticked. |
| Free line-up (no station) | Spot can't be saved. Start zoom still can. |
| Game window resized | The saved box no longer fits. Same as today: line up again. |
| Learned wheel factor is way off (<1.05 or >2) | Ignore it and keep the default. |

## Components

- `settings.py`: a `Home` data class (`spots: dict[str, Point]`,
  `spans: dict[str, float]` keyed "WxH", `wheel_factor: float | None`), plus load/save.
- `projection.py`: `Projection.centred_at(area, dpr, centre, nm_per_px)` builds
  a north-up projection.
- `vision/view.py`: `ViewModel.predict(delta: Similarity)` applies a mouse delta
  and `ViewModel.recentre_on(centre_grid, area_centre_px)` keeps the scale and
  moves the centre.
- `mousewatch.py`: drag and wheel watcher, which hands deltas to `CaptureWorker`.
- `capture.py`: learn the wheel factor from single-tick frames.
- `ui/panels.py`: the two check boxes in Lock mode, the Start view button and
  tooltips.
- `app.py`: wiring, the logon notice, and the new Re-centre behaviour.

## Testing

- **Unit:** `Projection.centred_at` puts the spot at the area centre at the given
  scale.
- **Unit:** `Home` round-trips through settings.
- **Unit:** `ViewModel.predict` and `recentre_on` (the scale is kept and the
  centre moves).
- **Unit:** learning the wheel factor from fake frame deltas (median, bounds).
- **App test:** Lock with both boxes ticked saves the spot and the scale. Start
  view then locks the same projection with no clicks.
- **App test:** Re-centre with a spot keeps the scale and moves the centre.
- **Playtest:**
  - Line up once with the boxes ticked, re-log in PTFS, then Start view: the
    tags should line up.
  - Zoom and pan, then small → big, then Re-centre: the tags should line up.
  - Resize the map box and check the start-zoom scale assumption.
