"""Plain Win32 test windows (solid colour, borderless) for the game-window tests.

Made with the Windows API directly: Tk was flaky inside the full test session
(intermittent "couldn't read file .../tk8.6/scrlbar.tcl" on start-up).
"""
import ctypes
import time
from ctypes import wintypes

u = ctypes.windll.user32
g = ctypes.windll.gdi32
k = ctypes.windll.kernel32

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.DefWindowProcW.restype = ctypes.c_ssize_t
u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                              wintypes.HINSTANCE, wintypes.LPVOID]
u.CreateWindowExW.restype = wintypes.HWND
u.DestroyWindow.argtypes = [wintypes.HWND]
u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
u.UpdateWindow.argtypes = [wintypes.HWND]
g.CreateSolidBrush.argtypes = [wintypes.COLORREF]
g.CreateSolidBrush.restype = wintypes.HBRUSH
k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
k.GetModuleHandleW.restype = wintypes.HMODULE


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


_proc = WNDPROC(lambda hwnd, msg, wp, lp: u.DefWindowProcW(hwnd, msg, wp, lp))
_classes: set[str] = set()
WS_POPUP, WS_VISIBLE = 0x80000000, 0x10000000
WS_EX_TOOLWINDOW = 0x80


def _class_for(rgb: tuple[int, int, int]) -> str:
    name = "v365test_%02x%02x%02x" % rgb
    if name not in _classes:
        wc = WNDCLASSW()
        wc.lpfnWndProc = _proc
        wc.hInstance = k.GetModuleHandleW(None)
        wc.hbrBackground = g.CreateSolidBrush(rgb[0] | rgb[1] << 8 | rgb[2] << 16)
        wc.lpszClassName = name
        u.RegisterClassW(ctypes.byref(wc))
        _classes.add(name)
    return name


def pump(seconds: float = 0.3) -> None:
    msg = wintypes.MSG()
    end = time.time() + seconds
    while time.time() < end:
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        time.sleep(0.01)


def solid_window(rgb: tuple[int, int, int], x: int, y: int, w: int, h: int, ex_style: int = 0) -> int:
    hwnd = u.CreateWindowExW(WS_EX_TOOLWINDOW | ex_style, _class_for(rgb), "v365 test", WS_POPUP | WS_VISIBLE,
                             x, y, w, h, None, None, k.GetModuleHandleW(None), None)
    u.UpdateWindow(hwnd)
    return hwnd


def destroy(hwnd: int) -> None:
    u.DestroyWindow(hwnd)
