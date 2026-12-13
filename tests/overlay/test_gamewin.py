"""Game-window capture and z-order, with small Tk windows standing in for the game."""
import ctypes
import sys
import time

import numpy as np
import pytest

from vector365.overlay import gamewin
from vector365.overlay.capture import CaptureWorker, game_grabber
from vector365.overlay.vision.engine import VisionEngine
from vector365.overlay.vision.view import ViewModel

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x8


@pytest.fixture
def windows():
    from tests.overlay import win32_windows as w32
    made = []

    def window(rgb, x, y, w=300, h=200, ex_style=0):
        # Always-on-top, so whatever else is open on the desktop can't sit above the test
        # windows (newer ones still stack above older ones).
        hwnd = w32.solid_window(rgb, x, y, w, h, ex_style | 0x8)
        made.append(hwnd)
        return hwnd
    yield window, w32.pump
    for hwnd in made:
        w32.destroy(hwnd)


def client_of(hwnd):
    return gamewin.client_rect(hwnd)


def test_grabs_the_game_window_even_when_covered(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)               # green "game"
    pump()
    cx, cy, w, h = client_of(game_hwnd)
    window((192, 32, 32), 150, 150, 500, 400)                 # red window opened on top
    pump()
    rect = (cx + 50, cy + 40, 120, 80)
    img = gamewin.WindowGrabber(game_hwnd).grab(rect)
    assert img is not None and img.shape == (80, 120, 3)
    r, g, b = (int(v) for v in img.reshape(-1, 3).mean(axis=0))
    assert g > 150 and r < 80, f"saw {(r, g, b)}, expected the green game, not the red cover"


def test_rect_outside_the_game_gives_none(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)
    pump()
    cx, cy, w, h = client_of(game_hwnd)
    assert gamewin.WindowGrabber(game_hwnd).grab((cx + w - 10, cy, 50, 50)) is None


def test_game_grabber_falls_back_to_the_screen():
    screen_calls = []
    def screen_factory():
        def grab(rect):
            screen_calls.append(rect)
            return np.zeros((rect[3], rect[2], 3), np.uint8)
        return grab
    grab = game_grabber(find_game=lambda: None, screen_factory=screen_factory)
    assert grab((0, 0, 40, 30)).shape == (30, 40, 3) and screen_calls == [(0, 0, 40, 30)]


def test_overlay_sits_just_above_the_game_not_above_everything(windows):
    window, pump = windows
    game_hwnd = window((32, 192, 64), 200, 200)
    overlay_hwnd = window((0, 0, 0), 220, 220, 100, 100)
    u = ctypes.windll.user32
    u.GetWindow.restype = ctypes.c_void_p
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    gamewin.attach_overlay(overlay_hwnd, None)
    pump(0.1)
    assert u.GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST      # no game: on top of everything
    gamewin.attach_overlay(overlay_hwnd, game_hwnd)
    pump(0.1)
    assert u.GetWindow(overlay_hwnd, GW_OWNER) == game_hwnd                     # owned by the game
    assert not u.GetWindowLongPtrW(overlay_hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST  # but not above other apps
    gamewin.attach_overlay(overlay_hwnd, None)
    pump(0.1)
    assert not u.GetWindow(overlay_hwnd, GW_OWNER)


def test_find_game_window_by_exe():
    assert gamewin.find_game_window("no-such-game.exe") is None


def test_worker_overlaps_grab_and_processing(minimap):
    """Grabbing the next frame runs while the current one is tracked: with a 25 ms grab
    and ~20 ms of tracking, frames arrive about every 25 ms, not every 45 ms."""
    def factory():
        def grab(rect):
            time.sleep(0.025)
            return minimap[100:100 + rect[3], 100:100 + rect[2]]
        return grab
    worker = CaptureWorker(VisionEngine(ViewModel()), fps=200, grabber_factory=factory)
    worker.set_area((0, 0, 600, 500))
    seen = []
    worker.start()
    try:
        end = time.time() + 1.5
        last = None
        while time.time() < end:
            if worker.latest is not last:
                last = worker.latest
                seen.append(time.perf_counter())
            time.sleep(0.002)
    finally:
        worker.stop()
    gaps = np.diff(seen[2:])
    assert len(gaps) > 10
    assert np.median(gaps) < 0.04, f"median frame gap {np.median(gaps) * 1000:.0f} ms"


def test_minimised_game_skips_frames():
    def factory():
        return lambda rect: None   # what game_grabber returns while the game is minimised
    worker = CaptureWorker(VisionEngine(ViewModel()), grabber_factory=factory)
    worker.set_area((0, 0, 100, 100))
    worker.start()
    time.sleep(0.3)
    worker.stop()
    assert worker.latest is None and worker.error is None


def test_is_covered_only_by_real_windows_over_the_map(windows):
    window, pump = windows
    game = window((32, 192, 64), 200, 200, 400, 300)
    pump()
    rect = (250, 250, 200, 150)
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((200, 200, 200), 900, 900, 100, 100)                      # opened elsewhere on screen
    pump()
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((0, 0, 0), 150, 150, 600, 500, ex_style=0x20 | 0x80000)  # click-through overlay (like NVIDIA's)
    pump()
    assert not gamewin.is_covered(game, rect, ignore_pid=0)
    window((192, 32, 32), 300, 280, 200, 200)                        # a real window over the map
    pump()
    assert gamewin.is_covered(game, rect, ignore_pid=0)
    assert not gamewin.is_covered(game, rect)                        # our own windows never count


def test_capture_pauses_while_covered_and_never_copies_from_the_game(monkeypatch):
    """Copying from the game window (PrintWindow) makes the game flicker, so while another
    window or the Alt+Tab switcher covers the map, frames are skipped instead."""
    monkeypatch.setattr(gamewin, "WindowGrabber", lambda hwnd: pytest.fail("must not copy from the game window"))
    monkeypatch.setattr(gamewin, "is_minimised", lambda hwnd: False)
    monkeypatch.setattr("vector365.overlay.capture.COVER_RECHECK_S", -1.0)   # recheck on every grab
    screen_calls = []
    covered = {"now": False}
    grab = game_grabber(find_game=lambda: 1,
                        screen_factory=lambda: (lambda r: screen_calls.append(r) or np.zeros((r[3], r[2], 3), np.uint8)),
                        is_covered=lambda hwnd, rect: covered["now"])
    assert grab((0, 0, 8, 8)) is not None and len(screen_calls) == 1
    covered["now"] = True
    assert grab((0, 0, 8, 8)) is None and len(screen_calls) == 1      # covered: no frame at all
    covered["now"] = False
    assert grab((0, 0, 8, 8)) is not None and len(screen_calls) == 2  # clear again: back to normal
