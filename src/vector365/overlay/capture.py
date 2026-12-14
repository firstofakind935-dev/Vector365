"""Background capture loop: grab the map area, run the vision engine (spec 5.3-5.5).

Two threads, so grabbing the next frame overlaps with tracking the current one:
  grab thread     captures the map area with a normal screen grab; while another window
                  covers the map (or the game is minimised) it skips frames instead
  process thread  runs the vision engine on the newest frame, up to 30 times a second
The grab thread stays at most one frame ahead. The UI reads `latest` (the newest
EngineResult) and calls lock_view / unlock / recentre / confirm, serialised with the
engine by one lock. If capture fails, `error` explains why.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

from vector365.shared.grid import Similarity

from . import gamewin
from .vision.engine import EngineResult, VisionEngine

Rect = tuple[int, int, int, int]   # x, y, w, h in physical screen pixels
Grabber = Callable[[Rect], "np.ndarray | None"]   # None: nothing to see right now (game minimised)

CAPTURE_ERROR = "Can't capture the screen. Run PTFS in windowed or borderless mode."
GAME_RECHECK_S = 2.0
COVER_RECHECK_S = 0.25


def mss_grabber() -> Grabber:
    import mss
    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()

    def grab(rect: Rect) -> np.ndarray:
        x, y, w, h = rect
        shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
        return np.asarray(shot)[..., 2::-1]   # BGRA -> RGB
    return grab


def game_grabber(find_game: Callable[[], int | None] = gamewin.find_game_window,
                 screen_factory: Callable[[], Grabber] = mss_grabber,
                 is_covered: Callable[[int, Rect], bool] = gamewin.is_covered) -> Grabber:
    """Screen grab, except while the game is minimised or another window covers the map:
    then no frame (None), so the overlay keeps its last alignment until the map is clear.

    Copying from the game window instead (PrintWindow) would work while covered, but it
    makes the game redraw for every copy and the whole game flickers white, which is far
    worse than pausing tracking while you look at another window or the Alt+Tab switcher."""
    screen = screen_factory()
    state = {"hwnd": None, "checked": -1e9, "covered": False, "cover_checked": -1e9}

    def grab(rect: Rect) -> np.ndarray | None:
        now = time.monotonic()
        if now - state["checked"] > GAME_RECHECK_S:
            state["checked"] = now
            state["hwnd"] = find_game()
        hwnd = state["hwnd"]
        if hwnd:
            if gamewin.is_minimised(hwnd):
                return None
            if now - state["cover_checked"] > COVER_RECHECK_S:
                state["cover_checked"] = now
                state["covered"] = is_covered(hwnd, rect)
            if state["covered"]:
                return None
        return screen(rect)
    return grab


class CaptureWorker:
    def __init__(self, engine: VisionEngine, fps: float = 30.0, grabber_factory: Callable[[], Grabber] = game_grabber):
        self.engine = engine
        self.period = 1.0 / fps
        self._factory = grabber_factory
        self._lock = threading.Lock()
        self._cond = threading.Condition()
        self._slot: tuple[Rect, np.ndarray | None, str | None] | None = None
        self._rect: Rect | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.latest: EngineResult | None = None
        self.error: str | None = None
        self.frame_ms = 0.0
        self.paused = False   # screenshot mode: our windows are in the capture, so stop reading it

    # --- UI thread ---------------------------------------------------------------

    def start(self) -> None:
        self._threads = [threading.Thread(target=self._grab_loop, name="capture-grab", daemon=True),
                         threading.Thread(target=self._process_loop, name="capture-process", daemon=True)]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        for t in self._threads:
            t.join(3)

    def set_area(self, rect: Rect | None) -> None:
        with self._lock:
            if rect != self._rect:
                self._rect = rect
                self.engine.recentre()   # new size: forget the previous frame and tracks
                self.latest = None

    def lock_view(self, capture_to_grid: Similarity) -> None:
        with self._lock:
            self.engine.view.lock(capture_to_grid)
            self.engine.recentre()

    def unlock(self) -> None:
        with self._lock:
            self.engine.view.unlock()
            self.latest = None

    def recentre(self) -> None:
        with self._lock:
            self.engine.recentre()

    def add_mouse(self, motion, ticks: int) -> None:
        self.engine.add_mouse(motion, ticks)   # engine has its own lock: never wait for a frame

    def recentre_on(self, centre_grid, centre_px) -> None:
        with self._lock:
            self.engine.recentre_on(centre_grid, centre_px)

    def confirm(self, local_id: str) -> None:
        with self._lock:
            self.engine.tracker.confirm(local_id)

    @property
    def view(self):
        return self.engine.view

    # --- capture threads ---------------------------------------------------------

    def _grab_loop(self) -> None:
        grab: Grabber | None = None
        while not self._stop.is_set():
            started = time.perf_counter()
            rect = self._rect
            if rect is None or self.paused:
                self._stop.wait(0.05)
                continue
            try:
                if grab is None:
                    grab = self._factory()
                img, err = grab(rect), None
            except Exception:   # noqa: BLE001 - any capture failure means "can't see the game"
                img, err, grab = None, CAPTURE_ERROR, None
            with self._cond:
                while self._slot is not None and not self._stop.is_set():   # stay one frame ahead at most
                    self._cond.wait(0.1)
                self._slot = (rect, img, err)
                self._cond.notify_all()
            self._stop.wait(max(0.0, self.period - (time.perf_counter() - started)))

    def _process_loop(self) -> None:
        while not self._stop.is_set():
            with self._cond:
                while self._slot is None and not self._stop.is_set():
                    self._cond.wait(0.1)
                slot, self._slot = self._slot, None
                self._cond.notify_all()
            if slot is None:
                continue
            rect, img, err = slot
            self.error = err
            if img is None:
                continue
            started = time.perf_counter()
            with self._lock:
                if rect == self._rect:
                    self.latest = self.engine.process(img)
            self.frame_ms = (time.perf_counter() - started) * 1000
