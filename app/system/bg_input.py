"""Background (PostMessageW) and Foreground (SendInput) Win32 input dispatchers.

Pure Python standard library (`ctypes`). All backends support dependency injection
for deterministic unit testing without touching real Windows message queues.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import struct
import sys
import threading
import time
from typing import Callable

from app.core.macro_model import EXTENDED_VKS, clamp_unit, vk_from_name

# Module logger for WARNING+ traces (error.log). Not named `logger`: the input classes take a
# `logger` argument for the optional macro debug log.
_log = logging.getLogger(__name__)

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
            except Exception:  # restoring the thread DPI context is best effort
                pass


def high_res_event_wait(stop_event: threading.Event, seconds: float) -> bool:
    """High-resolution interruptible wait using perf_counter deadline + hybrid sleep.

    On Windows, threading.Event.wait() uses the coarse ~15.6ms system timer tick, making
    short waits (15-60ms) overshoot by +10-15ms. Python's time.sleep() uses a high-res
    waitable timer, so we block with Event.wait() for the bulk (>37ms) and finish with
    short time.sleep() slices while checking stop_event.
    """
    if seconds <= 0:
        return stop_event.is_set()
    if stop_event.is_set():
        return True
    deadline = time.perf_counter() + seconds
    coarse = seconds - 0.032
    if coarse > 0.005:
        if stop_event.wait(timeout=coarse):
            return True
    while True:
        if stop_event.is_set():
            return True
        rem = deadline - time.perf_counter()
        if rem <= 0:
            return False
        time.sleep(min(0.005, rem))


def _map_vk_with_layout(user32, hwnd: int, vk: int) -> int:
    """Resolve scan code using the target window thread's keyboard layout when available."""
    if user32 is None:
        return 0
    if hwnd:
        get_tid = getattr(user32, "GetWindowThreadProcessId", None)
        get_kl = getattr(user32, "GetKeyboardLayout", None)
        map_ex = getattr(user32, "MapVirtualKeyExW", None)
        if callable(get_tid) and callable(get_kl) and callable(map_ex):
            try:
                tid = int(get_tid(hwnd, None) or 0)
                if tid:
                    hkl = get_kl(tid)
                    if hkl:
                        return int(map_ex(vk, 0, hkl)) & 0xFF
            except Exception:  # fall back to the system layout below
                pass
    if hasattr(user32, "MapVirtualKeyW"):
        try:
            return int(user32.MapVirtualKeyW(vk, 0)) & 0xFF
        except Exception:
            return 0
    return 0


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


class _ClientPointMixin:
    """`resolve_point` for every input backend; each backend supplies `get_client_size(hwnd)`."""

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


class BackgroundInput(_ClientPointMixin):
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
        scan = self._map_vk(vk, 0) if self._map_vk_fn is not None else _map_vk_with_layout(self.user32, hwnd, vk)
        lp = build_key_lparam(vk, is_up=False, scan_code=scan)
        return self._post(hwnd, WM_KEYDOWN, vk, lp)

    def key_up(self, hwnd: int, key: str | int) -> bool:
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        scan = self._map_vk(vk, 0) if self._map_vk_fn is not None else _map_vk_with_layout(self.user32, hwnd, vk)
        lp = build_key_lparam(vk, is_up=True, scan_code=scan)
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
            # Never sleep between a UTF-16 high surrogate and its low surrogate
            is_surrogate_pair = (
                0xD800 <= unit <= 0xDBFF
                and idx + 1 < len(units)
                and 0xDC00 <= units[idx + 1] <= 0xDFFF
            )
            if delay_s > 0 and idx + 1 < len(units) and not is_surrogate_pair:
                if wait_fn is not None:
                    if wait_fn(delay_s):
                        break
                else:
                    time.sleep(delay_s)
        return ok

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


class ForegroundInput(_ClientPointMixin):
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
        on_focus_skip: Callable[[int, str], None] | None = None,
        clock: Callable[[], float] | None = None,
    ):
        self.win_utils = win_utils
        self.user32 = user32 or (getattr(win_utils, "user32", None) if win_utils is not None else None)
        self.logger = logger
        self.approach_steps = max(1, int(approach_steps))
        self.approach_step_ms = max(0, int(approach_step_ms))
        self._sleep_fn = sleep_fn or time.sleep
        self._clock = clock or time.perf_counter
        self.on_focus_skip = on_focus_skip
        self.should_pause_fn: Callable[[], bool] | None = None
        self.skip_fg_restore: bool = False
        self.last_skip_reason: str = ""
        self._last_refocus_ts: dict[int, float] = {}
        self._refocus_fail_count: dict[int, int] = {}
        self._rapid_steal_count: dict[int, int] = {}
        self._last_focus_ok_ts: dict[int, float] = {}
        self._last_skip_notify_ts: dict[int, float] = {}
        self._skip_notified_reason: dict[int, str] = {}
        # Per-instance batch state; MacroEngine enforces at most one FG macro thread at a time.
        self._batch_depth: int = 0
        self._batch_prev_fg: int = 0
        self._batch_prev_cursor: tuple[int, int] | None = None
        self._batch_minimized_hwnds: list[int] = []

    def _log(self, fmt: str, *args) -> None:
        if self.logger is not None:
            self.logger.debug(fmt, *args)

    def _is_hwnd_focused(self, hwnd: int) -> bool:
        if sys.platform != "win32" or self.user32 is None or not hwnd:
            return False
        fg = int(self.user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        if fg == int(hwnd):
            return True
        get_anc = getattr(self.user32, "GetAncestor", None)
        if callable(get_anc):
            try:
                fg_root = int(get_anc(fg, 2) or fg)  # GA_ROOT = 2
                tgt_root = int(get_anc(hwnd, 2) or hwnd)
                return fg_root == tgt_root
            except Exception:
                return False
        return False

    def is_focused(self, hwnd: int) -> bool:
        """Public focus check for engine hold-monitoring (returns True when user32 is mocked out)."""
        if sys.platform != "win32" or self.user32 is None:
            return True
        return self._is_hwnd_focused(hwnd)

    def _is_own_process_foreground(self) -> bool:
        if sys.platform != "win32" or self.user32 is None:
            return False
        fg = int(self.user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        get_pid = getattr(self.user32, "GetWindowThreadProcessId", None)
        if not callable(get_pid):
            return False
        pid = wintypes.DWORD(0)
        try:
            get_pid(fg, ctypes.byref(pid))
        except Exception:
            return False
        return int(pid.value) == os.getpid()

    def is_own_process_foreground(self) -> bool:
        """Public check whether this Launcher process currently owns Windows foreground focus."""
        return self._is_own_process_foreground()

    def focus_loss_reason(self, hwnd: int) -> str:
        if self._is_own_process_foreground():
            return "launcher_focused"
        return "focus_refused"

    def _notify_focus_skip(self, hwnd: int, reason: str, now: float) -> None:
        cb = self.on_focus_skip
        if not callable(cb):
            return
        prev_reason = self._skip_notified_reason.get(hwnd)
        last_ts = self._last_skip_notify_ts.get(hwnd, -1e9)
        if prev_reason != reason or (now - last_ts) >= 3.0:
            self._skip_notified_reason[hwnd] = reason
            self._last_skip_notify_ts[hwnd] = now
            try:
                cb(hwnd, reason)
            except Exception:
                # At most once per window every 3 s (the throttle above), so this can't flood error.log.
                _log.warning("Focus-skip callback failed (reason=%s)", reason, exc_info=True)

    def _verify_focus(self, hwnd: int, clock: Callable[[], float] | None = None) -> bool:
        """Ensure `hwnd` is foreground before dispatching SendInput; never send to wrong window."""
        if callable(self.should_pause_fn) and self.should_pause_fn():
            self.last_skip_reason = "paused"
            return False
        if sys.platform != "win32" or self.user32 is None:
            self.last_skip_reason = ""
            return True
        if self._is_hwnd_focused(hwnd):
            self.last_skip_reason = ""
            self._refocus_fail_count.pop(hwnd, None)
            self._skip_notified_reason.pop(hwnd, None)
            return True
        return self.ensure_focus(hwnd, clock=clock or self._clock)

    def _capture_cursor(self) -> tuple[int, int] | None:
        if sys.platform != "win32" or self.user32 is None:
            return None
        try:
            with per_monitor_dpi_v2(self.user32):
                pt = _POINT()
                if self.user32.GetCursorPos(ctypes.byref(pt)):
                    return (int(pt.x), int(pt.y))
        except Exception:  # no cursor position: nothing to restore later
            pass
        return None

    def _restore_cursor_and_fg(self, prev_cursor: tuple[int, int] | None, prev_fg: int, skip_hwnd: int = 0) -> None:
        if sys.platform != "win32" or self.user32 is None:
            return
        if prev_cursor is not None:
            try:
                with per_monitor_dpi_v2(self.user32):
                    self.user32.SetCursorPos(prev_cursor[0], prev_cursor[1])
            except Exception:  # restoring the cursor is best effort
                pass
        if self.skip_fg_restore:
            return
        try:
            if prev_fg and int(prev_fg) != int(skip_hwnd) and self.user32.IsWindow(prev_fg):
                if self.win_utils is not None and hasattr(self.win_utils, "_focus_window"):
                    self.win_utils._focus_window(prev_fg)
                else:
                    self.user32.SetForegroundWindow(prev_fg)
        except Exception:  # the old window may be gone: restoring focus is best effort
            pass

    @contextlib.contextmanager
    def batch_session(self):
        """Wrap a multi-window foreground run so prev focus/cursor and minimized state restore once."""
        if sys.platform != "win32" or self.user32 is None:
            yield
            return
        outermost = self._batch_depth == 0
        if outermost:
            self._batch_prev_fg = int(self.user32.GetForegroundWindow() or 0)
            self._batch_prev_cursor = self._capture_cursor()
            self._batch_minimized_hwnds = []
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if outermost:
                prev_fg = self._batch_prev_fg
                prev_cursor = self._batch_prev_cursor
                minimized_hwnds = list(self._batch_minimized_hwnds)
                self._batch_prev_fg = 0
                self._batch_prev_cursor = None
                self._batch_minimized_hwnds = []
                for mh in minimized_hwnds:
                    try:
                        if self.user32.IsWindow(mh):
                            self.user32.ShowWindow(mh, 6)  # SW_MINIMIZE
                    except Exception:  # window may have closed meanwhile
                        pass
                self._restore_cursor_and_fg(prev_cursor, prev_fg)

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

    @contextlib.contextmanager
    def session(self, hwnd: int):
        """Focus target window (un-minimizing if needed) and restore focus, cursor, and minimize state on exit."""
        if sys.platform != "win32" or self.user32 is None or not self.is_window(hwnd):
            yield {"hwnd": hwnd, "mode": self.mode, "focused": False, "was_minimized": False}
            return

        in_batch = self._batch_depth > 0
        prev_fg = 0 if in_batch else int(self.user32.GetForegroundWindow() or 0)
        was_min = bool(self.user32.IsIconic(hwnd))
        if in_batch and was_min and hwnd not in self._batch_minimized_hwnds:
            self._batch_minimized_hwnds.append(hwnd)
        prev_cursor = None if in_batch else self._capture_cursor()

        focused = False
        try:
            if was_min:
                self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                self._sleep_fn(0.05)
                for _ in range(3):
                    if not self.user32.IsIconic(hwnd):
                        break
                    self._sleep_fn(0.03)
            if self.win_utils is not None and hasattr(self.win_utils, "_focus_window"):
                self.win_utils._focus_window(hwnd)
            else:
                self.user32.BringWindowToTop(hwnd)
                self.user32.SetForegroundWindow(hwnd)
            self._sleep_fn(0.03)
            focused = self._is_hwnd_focused(hwnd)
            now = self._clock()
            if not focused:
                reason = self.focus_loss_reason(hwnd)
                self.last_skip_reason = reason
                self._last_refocus_ts[hwnd] = now
                self._refocus_fail_count[hwnd] = self._refocus_fail_count.get(hwnd, 0) + 1
                self._notify_focus_skip(hwnd, reason, now)
                self._log("fg focus refused/pending for hwnd=%s", hwnd)
            else:
                self.last_skip_reason = ""
                self._refocus_fail_count.pop(hwnd, None)
                self._skip_notified_reason.pop(hwnd, None)
                self._last_focus_ok_ts[hwnd] = now
            yield {"hwnd": hwnd, "mode": self.mode, "focused": focused, "was_minimized": was_min}
        finally:
            if not in_batch:
                try:
                    if was_min and self.user32.IsWindow(hwnd):
                        self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                except Exception:  # window may have closed meanwhile
                    pass
                self._restore_cursor_and_fg(prev_cursor, prev_fg, skip_hwnd=hwnd)

    def ensure_focus(
        self,
        hwnd: int,
        *,
        min_retry_sec: float = 0.75,
        clock: Callable[[], float] | None = None,
    ) -> bool:
        """Fast check that `hwnd` still has focus; re-focus with backoff, never stealing from Launcher."""
        if callable(self.should_pause_fn) and self.should_pause_fn():
            self.last_skip_reason = "paused"
            return False
        if sys.platform != "win32" or self.user32 is None or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed" if (sys.platform == "win32" and self.user32 is not None) else ""
            return False
        now = (clock or self._clock)()
        if self._is_hwnd_focused(hwnd):
            self.last_skip_reason = ""
            self._refocus_fail_count.pop(hwnd, None)
            self._skip_notified_reason.pop(hwnd, None)
            last_ok = self._last_focus_ok_ts.get(hwnd)
            if last_ok is None:
                self._last_focus_ok_ts[hwnd] = now
            elif (now - last_ok) >= 5.0:
                self._rapid_steal_count.pop(hwnd, None)
            return True

        # Never fight the Launcher's own window so Stop / UI buttons always respond cleanly
        if self._is_own_process_foreground():
            self.last_skip_reason = "launcher_focused"
            self._notify_focus_skip(hwnd, "launcher_focused", now)
            self._log("fg skip refocus (launcher focused) hwnd=%s", hwnd)
            return False

        base_cd = max(0.0, float(min_retry_sec))
        fails = self._refocus_fail_count.get(hwnd, 0)
        steals = self._rapid_steal_count.get(hwnd, 0)
        fail_mult = min(8, 1 << fails) if fails > 0 else 1
        steal_mult = min(6, 1 << (steals - 2)) if steals >= 3 else 1
        eff_cd = base_cd * max(fail_mult, steal_mult)

        last = self._last_refocus_ts.get(hwnd)
        if last is not None and (now - last) < eff_cd:
            self.last_skip_reason = "focus_refused"
            self._notify_focus_skip(hwnd, "focus_refused", now)
            return False

        if last is not None and (now - last) < 3.0 and fails == 0:
            self._rapid_steal_count[hwnd] = steals + 1
        elif last is None or (now - last) >= 5.0:
            self._rapid_steal_count.pop(hwnd, None)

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
        except Exception:  # focus may be refused: checked right below
            pass
        focused = self._is_hwnd_focused(hwnd)
        if focused:
            self.last_skip_reason = ""
            self._refocus_fail_count.pop(hwnd, None)
            self._skip_notified_reason.pop(hwnd, None)
            self._last_focus_ok_ts[hwnd] = now
        else:
            self.last_skip_reason = "focus_refused"
            self._refocus_fail_count[hwnd] = fails + 1
            self._notify_focus_skip(hwnd, "focus_refused", now)
        self._log(
            "fg auto-refocus hwnd=%s focused=%s fails=%s steals=%s",
            hwnd,
            focused,
            self._refocus_fail_count.get(hwnd, 0),
            self._rapid_steal_count.get(hwnd, 0),
        )
        return focused

    def _send_inputs(self, inputs) -> bool:
        if sys.platform != "win32" or self.user32 is None:
            return False
        count = len(inputs)
        sent = self.user32.SendInput(count, ctypes.byref(inputs), ctypes.sizeof(_INPUT))
        return int(sent) == count

    def key_down(self, hwnd: int, key: str | int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip key_down (not focused) hwnd=%s key=%s", hwnd, key)
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        scan = _map_vk_with_layout(self.user32, hwnd, vk)
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_KEYBOARD
        inp[0].u.ki.wVk = vk
        inp[0].u.ki.wScan = scan
        inp[0].u.ki.dwFlags = flags
        self._log("fg key_down hwnd=%s vk=0x%X scan=0x%X flags=0x%X", hwnd, vk, scan, flags)
        return self._send_inputs(inp)

    def key_up(self, hwnd: int, key: str | int) -> bool:
        # Always release globally-injected OS key state even if target window closed or lost focus
        if sys.platform != "win32" or self.user32 is None:
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        scan = _map_vk_with_layout(self.user32, hwnd, vk)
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
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip unicode (not focused) hwnd=%s code_unit=0x%04X", hwnd, int(code_unit) & 0xFFFF)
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

    def send_surrogate_pair(self, hwnd: int, high: int, low: int) -> bool:
        """Atomically send a UTF-16 surrogate pair in a single SendInput batch so it can never split."""
        if sys.platform != "win32" or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log(
                "fg skip unicode pair (not focused) hwnd=%s pair=0x%04X,0x%04X",
                hwnd,
                int(high) & 0xFFFF,
                int(low) & 0xFFFF,
            )
            return False
        hi = int(high) & 0xFFFF
        lo = int(low) & 0xFFFF
        inp = (_INPUT * 4)()
        inp[0].type = INPUT_KEYBOARD
        inp[0].u.ki.wVk = 0
        inp[0].u.ki.wScan = hi
        inp[0].u.ki.dwFlags = KEYEVENTF_UNICODE
        inp[1].type = INPUT_KEYBOARD
        inp[1].u.ki.wVk = 0
        inp[1].u.ki.wScan = hi
        inp[1].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        inp[2].type = INPUT_KEYBOARD
        inp[2].u.ki.wVk = 0
        inp[2].u.ki.wScan = lo
        inp[2].u.ki.dwFlags = KEYEVENTF_UNICODE
        inp[3].type = INPUT_KEYBOARD
        inp[3].u.ki.wVk = 0
        inp[3].u.ki.wScan = lo
        inp[3].u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        self._log("fg unicode pair hwnd=%s pair=0x%04X,0x%04X", hwnd, hi, lo)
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
        idx = 0
        while idx < len(units):
            unit = units[idx]
            is_surrogate_pair = (
                0xD800 <= unit <= 0xDBFF
                and idx + 1 < len(units)
                and 0xDC00 <= units[idx + 1] <= 0xDFFF
            )
            if is_surrogate_pair:
                if not self.send_surrogate_pair(hwnd, unit, units[idx + 1]):
                    ok = False
                    break
                idx += 2
            else:
                if not self.send_char(hwnd, unit):
                    ok = False
                    break
                idx += 1
            if delay_s > 0 and idx < len(units):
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
            # Map to pixel center so Windows's floor(dx * vw / 65536) lands on exact pixel
            nx = int((((pt.x - vx) + 0.5) * 65536.0) / vw)
            ny = int((((pt.y - vy) + 0.5) * 65536.0) / vh)
            return (max(0, min(65535, nx)), max(0, min(65535, ny)))

    def mouse_move(self, hwnd: int, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip mouse_move (not focused) hwnd=%s client=(%s,%s)", hwnd, x, y)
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

    def _glide_to_target(self, hwnd: int, x: int, y: int, stop_event=None) -> bool:
        """Glide cursor through 2-3 small approach moves so Roblox detects hover before click (N1)."""
        w, h = self.get_client_size(hwnd)
        pts = compute_approach_points(x, y, w, h, steps=self.approach_steps)
        delay_s = self.approach_step_ms / 1000.0
        ok = True
        for idx, (ax, ay) in enumerate(pts):
            if stop_event is not None and stop_event.is_set():
                self.last_skip_reason = "stopped"
                return False
            if not self.is_window(hwnd):
                self.last_skip_reason = "window_closed"
                return False
            ok = self.mouse_move(hwnd, ax, ay) and ok
            if not ok:
                return False
            if delay_s > 0 and idx + 1 < len(pts):
                if stop_event is not None:
                    if high_res_event_wait(stop_event, delay_s):
                        self.last_skip_reason = "stopped"
                        return False
                else:
                    self._sleep_fn(delay_s)
        if delay_s > 0:
            if stop_event is not None:
                if high_res_event_wait(stop_event, delay_s):
                    self.last_skip_reason = "stopped"
                    return False
            else:
                self._sleep_fn(delay_s)
        return ok

    def mouse_down(
        self,
        hwnd: int,
        button: str,
        x: int,
        y: int,
        *,
        glide: bool = True,
        stop_event=None,
    ) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip mouse_down (not focused) hwnd=%s button=%s", hwnd, button)
            return False
        if glide:
            if not self._glide_to_target(hwnd, x, y, stop_event=stop_event):
                return False
        else:
            if not self.mouse_move(hwnd, x, y):
                return False
        if stop_event is not None and stop_event.is_set():
            self.last_skip_reason = "stopped"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip mouse_down after move (not focused) hwnd=%s button=%s", hwnd, button)
            return False
        down_flag, _ = _SENDINPUT_MOUSE_FLAGS[button]
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.dwFlags = down_flag
        self._log("fg mouse_down hwnd=%s button=%s client=(%s,%s)", hwnd, button, x, y)
        return self._send_inputs(inp)

    def mouse_up(self, hwnd: int, button: str, x: int, y: int) -> bool:
        # Always release globally-injected OS mouse button state even if target closed/unfocused
        if sys.platform != "win32":
            return False
        if self.is_window(hwnd) and (self.user32 is None or self._is_hwnd_focused(hwnd)):
            self.mouse_move(hwnd, x, y)
        _, up_flag = _SENDINPUT_MOUSE_FLAGS[button]
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.dwFlags = up_flag
        self._log("fg mouse_up hwnd=%s button=%s client=(%s,%s)", hwnd, button, x, y)
        return self._send_inputs(inp)

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        if sys.platform != "win32" or not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip mouse_wheel (not focused) hwnd=%s delta=%s", hwnd, delta)
            return False
        if not self.mouse_move(hwnd, x, y):
            return False
        inp = (_INPUT * 1)()
        inp[0].type = INPUT_MOUSE
        inp[0].u.mi.mouseData = int(delta) & 0xFFFFFFFF
        inp[0].u.mi.dwFlags = MOUSEEVENTF_WHEEL
        self._log("fg mouse_wheel hwnd=%s delta=%s client=(%s,%s)", hwnd, delta, x, y)
        return self._send_inputs(inp)


class FakeInput(_ClientPointMixin):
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
        if self.mode != "foreground" and not self.is_window(hwnd):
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
        if self.mode != "foreground" and not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_up", button, int(x), int(y)))
        return True

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        self._bump_and_check()
        if not self.is_window(hwnd):
            return False
        self.events.append((hwnd, "mouse_wheel", int(delta), int(x), int(y)))
        return True
