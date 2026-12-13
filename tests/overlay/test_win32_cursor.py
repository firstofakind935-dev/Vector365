"""keep_cursor_visible: the pointer comes back if hidden over our own window (Roblox hides it)."""
import ctypes
import sys

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QWidget

from vector365.overlay.ui import win32

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _cursor():
    info = win32._CURSORINFO(cbSize=ctypes.sizeof(win32._CURSORINFO))
    ctypes.windll.user32.GetCursorInfo(ctypes.byref(info))
    return info


def _window_under_cursor(qapp):
    """A small topmost window of ours right under the pointer (the mouse isn't moved)."""
    pt = _cursor().ptScreenPos
    w = QWidget(flags=Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    dpr = qapp.primaryScreen().devicePixelRatio()
    w.setGeometry(int(pt.x / dpr) - 40, int(pt.y / dpr) - 40, 80, 80)
    w.show()
    for _ in range(20):
        qapp.processEvents()
    _nudge_mouse(qapp)
    return w


def _nudge_mouse(qapp):
    """A zero-distance mouse move: the pointer stays put, but the window under it (ours)
    now owns the mouse, as it does once the user moves the mouse over the overlay."""
    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                    ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("mi", MOUSEINPUT), ("_pad", ctypes.c_byte * 8)]

    inp = INPUT(type=0, mi=MOUSEINPUT(0, 0, 0, 0x0001, 0, 0))   # INPUT_MOUSE, MOUSEEVENTF_MOVE
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    for _ in range(20):
        qapp.processEvents()


def test_hidden_pointer_over_our_window_is_shown_again(qapp):
    w = _window_under_cursor(qapp)
    hwnd = int(w.winId())
    u = ctypes.windll.user32
    try:
        u.SetCursor(None)                       # what the game does to the pointer
        if _cursor().hCursor:
            pytest.skip("Windows didn't give the test window the mouse (desktop locked or in use remotely)")
        restored = win32.keep_cursor_visible(hwnd)
        info = _cursor()
        if ctypes.windll.user32.WindowFromPoint(info.ptScreenPos) != hwnd:
            pytest.skip("the mouse was moved off the test window")
        assert restored
        assert info.hCursor and info.flags & win32.CURSOR_SHOWING
        assert not win32.keep_cursor_visible(hwnd)   # already visible: left alone
    finally:
        w.close()
        qapp.processEvents()


def test_pointer_not_over_our_window_is_left_alone(qapp):
    assert not win32.keep_cursor_visible(0)
