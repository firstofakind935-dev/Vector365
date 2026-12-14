"""Windows-only window tricks, as no-ops elsewhere (spec 3.1).

- click_through(hwnd, on): WS_EX_TRANSPARENT lets clicks fall through to the game.
- exclude_from_capture(hwnd): our own drawings never appear in our screen captures
  (SetWindowDisplayAffinity WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+), so tags and
  sector lines can't confuse the blip detector or the pan/zoom tracker.
- ctrl_down(): is either Ctrl key held right now (works while the game has focus).
- keep_cursor_visible(): Roblox hides the Windows cursor (it draws its own in-game), and
  while the overlay takes the mouse the game's cursor freezes, so the pointer can vanish.
  Called while the overlay is interactive: if the pointer is over one of our windows and
  hidden, show it again with the right shape.
"""
from __future__ import annotations

import sys

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
VK_CONTROL = 0x11
CURSOR_SHOWING = 0x1
IDC_ARROW = 32512
IDC_CROSS = 32515

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.GetAsyncKeyState.restype = ctypes.c_short

    class _CURSORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("hCursor", wintypes.HANDLE), ("ptScreenPos", wintypes.POINT)]

    _user32.GetCursorInfo.argtypes = [ctypes.POINTER(_CURSORINFO)]
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadCursorW.restype = wintypes.HANDLE
    _user32.SetCursor.argtypes = [wintypes.HANDLE]
    _user32.SetCursor.restype = wintypes.HANDLE
    _user32.ShowCursor.argtypes = [wintypes.BOOL]
    _user32.ShowCursor.restype = ctypes.c_int
    _kernel32 = ctypes.windll.kernel32


def _set_ex(hwnd: int, add: int = 0, remove: int = 0) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new = (style | add) & ~remove
    if new != style:
        _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new)


def make_overlay(hwnd: int) -> None:
    """Layered, never takes focus from the game, not in the taskbar/alt-tab."""
    _set_ex(hwnd, add=WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)


def click_through(hwnd: int, on: bool) -> None:
    if on:
        _set_ex(hwnd, add=WS_EX_TRANSPARENT | WS_EX_LAYERED)
    else:
        _set_ex(hwnd, remove=WS_EX_TRANSPARENT)


def exclude_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """exclude=False lets screenshots and streams see the window again."""
    if not IS_WINDOWS or not hwnd:
        return False
    return bool(_user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE))


def ctrl_down() -> bool:
    if not IS_WINDOWS:
        return False
    return bool(_user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)


def keep_cursor_visible(canvas_hwnd: int) -> bool:
    """Show the pointer again if it is hidden over one of our windows; True if it had to.

    Only touches the cursor while it is over a window of this thread, where setting it is
    ours to do (cross over the map overlay, arrow over the bar and panels)."""
    if not IS_WINDOWS or not canvas_hwnd:
        return False
    info = _CURSORINFO(cbSize=ctypes.sizeof(_CURSORINFO))
    if not _user32.GetCursorInfo(ctypes.byref(info)):
        return False
    if info.flags & CURSOR_SHOWING and info.hCursor:
        return False
    under = _user32.WindowFromPoint(info.ptScreenPos)
    if not under or _user32.GetWindowThreadProcessId(under, None) != _kernel32.GetCurrentThreadId():
        return False
    count = _user32.ShowCursor(True)
    for _ in range(64):            # undo any number of hides, then settle the count at 0
        if count >= 0:
            break
        count = _user32.ShowCursor(True)
    if count > 0:
        _user32.ShowCursor(False)
    shape = IDC_CROSS if under == canvas_hwnd else IDC_ARROW
    _user32.SetCursor(_user32.LoadCursorW(None, ctypes.c_void_p(shape)))
    return True


# --- mouse over the in-game map (auto line-up: following the mouse) --------------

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

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        hookproc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        _user32.SetWindowsHookExW.restype = wintypes.HHOOK
        _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hookproc, wintypes.HINSTANCE, wintypes.DWORD]
        _user32.CallNextHookEx.restype = ctypes.c_ssize_t
        _user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        _user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]

        def proc(code, wparam, lparam):
            if code >= 0 and wparam == WM_MOUSEWHEEL:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                if delta:
                    self._events.append((info.pt.x, info.pt.y, round(delta / 120)))
            return _user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = hookproc(proc)   # keep a reference: Windows calls it for as long as it's hooked
        self._hook = _user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, None, 0)
        return bool(self._hook)

    def take(self) -> list[tuple[int, int, int]]:
        events, self._events = self._events, []
        return events

    def remove(self) -> None:
        if IS_WINDOWS and self._hook:
            _user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
