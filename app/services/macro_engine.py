"""Multi-window macro execution engine with Stuck-Key Guard, debug logging, and queue events.

Thread-safety rules:
- Never touches Tkinter widgets from worker threads; emits status dicts into `status_queue`.
- `stop_all()` can be called directly from the global hotkey thread without waiting on Tk.
- Holds a per-window registry of pressed keys/mouse buttons and releases all of them on
  normal exit, Stop, Emergency Stop, exception, or interpreter exit (`atexit`).
"""

from __future__ import annotations

import atexit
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
    MacroStep,
    build_loop_jump_map,
    vk_from_name,
)
from app.system.bg_input import BackgroundInput, ForegroundInput


MACRO_DEBUG_LOGGER_NAME = "rml.macro_debug"


def create_macro_debug_logger(log_path: str | None, enabled: bool) -> logging.Logger:
    """Configure a single reused file logger for `<data_dir>/macro_debug.log` (L6)."""
    log = logging.getLogger(MACRO_DEBUG_LOGGER_NAME)
    log.setLevel(logging.DEBUG if enabled else logging.CRITICAL + 10)
    log.propagate = False
    for h in list(log.handlers):
        try:
            h.flush()
            h.close()
        except Exception:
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
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add_key(self, vk: int) -> None:
        with self.lock:
            self.keys.add(vk)

    def remove_key(self, vk: int) -> None:
        with self.lock:
            self.keys.discard(vk)

    def add_button(self, button: str, x: int, y: int) -> None:
        with self.lock:
            self.buttons[button] = (x, y)

    def release_key(self, vk: int, logger: logging.Logger | None = None) -> bool:
        """Atomically remove `vk` from held set and send key_up at most once."""
        with self.lock:
            if vk not in self.keys:
                return False
            self.keys.discard(vk)
        if self.backend.is_window(self.hwnd):
            self.backend.key_up(self.hwnd, vk)
            if logger:
                logger.debug("key release hwnd=%s vk=0x%X", self.hwnd, vk)
            return True
        return False

    def release_button(
        self,
        button: str,
        x: int | None = None,
        y: int | None = None,
        logger: logging.Logger | None = None,
    ) -> bool:
        """Atomically remove `button` from held map and send mouse_up at most once."""
        with self.lock:
            pos = self.buttons.pop(button, None)
        if pos is None:
            return False
        rx, ry = (pos[0], pos[1]) if (x is None or y is None) else (x, y)
        if self.backend.is_window(self.hwnd):
            self.backend.mouse_up(self.hwnd, button, rx, ry)
            if logger:
                logger.debug("button release hwnd=%s button=%s", self.hwnd, button)
            return True
        return False

    def release_all(self, logger: logging.Logger | None = None) -> tuple[list[int], list[str]]:
        with self.lock:
            keys_to_release = sorted(self.keys)
            buttons_to_release = list(self.buttons.items())
            self.keys.clear()
            self.buttons.clear()

        released_keys: list[int] = []
        released_buttons: list[str] = []
        for vk in keys_to_release:
            try:
                if self.backend.is_window(self.hwnd):
                    self.backend.key_up(self.hwnd, vk)
                    released_keys.append(vk)
                    if logger:
                        logger.debug("stuck-key release hwnd=%s vk=0x%X", self.hwnd, vk)
            except Exception:
                if logger:
                    logger.exception("Error releasing held key vk=0x%X on hwnd=%s", vk, self.hwnd)

        for button, (x, y) in buttons_to_release:
            try:
                if self.backend.is_window(self.hwnd):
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
    threads: list[threading.Thread] = field(default_factory=list)
    held_states: list[_WindowHeldState] = field(default_factory=list)


_LIVE_ENGINES: "weakref.WeakSet[MacroEngine]" = weakref.WeakSet()


def _atexit_stop_all():
    for eng in list(_LIVE_ENGINES):
        try:
            eng.stop_all(wait_timeout=0.5)
        except Exception:
            pass


atexit.register(_atexit_stop_all)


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
        self._clock = clock or time.monotonic
        self._wait_fn = wait_fn or (lambda ev, sec: ev.wait(timeout=sec))
        self._rng = rng or random.Random()
        self.min_infinite_loop_ms = max(1, int(min_infinite_loop_ms))
        self._debug_log_path = debug_log_path
        self._debug_enabled = bool(debug_enabled)
        self._logger = create_macro_debug_logger(debug_log_path, self._debug_enabled)

        self.status_queue: queue.Queue[dict] = queue.Queue()
        self._lock = threading.Lock()
        self._fg_lock = threading.Lock()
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
            except Exception:
                pass
            self._logger.removeHandler(h)

    def close(self) -> None:
        self.stop_all(wait_timeout=1.5)
        self._close_logger()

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

    def _make_backend(self, delivery_mode: str):
        if self._input_factory is not None:
            return self._input_factory(delivery_mode)
        log = self._logger if self._debug_enabled else None
        if delivery_mode == "foreground":
            return ForegroundInput(win_utils=self.win_utils, logger=log)
        return BackgroundInput(win_utils=self.win_utils, logger=log)

    def resolve_target_hwnds(
        self,
        macro: Macro,
        accounts: list[dict] | None = None,
        explicit_hwnds: list[int] | None = None,
    ) -> list[int]:
        if explicit_hwnds is not None:
            return [int(h) for h in explicit_hwnds if int(h)]
        if self.win_utils is None or not getattr(self.win_utils, "is_windows", False):
            return []
        windows = self.win_utils._enum_roblox_windows()
        if not windows:
            return []

        scope = macro.target_scope
        if scope == "all":
            return [int(hwnd) for hwnd, _ in windows]

        if scope == "active_roblox":
            fg = int(self.win_utils.user32.GetForegroundWindow() or 0)
            for hwnd, _ in windows:
                if int(hwnd) == fg:
                    return [int(hwnd)]
            # Do not silently fall back to an unrelated background Roblox window (L7)
            return []

        accs = accounts or []
        wanted_pids: set[int] = set()
        if scope == "checked":
            for acc in accs:
                if acc.get("enabled", True):
                    for p in acc.get("_pids", []) or []:
                        wanted_pids.add(int(p))
        elif scope == "accounts":
            names = {n.lower() for n in macro.target_accounts}
            for acc in accs:
                uname = str(acc.get("username", "")).strip().lower()
                alias = str(acc.get("alias", "")).strip().lower()
                if (uname and uname in names) or (alias and alias in names):
                    for p in acc.get("_pids", []) or []:
                        wanted_pids.add(int(p))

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

    def is_running(self, macro_id: str) -> bool:
        return macro_id in self.running_macro_ids()

    def start_macro(
        self,
        macro: Macro,
        *,
        accounts: list[dict] | None = None,
        explicit_hwnds: list[int] | None = None,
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

        try:
            loop_idx = 0
            while not handle.stop_event.is_set() and alive_hwnds:
                if max_loops is not None and loop_idx >= max_loops:
                    break
                loop_idx += 1
                slept_in_round = False
                still_alive: list[int] = []

                for hwnd in alive_hwnds:
                    if handle.stop_event.is_set():
                        break
                    if not backend.is_window(hwnd):
                        self._emit("window_closed", macro.id, hwnd=hwnd)
                        continue

                    held = held_map[hwnd]
                    self._emit("progress", macro.id, hwnd=hwnd, loop=loop_idx, step=0)
                    try:
                        with self._fg_lock:
                            with backend.session(hwnd):
                                slept = self._run_steps_once(
                                    macro, hwnd, backend, held, jump_map, handle.stop_event, loop_idx
                                )
                                slept_in_round = slept_in_round or slept
                    except Exception as exc:
                        if log:
                            log.exception("Macro '%s' failed on hwnd=%s", macro.name, hwnd)
                        self._emit("error", macro.id, hwnd=hwnd, error=str(exc))
                        return
                    finally:
                        held.release_all(log)

                    if backend.is_window(hwnd):
                        still_alive.append(hwnd)
                    else:
                        self._emit("window_closed", macro.id, hwnd=hwnd)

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
            self._emit("finished", handle.macro_id, name=handle.macro_name)

    def _execute_for_hwnd(
        self,
        macro: Macro,
        hwnd: int,
        jump_map: dict[int, int],
        handle: _MacroRunHandle,
    ) -> None:
        backend = self._make_backend(macro.delivery_mode)
        held = _WindowHeldState(backend=backend, hwnd=hwnd)
        handle.held_states.append(held)
        log = self._logger if self._debug_enabled else None

        if not backend.is_window(hwnd):
            self._emit("window_closed", macro.id, hwnd=hwnd)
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
            with backend.session(hwnd):
                loop_idx = 0
                while not handle.stop_event.is_set():
                    if max_loops is not None and loop_idx >= max_loops:
                        break
                    if not backend.is_window(hwnd):
                        self._emit("window_closed", macro.id, hwnd=hwnd)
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
                    slept_in_iter = self._run_steps_once(macro, hwnd, backend, held, jump_map, handle.stop_event, loop_idx)

                    if handle.stop_event.is_set() or not backend.is_window(hwnd):
                        break

                    has_next = max_loops is None or loop_idx < max_loops
                    if has_next:
                        delay_s = self._compute_wait_sec(macro.loop_delay_ms, macro.loop_jitter_ms, macro.speed)
                        if max_loops is None and not slept_in_iter and delay_s <= 0:
                            # Guard against 0-delay infinite loops spinning CPU or flooding queues
                            delay_s = self.min_infinite_loop_ms / 1000.0
                        if delay_s > 0:
                            self._sleep(handle.stop_event, delay_s)
        except Exception as exc:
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
        stop_event: threading.Event,
        loop_idx: int,
    ) -> bool:
        """Execute `macro.steps` once; returns True if any non-zero sleep occurred."""
        steps = macro.steps
        speed = macro.speed
        coord_mode = macro.coord_mode
        log = self._logger if self._debug_enabled else None
        loop_counters: dict[int, int] = {}
        loop_slept: dict[int, bool] = {}
        slept_any = False

        def _mark_slept() -> None:
            nonlocal slept_any
            slept_any = True
            for k in loop_slept:
                loop_slept[k] = True

        pc = 0
        while pc < len(steps) and not stop_event.is_set():
            if not backend.is_window(hwnd):
                self._emit("window_closed", macro.id, hwnd=hwnd)
                return slept_any

            step = steps[pc]
            t = step.type
            p = step.params
            if log:
                log.debug("macro=%s hwnd=%s loop=%s step=%s type=%s params=%s", macro.id, hwnd, loop_idx, pc, t, p)

            if t == "loop_start":
                count = int(p["count"])
                if count == 0:
                    pc = jump_map[pc] + 1
                    continue
                loop_counters[pc] = count
                loop_slept[pc] = False
                pc += 1
                continue

            if t == "loop_end":
                start_pc = jump_map[pc]
                rem = loop_counters.get(start_pc, 1) - 1
                if rem > 0:
                    # Guard zero-delay inner loops from spinning CPU / flooding queues (L4)
                    if not loop_slept.get(start_pc, False):
                        slept_any = True
                        self._sleep(stop_event, self.min_infinite_loop_ms / 1000.0)
                    loop_counters[start_pc] = rem
                    loop_slept[start_pc] = False
                    pc = start_pc + 1
                else:
                    loop_counters.pop(start_pc, None)
                    loop_slept.pop(start_pc, None)
                    pc += 1
                continue

            if t == "wait":
                wait_s = self._compute_wait_sec(p["ms"], p["jitter_ms"], speed)
                if wait_s > 0:
                    _mark_slept()
                    self._sleep(stop_event, wait_s)
                pc += 1
                continue

            if t == "key_down":
                vk = vk_from_name(p["key"])
                if backend.key_down(hwnd, vk):
                    held.add_key(vk)
                pc += 1
                continue

            if t == "key_up":
                vk = vk_from_name(p["key"])
                backend.key_up(hwnd, vk)
                held.remove_key(vk)
                pc += 1
                continue

            if t == "key_tap":
                vk = vk_from_name(p["key"])
                if backend.key_down(hwnd, vk):
                    held.add_key(vk)
                try:
                    hold_s = self._compute_wait_sec(p["hold_ms"], 0, speed)
                    if hold_s > 0:
                        _mark_slept()
                        self._sleep(stop_event, hold_s)
                finally:
                    held.release_key(vk, log)
                pc += 1
                continue

            if t == "key_combo":
                vks = [vk_from_name(k) for k in p["keys"]]
                pressed: list[int] = []
                try:
                    for vk in vks:
                        if stop_event.is_set() or not backend.is_window(hwnd):
                            break
                        if backend.key_down(hwnd, vk):
                            held.add_key(vk)
                            pressed.append(vk)
                    hold_s = self._compute_wait_sec(p["hold_ms"], 0, speed)
                    if hold_s > 0 and not stop_event.is_set():
                        _mark_slept()
                        self._sleep(stop_event, hold_s)
                finally:
                    for vk in reversed(pressed):
                        held.release_key(vk, log)
                pc += 1
                continue

            if t == "type_text":
                interval_ms = max(0, int(round(p["interval_ms"] / max(0.5, speed))))
                if interval_ms > 0 and len(p["text"]) > 1:
                    _mark_slept()
                backend.type_text(
                    hwnd,
                    p["text"],
                    interval_ms=interval_ms,
                    wait_fn=lambda sec: self._sleep(stop_event, sec),
                )
                pc += 1
                continue

            if t in ("mouse_move", "mouse_down", "mouse_up", "mouse_click", "mouse_wheel"):
                pt = backend.resolve_point(
                    hwnd,
                    x=p["x"],
                    y=p["y"],
                    rx=p["rx"],
                    ry=p["ry"],
                    coord_mode=coord_mode,
                )
                if pt is None:
                    if log:
                        log.debug("macro=%s hwnd=%s skip=%s reason=zero_client_rect", macro.id, hwnd, t)
                    pc += 1
                    continue
                cx, cy = pt

                if t == "mouse_move":
                    backend.mouse_move(hwnd, cx, cy)
                elif t == "mouse_down":
                    btn = p["button"]
                    if backend.mouse_down(hwnd, btn, cx, cy):
                        held.add_button(btn, cx, cy)
                elif t == "mouse_up":
                    btn = p["button"]
                    if not held.release_button(btn, cx, cy, log):
                        backend.mouse_up(hwnd, btn, cx, cy)
                elif t == "mouse_wheel":
                    backend.mouse_wheel(hwnd, p["delta"], cx, cy)
                elif t == "mouse_click":
                    btn = p["button"]
                    clicks = int(p["clicks"])
                    hold_s = self._compute_wait_sec(p["hold_ms"], 0, speed)
                    for c_idx in range(clicks):
                        if stop_event.is_set() or not backend.is_window(hwnd):
                            break
                        if backend.mouse_down(hwnd, btn, cx, cy):
                            held.add_button(btn, cx, cy)
                        try:
                            if hold_s > 0:
                                slept_any = True
                                self._sleep(stop_event, hold_s)
                        finally:
                            held.release_button(btn, cx, cy, log)
                        if c_idx + 1 < clicks and not stop_event.is_set():
                            gap_s = self._compute_wait_sec(35, 0, speed)
                            if gap_s > 0:
                                _mark_slept()
                                self._sleep(stop_event, gap_s)
                pc += 1
                continue

            pc += 1

        return slept_any
