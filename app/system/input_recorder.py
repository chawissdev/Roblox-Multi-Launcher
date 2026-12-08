"""Pure-ctypes Windows Low-Level Keyboard/Mouse Recorder + Point Picker.

Design invariants:
- Hook callbacks (`WH_KEYBOARD_LL`, `WH_MOUSE_LL`) are stored on `self` so Python's
  GC can never free an active `CFUNCTYPE` trampoline.
- Exact 64-bit Win32 types (`LRESULT`/`LPARAM` as `c_ssize_t`, `WPARAM` as `c_size_t`).
- Hook callbacks only copy primitive ints into a `queue.Queue` and immediately call
  `CallNextHookEx`, preventing `LowLevelHooksTimeout` stalls.
- Injected events (`LLKHF_INJECTED`, `LLMHF_INJECTED`) and the record-toggle hotkey
  (down & up) are filtered out.
- Per-thread `PER_MONITOR_AWARE_V2` runs inside hook/conversion paths so scaled displays
  (125%/150%) report exact client coordinates without changing Tk UI scaling.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import queue
import sys
import threading
import time
from typing import Callable

from app.core.macro_model import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    MacroStep,
    clamp_unit,
    name_from_vk,
    parse_hotkey,
)
from app.system.bg_input import per_monitor_dpi_v2

logger = logging.getLogger(__name__)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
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

LLKHF_LOWER_IL_INJECTED = 0x00000002
LLKHF_INJECTED = 0x00000010
LLMHF_INJECTED = 0x00000001
LLMHF_LOWER_IL_INJECTED = 0x00000002

GA_ROOT = 2

DEFAULT_IGNORED_HOTKEYS: tuple[str, ...] = (
    "F4",
    "F6",
    "F7",
    "F8",
    "F9",
    "F10",
    "F11",
    "Ctrl+Shift+P",
)

_MOD_VK_MAP = {
    0x10: MOD_SHIFT,
    0xA0: MOD_SHIFT,
    0xA1: MOD_SHIFT,
    0x11: MOD_CONTROL,
    0xA2: MOD_CONTROL,
    0xA3: MOD_CONTROL,
    0x12: MOD_ALT,
    0xA4: MOD_ALT,
    0xA5: MOD_ALT,
    0x5B: MOD_WIN,
    0x5C: MOD_WIN,
}


if sys.platform == "win32":
    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("pt", _POINT),
            ("mouseData", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]


def signed_high_word(dword: int) -> int:
    """Extract signed 16-bit high word (used for mouse wheel delta in MSLLHOOKSTRUCT.mouseData)."""
    hi = (int(dword) >> 16) & 0xFFFF
    return hi - 0x10000 if hi >= 0x8000 else hi


class RawEventConverter:
    """Pure-Python converter from raw hook events into normalized `MacroStep` objects.

    Decoupled from Win32 hooks so every filtering/coordinate/timing rule can be unit-tested.
    """

    def __init__(
        self,
        *,
        record_hotkey: str = "F11",
        ignored_hotkeys: tuple[str, ...] | list[str] | set[str] | None = DEFAULT_IGNORED_HOTKEYS,
        record_mouse_move: bool = False,
        move_throttle_ms: int = 40,
        min_wait_ms: int = 15,
        min_hold_ms: int = 17,
        screen_to_client_fn: Callable[[int, int, int], tuple[int, int, int, int] | None] | None = None,
        is_target_foreground_fn: Callable[[int], bool] | None = None,
        is_point_on_target_fn: Callable[[int, int, int], bool] | None = None,
        target_hwnd: int | None = None,
    ):
        self.record_mouse_move = bool(record_mouse_move)
        self.move_throttle_ms = max(1, int(move_throttle_ms))
        self.min_wait_ms = max(0, int(min_wait_ms))
        self.min_hold_ms = max(0, int(min_hold_ms))
        self._screen_to_client_fn = screen_to_client_fn
        self._is_target_foreground_fn = is_target_foreground_fn
        self._is_point_on_target_fn = is_point_on_target_fn
        self.target_hwnd = target_hwnd

        # Build set of (mods, vk) hotkeys to suppress during recording (M6)
        self._ignored_combos: set[tuple[int, int]] = set()
        self._record_hotkey_parsed: tuple[int, int] | None = None
        if record_hotkey:
            parsed_rec = parse_hotkey(record_hotkey)
            self._record_hotkey_parsed = parsed_rec
            self._ignored_combos.add(parsed_rec)
        for hk in ignored_hotkeys or ():
            if isinstance(hk, str) and hk.strip():
                try:
                    self._ignored_combos.add(parse_hotkey(hk))
                except ValueError:
                    pass

        self.steps: list[MacroStep] = []
        self._step_timestamps: list[float] = []
        self._held_mods = 0
        self._held_mod_vks: set[int] = set()
        self._held_vks: set[int] = set()
        self._held_buttons: dict[str, tuple[int, int, float, float]] = {}
        self._filtered_vks_down: set[int] = set()
        self._last_event_ts: float | None = None
        self._last_move_ts: float = 0.0

    def _recompute_held_mods(self) -> None:
        mods = 0
        for mv in self._held_mod_vks:
            mods |= _MOD_VK_MAP.get(mv, 0)
        self._held_mods = mods

    def _unwind_trailing_modifier_downs(self, required_mods: int) -> None:
        """Remove trailing modifier key_down steps belonging to `required_mods` of an ignored hotkey."""
        if not required_mods:
            return
        while self.steps:
            last = self.steps[-1]
            if last.type == "key_down":
                key_name = last.params.get("key", "")
                mod_vk = next(
                    (
                        vk
                        for vk in list(self._held_mod_vks)
                        if (_MOD_VK_MAP.get(vk, 0) & required_mods) and name_from_vk(vk) == key_name
                    ),
                    None,
                )
                if mod_vk is not None:
                    self.steps.pop()
                    if self._step_timestamps:
                        self._step_timestamps.pop()
                    self._held_vks.discard(mod_vk)
                    self._filtered_vks_down.add(mod_vk)
                    if self.steps and self.steps[-1].type == "wait":
                        self.steps.pop()
                        if self._step_timestamps:
                            self._step_timestamps.pop()
                    continue
            break
        self._last_event_ts = self._step_timestamps[-1] if self._step_timestamps else None

    def finalize(self) -> list[MacroStep]:
        """Synthesize closing key_up / mouse_up steps for any inputs still held when recording stops."""
        added: list[MacroStep] = []
        last_ts = self._last_event_ts or 0.0
        for vk in sorted(self._held_vks):
            step = MacroStep("key_up", {"key": name_from_vk(vk)})
            self.steps.append(step)
            self._step_timestamps.append(last_ts)
            added.append(step)
        self._held_vks.clear()
        for btn, (cx, cy, rx, ry) in list(self._held_buttons.items()):
            step = MacroStep("mouse_up", {"button": btn, "x": cx, "y": cy, "rx": rx, "ry": ry})
            self.steps.append(step)
            self._step_timestamps.append(last_ts)
            added.append(step)
        self._held_buttons.clear()
        return added

    def _is_immediate_matching_release(self, step: MacroStep) -> bool:
        if not self.steps:
            return False
        prev = self.steps[-1]
        if step.type == "key_up" and prev.type == "key_down":
            return prev.params.get("key") == step.params.get("key")
        if step.type == "mouse_up" and prev.type == "mouse_down":
            return prev.params.get("button") == step.params.get("button")
        return False

    def _append_step(self, step: MacroStep, ts: float) -> None:
        if self._last_event_ts is None:
            self._last_event_ts = ts
        else:
            delta_ms = int(round((ts - self._last_event_ts) * 1000.0))
            if self.min_hold_ms > 0 and self._is_immediate_matching_release(step):
                # Ensure quick taps (including 15-16ms) last at least ~1 Roblox frame (17ms at 60 FPS),
                # advancing the virtual anchor so injected padding is deducted from the next wait
                # instead of stretching total timeline duration.
                hold_ms = max(delta_ms, self.min_hold_ms)
                if delta_ms >= self.min_hold_ms:
                    new_anchor = ts
                else:
                    new_anchor = min(
                        self._last_event_ts + hold_ms / 1000.0,
                        ts + self.min_hold_ms / 1000.0,
                    )
                if hold_ms > 0:
                    self.steps.append(MacroStep("wait", {"ms": hold_ms, "jitter_ms": 0}))
                    self._step_timestamps.append(new_anchor)
                self._last_event_ts = new_anchor
            elif delta_ms >= self.min_wait_ms and delta_ms > 0:
                self.steps.append(MacroStep("wait", {"ms": delta_ms, "jitter_ms": 0}))
                self._step_timestamps.append(ts)
                self._last_event_ts = ts
            # Otherwise keep self._last_event_ts unchanged so sub-threshold time carries over
        self.steps.append(step)
        self._step_timestamps.append(self._last_event_ts)

    def feed_keyboard(self, msg: int, vk: int, flags: int, ts: float) -> MacroStep | None:
        if flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED):
            return None
        if not (1 <= vk <= 0xFE):
            return None

        is_down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = msg in (WM_KEYUP, WM_SYSKEYUP)
        if not (is_down or is_up):
            return None

        mod_bit = _MOD_VK_MAP.get(vk, 0)
        if mod_bit:
            if is_down:
                self._held_mod_vks.add(vk)
            else:
                self._held_mod_vks.discard(vk)
            self._recompute_held_mods()

        # Suppress all registered / launcher / record / emergency hotkeys (M6).
        # Also ignore the record hotkey VK regardless of extra held gameplay modifiers (e.g. Shift+F11).
        rec_match = (
            self._record_hotkey_parsed is not None
            and vk == self._record_hotkey_parsed[1]
            and (self._held_mods & self._record_hotkey_parsed[0]) == self._record_hotkey_parsed[0]
        )
        exact_match = (self._held_mods, vk) in self._ignored_combos
        if is_down and (exact_match or rec_match):
            req_mods = self._held_mods if exact_match else self._record_hotkey_parsed[0]
            if req_mods:
                self._unwind_trailing_modifier_downs(req_mods)
            self._filtered_vks_down.add(vk)
            return None
        if is_up and (vk in self._filtered_vks_down or exact_match or rec_match):
            self._filtered_vks_down.discard(vk)
            return None

        # Record keys only while target window is foreground (M6); still release already-held keys
        if self._is_target_foreground_fn is not None and self.target_hwnd:
            if not self._is_target_foreground_fn(self.target_hwnd):
                if is_down or vk not in self._held_vks:
                    return None

        # Collapse OS key auto-repeat on held keys (M3) and ignore orphan key_up from pre-recording holds
        if is_down:
            if vk in self._held_vks:
                return None
            self._held_vks.add(vk)
        else:
            if vk not in self._held_vks:
                return None
            self._held_vks.discard(vk)

        key_name = name_from_vk(vk)
        step = MacroStep("key_down" if is_down else "key_up", {"key": key_name})
        self._append_step(step, ts)
        return step

    def feed_mouse(
        self,
        msg: int,
        sx: int,
        sy: int,
        mouse_data: int,
        flags: int,
        ts: float,
    ) -> MacroStep | None:
        if flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED):
            return None
        if msg == WM_MOUSEMOVE:
            if not self.record_mouse_move:
                return None
            if (ts - self._last_move_ts) * 1000.0 < self.move_throttle_ms:
                return None

        if self._screen_to_client_fn is None or not self.target_hwnd:
            return None

        is_up = msg in (WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP)
        up_btn = {WM_LBUTTONUP: "left", WM_RBUTTONUP: "right", WM_MBUTTONUP: "middle"}.get(msg)

        if is_up:
            # Ignore orphan button releases that were never pressed inside this recording
            if up_btn not in self._held_buttons:
                return None
        else:
            # Ignore clicks/moves/scrolls hitting another window overlapping target Roblox
            if self._is_point_on_target_fn is not None:
                if not self._is_point_on_target_fn(self.target_hwnd, sx, sy):
                    return None

        mapped = self._screen_to_client_fn(self.target_hwnd, sx, sy)
        if mapped is None:
            if is_up and up_btn in self._held_buttons:
                cx, cy, rx, ry = self._held_buttons.pop(up_btn)
                step = MacroStep("mouse_up", {"button": up_btn, "x": cx, "y": cy, "rx": rx, "ry": ry})
                self._append_step(step, ts)
                return step
            return None
        cx, cy, width, height = mapped
        # Guard minimized / 0x0 windows and ignore non-release clicks outside the target client area
        if width <= 0 or height <= 0:
            return None
        if cx < 0 or cy < 0 or cx >= width or cy >= height:
            if not is_up:
                return None
            # Clamp drag-out release to target client bounds so mouse_down always pairs with mouse_up
            cx = max(0, min(width - 1, cx))
            cy = max(0, min(height - 1, cy))

        rx = round(clamp_unit(cx / max(1, width - 1) if width > 1 else 0.0), 4)
        ry = round(clamp_unit(cy / max(1, height - 1) if height > 1 else 0.0), 4)

        if msg == WM_MOUSEMOVE:
            self._last_move_ts = ts
            step = MacroStep("mouse_move", {"x": cx, "y": cy, "rx": rx, "ry": ry})
        elif msg in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN):
            btn = {WM_LBUTTONDOWN: "left", WM_RBUTTONDOWN: "right", WM_MBUTTONDOWN: "middle"}[msg]
            self._held_buttons[btn] = (cx, cy, rx, ry)
            step = MacroStep("mouse_down", {"button": btn, "x": cx, "y": cy, "rx": rx, "ry": ry})
        elif is_up and up_btn is not None:
            self._held_buttons.pop(up_btn, None)
            step = MacroStep("mouse_up", {"button": up_btn, "x": cx, "y": cy, "rx": rx, "ry": ry})
        elif msg == WM_MOUSEWHEEL:
            delta = signed_high_word(mouse_data)
            if delta == 0:
                return None
            step = MacroStep("mouse_wheel", {"delta": delta, "x": cx, "y": cy, "rx": rx, "ry": ry})
        else:
            return None

        self._append_step(step, ts)
        return step


def _setup_hook_winapi():
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    k32.GetCurrentThreadId.argtypes = []
    k32.GetCurrentThreadId.restype = wintypes.DWORD
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k32.GetModuleHandleW.restype = wintypes.HMODULE

    u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    u32.SetWindowsHookExW.restype = ctypes.c_void_p
    u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    u32.UnhookWindowsHookEx.restype = wintypes.BOOL
    u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, WPARAM, LPARAM]
    u32.CallNextHookEx.restype = LRESULT
    u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u32.GetMessageW.restype = ctypes.c_int
    u32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    u32.PeekMessageW.restype = wintypes.BOOL
    u32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, WPARAM, LPARAM]
    u32.PostThreadMessageW.restype = wintypes.BOOL
    u32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    u32.GetClientRect.restype = wintypes.BOOL
    u32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
    u32.ScreenToClient.restype = wintypes.BOOL
    u32.WindowFromPoint.argtypes = [_POINT]
    u32.WindowFromPoint.restype = wintypes.HWND
    u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u32.GetAncestor.restype = wintypes.HWND
    u32.IsWindow.argtypes = [wintypes.HWND]
    u32.IsWindow.restype = wintypes.BOOL
    u32.IsIconic.argtypes = [wintypes.HWND]
    u32.IsIconic.restype = wintypes.BOOL
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = wintypes.HWND
    if hasattr(u32, "SetThreadDpiAwarenessContext"):
        u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    return u32, k32


class InputRecorder:
    """Records keyboard and mouse actions targeted at a Roblox window."""

    def __init__(self, win_utils=None, on_step: Callable[[MacroStep], None] | None = None):
        self.win_utils = win_utils
        self.on_step = on_step
        self._running = False
        self._hook_thread: threading.Thread | None = None
        self._worker_thread: threading.Thread | None = None
        self._hook_tid: int | None = None
        self._ready = threading.Event()
        self._stop_event = threading.Event()
        self._raw_queue: queue.Queue = queue.Queue()
        self._kb_proc = None
        self._ms_proc = None
        self._converter: RawEventConverter | None = None
        self._u32 = None
        self._k32 = None
        self._start_error: str | None = None

    @property
    def is_recording(self) -> bool:
        return self._running

    def _map_screen_to_client(self, hwnd: int, sx: int, sy: int) -> tuple[int, int, int, int] | None:
        if sys.platform != "win32" or self._u32 is None or not hwnd:
            return None
        with per_monitor_dpi_v2(self._u32):
            if not self._u32.IsWindow(hwnd) or self._u32.IsIconic(hwnd):
                return None
            rect = _RECT()
            if not self._u32.GetClientRect(hwnd, ctypes.byref(rect)):
                return None
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width <= 0 or height <= 0:
                return None
            pt = _POINT(int(sx), int(sy))
            if not self._u32.ScreenToClient(hwnd, ctypes.byref(pt)):
                return None
            return (int(pt.x), int(pt.y), width, height)

    def _is_point_on_target(self, hwnd: int, sx: int, sy: int) -> bool:
        if sys.platform != "win32" or self._u32 is None or not hwnd:
            return False
        with per_monitor_dpi_v2(self._u32):
            hit = self._u32.WindowFromPoint(_POINT(int(sx), int(sy)))
            if not hit:
                return False
            hit_root = self._u32.GetAncestor(hit, GA_ROOT) or hit
            tgt_root = self._u32.GetAncestor(hwnd, GA_ROOT) or hwnd
            return int(hit_root) == int(tgt_root)

    def _is_target_foreground(self, hwnd: int) -> bool:
        if sys.platform != "win32" or self._u32 is None or not hwnd:
            return False
        fg = self._u32.GetForegroundWindow()
        if not fg:
            return False
        fg_root = self._u32.GetAncestor(fg, GA_ROOT) or fg
        tgt_root = self._u32.GetAncestor(hwnd, GA_ROOT) or hwnd
        return int(fg_root) == int(tgt_root)

    def start(
        self,
        target_hwnd: int,
        *,
        record_hotkey: str = "F11",
        ignored_hotkeys: tuple[str, ...] | list[str] | set[str] | None = DEFAULT_IGNORED_HOTKEYS,
        record_mouse_move: bool = False,
        move_throttle_ms: int = 40,
    ) -> bool:
        if sys.platform != "win32":
            self._start_error = "Input recording is only supported on Windows."
            return False
        if self._running:
            return False
        self._u32, self._k32 = _setup_hook_winapi()
        self._start_error = None
        self._raw_queue = queue.Queue()
        self._stop_event.clear()
        self._ready.clear()
        self._converter = RawEventConverter(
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
        self._worker_thread = threading.Thread(
            target=self._process_loop, daemon=True, name="MacroRecorderWorker"
        )
        self._hook_thread = threading.Thread(
            target=self._hook_loop, daemon=True, name="MacroRecorderHook"
        )
        self._worker_thread.start()
        self._hook_thread.start()
        if not self._ready.wait(timeout=2.0):
            self._start_error = "Timed out installing Windows low-level input hooks."
            self.stop()
            return False
        if self._start_error:
            self.stop()
            return False
        return True

    def _hook_loop(self):
        u32, k32 = self._u32, self._k32
        self._hook_tid = k32.GetCurrentThreadId()
        kb_hook = None
        ms_hook = None
        with per_monitor_dpi_v2(u32):
            def kb_cb(n_code, w_param, l_param):
                if n_code >= 0 and l_param:
                    kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                    self._raw_queue.put_nowait(
                        ("kb", int(w_param), int(kb.vkCode), int(kb.flags), time.perf_counter())
                    )
                return u32.CallNextHookEx(None, n_code, w_param, l_param)

            def ms_cb(n_code, w_param, l_param):
                if n_code >= 0 and l_param:
                    ms = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                    self._raw_queue.put_nowait(
                        (
                            "ms",
                            int(w_param),
                            int(ms.pt.x),
                            int(ms.pt.y),
                            int(ms.mouseData),
                            int(ms.flags),
                            time.perf_counter(),
                        )
                    )
                return u32.CallNextHookEx(None, n_code, w_param, l_param)

            # Retain strong references on self so GC never frees active callbacks
            self._kb_proc = HOOKPROC(kb_cb)
            self._ms_proc = HOOKPROC(ms_cb)
            try:
                kb_hook = u32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_proc, None, 0)
                ms_hook = u32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_proc, None, 0)
                if not kb_hook or not ms_hook:
                    self._start_error = "Failed to install Windows low-level input hooks."
                    self._ready.set()
                    return
                msg = wintypes.MSG()
                # Force creation of this thread's Win32 message queue before signaling ready
                u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
                self._ready.set()
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass
            finally:
                if kb_hook:
                    u32.UnhookWindowsHookEx(kb_hook)
                if ms_hook:
                    u32.UnhookWindowsHookEx(ms_hook)
                self._kb_proc = None
                self._ms_proc = None
                self._hook_tid = None
                self._ready.set()

    def _process_loop(self):
        conv = self._converter
        while not self._stop_event.is_set() or not self._raw_queue.empty():
            try:
                item = self._raw_queue.get(timeout=0.05)
            except queue.Empty:
                continue
            if conv is None:
                continue
            step = None
            try:
                if item[0] == "kb":
                    _, msg, vk, flags, ts = item
                    step = conv.feed_keyboard(msg, vk, flags, ts)
                elif item[0] == "ms":
                    _, msg, sx, sy, mdata, flags, ts = item
                    step = conv.feed_mouse(msg, sx, sy, mdata, flags, ts)
            except Exception:
                logger.exception("Error converting raw hook event")
            if step is not None and callable(self.on_step):
                try:
                    self.on_step(step)
                except Exception:
                    logger.exception("Error in recorder on_step callback")

    def stop(self) -> list[MacroStep]:
        """Stop recording, unhook on the hook thread, and return recorded steps."""
        self._running = False
        if sys.platform == "win32" and self._u32 is not None and self._hook_tid:
            try:
                self._u32.PostThreadMessageW(self._hook_tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._hook_thread and self._hook_thread.is_alive():
            self._hook_thread.join(timeout=2.0)
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        self._hook_thread = None
        self._worker_thread = None
        if self._converter:
            self._converter.finalize()
            return list(self._converter.steps)
        return []


def pick_point_once(
    target_hwnd: int | None = None,
    *,
    allowed_hwnds: set[int] | None = None,
    timeout_sec: float = 15.0,
) -> dict | None:
    """Wait for a single left-click on `target_hwnd` (or any window in `allowed_hwnds`).

    Pressing Esc or timing out cancels and returns None.
    Returns dict `{hwnd, x, y, rx, ry, width, height}` on success.
    """
    if sys.platform != "win32":
        return None
    u32, k32 = _setup_hook_winapi()
    result_box: dict = {"value": None}
    tid_box: dict = {"tid": None}
    ready = threading.Event()
    done = threading.Event()

    def _loop():
        tid_box["tid"] = k32.GetCurrentThreadId()
        kb_hook = None
        ms_hook = None
        with per_monitor_dpi_v2(u32):
            swallowing_esc = {"active": False}

            def kb_cb(n_code, w_param, l_param):
                if n_code >= 0 and l_param:
                    kb = ctypes.cast(l_param, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                    if int(kb.vkCode) == 0x1B:  # Esc cancels without opening Roblox menu
                        if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                            swallowing_esc["active"] = True
                            return 1
                        if w_param in (WM_KEYUP, WM_SYSKEYUP) and swallowing_esc["active"]:
                            swallowing_esc["active"] = False
                            u32.PostThreadMessageW(tid_box["tid"], WM_QUIT, 0, 0)
                            return 1
                return u32.CallNextHookEx(None, n_code, w_param, l_param)

            swallowing_up = {"active": False}

            def ms_cb(n_code, w_param, l_param):
                if n_code >= 0 and l_param:
                    if w_param == WM_LBUTTONUP and swallowing_up["active"]:
                        swallowing_up["active"] = False
                        u32.PostThreadMessageW(tid_box["tid"], WM_QUIT, 0, 0)
                        return 1  # Swallow matching LBUTTONUP so target doesn't see click (L5)
                    if w_param == WM_LBUTTONDOWN and not swallowing_up["active"]:
                        ms = ctypes.cast(l_param, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                        if not (int(ms.flags) & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)):
                            sx, sy = int(ms.pt.x), int(ms.pt.y)
                            hwnd = target_hwnd
                            if not hwnd:
                                hit = u32.WindowFromPoint(_POINT(sx, sy))
                                root_hit = u32.GetAncestor(hit, GA_ROOT) if hit else 0
                                cand = int(root_hit or hit or 0)
                                if allowed_hwnds is None or cand in allowed_hwnds:
                                    hwnd = cand
                            if hwnd and u32.IsWindow(hwnd) and not u32.IsIconic(hwnd):
                                rect = _RECT()
                                pt = _POINT(sx, sy)
                                if u32.GetClientRect(hwnd, ctypes.byref(rect)) and u32.ScreenToClient(
                                    hwnd, ctypes.byref(pt)
                                ):
                                    w = int(rect.right - rect.left)
                                    h = int(rect.bottom - rect.top)
                                    cx, cy = int(pt.x), int(pt.y)
                                    if w > 0 and h > 0 and 0 <= cx < w and 0 <= cy < h:
                                        rx = clamp_unit(cx / max(1, w - 1) if w > 1 else 0.0)
                                        ry = clamp_unit(cy / max(1, h - 1) if h > 1 else 0.0)
                                        result_box["value"] = {
                                            "hwnd": int(hwnd),
                                            "x": cx,
                                            "y": cy,
                                            "rx": round(rx, 4),
                                            "ry": round(ry, 4),
                                            "width": w,
                                            "height": h,
                                        }
                                        swallowing_up["active"] = True
                                        # Swallow the pick click so it doesn't click in-game (L5)
                                        return 1
                return u32.CallNextHookEx(None, n_code, w_param, l_param)

            kb_proc = HOOKPROC(kb_cb)
            ms_proc = HOOKPROC(ms_cb)
            try:
                kb_hook = u32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, None, 0)
                ms_hook = u32.SetWindowsHookExW(WH_MOUSE_LL, ms_proc, None, 0)
                msg = wintypes.MSG()
                u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
                ready.set()
                if not kb_hook or not ms_hook:
                    return
                while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass
            finally:
                if kb_hook:
                    u32.UnhookWindowsHookEx(kb_hook)
                if ms_hook:
                    u32.UnhookWindowsHookEx(ms_hook)
                done.set()

    th = threading.Thread(target=_loop, daemon=True, name="MacroPickPoint")
    th.start()
    ready.wait(timeout=2.0)
    if not done.wait(timeout=max(0.5, float(timeout_sec))):
        if tid_box["tid"]:
            u32.PostThreadMessageW(tid_box["tid"], WM_QUIT, 0, 0)
    th.join(timeout=2.0)
    return result_box["value"]
