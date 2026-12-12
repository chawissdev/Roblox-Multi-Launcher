"""Foreground macro input on macOS: Quartz events posted to the focused Roblox window.

Same contract as `app.system.bg_input.ForegroundInput` (which it subclasses for the OS-independent
parts: typing loop, approach glide, focus-skip notifications). Every key, character and click is
sent only after the target window is confirmed frontmost; key and button releases are always sent so
nothing stays held. macOS has no equivalent of posting messages to a background window, so there is
no background mode on Mac.

Needs Accessibility permission (focus via AX, CGEventPost). Mock-tested only.
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import Callable

from app.core.macro_model import vk_from_name
from app.system.bg_input import ForegroundInput
from app.system.mac import keycodes

# Windows modifier VK -> CGEventFlags bit, so keys typed while a macro holds a modifier carry it.
_FLAG_SHIFT, _FLAG_CONTROL, _FLAG_OPTION, _FLAG_COMMAND = 0x00020000, 0x00040000, 0x00080000, 0x00100000
MODIFIER_FLAGS = {
    0x10: _FLAG_SHIFT, 0xA0: _FLAG_SHIFT, 0xA1: _FLAG_SHIFT,
    0x11: _FLAG_CONTROL, 0xA2: _FLAG_CONTROL, 0xA3: _FLAG_CONTROL,
    0x12: _FLAG_OPTION, 0xA4: _FLAG_OPTION, 0xA5: _FLAG_OPTION,
    0x5B: _FLAG_COMMAND, 0x5C: _FLAG_COMMAND,
}

# button -> (down type, up type, dragged type, CGMouseButton)
MOUSE_BUTTONS = {
    "left": (1, 2, 6, 0),
    "right": (3, 4, 7, 1),
    "middle": (25, 26, 27, 2),
}
MOUSE_MOVED = 5


def wheel_lines(delta: int) -> int:
    """Windows wheel delta (120 per notch) -> whole lines, never 0 for a non-zero delta."""
    d = int(delta)
    if d == 0:
        return 0
    lines = int(d / 120)
    return lines if lines else (1 if d > 0 else -1)


class MacForegroundInput(ForegroundInput):
    """Foreground input for macOS. `hwnd` values are CGWindowIDs (see MacUtils)."""

    mode = "foreground"

    def __init__(self, win_utils=None, user32=None, logger: logging.Logger | None = None, quartz=None, **kwargs):
        super().__init__(win_utils=win_utils, user32=None, logger=logger, **kwargs)
        self.user32 = None  # nothing Win32 here; inherited Windows paths stay inert
        self._quartz = quartz
        self._held_vks: dict[int, int] = {}  # held modifier VK -> flag
        self._buttons_down: set[str] = set()

    @property
    def quartz(self):
        if self._quartz is None:
            self._quartz = getattr(self.win_utils, "quartz", None)
        if self._quartz is None:
            from app.system.mac import quartz

            self._quartz = quartz
        return self._quartz

    # --- window state ------------------------------------------------------------------------
    def _win(self, hwnd: int):
        finder = getattr(self.win_utils, "_cg_window", None)
        return finder(hwnd) if (hwnd and callable(finder)) else None

    def is_window(self, hwnd: int) -> bool:
        return self._win(hwnd) is not None

    def is_minimized(self, hwnd: int) -> bool:
        win = self._win(hwnd)
        return bool(win) and not win["onscreen"]

    def get_client_size(self, hwnd: int) -> tuple[int, int]:
        fn = getattr(self.win_utils, "get_client_size", None)
        return fn(hwnd) if callable(fn) else (0, 0)

    def _client_to_screen(self, hwnd: int, x: int, y: int):
        win = self._win(hwnd)
        if win is None:
            return None
        _cw, ch = self.get_client_size(hwnd)
        top = win["y"] + max(0, win["h"] - ch)  # skip the title bar
        return (int(win["x"] + x), int(top + y))

    def _is_hwnd_focused(self, hwnd: int) -> bool:
        fn = getattr(self.win_utils, "_is_hwnd_focused", None)
        return bool(hwnd) and callable(fn) and bool(fn(hwnd))

    def is_focused(self, hwnd: int) -> bool:
        return self._is_hwnd_focused(hwnd)

    def _is_own_process_foreground(self) -> bool:
        fn = getattr(self.win_utils, "foreground_window", None)
        return callable(fn) and fn()[1] == os.getpid()

    # --- focus ---------------------------------------------------------------------------------
    def _bring_forward(self, hwnd: int) -> None:
        if self.is_minimized(hwnd):
            self.win_utils.set_window_minimized(hwnd, False)
            self._sleep_fn(0.15)
        self.win_utils.focus_window(hwnd)
        self._sleep_fn(0.03)

    def _verify_focus(self, hwnd: int, clock: Callable[[], float] | None = None) -> bool:
        if callable(self.should_pause_fn) and self.should_pause_fn():
            self.last_skip_reason = "paused"
            return False
        if self._is_hwnd_focused(hwnd):
            self._focus_ok(hwnd, None)
            return True
        return self.ensure_focus(hwnd, clock=clock or self._clock)

    def _focus_ok(self, hwnd: int, now) -> None:
        self.last_skip_reason = ""
        self._refocus_fail_count.pop(hwnd, None)
        self._skip_notified_reason.pop(hwnd, None)
        if now is not None:
            self._last_focus_ok_ts[hwnd] = now

    def _refocus_cooldown(self, hwnd: int, min_retry_sec: float) -> float:
        """Same backoff as Windows: doubles per failed refocus (x8 max), grows on rapid focus steals."""
        fails = self._refocus_fail_count.get(hwnd, 0)
        steals = self._rapid_steal_count.get(hwnd, 0)
        fail_mult = min(8, 1 << fails) if fails > 0 else 1
        steal_mult = min(6, 1 << (steals - 2)) if steals >= 3 else 1
        return max(0.0, float(min_retry_sec)) * max(fail_mult, steal_mult)

    def ensure_focus(self, hwnd: int, *, min_retry_sec: float = 0.75, clock: Callable[[], float] | None = None) -> bool:
        """Re-focus `hwnd` with backoff; never steal focus back from the Launcher itself."""
        if callable(self.should_pause_fn) and self.should_pause_fn():
            self.last_skip_reason = "paused"
            return False
        if not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        now = (clock or self._clock)()
        if self._is_hwnd_focused(hwnd):
            last_ok = self._last_focus_ok_ts.get(hwnd)
            if last_ok is not None and (now - last_ok) >= 5.0:
                self._rapid_steal_count.pop(hwnd, None)
            self._focus_ok(hwnd, now if last_ok is None else None)
            return True
        if self._is_own_process_foreground():
            self.last_skip_reason = "launcher_focused"
            self._notify_focus_skip(hwnd, "launcher_focused", now)
            return False
        last = self._last_refocus_ts.get(hwnd)
        if last is not None and (now - last) < self._refocus_cooldown(hwnd, min_retry_sec):
            self.last_skip_reason = "focus_refused"
            self._notify_focus_skip(hwnd, "focus_refused", now)
            return False
        fails = self._refocus_fail_count.get(hwnd, 0)
        if last is not None and (now - last) < 3.0 and fails == 0:
            self._rapid_steal_count[hwnd] = self._rapid_steal_count.get(hwnd, 0) + 1
        elif last is None or (now - last) >= 5.0:
            self._rapid_steal_count.pop(hwnd, None)
        self._last_refocus_ts[hwnd] = now
        self._bring_forward(hwnd)
        if self._is_hwnd_focused(hwnd):
            self._focus_ok(hwnd, now)
            return True
        self.last_skip_reason = "focus_refused"
        self._refocus_fail_count[hwnd] = fails + 1
        self._notify_focus_skip(hwnd, "focus_refused", now)
        return False

    def _capture_cursor(self):
        try:
            return self.quartz.cursor_location()
        except OSError:
            return None

    def _restore_cursor_and_fg(self, prev_cursor, prev_fg: int, skip_hwnd: int = 0) -> None:
        if prev_cursor is not None:
            with contextlib.suppress(OSError):
                self.quartz.warp_cursor(prev_cursor[0], prev_cursor[1])
        if self.skip_fg_restore or not prev_fg or int(prev_fg) == int(skip_hwnd or 0):
            return
        with contextlib.suppress(OSError):
            self.win_utils.focus_window(prev_fg)

    def _foreground_id(self) -> int:
        fn = getattr(self.win_utils, "foreground_window", None)
        return int(fn()[0]) if callable(fn) else 0

    @contextlib.contextmanager
    def batch_session(self):
        """Restore the previous front window, cursor and minimized windows once, after a multi-window run."""
        outermost = self._batch_depth == 0
        if outermost:
            self._batch_prev_fg = self._foreground_id()
            self._batch_prev_cursor = self._capture_cursor()
            self._batch_minimized_hwnds = []
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if outermost:
                prev_fg, prev_cursor = self._batch_prev_fg, self._batch_prev_cursor
                minimized = list(self._batch_minimized_hwnds)
                self._batch_prev_fg, self._batch_prev_cursor, self._batch_minimized_hwnds = 0, None, []
                for mh in minimized:
                    if self.is_window(mh):
                        self.win_utils.set_window_minimized(mh, True)
                self._restore_cursor_and_fg(prev_cursor, prev_fg)

    @contextlib.contextmanager
    def session(self, hwnd: int):
        """Focus the window (un-minimizing it) and restore focus, cursor and minimized state afterwards."""
        if not self.is_window(hwnd):
            yield {"hwnd": hwnd, "mode": self.mode, "focused": False, "was_minimized": False}
            return
        in_batch = self._batch_depth > 0
        prev_fg = 0 if in_batch else self._foreground_id()
        was_min = self.is_minimized(hwnd)
        if in_batch and was_min and hwnd not in self._batch_minimized_hwnds:
            self._batch_minimized_hwnds.append(hwnd)
        prev_cursor = None if in_batch else self._capture_cursor()
        try:
            self._bring_forward(hwnd)
            now = self._clock()
            focused = self._is_hwnd_focused(hwnd)
            if focused:
                self._focus_ok(hwnd, now)
            else:
                reason = self.focus_loss_reason(hwnd)
                self.last_skip_reason = reason
                self._last_refocus_ts[hwnd] = now
                self._refocus_fail_count[hwnd] = self._refocus_fail_count.get(hwnd, 0) + 1
                self._notify_focus_skip(hwnd, reason, now)
            yield {"hwnd": hwnd, "mode": self.mode, "focused": focused, "was_minimized": was_min}
        finally:
            if not in_batch:
                if was_min and self.is_window(hwnd):
                    self.win_utils.set_window_minimized(hwnd, True)
                self._restore_cursor_and_fg(prev_cursor, prev_fg, skip_hwnd=hwnd)

    # --- keyboard ------------------------------------------------------------------------------
    def _flags(self) -> int:
        out = 0
        for flag in self._held_vks.values():
            out |= flag
        return out

    def _ready_for_input(self, hwnd: int, what: str) -> bool:
        if not self.is_window(hwnd):
            self.last_skip_reason = "window_closed"
            return False
        if not self._verify_focus(hwnd):
            self._log("fg skip %s (not focused) hwnd=%s", what, hwnd)
            return False
        return True

    def key_down(self, hwnd: int, key: str | int) -> bool:
        if not self._ready_for_input(hwnd, "key_down"):
            return False
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        kvk = keycodes.kvk_from_vk(vk)
        if kvk is None:
            self._log("fg key_down: no macOS key for vk=0x%X", vk)
            return False
        if vk in MODIFIER_FLAGS:
            self._held_vks[vk] = MODIFIER_FLAGS[vk]
        return bool(self.quartz.post_key(kvk, True, self._flags()))

    def key_up(self, hwnd: int, key: str | int) -> bool:
        # Always released, even if the window closed or lost focus, so no key stays held down.
        vk = vk_from_name(key) if isinstance(key, str) else int(key)
        self._held_vks.pop(vk, None)
        kvk = keycodes.kvk_from_vk(vk)
        if kvk is None:
            return False
        try:
            return bool(self.quartz.post_key(kvk, False, self._flags()))
        except OSError:
            return False

    def send_char(self, hwnd: int, code_unit: int) -> bool:
        if not self._ready_for_input(hwnd, "unicode"):
            return False
        return bool(self.quartz.post_unicode([int(code_unit) & 0xFFFF], flags=self._flags()))

    def send_surrogate_pair(self, hwnd: int, high: int, low: int) -> bool:
        if not self._ready_for_input(hwnd, "unicode pair"):
            return False
        return bool(self.quartz.post_unicode([int(high) & 0xFFFF, int(low) & 0xFFFF], flags=self._flags()))

    # --- mouse ---------------------------------------------------------------------------------
    def mouse_move(self, hwnd: int, x: int, y: int) -> bool:
        if not self._ready_for_input(hwnd, "mouse_move"):
            return False
        pos = self._client_to_screen(hwnd, x, y)
        if pos is None:
            return False
        held = next((b for b in ("left", "right", "middle") if b in self._buttons_down), None)
        event_type = MOUSE_BUTTONS[held][2] if held else MOUSE_MOVED
        button = MOUSE_BUTTONS[held][3] if held else 0
        return bool(self.quartz.post_mouse(event_type, pos[0], pos[1], button, flags=self._flags()))

    def mouse_down(self, hwnd: int, button: str, x: int, y: int, *, glide: bool = True, stop_event=None) -> bool:
        if not self._ready_for_input(hwnd, "mouse_down"):
            return False
        moved = self._glide_to_target(hwnd, x, y, stop_event=stop_event) if glide else self.mouse_move(hwnd, x, y)
        if not moved:
            return False
        if stop_event is not None and stop_event.is_set():
            self.last_skip_reason = "stopped"
            return False
        if not self._verify_focus(hwnd):
            return False
        pos = self._client_to_screen(hwnd, x, y)
        if pos is None:
            return False
        down_type, _up, _drag, number = MOUSE_BUTTONS[button]
        self._buttons_down.add(button)
        return bool(self.quartz.post_mouse(down_type, pos[0], pos[1], number, flags=self._flags()))

    def mouse_up(self, hwnd: int, button: str, x: int, y: int) -> bool:
        # Always released, even if the window closed or lost focus.
        self._buttons_down.discard(button)
        pos = self._client_to_screen(hwnd, x, y) if self.is_window(hwnd) else None
        if pos is None:
            pos = self._capture_cursor() or (0, 0)
        _down, up_type, _drag, number = MOUSE_BUTTONS[button]
        try:
            return bool(self.quartz.post_mouse(up_type, pos[0], pos[1], number, flags=self._flags()))
        except OSError:
            return False

    def mouse_wheel(self, hwnd: int, delta: int, x: int, y: int) -> bool:
        if not self._ready_for_input(hwnd, "mouse_wheel"):
            return False
        if not self.mouse_move(hwnd, x, y):
            return False
        return bool(self.quartz.post_scroll(wheel_lines(delta), flags=self._flags()))
