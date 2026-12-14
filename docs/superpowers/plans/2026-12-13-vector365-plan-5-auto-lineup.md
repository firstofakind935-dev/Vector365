# Auto Line-up Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Line up the overlay without clicks after the first time. It learns the player
spot and the start zoom, follows mouse drag/scroll when image tracking can't read a
frame, and re-centres on the player.

**Spec:** `docs/superpowers/specs/2026-12-13-vector365-auto-lineup-design.md`

**Architecture:** `Settings` stores `spots` (station → grid nm), `spans` (map box
"WxH" → nm across at start zoom) and `wheel_factor`. `Projection.centred` (already
there) builds the start view. `ViewModel` gets `apply_motion` and `recentre_on`.
`VisionEngine` takes mouse motion and uses it only for frames that image tracking
can't read (no double counting). It also learns the wheel factor from single-tick
frames. A pure `MouseWatch` turns cursor, left-button and wheel events into
capture-pixel motion. `win32` gets cursor, left-button and a low-level wheel hook.
The UI gets two check boxes at Lock and a Start view button.

**Deviation from spec:** mouse motion is not applied "at once" before every frame.
When a frame reads fine, the image measurement already includes that motion, and
applying both would count it twice. So mouse motion only fills in for frames that
image tracking can't read. Tags still follow in the normal case, through image
tracking.

**Tech stack:** Python 3.12, PyQt6, ctypes (Win32), pytest.

**Tests:** `timeout 120 .venv/Scripts/python.exe -m pytest <files> -q -p no:cacheprovider`

**Commits:** none until the user has playtested (user rule).

---

### Task 1: Settings — spots, spans, wheel factor

**Files:** Modify `src/vector365/overlay/settings.py`. Test: `tests/overlay/test_settings_home.py`.

- [ ] Test:

```python
from vector365.overlay.settings import Settings, box_key


def test_home_fields_round_trip(tmp_path):
    p = tmp_path / "s.json"
    s = Settings()
    s.spots["IRFD_TWR"] = (12.5, -3.0)
    s.spans[box_key((10, 20, 800, 600))] = 40.0
    s.wheel_factor = 1.3
    s.save(p)
    t = Settings.load(p)
    assert t.spots == {"IRFD_TWR": (12.5, -3.0)}
    assert t.spans == {"800x600": 40.0}
    assert t.wheel_factor == 1.3


def test_old_file_without_home_fields_loads(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"token": "x"}', encoding="utf-8")
    t = Settings.load(p)
    assert t.spots == {} and t.spans == {} and t.wheel_factor is None
```

- [ ] Code: add to `Settings`:

```python
    spots: dict[str, tuple[float, float]] = field(default_factory=dict)   # station -> player spot (grid nm)
    spans: dict[str, float] = field(default_factory=dict)                 # map box "WxH" -> nm across at start zoom
    wheel_factor: float | None = None                                     # in-game zoom per wheel tick (learned)
```

In `load`:

```python
                    spots={k: (float(v[0]), float(v[1])) for k, v in data.get("spots", {}).items()},
                    spans={k: float(v) for k, v in data.get("spans", {}).items()},
                    wheel_factor=(float(data["wheel_factor"]) if data.get("wheel_factor") else None),
```

At module level:

```python
def box_key(area: tuple[int, int, int, int]) -> str:
    """Saved start zoom is per map box size: screens and windows differ between players."""
    return f"{int(area[2])}x{int(area[3])}"
```

- [ ] Run the test: PASS.

### Task 2: ViewModel — apply_motion, recentre_on

**Files:** Modify `src/vector365/overlay/vision/view.py`. Test: `tests/overlay/test_engine.py` (append).

- [ ] Test:

```python
def test_apply_motion_moves_view_and_clears_lost():
    v = ViewModel()
    v.lock(Similarity(0.5, 0.0, 0.0, 0.0))
    v.lost = True
    v.apply_motion(Similarity(1.0, 0.0, 10.0, 0.0))   # map content moved 10 px right
    assert v.to_grid((10.0, 0.0)) == pytest.approx((0.0, 0.0))
    assert not v.lost


def test_recentre_on_keeps_zoom_and_moves_centre():
    v = ViewModel()
    v.lock(Similarity(0.5, 0.0, 100.0, 100.0))
    v.recentre_on((7.0, 8.0), (200.0, 150.0))
    assert v.screen_to_grid.scale == pytest.approx(0.5)
    assert v.to_grid((200.0, 150.0)) == pytest.approx((7.0, 8.0))
```

- [ ] Code (in `ViewModel`; import `Similarity` is already there):

```python
    def apply_motion(self, motion: Similarity) -> None:
        """Mouse-measured motion (prev capture px -> cur capture px) for a frame the image
        tracker couldn't read."""
        if self.screen_to_grid is None:
            return
        self.screen_to_grid = motion.inverse().then(self.screen_to_grid)
        self.lost = False

    def recentre_on(self, centre_grid: Point, centre_px: Point) -> None:
        """The map was re-centred on the player: same zoom, `centre_px` now shows `centre_grid`."""
        s = self.screen_to_grid or self.reference
        if s is None:
            return
        k = s.scale
        self.screen_to_grid = Similarity(k, 0.0, centre_grid[0] - k * centre_px[0], centre_grid[1] - k * centre_px[1])
        self.lost = False
```

- [ ] Run: PASS.

### Task 3: Engine — mouse fill-in and wheel learning

**Files:** Modify `src/vector365/overlay/vision/engine.py` and `src/vector365/overlay/capture.py`. Test: `tests/overlay/test_engine.py` (append).

- [ ] Test:

```python
from vector365.overlay.vision.engine import WheelLearner


def test_wheel_learner_uses_median_of_single_ticks():
    w = WheelLearner()
    for s in (1.2, 1.25, 1.3):
        w.add(s, 1)
    w.add(1 / 1.25, -1)
    w.add(1.9, 2)          # two ticks: ignored
    assert w.factor == pytest.approx(1.25)


def test_wheel_learner_ignores_silly_values():
    w = WheelLearner()
    for _ in range(5):
        w.add(1.01, 1)
    assert w.factor is None


def test_engine_uses_mouse_motion_only_for_unreadable_frames():
    v = ViewModel()
    v.lock(Similarity(1.0, 0.0, 0.0, 0.0))
    e = VisionEngine(v)
    bad = FrameDelta(1.0, 0.0, 0.0, 0.0, 0.0, 0.0, False)
    e.add_mouse(Similarity(1.0, 0.0, 5.0, 0.0), 0)
    e._apply_delta(bad)
    assert not v.lost
    assert v.to_grid((5.0, 0.0)) == pytest.approx((0.0, 0.0))
    good = FrameDelta(1.0, 3.0, 0.0, 0.0, 0.0, 1.0, True)
    e.add_mouse(Similarity(1.0, 0.0, 99.0, 0.0), 0)   # ignored: the image measured it
    e._apply_delta(good)
    assert v.to_grid((8.0, 0.0)) == pytest.approx((0.0, 0.0))
```

- [ ] Code in `engine.py`:

```python
import statistics
import threading

WHEEL_MIN, WHEEL_MAX = 1.05, 2.0


class WheelLearner:
    """In-game zoom per wheel tick, from frames that had exactly one tick."""

    def __init__(self, keep: int = 15, need: int = 3):
        self._samples: list[float] = []
        self.keep, self.need = keep, need

    def add(self, scale: float, ticks: int) -> None:
        if abs(ticks) != 1 or scale <= 0:
            return
        f = scale if ticks > 0 else 1 / scale
        if WHEEL_MIN <= f <= WHEEL_MAX:
            self._samples = (self._samples + [f])[-self.keep:]

    @property
    def factor(self) -> float | None:
        return statistics.median(self._samples) if len(self._samples) >= self.need else None
```

In `VisionEngine.__init__`:

```python
        self.wheel = WheelLearner()
        self._mouse_lock = threading.Lock()
        self._mouse: Similarity | None = None
        self._ticks = 0
```

New methods:

```python
    def add_mouse(self, motion: Similarity, ticks: int) -> None:
        """Called from the UI thread: map motion seen through the mouse since the last frame."""
        with self._mouse_lock:
            self._mouse = motion if self._mouse is None else self._mouse.then(motion)
            self._ticks += ticks

    def _take_mouse(self) -> tuple[Similarity | None, int]:
        with self._mouse_lock:
            m, t = self._mouse, self._ticks
            self._mouse, self._ticks = None, 0
            return m, t

    def _apply_delta(self, delta: FrameDelta) -> Similarity:
        """Update the view from one frame; returns the motion used for the blip tracker."""
        mouse, ticks = self._take_mouse()
        if not delta.ok and mouse is not None and self.view.active:
            self.view.apply_motion(mouse)
            return mouse
        self.view.apply(delta)
        if delta.ok:
            self.wheel.add(delta.scale, ticks)
            return delta.as_similarity()
        return Similarity.identity()
```

In `process`, replace the `view.apply`/`motion` lines:

```python
            delta = self.frame_tracker.estimate_prepared(self._prev, cur)
            motion = self._apply_delta(delta)
```

In `recentre`, add `self._take_mouse()`.

Also add, used by Task 6:

```python
    def recentre_on(self, centre_grid, centre_px) -> None:
        self.view.recentre_on(centre_grid, centre_px)
        self._take_mouse()
        self._prev = None
        self.tracker.reset()
```

In `capture.py` `CaptureWorker`:

```python
    def add_mouse(self, motion: Similarity, ticks: int) -> None:
        self.engine.add_mouse(motion, ticks)   # engine has its own lock: never wait for a frame

    def recentre_on(self, centre_grid, centre_px) -> None:
        with self._lock:
            self.engine.recentre_on(centre_grid, centre_px)
```

(Import `Similarity` from `vector365.shared.grid` if it isn't imported yet.)

- [ ] Run `tests/overlay/test_engine.py`: PASS.

### Task 4: MouseWatch (pure)

**Files:** Create `src/vector365/overlay/mousewatch.py`. Test: `tests/overlay/test_mousewatch.py`.

- [ ] Test:

```python
import pytest

from vector365.overlay.mousewatch import MouseWatch

AREA = (100, 100, 400, 300)   # physical px


def test_drag_that_starts_on_the_map_pans():
    m = MouseWatch()
    assert m.poll(AREA, (200, 200), True, [], 1.25) == (None, 0)   # press
    motion, ticks = m.poll(AREA, (230, 190), True, [], 1.25)
    assert ticks == 0 and motion.apply((0.0, 0.0)) == pytest.approx((30.0, -10.0))


def test_drag_from_outside_the_map_is_ignored():
    m = MouseWatch()
    m.poll(AREA, (50, 50), True, [], 1.25)
    assert m.poll(AREA, (200, 200), True, [], 1.25) == (None, 0)


def test_wheel_zooms_about_the_cursor_in_capture_px():
    m = MouseWatch()
    motion, ticks = m.poll(AREA, (300, 250), False, [(300, 250, 1)], 1.25)
    assert ticks == 1
    assert motion.apply((200.0, 150.0)) == pytest.approx((200.0, 150.0))   # cursor point stays
    assert motion.scale == pytest.approx(1.25)


def test_wheel_outside_the_map_is_ignored():
    m = MouseWatch()
    assert m.poll(AREA, (0, 0), False, [(0, 0, 1)], 1.25) == (None, 0)
```

- [ ] Code:

```python
"""Map motion from the mouse (spec: auto line-up, following the mouse).

Turns the cursor, the left button and wheel ticks over the in-game map into capture-pixel
motion (previous capture px -> current capture px), the same convention as FrameDelta.
Pure: the Win32 reading lives in ui/win32.py.
"""
from __future__ import annotations

from vector365.shared.grid import Point, Similarity

Rect = tuple[int, int, int, int]


def _inside(area: Rect, p: Point) -> bool:
    x, y, w, h = area
    return x <= p[0] < x + w and y <= p[1] < y + h


class MouseWatch:
    def __init__(self) -> None:
        self._last: Point | None = None   # cursor while a drag that began on the map is held

    def reset(self) -> None:
        self._last = None

    def poll(self, area: Rect, cursor: Point, left_down: bool, wheel: list[tuple[int, int, int]],
             factor: float) -> tuple[Similarity | None, int]:
        motion: Similarity | None = None
        if left_down:
            if self._last is not None:
                dx, dy = cursor[0] - self._last[0], cursor[1] - self._last[1]
                if dx or dy:
                    motion = Similarity(1.0, 0.0, float(dx), float(dy))
                self._last = cursor
            elif _inside(area, cursor):
                self._last = cursor
        else:
            self._last = None
        ticks = 0
        for px, py, n in wheel:
            if not n or not _inside(area, (px, py)):
                continue
            f = factor ** n
            cx, cy = px - area[0], py - area[1]
            z = Similarity(f, 0.0, cx * (1 - f), cy * (1 - f))
            motion = z if motion is None else motion.then(z)
            ticks += n
        return motion, ticks
```

- [ ] Run: PASS.

### Task 5: win32 — cursor, left button, wheel hook

**Files:** Modify `src/vector365/overlay/ui/win32.py`. Test: none (OS glue). Checked at playtest.

- [ ] Code:

```python
VK_LBUTTON = 0x01
WH_MOUSE_LL = 14
WM_MOUSEWHEEL = 0x020A


def cursor_pos() -> tuple[int, int]:
    if not IS_WINDOWS:
        return (0, 0)
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return (pt.x, pt.y)


def left_down() -> bool:
    if not IS_WINDOWS:
        return False
    return bool(_user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class WheelHook:
    """Low-level mouse hook that only records wheel ticks (x, y, ticks). Must be installed on
    a thread that pumps messages (the Qt main thread). The callback does nothing slow."""

    def __init__(self) -> None:
        self._events: list[tuple[int, int, int]] = []
        self._hook = None
        self._proc = None

    def install(self) -> bool:
        if not IS_WINDOWS or self._hook:
            return bool(self._hook)
        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        def proc(code, wparam, lparam):
            if code >= 0 and wparam == WM_MOUSEWHEEL:
                info = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                if delta:
                    self._events.append((info.pt.x, info.pt.y, round(delta / 120)))
            return _user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = HOOKPROC(proc)
        _user32.SetWindowsHookExW.restype = wintypes.HHOOK
        _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        _user32.CallNextHookEx.restype = ctypes.c_ssize_t
        _user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        self._hook = _user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, None, 0)
        return bool(self._hook)

    def take(self) -> list[tuple[int, int, int]]:
        events, self._events = self._events, []
        return events

    def remove(self) -> None:
        if IS_WINDOWS and self._hook:
            _user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
```

(Check that `wintypes` is already imported in `win32.py`; if not, add `from ctypes import wintypes`.)

### Task 6: UI and app wiring

**Files:** Modify `src/vector365/overlay/ui/panels.py` and `src/vector365/overlay/app.py`. Test: `tests/overlay/test_app.py` (append).

- [ ] Test (uses the existing `overlay` fixture and `line_up` helper):

```python
def test_lock_learns_home_and_start_view_lines_up_without_clicks(qapp, overlay):
    from vector365.overlay.settings import box_key
    line_up(overlay)
    overlay.topbar.start_box.setChecked(True)
    overlay.topbar.centre_box.setChecked(True)
    key = overlay.lineup_key
    proj = overlay.canvas.align_projection
    overlay.lock_lineup()
    x, y, w, h = proj.area
    assert overlay.settings.spans[box_key(proj.area)] == pytest.approx(proj.nm_per_px * w)
    if key != "free":
        assert overlay.settings.spots[key] == pytest.approx(proj.to_grid((x + w / 2, y + h / 2)))
    else:
        assert key not in overlay.settings.spots
    assert not overlay.topbar.start_box.isChecked()


def test_start_view_uses_spot_and_span(qapp, overlay):
    from vector365.overlay.settings import box_key
    overlay.area = (0, 0, 400, 300)
    overlay.settings.spots[overlay.lineup_key] = (10.0, 20.0)
    overlay.settings.spans[box_key(overlay.area)] = 40.0
    overlay.start_view()
    proj = overlay.projection()
    assert proj.to_grid((200, 150)) == pytest.approx((10.0, 20.0))
    assert proj.nm_per_px == pytest.approx(0.1)


def test_recentre_with_spot_keeps_zoom(qapp, overlay):
    from vector365.overlay.settings import box_key
    overlay.area = (0, 0, 400, 300)
    overlay.settings.spots[overlay.lineup_key] = (10.0, 20.0)
    overlay.settings.spans[box_key(overlay.area)] = 40.0
    overlay.start_view()
    overlay.worker.view.screen_to_grid = overlay.worker.view.screen_to_grid.then(
        __import__("vector365.shared.grid", fromlist=["Similarity"]).Similarity(2.0, 0.0, 5.0, 5.0))
    overlay.recentre()
    proj = overlay.projection()
    assert proj.to_grid((200, 150)) == pytest.approx((10.0, 20.0))
    assert proj.nm_per_px == pytest.approx(0.2)
```

- [ ] `panels.py` `TopBar`. Add the signal `start_view_clicked = pyqtSignal()`. Create the widgets after `recentre_btn`:

```python
        self.start_view_btn = QPushButton("Start view")
        self.start_view_btn.setToolTip("Line up from your spot at start zoom. Use right after logging on in the game.")
        self.start_box = QCheckBox("Start zoom (just logged on)")
        self.centre_box = QCheckBox("Centred on me (small → big)")
```

Add `self.start_box, self.centre_box` to the row next to `lock_btn`, and `self.start_view_btn` after `recentre_btn`. Connect `self.start_view_btn.clicked.connect(self.start_view_clicked)`. In `set_lineup_mode` add:

```python
        self.start_box.setVisible(aligning)
        self.centre_box.setVisible(aligning)
```

Add `self.start_view_btn` to the normal-mode visibility tuple. Add:

```python
    def set_home_ready(self, ready: bool) -> None:
        self.start_view_btn.setEnabled(ready)
        self.start_view_btn.setToolTip(
            "Line up from your spot at start zoom. Use right after logging on in the game." if ready else
            "Line up once with 'Start zoom' and 'Centred on me' ticked to use this.")
```

- [ ] `app.py`:
  - Imports: `from .mousewatch import MouseWatch` and `from .settings import Lineup, Settings, box_key`.
  - In `__init__`: `self.mouse = MouseWatch()`, `self.wheel = win32.WheelHook()`, and connect `tb.start_view_clicked.connect(self.start_view)`.
  - In `start()`: `self.wheel.install()` and `self._update_home()`.
  - In `quit()`: `self.wheel.remove()` before saving.

Methods:

```python
    def _home(self) -> tuple[tuple[float, float], float] | None:
        """(player spot, start span) for this station and map box, once both were learned."""
        spot = self.settings.spots.get(self.lineup_key)
        span = self.settings.spans.get(box_key(self.area)) if self.area else None
        return (tuple(spot), span) if spot is not None and span else None

    def _update_home(self) -> None:
        self.topbar.set_home_ready(self._home() is not None)

    def start_view(self) -> None:
        home = self._home()
        if home is None:
            self.notice("Line up once with 'Start zoom' and 'Centred on me' ticked first.")
            return
        proj = Projection.centred(self.area, self.dpr, home[0], home[1])
        self.worker.set_area(self._physical(self.area))
        self.worker.lock_view(proj.capture_to_grid)
        self.notice("Lined up from the start view.")
        self.touch()
```

In `lock_lineup`, after `proj` is known and before `apply_lineup`:

```python
        x, y, w, h = proj.area
        if self.topbar.start_box.isChecked():
            self.settings.spans[box_key(proj.area)] = proj.nm_per_px * w
        if self.topbar.centre_box.isChecked() and self.lineup_key != FREE_LINEUP:
            self.settings.spots[self.lineup_key] = proj.to_grid((x + w / 2, y + h / 2))
        self.topbar.start_box.setChecked(False)
        self.topbar.centre_box.setChecked(False)
```

After the save: `self._update_home()`.

`recentre` becomes:

```python
    def recentre(self) -> None:
        spot = self.settings.spots.get(self.lineup_key)
        if spot is not None and self.area is not None and self.worker.view.screen_to_grid is not None:
            w, h = self.area[2] * self.dpr, self.area[3] * self.dpr
            self.worker.recentre_on(tuple(spot), (w / 2, h / 2))
            self.notice("Centred on you. Switch the map small → big first if you panned.")
            return
        if self.worker.view.reference is None:
            self.notice("Line up first.")
            return
        self.worker.recentre()
        self.notice("Re-centred on the saved view.")
```

In `_on_connected`, after applying the line-up: `self._update_home()`. If `self._home()` is not None, show `self.notice("Map just opened? Click Start view.")`.

At the end of `_poll_ctrl`:

```python
        if (self.mode == "normal" and not interactive and not _screenshot_mode and self.area is not None
                and self.worker.view.active):
            motion, ticks = self.mouse.poll(self._physical(self.area), win32.cursor_pos(), win32.left_down(),
                                            self.wheel.take(), self.settings.wheel_factor or 1.25)
            if motion is not None:
                self.worker.add_mouse(motion, ticks)
        else:
            self.wheel.take()
            self.mouse.reset()
```

Note: `area` is in logical px, but the cursor and hook positions are physical screen px. `_physical(area)` scales both the origin and the size by dpr. That is right for a single monitor at one DPI, which is how the overlay already works.

In `_slow_tick`, save the learned wheel factor:

```python
        f = self.worker.engine.wheel.factor
        if f is not None and (self.settings.wheel_factor is None or abs(f - self.settings.wheel_factor) > 0.01):
            self.settings.wheel_factor = f
            self.settings.save()
```

(`CaptureWorker` stores the engine as `self.engine`.)

- [ ] Run `tests/overlay/test_app.py`: PASS.

### Task 7: Full test run, restart, playtest

- [ ] Overlay half: `timeout 150 .venv/Scripts/python.exe -m pytest tests/overlay tests/shared tests/tools tests/test_smoke.py -q -p no:cacheprovider`
  (`test_gamewin` and `test_client` reconnect are known to be flaky when real windows or relays are running.)
- [ ] Restart the overlay in the terminal tab.
- [ ] Playtest (user):
  - Line up right after logon with both boxes ticked. Re-log in PTFS, then press Start view.
  - Pan and zoom, then switch small → big, then press Re-centre.
  - Cover the map (Alt+Tab), drag it, come back: the tags should still line up.
  - Line up at two window sizes and compare the spans in `settings.json`.
