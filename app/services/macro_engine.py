"""Multi-window macro execution engine with Stuck-Key Guard, debug logging, and queue events.

Thread-safety rules:
- Never touches Tkinter widgets from worker threads; emits status dicts into `status_queue`.
- `stop_all()` can be called directly from the global hotkey thread without waiting on Tk.
- Holds a per-window registry of pressed keys/mouse buttons and releases all of them on
  normal exit, Stop, Emergency Stop, exception, or interpreter exit (`atexit`).
"""

from __future__ import annotations

import atexit
import contextlib
import copy
import logging
import os
import queue
import random
import threading
import time
import weakref
from dataclasses import dataclass, field
from typing import Callable

from app.core.macro_model import (
    Macro,
    build_loop_jump_map,
    vk_from_name,
)
from app.platform import ForegroundInput  # SendInput on Windows, Quartz CGEvent on macOS
from app.system.bg_input import BackgroundInput, high_res_event_wait, utf16_code_units


MACRO_DEBUG_LOGGER_NAME = "rml.macro_debug"
# Module logger: WARNING+ records reach error.log (the macro debug logger above only writes macro_debug.log).
_log = logging.getLogger(__name__)


def create_macro_debug_logger(log_path: str | None, enabled: bool) -> logging.Logger:
    """Configure a single reused file logger for `<data_dir>/macro_debug.log` (L6)."""
    log = logging.getLogger(MACRO_DEBUG_LOGGER_NAME)
    log.setLevel(logging.DEBUG if enabled else logging.CRITICAL + 10)
    log.propagate = False
    for h in list(log.handlers):
        try:
            h.flush()
            h.close()
        except Exception:  # closing an old handler is best effort
            pass
        log.removeHandler(h)
    if enabled and log_path:
        parent = os.path.dirname(os.path.abspath(log_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        fh = logging.FileHandler(log_path, mode="a", encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        log.addHandler(fh)
    return log


@dataclass
class _WindowHeldState:
    backend: object
    hwnd: int
    keys: set[int] = field(default_factory=set)
    buttons: dict[str, tuple[int, int]] = field(default_factory=dict)
    os_keys: set[int] = field(default_factory=set)
    os_buttons: dict[str, tuple[int, int]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_key(self, vk: int) -> None:
        with self.lock:
            self.keys.add(vk)
            self.os_keys.add(vk)

    def remove_key(self, vk: int) -> None:
        with self.lock:
            self.keys.discard(vk)
            self.os_keys.discard(vk)

    def add_button(self, button: str, x: int, y: int) -> None:
        with self.lock:
            self.buttons[button] = (x, y)
            self.os_buttons[button] = (x, y)

    def has_any(self) -> bool:
        with self.lock:
            return bool(self.keys or self.buttons)

    def has_buttons(self) -> bool:
        with self.lock:
            return bool(self.buttons)

    def is_suspended(self) -> bool:
        with self.lock:
            return bool((self.keys - self.os_keys) or (self.buttons.keys() - self.os_buttons.keys()))

    def _can_send_release(self) -> bool:
        # Foreground (SendInput) modifies global OS input state, so releases must still fire
        # even if the target Roblox window crashed or closed mid-hold.
        if getattr(self.backend, "mode", "background") == "foreground":
            return True
        return bool(self.backend.is_window(self.hwnd))

    def suspend_os(self, logger: logging.Logger | None = None) -> bool:
        """Temporarily release OS-held keys/buttons while target loses focus, keeping logical state."""
        with self.lock:
            keys_to_up = sorted(self.os_keys)
            btns_to_up = list(self.os_buttons.items())
            self.os_keys.clear()
            self.os_buttons.clear()
        if not keys_to_up and not btns_to_up:
            return False
        for vk in keys_to_up:
            try:
                if self._can_send_release():
                    self.backend.key_up(self.hwnd, vk)
                    if logger:
                        logger.debug("focus-suspend key_up hwnd=%s vk=0x%X", self.hwnd, vk)
            except Exception:
                if logger:
                    logger.exception("Error suspending key vk=0x%X on hwnd=%s", vk, self.hwnd)
        for btn, (x, y) in btns_to_up:
            try:
                if self._can_send_release():
                    self.backend.mouse_up(self.hwnd, btn, x, y)
                    if logger:
                        logger.debug("focus-suspend mouse_up hwnd=%s button=%s", self.hwnd, btn)
            except Exception:
                if logger:
                    logger.exception("Error suspending button %s on hwnd=%s", btn, self.hwnd)
        return True

    def resume_os(self, logger: logging.Logger | None = None, stop_event: threading.Event | None = None) -> bool:
        """Re-press logically held keys/buttons after target regains focus (Roblox resets input on WM_KILLFOCUS)."""
        if stop_event is not None and stop_event.is_set():
            return False
        with self.lock:
            keys_to_down = sorted(self.keys - self.os_keys)
            btns_to_down = [(b, pos) for b, pos in self.buttons.items() if b not in self.os_buttons]
        if not keys_to_down and not btns_to_down:
            return False
        resumed = False
        for vk in keys_to_down:
            if stop_event is not None and stop_event.is_set():
                break
            try:
                if self.backend.key_down(self.hwnd, vk):
                    resumed = True
                    need_undo = False
                    with self.lock:
                        if vk in self.keys:
                            self.os_keys.add(vk)
                        else:
                            need_undo = True
                    if need_undo and self._can_send_release():
                        self.backend.key_up(self.hwnd, vk)
                    elif logger:
                        logger.debug("focus-resume key_down hwnd=%s vk=0x%X", self.hwnd, vk)
            except Exception:
                if logger:
                    logger.exception("Error resuming key vk=0x%X on hwnd=%s", vk, self.hwnd)
        for btn, (x, y) in btns_to_down:
            if stop_event is not None and stop_event.is_set():
                break
            try:
                if isinstance(self.backend, ForegroundInput):
                    ok = self.backend.mouse_down(self.hwnd, btn, x, y, glide=False, stop_event=stop_event)
                else:
                    ok = self.backend.mouse_down(self.hwnd, btn, x, y)
                if ok:
                    resumed = True
                    need_undo = False
                    with self.lock:
                        if btn in self.buttons:
                            self.os_buttons[btn] = (x, y)
                        else:
                            need_undo = True
                    if need_undo and self._can_send_release():
                        self.backend.mouse_up(self.hwnd, btn, x, y)
                    elif logger:
                        logger.debug("focus-resume mouse_down hwnd=%s button=%s", self.hwnd, btn)
            except Exception:
                if logger:
                    logger.exception("Error resuming button %s on hwnd=%s", btn, self.hwnd)
        return resumed

    def release_key(self, vk: int, logger: logging.Logger | None = None) -> bool:
        """Atomically remove `vk` from held set and send key_up at most once if OS-pressed."""
        with self.lock:
            if vk not in self.keys:
                return False
            self.keys.discard(vk)
            was_os = vk in self.os_keys
            self.os_keys.discard(vk)
        if was_os and self._can_send_release():
            self.backend.key_up(self.hwnd, vk)
            if logger:
                logger.debug("key release hwnd=%s vk=0x%X", self.hwnd, vk)
        return True

    def release_button(
        self,
        button: str,
        x: int | None = None,
        y: int | None = None,
        logger: logging.Logger | None = None,
    ) -> bool:
        """Atomically remove `button` from held map and send mouse_up at most once if OS-pressed."""
        with self.lock:
            pos = self.buttons.pop(button, None)
            os_pos = self.os_buttons.pop(button, None)
        if pos is None:
            return False
        if os_pos is not None and self._can_send_release():
            rx, ry = (os_pos[0], os_pos[1]) if (x is None or y is None) else (x, y)
            self.backend.mouse_up(self.hwnd, button, rx, ry)
            if logger:
                logger.debug("button release hwnd=%s button=%s", self.hwnd, button)
        return True

    def release_all(self, logger: logging.Logger | None = None) -> tuple[list[int], list[str]]:
        with self.lock:
            keys_to_release = sorted(self.os_keys)
            buttons_to_release = list(self.os_buttons.items())
            self.keys.clear()
            self.buttons.clear()
            self.os_keys.clear()
            self.os_buttons.clear()

        released_keys: list[int] = []
        released_buttons: list[str] = []
        for vk in keys_to_release:
            try:
                if self._can_send_release():
                    self.backend.key_up(self.hwnd, vk)
                    released_keys.append(vk)
                    if logger:
                        logger.debug("stuck-key release hwnd=%s vk=0x%X", self.hwnd, vk)
            except Exception:
                if logger:
                    logger.exception("Error releasing held key vk=0x%X on hwnd=%s", vk, self.hwnd)

        for button, (x, y) in buttons_to_release:
            try:
                if self._can_send_release():
                    self.backend.mouse_up(self.hwnd, button, x, y)
                    released_buttons.append(button)
                    if logger:
                        logger.debug("stuck-button release hwnd=%s button=%s", self.hwnd, button)
            except Exception:
                if logger:
                    logger.exception("Error releasing held button %s on hwnd=%s", button, self.hwnd)

        return released_keys, released_buttons


@dataclass
class _MacroRunHandle:
    macro_id: str
    macro_name: str
    delivery_mode: str
    stop_event: threading.Event
    target_hwnds: set[int] = field(default_factory=set)
    threads: list[threading.Thread] = field(default_factory=list)
    held_states: list[_WindowHeldState] = field(default_factory=list)
    backends: list[object] = field(default_factory=list)
    closed_hwnds: set[int] = field(default_factory=set)
    wait_release_vks: tuple[int, ...] = ()
    had_error: bool = False
    completed_windows: int = 0
    closed_windows: int = 0


_LIVE_ENGINES: "weakref.WeakSet[MacroEngine]" = weakref.WeakSet()


def _atexit_stop_all():
    for eng in list(_LIVE_ENGINES):
        try:
            eng.stop_all(wait_timeout=0.5)
        except Exception:  # interpreter is exiting: stop the other engines anyway
            pass


atexit.register(_atexit_stop_all)


# Idle waits may absorb up to one frame of step overhead (see MacroEngine._step_wait).
_MAX_CATCHUP_SEC = 0.016


class _StepRun:
    """State shared by the step handlers during one pass over a macro's steps in one window."""

    def __init__(self, engine: "MacroEngine", macro: Macro, hwnd: int, backend, held: _WindowHeldState,
                 handle: _MacroRunHandle, jump_map: dict[int, int]):
        self.engine = engine
        self.macro = macro
        self.hwnd = hwnd
        self.backend = backend
        self.held = held
        self.handle = handle
        self.jump_map = jump_map
        self.stop_event = handle.stop_event
        self.speed = macro.speed
        self.coord_mode = macro.coord_mode
        self.log = engine._logger if engine._debug_enabled else None
        self.loop_counters: dict[int, int] = {}
        self.loop_slept: dict[int, bool] = {}
        self.slept_any = False
        # Where the schedule should be now; waits use it to absorb small step overhead.
        self.expected_ts = engine._clock()

    def mark_slept(self) -> None:
        self.slept_any = True
        for k in self.loop_slept:
            self.loop_slept[k] = True

    def sleep(self, seconds: float) -> bool:
        """Pause-aware step sleep that moves the schedule on by `seconds` plus any suspended time.

        Returns True if stopped.
        """
        stopped, susp = self.engine._sleep_for_step(
            self.stop_event, seconds, self.macro, self.hwnd, self.backend, self.held, self.log
        )
        self.expected_ts += seconds + susp
        return stopped

    def hold(self, seconds: float) -> None:
        """Keep held inputs down for `seconds` (skipped when zero or stopping)."""
        if seconds > 0 and not self.stop_event.is_set():
            self.mark_slept()
            self.sleep(seconds)

    def wait_if_maint_paused(self) -> bool:
        """Wait out an Anti-AFK maintenance pause, moving the schedule on by its length. Returns True if stopped."""
        stopped, paused_s = self.engine._wait_if_maint_paused(
            self.stop_event, self.macro, self.hwnd, self.backend, self.held, self.log
        )
        self.expected_ts += paused_s
        return stopped

    def resume_if_focused(self) -> None:
        """Press suspended held inputs again once the target window has focus."""
        if self.held.is_suspended():
            is_foc = getattr(self.backend, "is_focused", None)
            if callable(is_foc) and is_foc(self.hwnd):
                self.held.resume_os(self.log, stop_event=self.stop_event)

    def _skip_was_pause(self) -> bool:
        """True if the foreground backend skipped the last input because of a pause or Launcher focus."""
        reason = getattr(self.backend, "last_skip_reason", "")
        pause_fn = getattr(self.backend, "should_pause_fn", None)
        is_paused_cb = bool(callable(pause_fn) and pause_fn())
        return reason in ("paused", "launcher_focused") or self.engine._maint_pause.is_set() or is_paused_cb

    def dispatch(self, action_fn) -> bool:
        """Run an input step; if FG skipped due to pause or Launcher focus, wait at this step and retry."""
        engine, backend, hwnd, held, stop_event = self.engine, self.backend, self.hwnd, self.held, self.stop_event
        foreground = self.macro.delivery_mode == "foreground"
        while not stop_event.is_set():
            if not backend.is_window(hwnd):
                return False
            if foreground:
                if engine._maint_pause.is_set():
                    if self.wait_if_maint_paused():
                        return False
                    continue
                self.resume_if_focused()
            if action_fn():
                return True
            if not foreground or not self._skip_was_pause():
                return False
            t_wait = engine._clock()
            if engine._maint_pause.is_set():
                stopped, _ = engine._wait_if_maint_paused(stop_event, self.macro, hwnd, backend, held, self.log)
                self.expected_ts += max(0.0, engine._clock() - t_wait)
                if stopped:
                    return False
            else:
                if held.has_any():
                    held.suspend_os(self.log)
                if engine._sleep(stop_event, 0.05):
                    return False
                self.expected_ts += max(0.0, engine._clock() - t_wait)
        return False


class MacroEngine:
    """Runs macros concurrently across target Roblox windows with safe teardown."""

    def __init__(
        self,
        win_utils=None,
        *,
        input_factory: Callable[[str], object] | None = None,
        clock: Callable[[], float] | None = None,
        wait_fn: Callable[[threading.Event, float], bool] | None = None,
        rng: random.Random | None = None,
        min_infinite_loop_ms: int = 10,
        debug_log_path: str | None = None,
        debug_enabled: bool = False,
    ):
        self.win_utils = win_utils
        self._input_factory = input_factory
        self._clock = clock or time.perf_counter
        self._wait_fn = wait_fn or high_res_event_wait
        self._rng = rng or random.Random()
        self.min_infinite_loop_ms = max(1, int(min_infinite_loop_ms))
        self._debug_log_path = debug_log_path
        self._debug_enabled = bool(debug_enabled)
        self._logger = create_macro_debug_logger(debug_log_path, self._debug_enabled)

        self.status_queue: queue.Queue[dict] = queue.Queue()
        self._lock = threading.Lock()
        self._fg_lock = threading.Lock()
        self._maint_pause_lock = threading.Lock()
        self._maint_pause_count = 0
        self._maint_pause = threading.Event()
        self._maint_parked = threading.Event()
        self._runs: dict[str, _MacroRunHandle] = {}
        _LIVE_ENGINES.add(self)

    def configure_debug_log(self, log_path: str | None, enabled: bool) -> None:
        self._debug_log_path = log_path
        self._debug_enabled = bool(enabled)
        self._close_logger()
        self._logger = create_macro_debug_logger(log_path, self._debug_enabled)

    def _close_logger(self) -> None:
        if self._logger is None:
            return
        for h in list(self._logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:  # closing an old handler is best effort
                pass
            self._logger.removeHandler(h)

    def close(self) -> None:
        # Skip restoring focus back to the closing UI thread (avoids 1.5s BringWindowToTop stall during join)
        with self._lock:
            for h in self._runs.values():
                for b in list(h.backends):
                    if hasattr(b, "skip_fg_restore"):
                        b.skip_fg_restore = True
        self.stop_all(wait_timeout=1.5)
        self._close_logger()

    def _mark_window_closed(self, handle: _MacroRunHandle, hwnd: int) -> None:
        """Record a closed target window and emit `window_closed` at most once per hwnd."""
        with self._lock:
            if hwnd in handle.closed_hwnds:
                return
            handle.closed_hwnds.add(hwnd)
            handle.closed_windows += 1
        self._emit("window_closed", handle.macro_id, hwnd=hwnd)

    def _attach_backend(self, handle: _MacroRunHandle, backend) -> None:
        with self._lock:
            handle.backends.append(backend)
        if hasattr(backend, "on_focus_skip") and backend.on_focus_skip is None:
            macro_id = handle.macro_id
            backend.on_focus_skip = lambda hwnd, reason: self._emit(
                "focus_lost", macro_id, hwnd=hwnd, reason=reason
            )
        if hasattr(backend, "should_pause_fn") and backend.should_pause_fn is None:
            backend.should_pause_fn = self._maint_pause.is_set

    def _emit(self, event_type: str, macro_id: str, **payload) -> None:
        ev = {"event": event_type, "macro_id": macro_id, "ts": self._clock()}
        ev.update(payload)
        self.status_queue.put(ev)

    def drain_events(self) -> list[dict]:
        items: list[dict] = []
        while True:
            try:
                items.append(self.status_queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _on_mac(self) -> bool:
        """True only for the macOS window backend (test mocks answer every attribute, so compare to True)."""
        return getattr(self.win_utils, "is_mac", False) is True

    def _run_snapshot(self, macro: Macro) -> Macro:
        """Deep copy for one run. On macOS a Background macro runs in Foreground (the saved one is unchanged)."""
        snap = copy.deepcopy(macro)
        if snap.delivery_mode == "background" and self._on_mac():
            snap.delivery_mode = "foreground"  # macOS cannot send input to a background window
        return snap

    def _make_backend(self, delivery_mode: str):
        if self._input_factory is not None:
            return self._input_factory(delivery_mode)
        log = self._logger if self._debug_enabled else None
        if delivery_mode == "foreground":
            return ForegroundInput(win_utils=self.win_utils, logger=log, clock=self._clock)
        return BackgroundInput(win_utils=self.win_utils, logger=log)

    def resolve_target_hwnds(
        self,
        macro: Macro,
        accounts: list[dict] | None = None,
        explicit_hwnds: list[int] | None = None,
    ) -> list[int]:
        if explicit_hwnds is not None:
            return [int(h) for h in explicit_hwnds if int(h)]
        if self.win_utils is None or not (getattr(self.win_utils, "is_windows", False) or self._on_mac()):
            return []
        windows = self.win_utils._enum_roblox_windows()
        if not windows:
            return []

        scope = macro.target_scope
        if scope == "all":
            return [int(hwnd) for hwnd, _ in windows]

        if scope == "active_roblox" and self._on_mac():
            fg = int(self.win_utils.foreground_window()[0])
            return [fg] if fg in {int(h) for h, _ in windows} else []  # never an unrelated window (L7)
        if scope == "active_roblox":
            fg = int(self.win_utils.user32.GetForegroundWindow() or 0)
            get_anc = getattr(self.win_utils.user32, "GetAncestor", None)
            fg_root = int(get_anc(fg, 2) or fg) if (fg and callable(get_anc)) else fg
            for hwnd, _ in windows:
                h_int = int(hwnd)
                h_root = int(get_anc(h_int, 2) or h_int) if callable(get_anc) else h_int
                if h_int == fg or (fg_root and h_root == fg_root):
                    return [h_int]
            # Do not silently fall back to an unrelated background Roblox window (L7)
            return []

        accs = accounts or []
        visible_pids = {int(pid) for _, pid in windows}
        eligible_accs: list[dict] = []
        if scope == "checked":
            eligible_accs = [acc for acc in accs if acc.get("enabled", True)]
        elif scope == "accounts":
            names = {n.lower() for n in macro.target_accounts}
            for acc in accs:
                uname = str(acc.get("username", "")).strip().lower()
                alias = str(acc.get("alias", "")).strip().lower()
                if (uname and uname in names) or (alias and alias in names):
                    eligible_accs.append(acc)

        wanted_pids: set[int] = set()
        needs_live_lookup: list[dict] = []
        for acc in eligible_accs:
            acc_pids = {int(p) for p in (acc.get("_pids") or [])}
            live_tracked = acc_pids & visible_pids
            if live_tracked:
                wanted_pids.update(live_tracked)
            else:
                needs_live_lookup.append(acc)

        # Fallback: resolve live PIDs when cached _pids are empty/stale (e.g., before Refresh)
        find_fn = getattr(self.win_utils, "find_roblox_pids_for_account", None)
        if needs_live_lookup and callable(find_fn):
            scan_fn = getattr(self.win_utils, "scan_cache", None)
            cm = scan_fn() if callable(scan_fn) else contextlib.nullcontext()
            with cm:
                for acc in needs_live_lookup:
                    try:
                        found = find_fn(
                            tracked_pids=acc.get("_pids") or [],
                            tracker_id=acc.get("_tracker_id") or "",
                            user_id=str(acc.get("user_id") or ""),
                        )
                        for p in found or ():
                            wanted_pids.add(int(p))
                    except Exception:
                        # Skip this account, but leave a trace: its windows will get no input.
                        _log.warning("Could not find the Roblox process of a macro target account", exc_info=True)

        return [int(hwnd) for hwnd, pid in windows if int(pid) in wanted_pids]

    def running_macro_ids(self) -> set[str]:
        with self._lock:
            alive = set()
            for mid, handle in list(self._runs.items()):
                if any(t.is_alive() for t in handle.threads):
                    alive.add(mid)
                else:
                    del self._runs[mid]
            return alive

    def has_running_foreground_macro(self) -> bool:
        with self._lock:
            for handle in self._runs.values():
                if handle.delivery_mode == "foreground" and any(t.is_alive() for t in handle.threads):
                    return True
            return False

    def active_foreground_hwnds(self) -> set[int]:
        """Return target HWNDs currently driven by any live foreground macro."""
        with self._lock:
            hwnds: set[int] = set()
            for handle in self._runs.values():
                if handle.delivery_mode == "foreground" and any(t.is_alive() for t in handle.threads):
                    hwnds.update(handle.target_hwnds - handle.closed_hwnds)
            return hwnds

    @contextlib.contextmanager
    def foreground_maintenance_pause(self):
        """Briefly pause foreground macro dispatch while Anti-AFK services non-target Roblox windows."""
        with self._maint_pause_lock:
            self._maint_pause_count += 1
            first = self._maint_pause_count == 1
            if first:
                self._maint_parked.clear()
                self._maint_pause.set()
        # Handshake: let active FG worker finish any in-flight key_down+add_key and suspend OS keys itself
        if first and self.has_running_foreground_macro():
            self._maint_parked.wait(timeout=0.25)
        # Safety-net sweep (idempotent if FG worker already suspended OS keys before parking)
        with self._lock:
            fg_held = [
                hs
                for h in self._runs.values()
                if h.delivery_mode == "foreground"
                for hs in list(h.held_states)
            ]
        log = self._logger if self._debug_enabled else None
        for hs in fg_held:
            hs.suspend_os(log)
        try:
            yield
        finally:
            with self._maint_pause_lock:
                self._maint_pause_count = max(0, self._maint_pause_count - 1)
                if self._maint_pause_count == 0:
                    self._maint_pause.clear()

    def is_running(self, macro_id: str) -> bool:
        return macro_id in self.running_macro_ids()

    def start_macro(
        self,
        macro: Macro,
        *,
        accounts: list[dict] | None = None,
        explicit_hwnds: list[int] | None = None,
        wait_release_vks: tuple[int, ...] = (),
    ) -> tuple[bool, str]:
        """Start running `macro` across resolved target windows. Returns `(started, message)`."""
        if not macro.steps:
            return False, f"Macro '{macro.name}' has no steps."
        if macro.loop_mode == "count" and macro.loop_count == 0:
            self._emit("finished", macro.id, name=macro.name, windows=0, reason="loop_count_zero")
            return True, f"Macro '{macro.name}' completed (0 loops)."

        hwnds = self.resolve_target_hwnds(macro, accounts=accounts, explicit_hwnds=explicit_hwnds)
        if not hwnds:
            return False, f"No target Roblox windows found for '{macro.name}'."

        # Snapshot macro so concurrent UI edits/recording never mutate an in-flight run
        macro = self._run_snapshot(macro)
        # Pre-validate loop map before spawning threads
        jump_map = build_loop_jump_map(macro.steps)

        with self._lock:
            # Prune finished runs first
            for mid, h in list(self._runs.items()):
                if not any(t.is_alive() for t in h.threads):
                    del self._runs[mid]

            existing = self._runs.get(macro.id)
            if existing and any(t.is_alive() for t in existing.threads):
                return False, f"Macro '{macro.name}' is already running."

            # Refuse a second concurrent Foreground macro instead of blocking silently forever (M2)
            if macro.delivery_mode == "foreground":
                for other in self._runs.values():
                    if other.delivery_mode == "foreground" and any(t.is_alive() for t in other.threads):
                        return (
                            False,
                            f"Foreground macro '{other.macro_name}' is already running. Stop it first.",
                        )

            stop_event = threading.Event()
            handle = _MacroRunHandle(
                macro_id=macro.id,
                macro_name=macro.name,
                delivery_mode=macro.delivery_mode,
                stop_event=stop_event,
                target_hwnds=set(hwnds),
                wait_release_vks=tuple(int(v) for v in (wait_release_vks or ()) if int(v)),
            )

            if macro.delivery_mode == "foreground" and len(hwnds) > 1:
                # Multi-window foreground: round-robin 1 iteration per window per turn so none starves (H4)
                t = threading.Thread(
                    target=self._run_foreground_group,
                    args=(macro, hwnds, jump_map, handle),
                    daemon=True,
                    name=f"MacroFG-{macro.id}",
                )
                handle.threads.append(t)
            else:
                # Single-window FG keeps one continuous session (no focus flicker between loops, N2);
                # BG runs one concurrent worker per window.
                for hwnd in hwnds:
                    t = threading.Thread(
                        target=self._run_window_worker,
                        args=(macro, hwnd, jump_map, handle),
                        daemon=True,
                        name=f"Macro-{macro.id}-{hwnd}",
                    )
                    handle.threads.append(t)

            self._runs[macro.id] = handle
            for t in handle.threads:
                t.start()

        self._emit(
            "started",
            macro.id,
            name=macro.name,
            mode=macro.delivery_mode,
            windows=len(hwnds),
        )
        return True, f"Started '{macro.name}' on {len(hwnds)} window(s) ({macro.delivery_mode})."

    def stop_macro(self, macro_id: str, wait_timeout: float = 0.0) -> bool:
        """Signal a running macro to stop immediately and release held inputs."""
        with self._lock:
            handle = self._runs.get(macro_id)
        if handle is None:
            return False
        handle.stop_event.set()
        for hs in list(handle.held_states):
            hs.release_all(self._logger if self._debug_enabled else None)
        if wait_timeout > 0:
            deadline = self._clock() + wait_timeout
            for t in list(handle.threads):
                rem = max(0.0, deadline - self._clock())
                t.join(timeout=rem)
        self._emit("stopped", macro_id, name=handle.macro_name)
        return True

    def stop_all(self, wait_timeout: float = 0.0) -> int:
        """Emergency Stop: immediately halt all running macros and release all held keys/buttons.

        Safe to call directly from the GlobalHotkeyManager listener thread.
        """
        with self._lock:
            handles = list(self._runs.values())
        if not handles:
            return 0
        for h in handles:
            h.stop_event.set()
        for h in handles:
            for hs in list(h.held_states):
                hs.release_all(self._logger if self._debug_enabled else None)
        if wait_timeout > 0:
            deadline = self._clock() + wait_timeout
            for h in handles:
                for t in list(h.threads):
                    rem = max(0.0, deadline - self._clock())
                    t.join(timeout=rem)
        self._emit("emergency_stop", "*", count=len(handles))
        return len(handles)

    def wait_for_macro(self, macro_id: str, timeout: float = 5.0) -> bool:
        """Join all threads for `macro_id` (primarily useful for tests & clean shutdown)."""
        with self._lock:
            handle = self._runs.get(macro_id)
        if handle is None:
            return True
        deadline = self._clock() + timeout
        for t in list(handle.threads):
            rem = max(0.0, deadline - self._clock())
            t.join(timeout=rem)
        return not any(t.is_alive() for t in handle.threads)

    def _sleep(self, stop_event: threading.Event, seconds: float) -> bool:
        """Sleep up to `seconds`, waking immediately if `stop_event` is set. Returns True if stopped."""
        if seconds <= 0:
            return stop_event.is_set()
        return bool(self._wait_fn(stop_event, seconds))

    def _wait_for_keys_released(
        self,
        stop_event: threading.Event,
        vks: tuple[int, ...],
        timeout_s: float = 0.4,
    ) -> bool:
        """Wait briefly for hotkey modifier/trigger keys to be released so they don't bleed into step 1.

        Returns True if `stop_event` was signaled while waiting.
        """
        if not vks or stop_event.is_set():
            return stop_event.is_set()
        if self.win_utils is None or not getattr(self.win_utils, "is_windows", False):
            return stop_event.is_set()
        u32 = getattr(self.win_utils, "user32", None)
        get_async = getattr(u32, "GetAsyncKeyState", None) if u32 is not None else None
        if not callable(get_async):
            return stop_event.is_set()
        deadline = self._clock() + max(0.0, float(timeout_s))
        while not stop_event.is_set():
            try:
                still_down = any((int(get_async(vk)) & 0x8000) != 0 for vk in vks)
            except Exception:
                return stop_event.is_set()
            if not still_down:
                return False
            rem = deadline - self._clock()
            if rem <= 0:
                return False
            if self._sleep(stop_event, min(0.015, rem)):
                return True
        return True

    def _wait_if_maint_paused(
        self,
        stop_event: threading.Event,
        macro: Macro,
        hwnd: int,
        backend,
        held: _WindowHeldState,
        log: logging.Logger | None,
    ) -> tuple[bool, float]:
        """Pause FG dispatch briefly during Anti-AFK maintenance; returns `(stopped, paused_sec)`."""
        if macro.delivery_mode != "foreground" or not self._maint_pause.is_set():
            return stop_event.is_set(), 0.0
        t0 = self._clock()
        held.suspend_os(log)
        self._maint_parked.set()
        while self._maint_pause.is_set() and not stop_event.is_set():
            if self._sleep(stop_event, 0.05):
                return True, max(0.0, self._clock() - t0)
        if not stop_event.is_set() and held.is_suspended():
            is_foc = getattr(backend, "is_focused", None)
            if callable(is_foc):
                if not is_foc(hwnd):
                    ensure_fn = getattr(backend, "ensure_focus", None)
                    if callable(ensure_fn):
                        ensure_fn(hwnd, clock=self._clock)
                if is_foc(hwnd):
                    held.resume_os(log, stop_event=stop_event)
            else:
                held.resume_os(log, stop_event=stop_event)
        return stop_event.is_set(), max(0.0, self._clock() - t0)

    def _sleep_for_step(
        self,
        stop_event: threading.Event,
        seconds: float,
        macro: Macro,
        hwnd: int,
        backend,
        held: _WindowHeldState,
        log: logging.Logger | None,
    ) -> tuple[bool, float]:
        """Step wait with pause-aware hold deadline, focus monitoring, and OS hold suspend/resume.

        Returns `(stopped, suspended_sec)` where `suspended_sec` is time excluded from the hold
        countdown while logically held inputs were suspended in OS (Anti-AFK pause or focus loss).
        """
        if seconds <= 0:
            return stop_event.is_set(), 0.0
        if macro.delivery_mode != "foreground":
            return self._sleep(stop_event, seconds), 0.0

        is_foc = getattr(backend, "is_focused", None)
        ensure_fn = getattr(backend, "ensure_focus", None)
        rem_work = float(seconds)
        total_suspended = 0.0
        using_real_wait = self._wait_fn is high_res_event_wait

        while not stop_event.is_set() and rem_work > 0:
            if not backend.is_window(hwnd):
                break

            if self._maint_pause.is_set():
                had_held = held.has_any()
                stopped, paused_sec = self._wait_if_maint_paused(
                    stop_event, macro, hwnd, backend, held, log
                )
                if had_held:
                    total_suspended += paused_sec
                else:
                    rem_work -= paused_sec
                if stopped:
                    return True, total_suspended
                if rem_work <= 0:
                    break

            if held.has_any():
                focused = bool(is_foc(hwnd)) if callable(is_foc) else True
                if not focused:
                    t_susp = self._clock()
                    held.suspend_os(log)
                    if callable(ensure_fn) and ensure_fn(hwnd, clock=self._clock):
                        focused = True
                    total_suspended += max(0.0, self._clock() - t_susp)
                if focused and held.is_suspended():
                    t_res = self._clock()
                    resumed = held.resume_os(log, stop_event=stop_event)
                    total_suspended += max(0.0, self._clock() - t_res)
                    # Guard against permanent SendInput failure (e.g. UIPI) while focused
                    if not resumed and not self._maint_pause.is_set() and held.is_suspended():
                        chunk = min(rem_work, 0.08)
                        t0 = self._clock()
                        if self._sleep(stop_event, chunk):
                            return True, total_suspended
                        actual = max(0.0, self._clock() - t0)
                        rem_work -= actual if using_real_wait else max(actual, chunk)
                        continue
                if held.is_suspended():
                    t_poll = self._clock()
                    if self._sleep(stop_event, 0.05):
                        total_suspended += max(0.0, self._clock() - t_poll)
                        return True, total_suspended
                    total_suspended += max(0.0, self._clock() - t_poll)
                    continue

            chunk = 0.08 if held.has_any() else 0.15
            slice_s = min(rem_work, chunk)
            t0 = self._clock()
            if self._sleep(stop_event, slice_s):
                return True, total_suspended
            actual = max(0.0, self._clock() - t0)
            rem_work -= actual if using_real_wait else max(actual, slice_s)
        return stop_event.is_set(), total_suspended

    def _compute_wait_sec(self, base_ms: int, jitter_ms: int, speed: float) -> float:
        ms = int(base_ms)
        if jitter_ms > 0:
            ms += self._rng.randint(-int(jitter_ms), int(jitter_ms))
        ms = max(0, ms)
        return (ms / 1000.0) / max(0.5, float(speed))

    def _run_foreground_group(
        self,
        macro: Macro,
        hwnds: list[int],
        jump_map: dict[int, int],
        handle: _MacroRunHandle,
    ) -> None:
        """Round-robin foreground execution: one iteration per window per turn (H4)."""
        backend = self._make_backend("foreground")
        self._attach_backend(handle, backend)
        log = self._logger if self._debug_enabled else None
        alive_hwnds = list(hwnds)
        held_map: dict[int, _WindowHeldState] = {}
        for h in alive_hwnds:
            hs = _WindowHeldState(backend=backend, hwnd=h)
            held_map[h] = hs
            handle.held_states.append(hs)

        if macro.loop_mode == "once":
            max_loops: int | None = 1
        elif macro.loop_mode == "count":
            max_loops = macro.loop_count
        else:
            max_loops = None

        batch_fn = getattr(backend, "batch_session", None)
        outer_ctx = batch_fn() if callable(batch_fn) else contextlib.nullcontext()
        try:
            if self._wait_for_keys_released(handle.stop_event, handle.wait_release_vks):
                return
            with outer_ctx:
                loop_idx = 0
                first_focus = True
                while not handle.stop_event.is_set() and alive_hwnds:
                    if max_loops is not None and loop_idx >= max_loops:
                        break
                    loop_idx += 1
                    slept_in_round = False
                    still_alive: list[int] = []

                    with self._fg_lock:
                        for hwnd in alive_hwnds:
                            if handle.stop_event.is_set():
                                break
                            if not backend.is_window(hwnd):
                                self._mark_window_closed(handle, hwnd)
                                continue

                            # After initial launch focus, never steal focus back from Launcher between windows
                            if not first_focus:
                                is_own_fg = getattr(backend, "is_own_process_foreground", None)
                                while (
                                    not handle.stop_event.is_set()
                                    and backend.is_window(hwnd)
                                    and (self._maint_pause.is_set() or (callable(is_own_fg) and is_own_fg()))
                                ):
                                    if self._maint_pause.is_set():
                                        self._maint_parked.set()
                                    else:
                                        notify_fn = getattr(backend, "_notify_focus_skip", None)
                                        if callable(notify_fn):
                                            notify_fn(hwnd, "launcher_focused", self._clock())
                                    if self._sleep(handle.stop_event, 0.05):
                                        break
                                if handle.stop_event.is_set():
                                    break
                                if not backend.is_window(hwnd):
                                    self._mark_window_closed(handle, hwnd)
                                    continue
                            first_focus = False

                            held = held_map[hwnd]
                            self._emit("progress", macro.id, hwnd=hwnd, loop=loop_idx, step=0)
                            try:
                                with backend.session(hwnd):
                                    try:
                                        slept = self._run_steps_once(
                                            macro, hwnd, backend, held, jump_map, handle, loop_idx
                                        )
                                        slept_in_round = slept_in_round or slept
                                    finally:
                                        # Release stuck keys/buttons WHILE target window is still focused
                                        held.release_all(log)
                            except Exception as exc:
                                handle.had_error = True
                                if log:
                                    log.exception("Macro '%s' failed on hwnd=%s", macro.name, hwnd)
                                self._emit("error", macro.id, hwnd=hwnd, error=str(exc))
                                return
                            finally:
                                held.release_all(log)

                            if backend.is_window(hwnd):
                                still_alive.append(hwnd)
                            else:
                                self._mark_window_closed(handle, hwnd)

                    alive_hwnds = still_alive
                    if handle.stop_event.is_set() or not alive_hwnds:
                        break

                    has_next = max_loops is None or loop_idx < max_loops
                    if has_next:
                        delay_s = self._compute_wait_sec(macro.loop_delay_ms, macro.loop_jitter_ms, macro.speed)
                        if max_loops is None and not slept_in_round and delay_s <= 0:
                            delay_s = self.min_infinite_loop_ms / 1000.0
                        if delay_s > 0:
                            self._sleep(handle.stop_event, delay_s)
                if alive_hwnds and not handle.stop_event.is_set():
                    handle.completed_windows += len(alive_hwnds)
        finally:
            for hs in held_map.values():
                hs.release_all(log)
            self._finalize_thread(handle)

    def _run_window_worker(
        self,
        macro: Macro,
        hwnd: int,
        jump_map: dict[int, int],
        handle: _MacroRunHandle,
    ) -> None:
        try:
            if macro.delivery_mode == "foreground":
                with self._fg_lock:
                    self._execute_for_hwnd(macro, hwnd, jump_map, handle)
            else:
                self._execute_for_hwnd(macro, hwnd, jump_map, handle)
        finally:
            self._finalize_thread(handle)

    def _finalize_thread(self, handle: _MacroRunHandle) -> None:
        cur = threading.current_thread()
        with self._lock:
            others_alive = any(t.is_alive() and t is not cur for t in handle.threads)
            if not others_alive and self._runs.get(handle.macro_id) is handle:
                del self._runs[handle.macro_id]
        if not others_alive:
            if handle.had_error:
                reason = "error"
            elif handle.stop_event.is_set():
                reason = "stopped"
            elif handle.closed_windows > 0 and handle.completed_windows == 0:
                reason = "window_closed"
            else:
                reason = "completed"
            self._emit("finished", handle.macro_id, name=handle.macro_name, reason=reason)

    def _execute_for_hwnd(
        self,
        macro: Macro,
        hwnd: int,
        jump_map: dict[int, int],
        handle: _MacroRunHandle,
    ) -> None:
        backend = self._make_backend(macro.delivery_mode)
        self._attach_backend(handle, backend)
        held = _WindowHeldState(backend=backend, hwnd=hwnd)
        handle.held_states.append(held)
        log = self._logger if self._debug_enabled else None

        if not backend.is_window(hwnd):
            self._mark_window_closed(handle, hwnd)
            return

        if macro.delivery_mode == "background" and backend.is_minimized(hwnd):
            self._emit("warning", macro.id, hwnd=hwnd, message="Window is minimized; background input may be ignored.")
            if log:
                log.debug("macro=%s hwnd=%s warning=minimized_in_bg_mode", macro.id, hwnd)

        max_loops: int | None
        if macro.loop_mode == "once":
            max_loops = 1
        elif macro.loop_mode == "count":
            max_loops = macro.loop_count
        else:
            max_loops = None  # infinite

        try:
            if self._wait_for_keys_released(handle.stop_event, handle.wait_release_vks):
                return
            with backend.session(hwnd):
                try:
                    loop_idx = 0
                    while not handle.stop_event.is_set():
                        if max_loops is not None and loop_idx >= max_loops:
                            break
                        if not backend.is_window(hwnd):
                            self._mark_window_closed(handle, hwnd)
                            break

                        loop_idx += 1
                        if (
                            macro.delivery_mode == "foreground"
                            and loop_idx > 1
                            and not handle.stop_event.is_set()
                        ):
                            ensure_fn = getattr(backend, "ensure_focus", None)
                            if callable(ensure_fn):
                                ensure_fn(hwnd, clock=self._clock)
                        self._emit("progress", macro.id, hwnd=hwnd, loop=loop_idx, step=0)
                        try:
                            slept_in_iter = self._run_steps_once(
                                macro, hwnd, backend, held, jump_map, handle, loop_idx
                            )
                        finally:
                            # Release any unclosed keys/buttons at the end of each iteration while focused
                            held.release_all(log)

                        if handle.stop_event.is_set():
                            break
                        if not backend.is_window(hwnd):
                            self._mark_window_closed(handle, hwnd)
                            break

                        has_next = max_loops is None or loop_idx < max_loops
                        if has_next:
                            delay_s = self._compute_wait_sec(macro.loop_delay_ms, macro.loop_jitter_ms, macro.speed)
                            if max_loops is None and not slept_in_iter and delay_s <= 0:
                                # Guard against 0-delay infinite loops spinning CPU or flooding queues
                                delay_s = self.min_infinite_loop_ms / 1000.0
                            if delay_s > 0:
                                self._sleep(handle.stop_event, delay_s)
                    if not handle.stop_event.is_set() and backend.is_window(hwnd):
                        with self._lock:
                            handle.completed_windows += 1
                finally:
                    # Release before session() restores focus/cursor
                    held.release_all(log)
        except Exception as exc:
            handle.had_error = True
            if log:
                log.exception("Macro '%s' failed on hwnd=%s", macro.name, hwnd)
            self._emit("error", macro.id, hwnd=hwnd, error=str(exc))
        finally:
            held.release_all(log)

    def _run_steps_once(
        self,
        macro: Macro,
        hwnd: int,
        backend,
        held: _WindowHeldState,
        jump_map: dict[int, int],
        handle: _MacroRunHandle,
        loop_idx: int,
    ) -> bool:
        """Execute `macro.steps` once; returns True if any non-zero sleep occurred."""
        run = _StepRun(self, macro, hwnd, backend, held, handle, jump_map)
        handlers = self._step_handlers()
        steps = macro.steps
        pc = 0
        while pc < len(steps) and not run.stop_event.is_set():
            if not backend.is_window(hwnd):
                self._mark_window_closed(handle, hwnd)
                return run.slept_any

            if macro.delivery_mode == "foreground":
                if self._maint_pause.is_set() and run.wait_if_maint_paused():
                    return run.slept_any
                run.resume_if_focused()

            step = steps[pc]
            if run.log:
                run.log.debug(
                    "macro=%s hwnd=%s loop=%s step=%s type=%s params=%s", macro.id, hwnd, loop_idx, pc, step.type, step.params
                )
            handler = handlers.get(step.type)
            pc = handler(run, pc, step) if handler is not None else pc + 1
        return run.slept_any

    def _step_handlers(self) -> dict:
        """Step type -> handler(run, pc, step) returning the next step index."""
        mouse = self._step_mouse
        return {
            "loop_start": self._step_loop_start,
            "loop_end": self._step_loop_end,
            "wait": self._step_wait,
            "key_down": self._step_key_down,
            "key_up": self._step_key_up,
            "key_tap": self._step_key_tap,
            "key_combo": self._step_key_combo,
            "type_text": self._step_type_text,
            "mouse_move": mouse,
            "mouse_down": mouse,
            "mouse_up": mouse,
            "mouse_click": mouse,
            "mouse_wheel": mouse,
        }

    def _step_loop_start(self, run: _StepRun, pc: int, step) -> int:
        count = int(step.params["count"])
        if count == 0:
            return run.jump_map[pc] + 1
        run.loop_counters[pc] = count
        run.loop_slept[pc] = False
        return pc + 1

    def _step_loop_end(self, run: _StepRun, pc: int, step) -> int:
        start_pc = run.jump_map[pc]
        rem = run.loop_counters.get(start_pc, 1) - 1
        if rem <= 0:
            run.loop_counters.pop(start_pc, None)
            run.loop_slept.pop(start_pc, None)
            return pc + 1
        # Guard zero-delay inner loops from spinning CPU / flooding queues (L4)
        if not run.loop_slept.get(start_pc, False):
            run.slept_any = True
            self._sleep(run.stop_event, self.min_infinite_loop_ms / 1000.0)
            run.expected_ts = self._clock()
        run.loop_counters[start_pc] = rem
        run.loop_slept[start_pc] = False
        return start_pc + 1

    def _step_wait(self, run: _StepRun, pc: int, step) -> int:
        p = step.params
        wait_s = self._compute_wait_sec(p["ms"], p["jitter_ms"], run.speed)
        if wait_s <= 0:
            return pc + 1
        run.mark_slept()
        if run.held.has_any():
            # Hold wait: preserve full requested duration (pause-aware, no catch-up trim)
            run.sleep(wait_s)
            return pc + 1
        # Idle wait: absorb normal step overhead (glide/SendInput) up to 1 frame (16ms),
        # never shrinking below 50% of requested wait and dropping excess debt after stalls.
        adj_wait = wait_s
        if run.macro.delivery_mode == "foreground":
            debt = max(0.0, self._clock() - run.expected_ts)
            if debt >= 0.0005:
                catchup = min(debt, _MAX_CATCHUP_SEC, wait_s * 0.5)
                adj_wait = max(0.0, wait_s - catchup)
        if adj_wait > 0:
            self._sleep_for_step(run.stop_event, adj_wait, run.macro, run.hwnd, run.backend, run.held, run.log)
        run.expected_ts = self._clock()
        return pc + 1

    def _step_key_down(self, run: _StepRun, pc: int, step) -> int:
        vk = vk_from_name(step.params["key"])
        if run.dispatch(lambda: run.backend.key_down(run.hwnd, vk)):
            run.held.add_key(vk)
        return pc + 1

    def _step_key_up(self, run: _StepRun, pc: int, step) -> int:
        vk = vk_from_name(step.params["key"])
        if not run.held.release_key(vk, run.log):
            run.backend.key_up(run.hwnd, vk)
        return pc + 1

    def _step_key_tap(self, run: _StepRun, pc: int, step) -> int:
        vk = vk_from_name(step.params["key"])
        if run.dispatch(lambda: run.backend.key_down(run.hwnd, vk)):
            run.held.add_key(vk)
        try:
            run.hold(self._compute_wait_sec(step.params["hold_ms"], 0, run.speed))
        finally:
            run.held.release_key(vk, run.log)
        return pc + 1

    def _step_key_combo(self, run: _StepRun, pc: int, step) -> int:
        # Deduplicate VKs while preserving order so duplicate keys are pressed/released once
        vks: list[int] = []
        for k in step.params["keys"]:
            vk = vk_from_name(k)
            if vk not in vks:
                vks.append(vk)
        pressed: list[int] = []
        try:
            for vk in vks:
                if run.stop_event.is_set() or not run.backend.is_window(run.hwnd):
                    break
                if run.dispatch(lambda k=vk: run.backend.key_down(run.hwnd, k)):
                    run.held.add_key(vk)
                    pressed.append(vk)
            run.hold(self._compute_wait_sec(step.params["hold_ms"], 0, run.speed))
        finally:
            for vk in reversed(pressed):
                run.held.release_key(vk, run.log)
        return pc + 1

    def _step_type_text(self, run: _StepRun, pc: int, step) -> int:
        p = step.params
        interval_ms = max(0, int(round(p["interval_ms"] / max(0.5, run.speed))))
        if interval_ms > 0 and len(p["text"]) > 1:
            run.mark_slept()
        if run.macro.delivery_mode == "foreground":
            self._type_text_foreground(run, p["text"], interval_ms)
        else:
            run.backend.type_text(
                run.hwnd,
                p["text"],
                interval_ms=interval_ms,
                wait_fn=lambda sec: self._sleep(run.stop_event, sec),
            )
        return pc + 1

    def _type_text_foreground(self, run: _StepRun, text: str, interval_ms: int) -> None:
        """Send `text` one UTF-16 unit (or surrogate pair) at a time, pause-aware, `interval_ms` apart."""
        backend, hwnd = run.backend, run.hwnd
        units = utf16_code_units(text)
        delay_s = max(0.0, float(interval_ms) / 1000.0)
        pair_fn = getattr(backend, "send_surrogate_pair", None)
        idx = 0
        while idx < len(units) and not run.stop_event.is_set():
            unit = units[idx]
            if 0xD800 <= unit <= 0xDBFF and idx + 1 < len(units) and 0xDC00 <= units[idx + 1] <= 0xDFFF:
                hi, lo = unit, units[idx + 1]
                if callable(pair_fn):
                    sent = run.dispatch(lambda h_=hi, l_=lo: pair_fn(hwnd, h_, l_))
                else:
                    sent = run.dispatch(lambda h_=hi: backend.send_char(hwnd, h_)) and run.dispatch(
                        lambda l_=lo: backend.send_char(hwnd, l_)
                    )
                idx += 2
            else:
                sent = run.dispatch(lambda u=unit: backend.send_char(hwnd, u))
                idx += 1
            if not sent:
                break
            if delay_s > 0 and idx < len(units) and run.sleep(delay_s):
                break

    def _step_mouse(self, run: _StepRun, pc: int, step) -> int:
        t, p = step.type, step.params
        backend, hwnd, held = run.backend, run.hwnd, run.held
        pt = backend.resolve_point(hwnd, x=p["x"], y=p["y"], rx=p["rx"], ry=p["ry"], coord_mode=run.coord_mode)
        if pt is None:
            if run.log:
                run.log.debug("macro=%s hwnd=%s skip=%s reason=zero_client_rect", run.macro.id, hwnd, t)
            return pc + 1
        cx, cy = pt
        if t == "mouse_move":
            run.dispatch(lambda: backend.mouse_move(hwnd, cx, cy))
        elif t == "mouse_down":
            if self._press_button(run, p["button"], cx, cy, first_click=True):
                held.add_button(p["button"], cx, cy)
        elif t == "mouse_up":
            if not held.release_button(p["button"], cx, cy, run.log):
                backend.mouse_up(hwnd, p["button"], cx, cy)
        elif t == "mouse_wheel":
            delta = p["delta"]
            run.dispatch(lambda: backend.mouse_wheel(hwnd, delta, cx, cy))
        elif t == "mouse_click":
            self._mouse_click(run, p, cx, cy)
        return pc + 1

    def _press_button(self, run: _StepRun, btn: str, cx: int, cy: int, first_click: bool) -> bool:
        backend, hwnd, held = run.backend, run.hwnd, run.held
        if isinstance(backend, ForegroundInput):
            # Glide on the first press so Roblox registers hover; skip it if another button is already
            # held (avoids a 6px hover-glide jerk during e.g. an RMB drag).
            return run.dispatch(
                lambda: backend.mouse_down(
                    hwnd, btn, cx, cy, glide=(first_click and not held.has_buttons()), stop_event=run.stop_event
                )
            )
        return run.dispatch(lambda: backend.mouse_down(hwnd, btn, cx, cy))

    def _mouse_click(self, run: _StepRun, p: dict, cx: int, cy: int) -> None:
        btn = p["button"]
        clicks = int(p["clicks"])
        hold_s = self._compute_wait_sec(p["hold_ms"], 0, run.speed)
        for c_idx in range(clicks):
            if run.stop_event.is_set() or not run.backend.is_window(run.hwnd):
                break
            if self._press_button(run, btn, cx, cy, first_click=(c_idx == 0)):
                run.held.add_button(btn, cx, cy)
            try:
                run.hold(hold_s)
            finally:
                run.held.release_button(btn, cx, cy, run.log)
            if c_idx + 1 < clicks and not run.stop_event.is_set():
                gap_s = self._compute_wait_sec(35, 0, run.speed)
                if gap_s > 0:
                    run.mark_slept()
                    run.sleep(gap_s)
