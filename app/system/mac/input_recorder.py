"""Macro recording and point picking on macOS via CGEventTap.

Mac events are translated into the Win32 message codes and VK codes that the shared
`RawEventConverter` understands, so every filtering, timing and coordinate rule is the one already
tested on Windows and recorded macros are identical on both systems.

- Recording uses a listen-only tap (Input Monitoring permission).
- Point picking uses an active tap so the pick click and Esc do not reach Roblox (Accessibility).
- Events this process posted itself (a running macro) are marked injected and ignored, as on Windows.

Mock-tested only.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time

from app.core.macro_model import clamp_unit
from app.system import input_recorder as win_rec
from app.system.mac import keycodes
from app.system.mac.quartz import tap_problem  # pure helper: importing quartz loads no framework

logger = logging.getLogger(__name__)

KEY_DOWN, KEY_UP, FLAGS_CHANGED = 10, 11, 12
LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP = 1, 2, 3, 4
MOUSE_MOVED, LEFT_DRAGGED, RIGHT_DRAGGED = 5, 6, 7
SCROLL_WHEEL = 22
OTHER_DOWN, OTHER_UP, OTHER_DRAGGED = 25, 26, 27
ESCAPE_KVK = 0x35

# Mac modifier key code -> the CGEventFlags bit that is set while it is down
_MODIFIER_FLAG_BY_KVK = {
    0x38: 0x00020000, 0x3C: 0x00020000,  # Shift
    0x3B: 0x00040000, 0x3E: 0x00040000,  # Control
    0x3A: 0x00080000, 0x3D: 0x00080000,  # Option
    0x37: 0x00100000, 0x36: 0x00100000,  # Command
}
_MOUSE_MSG = {
    LEFT_DOWN: win_rec.WM_LBUTTONDOWN,
    LEFT_UP: win_rec.WM_LBUTTONUP,
    RIGHT_DOWN: win_rec.WM_RBUTTONDOWN,
    RIGHT_UP: win_rec.WM_RBUTTONUP,
    MOUSE_MOVED: win_rec.WM_MOUSEMOVE,
    LEFT_DRAGGED: win_rec.WM_MOUSEMOVE,
    RIGHT_DRAGGED: win_rec.WM_MOUSEMOVE,
    OTHER_DRAGGED: win_rec.WM_MOUSEMOVE,
}

RECORD_PERMISSION_MESSAGE = (
    "Recording needs Input Monitoring permission on macOS. Open System Settings > Privacy & Security > "
    "Input Monitoring, turn on the app that runs this launcher (Terminal, or Python), then restart the launcher."
)


def translate_event(data: dict, own_pid: int | None = None):
    """A tap event -> the raw tuple InputRecorder's worker feeds to RawEventConverter, or None."""
    own_pid = os.getpid() if own_pid is None else own_pid
    etype = data.get("type")
    ts = time.perf_counter()
    injected = data.get("pid") == own_pid
    kvk = int(data.get("keycode", -1))
    if etype in (KEY_DOWN, KEY_UP, FLAGS_CHANGED):
        vk = keycodes.vk_from_kvk(kvk)
        if not vk:
            return None
        if etype == FLAGS_CHANGED:
            flag = _MODIFIER_FLAG_BY_KVK.get(kvk)
            if flag is None:
                return None  # Caps Lock / Fn: not recorded
            down = bool(int(data.get("flags", 0)) & flag)
        else:
            down = etype == KEY_DOWN
        msg = win_rec.WM_KEYDOWN if down else win_rec.WM_KEYUP
        return ("kb", msg, vk, win_rec.LLKHF_INJECTED if injected else 0, ts)
    if etype in (OTHER_DOWN, OTHER_UP):
        if int(data.get("button", 0)) != 2:
            return None  # extra mouse buttons are not recorded on Windows either
        msg = win_rec.WM_MBUTTONDOWN if etype == OTHER_DOWN else win_rec.WM_MBUTTONUP
    elif etype == SCROLL_WHEEL:
        msg = win_rec.WM_MOUSEWHEEL
    else:
        msg = _MOUSE_MSG.get(etype)
        if msg is None:
            return None
    mouse_data = ((int(data.get("scroll", 0)) * 120) & 0xFFFF) << 16 if etype == SCROLL_WHEEL else 0
    flags = win_rec.LLMHF_INJECTED if injected else 0
    return ("ms", msg, int(data.get("x", 0)), int(data.get("y", 0)), mouse_data, flags, ts)


def _listen_allowed(quartz, prompted: dict) -> bool:
    """Input Monitoring check. A framework that did not load is kept in `prompted["error"]`."""
    try:
        if quartz.listen_allowed():
            return True
        if not prompted.get("done"):
            prompted["done"] = True
            return bool(quartz.listen_allowed(prompt=True))
    except OSError as exc:  # the frameworks did not load: reported instead of the permission advice
        prompted["error"] = str(exc) or type(exc).__name__
    return False


class MacInputRecorder(win_rec.InputRecorder):
    """Same API as the Windows InputRecorder; reuses its worker loop and RawEventConverter."""

    def __init__(self, win_utils=None, on_step=None, quartz=None):
        super().__init__(win_utils=win_utils, on_step=on_step)
        self._quartz = quartz
        self._tap = None
        self._prompted: dict = {}

    @property
    def quartz(self):
        if self._quartz is None:
            self._quartz = getattr(self.win_utils, "quartz", None)
        if self._quartz is None:
            from app.system.mac import quartz

            self._quartz = quartz
        return self._quartz

    def _map_screen_to_client(self, hwnd: int, sx: int, sy: int):
        return self.win_utils.screen_to_client(hwnd, sx, sy) if hwnd else None

    def _is_point_on_target(self, hwnd: int, sx: int, sy: int) -> bool:
        return bool(hwnd) and self.win_utils.window_at_point(sx, sy) == int(hwnd)

    def _is_target_foreground(self, hwnd: int) -> bool:
        return bool(hwnd) and bool(self.win_utils._is_hwnd_focused(hwnd))

    def _on_event(self, data: dict) -> bool:
        raw = translate_event(data)
        if raw is not None:
            self._raw_queue.put_nowait(raw)
        return False

    def start(self, target_hwnd: int, *, record_hotkey: str = "F11", ignored_hotkeys=win_rec.DEFAULT_IGNORED_HOTKEYS,
              record_mouse_move: bool = False, move_throttle_ms: int = 40) -> bool:
        if self._running:
            return False
        self._start_error = None
        self._prompted.pop("error", None)
        if not _listen_allowed(self.quartz, self._prompted):
            self._start_error = tap_problem("Recording", self._prompted.get("error", ""), RECORD_PERMISSION_MESSAGE)
            return False
        self._raw_queue = queue.Queue()
        self._stop_event.clear()
        self._converter = win_rec.RawEventConverter(
            record_hotkey=record_hotkey,
            ignored_hotkeys=ignored_hotkeys,
            record_mouse_move=record_mouse_move,
            move_throttle_ms=move_throttle_ms,
            screen_to_client_fn=self._map_screen_to_client,
            is_target_foreground_fn=self._is_target_foreground,
            is_point_on_target_fn=self._is_point_on_target,
            target_hwnd=int(target_hwnd),
        )
        self._running = True
        self._worker_thread = threading.Thread(target=self._process_loop, daemon=True, name="MacroRecorderWorker")
        self._worker_thread.start()
        mask = self.quartz.KEY_EVENTS_MASK | self.quartz.MOUSE_EVENTS_MASK
        self._tap = self.quartz.EventTap(mask, self._on_event, listen_only=True, name="MacroRecorderHook")
        if not self._tap.start():
            self._start_error = tap_problem("Recording", getattr(self._tap, "error", ""), RECORD_PERMISSION_MESSAGE)
            self.stop()
            return False
        return True

    def stop(self):
        self._running = False
        tap, self._tap = self._tap, None
        if tap is not None:
            tap.stop()
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        self._worker_thread = None
        if self._converter:
            self._converter.finalize()
            return list(self._converter.steps)
        return []


def _pick_result(hwnd: int, mapped) -> dict | None:
    if mapped is None:
        return None
    cx, cy, w, h = mapped
    if not (w > 0 and h > 0 and 0 <= cx < w and 0 <= cy < h):
        return None
    rx = clamp_unit(cx / max(1, w - 1) if w > 1 else 0.0)
    ry = clamp_unit(cy / max(1, h - 1) if h > 1 else 0.0)
    return {"hwnd": int(hwnd), "x": cx, "y": cy, "rx": round(rx, 4), "ry": round(ry, 4), "width": w, "height": h}


class _PointPicker:
    """Tap handler: the first left click on an allowed window wins; Esc cancels. Both are swallowed."""

    def __init__(self, utils, target_hwnd, allowed_hwnds):
        self.utils = utils
        self.target_hwnd = target_hwnd
        self.allowed_hwnds = allowed_hwnds
        self.result = None
        self.done = threading.Event()
        self._swallow_up = False
        self._esc_down = False

    def __call__(self, data: dict) -> bool:
        etype = data.get("type")
        if etype in (KEY_DOWN, KEY_UP) and int(data.get("keycode", -1)) == ESCAPE_KVK:
            if etype == KEY_DOWN:
                self._esc_down = True
            elif self._esc_down:
                self.done.set()
            return True
        if etype == LEFT_UP and self._swallow_up:
            self._swallow_up = False
            self.done.set()
            return True
        if etype == LEFT_DOWN and not self._swallow_up and data.get("pid") != os.getpid():
            sx, sy = int(data.get("x", 0)), int(data.get("y", 0))
            hwnd = self.target_hwnd or self.utils.window_at_point(sx, sy)
            if hwnd and (self.target_hwnd or self.allowed_hwnds is None or hwnd in self.allowed_hwnds):
                self.result = _pick_result(hwnd, self.utils.screen_to_client(hwnd, sx, sy))
                if self.result is not None:
                    self._swallow_up = True
                    return True
        return False


def pick_point_once(target_hwnd=None, *, allowed_hwnds=None, timeout_sec: float = 15.0, win_utils=None, quartz=None):
    """Same contract as the Windows pick_point_once: a dict for the picked point, or None."""
    if win_utils is None:
        from app.system.mac.window_utils import MacUtils

        win_utils = MacUtils(quartz=quartz)
    q = quartz or win_utils.quartz
    picker = _PointPicker(win_utils, target_hwnd, set(allowed_hwnds) if allowed_hwnds is not None else None)
    mask = (1 << KEY_DOWN) | (1 << KEY_UP) | (1 << LEFT_DOWN) | (1 << LEFT_UP)
    try:
        tap = q.EventTap(mask, picker, listen_only=False, name="MacroPickPoint")
    except OSError:
        return None
    if not tap.start():
        return None  # needs Accessibility permission
    try:
        picker.done.wait(timeout=max(0.5, float(timeout_sec)))
    finally:
        tap.stop()
    return picker.result
