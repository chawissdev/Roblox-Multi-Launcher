"""Background (PostMessageW) and Foreground (SendInput) Win32 input dispatchers.

Pure Python standard library (`ctypes`). All backends support dependency injection
for deterministic unit testing without touching real Windows message queues.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wintypes
import logging
import struct
import sys
import time
from typing import Callable

from app.core.macro_model import EXTENDED_VKS, clamp_unit, vk_from_name

# Window messages
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

# SendInput flags
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

_MOUSE_MSG_MAP = {
    "left": (WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
    "right": (WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
    "middle": (WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
}

_SENDINPUT_MOUSE_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


if sys.platform == "win32":
    # Reuse the exact Structure types declared on win_utils.user32.*.argtypes
    # to avoid ctypes.ArgumentError when passing instances to win_utils.user32 (H1).
    from app.system.win_utils import (
        _HARDWAREINPUT,
        _INPUT,
        _INPUT_UNION,
        _KEYBDINPUT,
        _MOUSEINPUT,
        _POINT,
        _RECT,
    )


@contextlib.contextmanager
def per_monitor_dpi_v2(user32=None):
    """Temporarily set PER_MONITOR_AWARE_V2 on the current thread only (keeps Tk scaling untouched)."""
    if sys.platform != "win32":
        yield False
        return
    u32 = user32
    if u32 is None:
        try:
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            if hasattr(u32, "SetThreadDpiAwarenessContext"):
                u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
                u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        except Exception:
            yield False
            return
    fn = getattr(u32, "SetThreadDpiAwarenessContext", None)
    if fn is None:
        yield False
        return
    prev = None
    try:
        prev = fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    except Exception:
        prev = None
    try:
        yield bool(prev)
    finally:
        if prev:
            try:
                fn(prev)
            except Exception:
                pass


def build_key_lparam(
    vk: int,
    *,
    is_up: bool = False,
    scan_code: int | None = None,
    repeat: int = 1,
    extended: bool | None = None,
    map_vk: Callable[[int, int], int] | None = None,
) -> int:
    """Build a Win32 WM_KEYDOWN / WM_KEYUP lParam bitfield."""
    if scan_code is None:
        if callable(map_vk):
            scan_code = int(map_vk(vk, 0)) & 0xFF
        else:
            scan_code = 0
    else:
        scan_code = int(scan_code) & 0xFF
    is_ext = (vk in EXTENDED_VKS) if extended is None else bool(extended)
    lp = (int(repeat) & 0xFFFF) | (scan_code << 16)
    if is_ext:
        lp |= 1 << 24
    if is_up:
        lp |= (1 << 30) | (1 << 31)
    return lp


def make_client_lparam(x: int, y: int) -> int:
    """Pack signed 16-bit client coordinates `(x, y)` into a Win32 LPARAM."""
    cx = max(-32768, min(32767, int(x)))
    cy = max(-32768, min(32767, int(y)))
    return ((cy & 0xFFFF) << 16) | (cx & 0xFFFF)


def make_wheel_wparam(delta: int, key_state: int = 0) -> int:
    """Pack signed 16-bit wheel delta and low-word button/modifier flags into WPARAM."""
    d = max(-32768, min(32767, int(delta)))
    return ((d & 0xFFFF) << 16) | (int(key_state) & 0xFFFF)


def utf16_code_units(text: str) -> list[int]:
    """Convert any Unicode string (including Thai and non-BMP emoji) to UTF-16 code units."""
    if not text:
        return []
    raw = text.encode("utf-16-le")
    count = len(raw) // 2
    return list(struct.unpack(f"<{count}H", raw))


def resolve_client_point(
    width: int,
    height: int,
    *,
    x: int = 0,
    y: int = 0,
    rx: float = 0.5,
    ry: float = 0.5,
    coord_mode: str = "relative",
) -> tuple[int, int] | None:
    """Resolve client coordinates for a window of size `(width, height)`.

    Returns None when the client area is 0x0 (e.g. minimized or invalid window).
    """
    if width <= 0 or height <= 0:
        return None
    if coord_mode == "pixel":
        # Clamp pixel coordinates to client area so FG SendInput never clicks outside target (M5)
        px = max(0, min(width - 1, int(x)))
        py = max(0, min(height - 1, int(y)))
        return (px, py)
    ux = clamp_unit(rx)
    uy = clamp_unit(ry)
    px = int(round(ux * max(0, width - 1)))
    py = int(round(uy * max(0, height - 1)))
    return (max(0, min(width - 1, px)), max(0, min(height - 1, py)))


class BackgroundInput:
    """Dispatches keyboard and mouse input to a window via Win32 `PostMessageW`."""

    mode = "background"

    def __init__(
        self,
        win_utils=None,
        user32=None,
        post: Callable[[int, int, int, int], bool] | None = None,
        client_size_fn: Callable[[int], tuple[int, int]] | None = None,
        client_to_screen_fn: Callable[[int, int, int], tuple[int, int]] | None = None,
        is_window_fn: Callable[[int], bool] | None = None,
        is_minimized_fn: Callable[[int], bool] | None = None,
        map_vk_fn: Callable[[int, int], int] | None = None,
        logger: logging.Logger | None = None,
    ):
        self.win_utils = win_utils
        self.user32 = user32 or (getattr(win_utils, "user32", None) if win_utils is not None else None)
        self._post_override = post
        self._client_size_fn = client_size_fn
        self._client_to_screen_fn = client_to_screen_fn
        self._is_window_fn = is_window_fn
        self._is_minimized_fn = is_minimized_fn
        self._map_vk_fn = map_vk_fn
        self.logger = logger

    def _log(self, fmt: str, *args) -> None:
        if self.logger is not None:
            self.logger.debug(fmt, *args)

    def is_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        if self._is_window_fn is not None:
            return bool(self._is_window_fn(hwnd))
        if self.user32 is not None and hasattr(self.user32, "IsWindow"):
            return bool(self.user32.IsWindow(hwnd))
        return self._post_override is not None

    def is_minimized(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        if self._is_minimized_fn is not None:
            return bool(self._is_minimized_fn(hwnd))
        if self.user32 is not None and hasattr(self.user32, "IsIconic"):
            return bool(self.user32.IsIconic(hwnd))
        return False

    def get_client_size(self, hwnd: int) -> tuple[int, int]:
        if self._client_size_fn is not None:
            return self._client_size_fn(hwnd)
        if self.win_utils is not None and hasattr(self.win_utils, "get_client_size"):
            with per_monitor_dpi_v2(self.user32):
                return self.win_utils.get_client_size(hwnd)
        if sys.platform == "win32" and self.user32 is not None and hasattr(self.user32, "GetClientRect"):
            with per_monitor_dpi_v2(self.user32):
                rect = _RECT()
                if self.user32.GetClientRect(hwnd, ctypes.byref(rect)):
                    return (max(0, int(rect.right - rect.left)), max(0, int(rect.bottom - rect.top)))
        return (0, 0)

    def client_to_screen(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        if self._client_to_screen_fn is not None:
            return self._client_to_screen_fn(hwnd, x, y)
        if sys.platform == "win32" and self.user32 is not None and hasattr(self.user32, "ClientToScreen"):
            with per_monitor_dpi_v2(self.user32):
                pt = _POINT(int(x), int(y))
                if self.user32.ClientToScreen(hwnd, ctypes.byref(pt)):
                    return (int(pt.x), int(pt.y))
        return (int(x), int(y))

    def _map_vk(self, vk: int, map_type: int = 0) -> int:
        if self._map_vk_fn is not None:
            return int(self._map_vk_fn(vk, map_type))
        if self.user32 is not None and hasattr(self.user32, "MapVirtualKeyW"):
            return int(self.user32.MapVirtualKeyW(vk, map_type))
        return 0

    def _post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        if not self.is_window(hwnd):
            self._log("bg skip (invalid hwnd=%s) msg=0x%04X", hwnd, msg)
            return False
        self._log("bg post hwnd=%s msg=0x%04X wp=0x%X lp=0x%X", hwnd, msg, wparam, lparam)
        if self._post_override is not None:
            return bool(self._post_override(hwnd, msg, wparam, lparam))
        if self.user32 is None:
            return False
        return bool(self.user32.PostMessageW(hwnd, msg, wparam, lparam))

    @contextlib.contextmanager
    def session(self, hwnd: int):
        """No-op window session for background mode (never steals focus)."""
        yield {"hwnd": hwnd, "mode": self.mode, "minimized": self.is_minimized(hwnd)}

    def key_down(self, hwnd: int, key: str | int) -> bool:
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        lp = build_key_lparam(vk, is_up=False, map_vk=self._map_vk)
        return self._post(hwnd, WM_KEYDOWN, vk, lp)

    def key_up(self, hwnd: int, key: str | int) -> bool:
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        lp = build_key_lparam(vk, is_up=True, map_vk=self._map_vk)
        return self._post(hwnd, WM_KEYUP, vk, lp)

    def send_char(self, hwnd: int, code_unit: int) -> bool:
        return self._post(hwnd, WM_CHAR, int(code_unit) & 0xFFFF, 1)

    def type_text(
        self,
        hwnd: int,
        text: str,
        interval_ms: int = 20,
        wait_fn: Callable[[float], bool] | None = None,
    ) -> bool:
        units = utf16_code_units(text)
        if not units:
            return True
        ok = True
        delay_s = max(0.0, float(interval_ms) / 1000.0)
        for idx, unit in enumerate(units):
            if not self.send_char(hwnd, unit):
                ok = False
                break
            if delay_s > 0 and idx + 1 < len(units):
                if wait_fn is not None:
                    if wait_fn(delay_s):
                        break
                else:
                    time.sleep(delay_s)
        return ok

    def resolve_point(
        self,
        hwnd: int,
        *,
        x: int = 0,
        y: int = 0,
        rx: float = 0.5,
        ry: float = 0.5,
        coord_mode: str = "relative",
    ) -> tuple[int, int] | None:
        w, h = self.get_client_size(hwnd)
        return resolve_client_point(w, h, x=x, y=y, rx=rx, ry=ry, coord_mode=coord_mode)

    def mouse_move(self, hwnd: int, x: int, y: int) -> bool:
        return self._post(hwnd, WM_MOUSEMOVE, 0, make_client_lparam(x, y))

    def mouse_down(self, hwnd: int, button: str, x: int, y: int) -> bool:
        down_msg, _, mk = _MOUSE_MSG_MAP[button]
        lp = make_client_lparam(x, y)
        self._post(hwnd, WM_MOUSEMOVE, 0, lp)
        return self._post(hwnd, down_msg, mk, lp)

    def mouse_up(self, hwnd: int, button: str, x: int, y: int) -> bool:
        _, up_msg, _ = _MOUSE_MSG_MAP[button]
        lp = make_client_lparam(x, y)
        return self._post(hwnd, up_msg, 0, lp)

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        sx, sy = self.client_to_screen(hwnd, x, y)
        return self._post(hwnd, WM_MOUSEWHEEL, make_wheel_wparam(delta), make_client_lparam(sx, sy))


def compute_approach_points(
    x: int,
    y: int,
    width: int,
    height: int,
    steps: int = 3,
) -> list[tuple[int, int]]:
    """Return `steps` client points gliding into `(x, y)` so Roblox registers hover before click (N1).

    All intermediate points stay clamped inside `[0, width-1] x [0, height-1]`.
    """
    n = max(1, int(steps))
    tx = max(0, min(max(0, width - 1), int(x))) if width > 0 else int(x)
    ty = max(0, min(max(0, height - 1), int(y))) if height > 0 else int(y)
    if n == 1:
        return [(tx, ty)]
    # Approach from left/top unless too close to origin, then approach from right/bottom
    dx_dir = -1 if tx >= 6 else 1
    dy_dir = -1 if ty >= 4 else 1
    pts: list[tuple[int, int]] = []
    for i in range(n - 1, 0, -1):
        ax = tx + dx_dir * (i * 3)
        ay = ty + dy_dir * (i * 2)
        if width > 0 and height > 0:
            ax = max(0, min(width - 1, ax))
            ay = max(0, min(height - 1, ay))
        pts.append((ax, ay))
    pts.append((tx, ty))
    return pts


class ForegroundInput:
    """Dispatches keyboard and mouse input via `SendInput` after focusing target `hwnd`.

    Always restores previous foreground window, cursor position, and minimized state on session exit,
    even if an exception occurs mid-macro.
    """

    mode = "foreground"

    def __init__(
        self,
        win_utils=None,
        user32=None,
        logger: logging.Logger | None = None,
        approach_steps: int = 3,
        approach_step_ms: int = 18,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.win_utils = win_utils
        self.user32 = user32 or (getattr(win_utils, "user32", None) if win_utils is not None else None)
        self.logger = logger
        self.approach_steps = max(1, int(approach_steps))
        self.approach_step_ms = max(0, int(approach_step_ms))
        self._sleep_fn = sleep_fn or time.sleep
        self._last_refocus_ts: dict[int, float] = {}

    def _log(self, fmt: str, *args) -> None:
        if self.logger is not None:
            self.logger.debug(fmt, *args)

    def is_window(self, hwnd: int) -> bool:
        if not hwnd or self.user32 is None:
            return False
        return bool(self.user32.IsWindow(hwnd))

    def is_minimized(self, hwnd: int) -> bool:
        if not hwnd or self.user32 is None:
            return False
        return bool(self.user32.IsIconic(hwnd))

    def get_client_size(self, hwnd: int) -> tuple[int, int]:
        if self.win_utils is not None and hasattr(self.win_utils, "get_client_size"):
            with per_monitor_dpi_v2(self.user32):
                return self.win_utils.get_client_size(hwnd)
        return (0, 0)

    def resolve_point(
        self,
        hwnd: int,
        *,
        x: int = 0,
        y: int = 0,
        rx: float = 0.5,
        ry: float = 0.5,
        coord_mode: str = "relative",
    ) -> tuple[int, int] | None:
        w, h = self.get_client_size(hwnd)
        return resolve_client_point(w, h, x=x, y=y, rx=rx, ry=ry, coord_mode=coord_mode)

    @contextlib.contextmanager
    def session(self, hwnd: int):
        """Focus target window (un-minimizing if needed) and restore focus, cursor, and minimize state on exit."""
        if sys.platform != "win32" or self.user32 is None or not self.is_window(hwnd):
            yield {"hwnd": hwnd, "mode": self.mode, "focused": False, "was_minimized": False}
            return

        prev_fg = self.user32.GetForegroundWindow()
        was_min = bool(self.user32.IsIconic(hwnd))
        prev_cursor = None
        try:
            with per_monitor_dpi_v2(self.user32):
                pt = _POINT()
                if self.user32.GetCursorPos(ctypes.byref(pt)):
                    prev_cursor = (int(pt.x), int(pt.y))
        except Exception:
            prev_cursor = None

        focused = False
        try:
            if was_min:
                self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                time.sleep(0.05)
            if self.win_utils is not None and hasattr(self.win_utils, "_focus_window"):
                self.win_utils._focus_window(hwnd)
            else:
                self.user32.BringWindowToTop(hwnd)
                self.user32.SetForegroundWindow(hwnd)
            time.sleep(0.03)
            focused = int(self.user32.GetForegroundWindow() or 0) == int(hwnd)
            if not focused:
                self._log("fg focus refused/pending for hwnd=%s", hwnd)
            yield {"hwnd": hwnd, "mode": self.mode, "focused": focused, "was_minimized": was_min}
        finally:
            if prev_cursor is not None:
                try:
                    with per_monitor_dpi_v2(self.user32):
                        self.user32.SetCursorPos(prev_cursor[0], prev_cursor[1])
                except Exception:
                    pass
            try:
                if was_min and self.user32.IsWindow(hwnd):
                    self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            except Exception:
                pass
            try:
                if prev_fg and int(prev_fg) != int(hwnd) and self.user32.IsWindow(prev_fg):
                    if self.win_utils is not None and hasattr(self.win_utils, "_focus_window"):
                        self.win_utils._focus_window(prev_fg)
                    else:
                        self.user32.SetForegroundWindow(prev_fg)
            except Exception:
                pass

    def ensure_focus(
        self,
        hwnd: int,
        *,
        min_retry_sec: float = 0.75,
        clock: Callable[[], float] | None = None,
    ) -> bool:
        """Fast check that `hwnd` still has focus; re-focus only if lost and outside cooldown."""
        if sys.platform != "win32" or self.user32 is None or not self.is_window(hwnd):
            return False
        if int(self.user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        now = (clock or time.monotonic)()
        last = self._last_refocus_ts.get(hwnd)
        if last is not None and (now - last) < max(0.0, float(min_retry_sec)):
            return False
        self._last_refocus_ts[hwnd] = now
        try:
            if self.user32.IsIconic(hwnd):
                self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                self._sleep_fn(0.05)
            if self.win_utils is not None and hasattr(self.win_utils, "_focus_window"):
                self.win_utils._focus_window(hwnd)
            else:
                self.user32.BringWindowToTop(hwnd)
                self.user32.SetForegroundWindow(hwnd)
            self._sleep_fn(0.03)
        except Exception:
            pass
        focused = int(self.user32.GetForegroundWindow() or 0) == int(hwnd)
        self._log("fg auto-refocus hwnd=%s focused=%s", hwnd, focused)
        return focused

    def _send_inputs(self, inputs) -> bool:
        if sys.platform != "win32" or self.user32 is None:
            return False
        count = len(inputs)
        sent = self.user32.SendInput(count, ctypes.byref(inputs), ctypes.sizeof(_INPUT))
        return int(sent) == count

    def key_down(self, hwnd: int, key: str | int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        scan = int(self.user32.MapVirtualKeyW(vk, 0)) & 0xFF
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_KEYBOARD
        inp[0].u.ki.wVk = vk
        inp[0].u.ki.wScan = scan
        inp[0].u.ki.dwFlags = flags
        self._log("fg key_down hwnd=%s vk=0x%X scan=0x%X flags=0x%X", hwnd, vk, scan, flags)
        return self._send_inputs(inp)

    def key_up(self, hwnd: int, key: str | int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        scan = int(self.user32.MapVirtualKeyW(vk, 0)) & 0xFF
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_KEYBOARD
        inp[0].u.ki.wVk = vk
        inp[0].u.ki.wScan = scan
        inp[0].u.ki.dwFlags = flags
        self._log("fg key_up hwnd=%s vk=0x%X scan=0x%X flags=0x%X", hwnd, vk, scan, flags)
        return self._send_inputs(inp)

    def send_char(self, hwnd: int, code_unit: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        cu = int(code_unit) & 0xFFFF
        inp = (_INPUT * 2)()
        inp[0].type = INPUT_KEYBOARD
        inp[0].u.ki.wVk = 0
        inp[0].u.ki.wScan = cu
        inp[0].u.ki.dwFlags = KEYEVENTF_UNICODE
        inp[1].type = INPUT_KEYBOARD
        inp[1].u.ki.wVk = 0
        inp[1].u.ki.wScan = cu
        inp[1].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        self._log("fg unicode hwnd=%s code_unit=0x%04X", hwnd, cu)
        return self._send_inputs(inp)

    def type_text(
        self,
        hwnd: int,
        text: str,
        interval_ms: int = 20,
        wait_fn: Callable[[float], bool] | None = None,
    ) -> bool:
        units = utf16_code_units(text)
        if not units:
            return True
        ok = True
        delay_s = max(0.0, float(interval_ms) / 1000.0)
        for idx, unit in enumerate(units):
            if not self.send_char(hwnd, unit):
                ok = False
                break
            if delay_s > 0 and idx + 1 < len(units):
                if wait_fn is not None:
                    if wait_fn(delay_s):
                        break
                else:
                    time.sleep(delay_s)
        return ok

    def _client_to_abs_virtual(self, hwnd: int, x: int, y: int) -> tuple[int, int] | None:
        if sys.platform != "win32" or self.user32 is None:
            return None
        with per_monitor_dpi_v2(self.user32):
            pt = _POINT(int(x), int(y))
            if not self.user32.ClientToScreen(hwnd, ctypes.byref(pt)):
                return None
            vx = int(self.user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
            vy = int(self.user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
            vw = max(1, int(self.user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)))
            vh = max(1, int(self.user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)))
            nx = int(round(((pt.x - vx) * 65535) / max(1, vw - 1)))
            ny = int(round(((pt.y - vy) * 65535) / max(1, vh - 1)))
            return (max(0, min(65535, nx)), max(0, min(65535, ny)))

    def mouse_move(self, hwnd: int, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        pos = self._client_to_abs_virtual(hwnd, x, y)
        if pos is None:
            return False
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.dx = pos[0]
        inp[0].u.mi.dy = pos[1]
        inp[0].u.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self._log("fg mouse_move hwnd=%s client=(%s,%s) abs=%s", hwnd, x, y, pos)
        return self._send_inputs(inp)

    def _glide_to_target(self, hwnd: int, x: int, y: int) -> bool:
        """Glide cursor through 2-3 small approach moves so Roblox detects hover before click (N1)."""
        w, h = self.get_client_size(hwnd)
        pts = compute_approach_points(x, y, w, h, steps=self.approach_steps)
        delay_s = self.approach_step_ms / 1000.0
        ok = True
        for idx, (ax, ay) in enumerate(pts):
            ok = self.mouse_move(hwnd, ax, ay) and ok
            if delay_s > 0 and idx + 1 < len(pts):
                self._sleep_fn(delay_s)
        if delay_s > 0:
            self._sleep_fn(delay_s)
        return ok

    def mouse_down(self, hwnd: int, button: str, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        self._glide_to_target(hwnd, x, y)
        down_flag, _ = _SENDINPUT_MOUSE_FLAGS[button]
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.dwFlags = down_flag
        self._log("fg mouse_down hwnd=%s button=%s client=(%s,%s)", hwnd, button, x, y)
        return self._send_inputs(inp)

    def mouse_up(self, hwnd: int, button: str, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        self.mouse_move(hwnd, x, y)
        _, up_flag = _SENDINPUT_MOUSE_FLAGS[button]
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.dwFlags = up_flag
        self._log("fg mouse_up hwnd=%s button=%s client=(%s,%s)", hwnd, button, x, y)
        return self._send_inputs(inp)

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            return False
        self.mouse_move(hwnd, x, y)
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.mouseData = int(delta) & 0xFFFFFFFF
        inp[0].u.mi.dwFlags = MOUSEEVENTF_WHEEL
        self._log("fg mouse_wheel hwnd=%s delta=%s client=(%s,%s)", hwnd, delta, x, y)
        return self._send_inputs(inp)


class FakeInput:
    """In-memory mock input backend for fast, deterministic unit tests."""

    def __init__(
        self,
        windows: dict[int, tuple[int, int, bool]] | None = None,
        mode: str = "background",
        fail_on_call: int | None = None,
    ):
        # windows: hwnd -> (width, height, is_minimized)
        self.windows: dict[int, tuple[int, int, bool]] = dict(windows or {1001: (800, 600, False)})
        self.mode = mode
        self.fail_on_call = fail_on_call
        self.events: list[tuple] = []
        self.sessions: list[tuple[str, int]] = []
        self._call_count = 0

    def _bump_and_check(self):
        self._call_count += 1
        if self.fail_on_call is not None and self._call_count == self.fail_on_call:
            raise RuntimeError("Simulated input backend failure")

    def close_window(self, hwnd: int) -> None:
        self.windows.pop(hwnd, None)

    def is_window(self, hwnd: int) -> bool:
        return hwnd in self.windows

    def is_minimized(self, hwnd: int) -> bool:
        info = self.windows.get(hwnd)
        return bool(info[2]) if info else False

    def get_client_size(self, hwnd: int) -> tuple[int, int]:
        info = self.windows.get(hwnd)
        return (info[0], info[1]) if info else (0, 0)

    def resolve_point(
        self,
        hwnd: int,
        *,
        x: int = 0,
        y: int = 0,
        rx: float = 0.5,
        ry: float = 0.5,
        coord_mode: str = "relative",
    ) -> tuple[int, int] | None:
        w, h = self.get_client_size(hwnd)
        return resolve_client_point(w, h, x=x, y=y, rx=rx, ry=ry, coord_mode=coord_mode)

    @contextlib.contextmanager
    def session(self, hwnd: int):
        self.sessions.append(("enter", hwnd))
        try:
            yield {"hwnd": hwnd, "mode": self.mode, "minimized": self.is_minimized(hwnd)}
        finally:
            self.sessions.append(("exit", hwnd))

    def key_down(self, hwnd: int, key: str | int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        self.events.append((hwnd, "key_down", vk))
        return True

    def key_up(self, hwnd: int, key: str | int) -> bool:
        if not self.is_window(hwnd):
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        self.events.append((hwnd, "key_up", vk))
        return True

    def send_char(self, hwnd: int, code_unit: int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "char", int(code_unit) & 0xFFFF))
        return True

    def type_text(
        self,
        hwnd: int,
        text: str,
        interval_ms: int = 20,
        wait_fn: Callable[[float], bool] | None = None,
    ) -> bool:
        units = utf16_code_units(text)
        for idx, unit in enumerate(units):
            if not self.send_char(hwnd, unit):
                return False
            if interval_ms > 0 and idx + 1 < len(units) and wait_fn is not None:
                if wait_fn(interval_ms / 1000.0):
                    break
        return True

    def mouse_move(self, hwnd: int, x: int, y: int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_move", int(x), int(y)))
        return True

    def mouse_down(self, hwnd: int, button: str, x: int, y: int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_down", button, int(x), int(y)))
        return True

    def mouse_up(self, hwnd: int, button: str, x: int, y: int) -> bool:
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_up", button, int(x), int(y)))
        return True

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_wheel", int(delta), int(x), int(y)))
        return True
