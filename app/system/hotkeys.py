"""Windows global hotkey manager using RegisterHotKey + GetMessageW.

Supports both legacy 2-tuples `(vk_code, callback)` and 3-tuples
`(modifiers, vk_code, callback)` as well as live thread-safe `reload()`.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import logging
import threading

from app.system.win_utils import WindowsUtils

logger = logging.getLogger(__name__)


def normalize_bindings(bindings: dict) -> dict[int, tuple[int, int, callable]]:
    """Normalize `{id: (vk, cb)}` and `{id: (mods, vk, cb)}` into `{id: (mods, vk, cb)}`."""
    normalized: dict[int, tuple[int, int, callable]] = {}
    for hk_id, entry in (bindings or {}).items():
        if not isinstance(entry, tuple) or len(entry) not in (2, 3):
            raise ValueError(f"Hotkey binding {hk_id!r} must be (vk, cb) or (mods, vk, cb).")
        if len(entry) == 2:
            mods, vk, cb = 0, int(entry[0]), entry[1]
        else:
            mods, vk, cb = int(entry[0]), int(entry[1]), entry[2]
        if not callable(cb):
            raise ValueError(f"Hotkey binding {hk_id!r} callback is not callable.")
        if not (1 <= vk <= 0xFE):
            raise ValueError(f"Hotkey binding {hk_id!r} has invalid VK code: {vk!r}")
        normalized[int(hk_id)] = (mods, vk, cb)
    return normalized


class GlobalHotkeyManager:
    """
    Lightweight Windows global hotkey listener using user32.RegisterHotKey + GetMessageW.
    Uses ~0% CPU while idle, supports modifiers + live reload on the listener thread,
    and cleanly unregisters all hotkeys on stop.
    """

    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    WM_APP_RELOAD = 0x8001  # WM_APP + 1
    WM_APP_SET_RELAXED = 0x8002  # WM_APP + 2
    PM_NOREMOVE = 0x0000
    _ALIAS_ID_BASE = 0xA000
    _EXTRA_MOD_BITS = (0x0001, 0x0002, 0x0004)  # ALT, CONTROL, SHIFT (never hijack Win combos)

    def __init__(
        self,
        win_utils: WindowsUtils,
        bindings: dict,
        on_error=None,
        relaxed_modifier_ids: set[int] | list[int] | tuple[int, ...] | None = None,
    ):
        """
        bindings: dict[int, tuple] mapping hotkey_id -> (vk_code, callback)
                  or hotkey_id -> (modifiers, vk_code, callback)
        relaxed_modifier_ids: optional set of primary hotkey IDs (e.g. Emergency Stop)
                  that should also register extra-modifier variants so the hotkey still
                  fires even while a macro holds Alt/Ctrl/Shift/Win down via SendInput.
        """
        self.win_utils = win_utils
        self.bindings: dict[int, tuple[int, int, callable]] = normalize_bindings(bindings)
        self.on_error = on_error
        self._relaxed_modifier_ids: set[int] = {int(i) for i in (relaxed_modifier_ids or ())}
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._reload_lock = threading.Lock()
        self._reload_done = threading.Event()
        self._pending_bindings: dict[int, tuple[int, int, callable]] | None = None
        self._pending_relaxed_ids: set[int] | None = None
        self._pending_relaxed_only: set[int] | None = None
        self.registered_ids: list[int] = []
        self.failed_ids: list[int] = []
        self._alias_to_primary: dict[int, int] = {}

    def start(self) -> list[int]:
        if not self.win_utils.is_windows:
            self.registered_ids = []
            self.failed_ids = []
            return []
        if self._thread and self._thread.is_alive():
            return list(self.registered_ids)
        self._ready.clear()
        self.registered_ids = []
        self.failed_ids = []
        self._thread = threading.Thread(target=self._loop, daemon=True, name="GlobalHotkeyLoop")
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return list(self.registered_ids)

    def reload(
        self,
        new_bindings: dict,
        *,
        relaxed_modifier_ids: set[int] | list[int] | tuple[int, ...] | None = None,
    ) -> tuple[list[int], list[int]]:
        """Update hotkey bindings (and optionally relaxed_modifier_ids) safely on the listener thread.

        Passing `relaxed_modifier_ids=None` keeps the existing relaxed ID set unchanged.
        Returns `(registered_ids, failed_ids)`.
        """
        normalized = normalize_bindings(new_bindings)
        new_relaxed = (
            {int(i) for i in relaxed_modifier_ids}
            if relaxed_modifier_ids is not None
            else None
        )
        if not self.win_utils.is_windows:
            self.bindings = normalized
            if new_relaxed is not None:
                self._relaxed_modifier_ids = new_relaxed
            self.registered_ids = []
            self.failed_ids = []
            return ([], [])

        with self._reload_lock:
            if not (self._thread and self._thread.is_alive() and self._thread_id):
                self.bindings = normalized
                if new_relaxed is not None:
                    self._relaxed_modifier_ids = new_relaxed
                return (list(self.registered_ids), list(self.failed_ids))
            # If called from inside a hotkey callback (same thread as listener), apply inline (L1)
            if threading.current_thread() is self._thread:
                u32 = self.win_utils.user32
                self._unregister_all(u32, self.registered_ids)
                self.bindings = normalized
                if new_relaxed is not None:
                    self._relaxed_modifier_ids = new_relaxed
                reg, failed = self._register_all(u32)
                self.registered_ids = reg
                self.failed_ids = failed
                return (list(self.registered_ids), list(self.failed_ids))
            self._pending_bindings = normalized
            self._pending_relaxed_ids = new_relaxed
            self._reload_done.clear()
            posted = self.win_utils.user32.PostThreadMessageW(
                self._thread_id, self.WM_APP_RELOAD, 0, 0
            )
            if posted:
                self._reload_done.wait(timeout=2.0)
            else:
                # Fallback if thread was just shutting down: restart cleanly
                self._pending_bindings = None
                self._pending_relaxed_ids = None
                self.stop()
                self.bindings = normalized
                if new_relaxed is not None:
                    self._relaxed_modifier_ids = new_relaxed
                self.start()
            return (list(self.registered_ids), list(self.failed_ids))

    def set_relaxed_modifier_ids(
        self,
        relaxed_modifier_ids: set[int] | list[int] | tuple[int, ...],
    ) -> None:
        """Update only relaxed modifier aliases without unregistering primary hotkeys."""
        new_relaxed = {int(i) for i in (relaxed_modifier_ids or ())}
        if not self.win_utils.is_windows:
            self._relaxed_modifier_ids = new_relaxed
            return
        with self._reload_lock:
            if not (self._thread and self._thread.is_alive() and self._thread_id):
                self._relaxed_modifier_ids = new_relaxed
                return
            if threading.current_thread() is self._thread:
                u32 = self.win_utils.user32
                self._unregister_aliases(u32)
                self._relaxed_modifier_ids = new_relaxed
                self._register_aliases(u32)
                return
            self._pending_relaxed_only = new_relaxed
            self._reload_done.clear()
            posted = self.win_utils.user32.PostThreadMessageW(
                self._thread_id, self.WM_APP_SET_RELAXED, 0, 0
            )
            if posted:
                self._reload_done.wait(timeout=2.0)
            else:
                self._pending_relaxed_only = None
                self._relaxed_modifier_ids = new_relaxed

    def _register_aliases(self, u32) -> None:
        aliases: dict[int, int] = {}
        primary_combos = {(mods & 0x000F, vk) for mods, vk, _ in self.bindings.values()}
        next_alias_id = self._ALIAS_ID_BASE

        for hk_id, (mods, vk_code, _) in self.bindings.items():
            if hk_id not in self._relaxed_modifier_ids:
                continue
            base_mod_bits = mods & 0x000F
            extra_bits = [b for b in self._EXTRA_MOD_BITS if not (base_mod_bits & b)]
            registered_aliases: list[int] = []
            # Register only single extra-modifier variants (+Alt, +Ctrl, +Shift; never Win or
            # multi-modifier explosions) so a macro holding one modifier cannot block Emergency Stop.
            for bit_val in extra_bits:
                cand_bits = base_mod_bits | bit_val
                if (cand_bits, vk_code) in primary_combos:
                    continue
                alias_id = next_alias_id
                next_alias_id += 1
                if u32.RegisterHotKey(None, alias_id, mods | bit_val, vk_code):
                    aliases[alias_id] = hk_id
                    primary_combos.add((cand_bits, vk_code))
                    registered_aliases.append(cand_bits)
            if registered_aliases:
                logger.debug(
                    "Registered %d relaxed alias(es) for hotkey id=%s (vk=0x%X, mods=%s)",
                    len(registered_aliases),
                    hk_id,
                    vk_code,
                    [hex(m) for m in registered_aliases],
                )

        self._alias_to_primary = aliases

    def _unregister_aliases(self, u32) -> None:
        for alias_id in list(self._alias_to_primary.keys()):
            try:
                u32.UnregisterHotKey(None, alias_id)
            except Exception:
                logger.exception("Failed to unregister hotkey alias id=%s", alias_id)
        self._alias_to_primary = {}

    def _register_all(self, u32) -> tuple[list[int], list[int]]:
        reg: list[int] = []
        failed: list[int] = []

        for hk_id, (mods, vk_code, _) in self.bindings.items():
            if u32.RegisterHotKey(None, hk_id, mods, vk_code):
                reg.append(hk_id)
            else:
                failed.append(hk_id)
                logger.warning(
                    "Failed to register hotkey id=%s (mods=0x%X, vk=0x%X)",
                    hk_id,
                    mods,
                    vk_code,
                )

        self._register_aliases(u32)
        return reg, failed

    def _unregister_all(self, u32, reg_ids: list[int]) -> None:
        self._unregister_aliases(u32)
        for hk_id in reg_ids:
            try:
                u32.UnregisterHotKey(None, hk_id)
            except Exception:
                logger.exception("Failed to unregister hotkey id=%s", hk_id)

    def _loop(self):
        u32 = self.win_utils.user32
        k32 = self.win_utils.kernel32
        self._thread_id = k32.GetCurrentThreadId()
        reg, failed = self._register_all(u32)
        self.registered_ids = reg
        self.failed_ids = failed
        msg = wintypes.MSG()
        # Ensure the Win32 thread message queue exists before signaling _ready so an immediate
        # PostThreadMessageW from reload() or stop() never fails with ERROR_INVALID_THREAD_ID.
        if hasattr(u32, "PeekMessageW"):
            try:
                u32.PeekMessageW(ctypes.byref(msg), None, 0, 0, self.PM_NOREMOVE)
            except Exception:  # best effort: GetMessageW below creates the queue too
                pass
        self._ready.set()

        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    raw_id = int(msg.wParam)
                    hk_id = self._alias_to_primary.get(raw_id, raw_id)
                    entry = self.bindings.get(hk_id)
                    if entry:
                        try:
                            entry[2]()
                        except Exception as exc:
                            logger.exception("Unhandled exception in hotkey id=%s callback", hk_id)
                            if callable(self.on_error):
                                try:
                                    self.on_error(hk_id, exc)
                                except Exception:
                                    logger.warning("Hotkey error handler failed for id=%s", hk_id, exc_info=True)
                elif msg.message == self.WM_APP_RELOAD:
                    new_map = self._pending_bindings
                    new_relaxed = self._pending_relaxed_ids
                    self._pending_bindings = None
                    self._pending_relaxed_ids = None
                    if new_map is not None:
                        self._unregister_all(u32, self.registered_ids)
                        self.bindings = new_map
                        if new_relaxed is not None:
                            self._relaxed_modifier_ids = new_relaxed
                        reg, failed = self._register_all(u32)
                        self.registered_ids = reg
                        self.failed_ids = failed
                    self._reload_done.set()
                elif msg.message == self.WM_APP_SET_RELAXED:
                    new_relaxed = self._pending_relaxed_only
                    self._pending_relaxed_only = None
                    if new_relaxed is not None:
                        self._unregister_aliases(u32)
                        self._relaxed_modifier_ids = new_relaxed
                        self._register_aliases(u32)
                    self._reload_done.set()
        finally:
            self._unregister_all(u32, self.registered_ids)
            self._thread_id = None
            self._reload_done.set()

    def stop(self):
        th = self._thread
        if th and th.is_alive() and self._thread_id:
            self.win_utils.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            if threading.current_thread() is not th:
                th.join(timeout=1.5)
        if threading.current_thread() is not th:
            self._thread = None
            self.registered_ids = []
            self.failed_ids = []
