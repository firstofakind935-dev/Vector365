"""Work with the game's own window instead of the whole screen (Windows only).

- find_game_window(): the Roblox player window (biggest visible window of RobloxPlayerBeta.exe).
- is_covered(): is another app's window over the map? Capture pauses while it is.
- WindowGrabber: captures part of that window with PrintWindow(PW_RENDERFULLCONTENT), which
  works even when other windows cover the game. NOT used for live capture: PrintWindow makes
  the game redraw for every copy and the game flickers white.
- attach_overlay(): makes the overlay *owned* by the game window instead of always-on-top.
  Windows keeps an owned window just above its owner, so the overlay sits on the game but
  anything you open on top of the game also covers the overlay, and it hides with the game.

Everything returns None / does nothing on other platforms or when the game isn't running.
"""
from __future__ import annotations

import ctypes
import os
import sys

import numpy as np

GAME_EXE = "robloxplayerbeta.exe"
IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    from ctypes import wintypes

    _u = ctypes.windll.user32
    _g = ctypes.windll.gdi32
    _k = ctypes.windll.kernel32
    _ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u.EnumWindows.argtypes = [_ENUM, wintypes.LPARAM]
    _u.IsWindowVisible.argtypes = [wintypes.HWND]
    _u.IsWindow.argtypes = [wintypes.HWND]
    _u.IsIconic.argtypes = [wintypes.HWND]
    _u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _u.GetDC.argtypes = [wintypes.HWND]
    _u.GetDC.restype = wintypes.HDC
    _u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
    _g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _g.CreateCompatibleDC.restype = wintypes.HDC
    _g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _g.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _g.SelectObject.restype = wintypes.HGDIOBJ
    _g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _g.DeleteDC.argtypes = [wintypes.HDC]
    _g.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC,
                          ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    _g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.UINT]
    _k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k.OpenProcess.restype = wintypes.HANDLE
    _k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              ctypes.POINTER(wintypes.DWORD)]
    _k.CloseHandle.argtypes = [wintypes.HANDLE]
    _k.GetCurrentProcessId.restype = wintypes.DWORD
    _u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _u.GetWindow.restype = wintypes.HWND
    _u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _dwm = ctypes.windll.dwmapi
    _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    class _BMI(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

PW_CLIENTONLY_FULLCONTENT = 0x1 | 0x2
SRCCOPY = 0x00CC0020
GWLP_HWNDPARENT = -8
HWND_NOTOPMOST = -2
HWND_TOPMOST = -1
SWP_NOSIZE_NOMOVE_NOACTIVATE = 0x0001 | 0x0002 | 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _exe_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = _k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not _k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value).lower()
    finally:
        _k.CloseHandle(handle)


def client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """The window's drawing area on screen, physical pixels: (x, y, w, h)."""
    if not IS_WINDOWS or not hwnd or not _u.IsWindow(hwnd):
        return None
    rc = wintypes.RECT()
    _u.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    _u.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right, rc.bottom


def find_game_window(exe: str = GAME_EXE) -> int | None:
    """Biggest visible top-level window belonging to the game's process."""
    if not IS_WINDOWS:
        return None
    found: list[tuple[int, int]] = []

    def visit(hwnd, _):
        if _u.IsWindowVisible(hwnd) and _exe_name(hwnd) == exe:
            r = client_rect(hwnd)
            if r and r[2] * r[3] > 0:
                found.append((r[2] * r[3], hwnd))
        return True

    _u.EnumWindows(_ENUM(visit), 0)
    return max(found)[1] if found else None


GW_HWNDPREV = 3
GWL_EXSTYLE_ = -20
WS_EX_TRANSPARENT_ = 0x20
DWMWA_CLOAKED = 14


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def is_covered(game_hwnd: int, rect: tuple[int, int, int, int], ignore_pid: int | None = None) -> bool:
    """Is any other app's window above the game and overlapping this screen rect?

    Ignored: our own windows (left out of captures anyway), hidden / minimised / cloaked
    windows, and click-through ones (WS_EX_TRANSPARENT: game and GPU overlays such as the
    NVIDIA one, which are see-through and sit over everything).
    """
    if not IS_WINDOWS or not game_hwnd:
        return False
    me = _k.GetCurrentProcessId() if ignore_pid is None else ignore_pid
    x, y, w, h = rect
    hwnd = _u.GetWindow(game_hwnd, GW_HWNDPREV)
    while hwnd:
        if (_u.IsWindowVisible(hwnd) and not _u.IsIconic(hwnd) and _pid(hwnd) != me
                and not _u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE_) & WS_EX_TRANSPARENT_):
            cloaked = wintypes.DWORD()
            _dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if not cloaked.value:
                r = wintypes.RECT()
                _u.GetWindowRect(hwnd, ctypes.byref(r))
                if r.left < x + w and r.right > x and r.top < y + h and r.bottom > y:
                    return True
        hwnd = _u.GetWindow(hwnd, GW_HWNDPREV)
    return False


def is_minimised(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and _u.IsIconic(hwnd))


def attach_overlay(overlay_hwnd: int, game_hwnd: int | None) -> None:
    """Own the overlay by the game window (sits just above it), or go back to always-on-top."""
    if not IS_WINDOWS or not overlay_hwnd:
        return
    if game_hwnd:
        _u.SetWindowLongPtrW(overlay_hwnd, GWLP_HWNDPARENT, game_hwnd)
        _u.SetWindowPos(overlay_hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)
    else:
        _u.SetWindowLongPtrW(overlay_hwnd, GWLP_HWNDPARENT, 0)
        _u.SetWindowPos(overlay_hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE_NOMOVE_NOACTIVATE)


class WindowGrabber:
    """Capture a screen rectangle *from the game window's own content* (works when covered).

    grab(rect) takes the rect in physical screen pixels (like a screen grab) and returns an
    RGB view, or None if the window is gone, minimised or the rect isn't inside it.
    """

    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self._size: tuple[int, int] | None = None
        self._crop: tuple[int, int] | None = None
        self._dc = self._mem = self._bmp = self._crop_dc = self._crop_bmp = None

    def _ensure(self, w: int, h: int, cw: int, ch: int) -> None:
        if self._size == (w, h) and self._crop == (cw, ch):
            return
        self.close()
        self._dc = _u.GetDC(self.hwnd)
        self._mem = _g.CreateCompatibleDC(self._dc)
        self._bmp = _g.CreateCompatibleBitmap(self._dc, w, h)
        _g.SelectObject(self._mem, self._bmp)
        self._crop_dc = _g.CreateCompatibleDC(self._dc)
        self._crop_bmp = _g.CreateCompatibleBitmap(self._dc, cw, ch)
        _g.SelectObject(self._crop_dc, self._crop_bmp)
        self._size, self._crop = (w, h), (cw, ch)

    def covers(self, rect: tuple[int, int, int, int]) -> bool:
        """Is this screen rect inside the game window's drawing area?"""
        client = client_rect(self.hwnd)
        if client is None:
            return False
        cx, cy, w, h = client
        x, y, cw, ch = rect
        return x >= cx and y >= cy and x + cw <= cx + w and y + ch <= cy + h

    def grab(self, rect: tuple[int, int, int, int]) -> np.ndarray | None:
        if not IS_WINDOWS or is_minimised(self.hwnd):
            return None
        client = client_rect(self.hwnd)
        if client is None:
            return None
        cx, cy, w, h = client
        x, y, cw, ch = rect
        ox, oy = x - cx, y - cy                     # rect relative to the window's drawing area
        if ox < 0 or oy < 0 or ox + cw > w or oy + ch > h or cw <= 0 or ch <= 0:
            return None
        self._ensure(w, h, cw, ch)
        if not _u.PrintWindow(self.hwnd, self._mem, PW_CLIENTONLY_FULLCONTENT):
            return None
        _g.BitBlt(self._crop_dc, 0, 0, cw, ch, self._mem, ox, oy, SRCCOPY)
        out = np.empty((ch, cw, 4), np.uint8)
        bmi = _BMI(ctypes.sizeof(_BMI), cw, -ch, 1, 32, 0, 0, 0, 0, 0, 0)
        if not _g.GetDIBits(self._crop_dc, self._crop_bmp, 0, ch, out.ctypes.data, ctypes.byref(bmi), 0):
            return None
        sample = out[::16, ::16, :3]
        if int(sample.max()) == int(sample.min()):
            # PrintWindow now and then hands back a blank (all-white) frame instead of the game.
            # Treat it as "no new frame": feeding it to the tracker would lose the alignment.
            return None
        return out[..., 2::-1]                      # BGRA -> RGB (a view, no copy)

    def close(self) -> None:
        if self._bmp:
            _g.DeleteObject(self._bmp)
        if self._crop_bmp:
            _g.DeleteObject(self._crop_bmp)
        if self._mem:
            _g.DeleteDC(self._mem)
        if self._crop_dc:
            _g.DeleteDC(self._crop_dc)
        if self._dc:
            _u.ReleaseDC(self.hwnd, self._dc)
        self._dc = self._mem = self._bmp = self._crop_dc = self._crop_bmp = None
        self._size = self._crop = None
