"""Global hotkeys on macOS: a listen-only CGEventTap matched against the same bindings as Windows.

Bindings keep the Windows form `{id: (MOD_* bits, VK, callback)}`; key codes are translated with
`app.system.mac.keycodes`. Command counts as the Windows key (MOD_WIN), Option as Alt.

Differences from Windows RegisterHotKey, by design of macOS:
- the tap only listens, so the key also reaches the frontmost app;
- it needs Input Monitoring permission; without it nothing registers and `permission_problem` says why.

Mock-tested only.
"""

from __future__ import annotations

import logging
import threading

from app.system.hotkeys import normalize_bindings
from app.system.mac import keycodes
from app.system.mac.quartz import tap_problem  # pure helper: importing quartz loads no framework

logger = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
_MOD_MASK = MOD_ALT | MOD_CONTROL | MOD_SHIFT | MOD_WIN
_EXTRA_MOD_BITS = (MOD_ALT, MOD_CONTROL, MOD_SHIFT)  # relaxed variants never add Command
_FLAG_TO_MOD = ((0x00080000, MOD_ALT), (0x00040000, MOD_CONTROL), (0x00020000, MOD_SHIFT), (0x00100000, MOD_WIN))
KEY_DOWN = 10

INPUT_MONITORING_MESSAGE = (
    "Global hotkeys need Input Monitoring permission on macOS. Open System Settings > Privacy & Security > "
    "Input Monitoring, turn on the app that runs this launcher (Terminal, or Python), then restart the launcher."
)


def mods_from_flags(flags: int) -> int:
    """CGEventFlags -> Windows MOD_* bits."""
    out = 0
    for flag, mod in _FLAG_TO_MOD:
        if int(flags) & flag:
            out |= mod
    return out


def match_hotkey(bindings: dict, relaxed_ids, vk: int, mods: int, autorepeat: bool = False):
    """The binding id a key press triggers, or None. Same rules as the Windows manager:
    exact modifiers first; relaxed ids also fire with one extra Alt/Ctrl/Shift held, unless another
    binding owns that exact combination; MOD_NOREPEAT bindings ignore auto-repeat."""
    mods &= _MOD_MASK
    exact = {(m & _MOD_MASK, v): hk_id for hk_id, (m, v, _cb) in bindings.items()}
    hk_id = exact.get((mods, vk))
    if hk_id is None:
        for rid in sorted(relaxed_ids or ()):
            entry = bindings.get(rid)
            if entry is None or entry[1] != vk:
                continue
            base = entry[0] & _MOD_MASK
            if any(mods == (base | bit) and not (base & bit) for bit in _EXTRA_MOD_BITS):
                hk_id = rid
                break
    if hk_id is None:
        return None
    if autorepeat and bindings[hk_id][0] & MOD_NOREPEAT:
        return None
    return hk_id


class MacHotkeyManager:
    """Same API as app.system.hotkeys.GlobalHotkeyManager."""

    def __init__(self, win_utils, bindings: dict, on_error=None, relaxed_modifier_ids=None, quartz=None):
        self.win_utils = win_utils
        self.bindings = normalize_bindings(bindings)
        self.on_error = on_error
        self._relaxed_modifier_ids = {int(i) for i in (relaxed_modifier_ids or ())}
        self._quartz = quartz
        self._tap = None
        self._lock = threading.Lock()
        self._prompted = False
        self.registered_ids: list[int] = []
        self.failed_ids: list[int] = []
        self.permission_problem = ""
        self._start_error = ""  # why the tap failed when it was not the permission

    @property
    def quartz(self):
        if self._quartz is None:
            from app.system.mac import quartz

            self._quartz = quartz
        return self._quartz

    @property
    def _thread(self):
        """The tap's listener thread (the UI checks it like the Windows manager's thread)."""
        return getattr(self._tap, "_thread", None)

    def _running(self) -> bool:
        th = self._thread
        return th is not None and th.is_alive()

    def _listen_allowed(self) -> bool:
        try:
            if self.quartz.listen_allowed():
                return True
            if not self._prompted:
                self._prompted = True
                return bool(self.quartz.listen_allowed(prompt=True))
        except OSError as exc:  # the frameworks did not load: say so instead of blaming the permission
            self._start_error = str(exc) or type(exc).__name__
        return False

    def start(self) -> list[int]:
        if self._running():
            return list(self.registered_ids)
        self.permission_problem = ""
        self._start_error = ""
        tap = None
        if self._listen_allowed():
            tap = self.quartz.EventTap(1 << KEY_DOWN, self._on_event, listen_only=True, name="GlobalHotkeyLoop")
            if not tap.start():
                self._start_error = getattr(tap, "error", "")
                tap = None
        if tap is None:
            self.permission_problem = tap_problem("Global hotkeys", self._start_error, INPUT_MONITORING_MESSAGE)
            self.registered_ids, self.failed_ids = [], sorted(self.bindings)
            return []
        self._tap = tap
        self.registered_ids, self.failed_ids = sorted(self.bindings), []
        return list(self.registered_ids)

    def _on_event(self, data: dict) -> bool:
        if data.get("type") != KEY_DOWN:
            return False
        vk = keycodes.vk_from_kvk(int(data.get("keycode", -1)))
        if not vk:
            return False
        with self._lock:
            bindings = dict(self.bindings)
            relaxed = set(self._relaxed_modifier_ids)
        hk_id = match_hotkey(bindings, relaxed, vk, mods_from_flags(data.get("flags", 0)), bool(data.get("autorepeat")))
        if hk_id is not None:
            self._fire(hk_id, bindings[hk_id][2])
        return False  # listen-only: never swallow

    def _fire(self, hk_id: int, callback) -> None:
        try:
            callback()
        except Exception as exc:
            logger.exception("Unhandled exception in hotkey id=%s callback", hk_id)
            if callable(self.on_error):
                try:
                    self.on_error(hk_id, exc)
                except Exception:
                    logger.warning("Hotkey error handler failed for id=%s", hk_id, exc_info=True)

    def reload(self, new_bindings: dict, *, relaxed_modifier_ids=None) -> tuple[list[int], list[int]]:
        normalized = normalize_bindings(new_bindings)
        with self._lock:
            self.bindings = normalized
            if relaxed_modifier_ids is not None:
                self._relaxed_modifier_ids = {int(i) for i in relaxed_modifier_ids}
        if self._running():
            self.registered_ids, self.failed_ids = sorted(normalized), []
        return (list(self.registered_ids), list(self.failed_ids))

    def set_relaxed_modifier_ids(self, relaxed_modifier_ids) -> None:
        with self._lock:
            self._relaxed_modifier_ids = {int(i) for i in (relaxed_modifier_ids or ())}

    def stop(self):
        tap, self._tap = self._tap, None
        if tap is not None:
            tap.stop()
        self.registered_ids = []
        self.failed_ids = []
