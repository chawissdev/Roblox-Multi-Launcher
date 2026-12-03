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

    def __init__(self, win_utils: WindowsUtils, bindings: dict, on_error=None):
        """
        bindings: dict[int, tuple] mapping hotkey_id -> (vk_code, callback)
                  or hotkey_id -> (modifiers, vk_code, callback)
        """
        self.win_utils = win_utils
        self.bindings: dict[int, tuple[int, int, callable]] = normalize_bindings(bindings)
        self.on_error = on_error
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._reload_lock = threading.Lock()
        self._reload_done = threading.Event()
        self._pending_bindings: dict[int, tuple[int, int, callable]] | None = None
        self.registered_ids: list[int] = []
        self.failed_ids: list[int] = []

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

    def reload(self, new_bindings: dict) -> tuple[list[int], list[int]]:
        """Update hotkey bindings safely on the listener thread.

        Returns `(registered_ids, failed_ids)`.
        """
        normalized = normalize_bindings(new_bindings)
        if not self.win_utils.is_windows:
            self.bindings = normalized
            self.registered_ids = []
            self.failed_ids = []
            return ([], [])

        with self._reload_lock:
            if not (self._thread and self._thread.is_alive() and self._thread_id):
                self.bindings = normalized
                return (list(self.registered_ids), list(self.failed_ids))
            # If called from inside a hotkey callback (same thread as listener), apply inline (L1)
            if threading.current_thread() is self._thread:
                u32 = self.win_utils.user32
                self._unregister_all(u32, self.registered_ids)
                self.bindings = normalized
                reg, failed = self._register_all(u32)
                self.registered_ids = reg
                self.failed_ids = failed
                return (list(self.registered_ids), list(self.failed_ids))
            self._pending_bindings = normalized
            self._reload_done.clear()
            posted = self.win_utils.user32.PostThreadMessageW(
                self._thread_id, self.WM_APP_RELOAD, 0, 0
            )
            if posted:
                self._reload_done.wait(timeout=2.0)
            else:
                # Fallback if thread was just shutting down: restart cleanly
                self._pending_bindings = None
                self.stop()
                self.bindings = normalized
                self.start()
            return (list(self.registered_ids), list(self.failed_ids))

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
        return reg, failed

    def _unregister_all(self, u32, reg_ids: list[int]) -> None:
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
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    hk_id = int(msg.wParam)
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
                                    pass
                elif msg.message == self.WM_APP_RELOAD:
                    new_map = self._pending_bindings
                    self._pending_bindings = None
                    if new_map is not None:
                        self._unregister_all(u32, self.registered_ids)
                        self.bindings = new_map
                        reg, failed = self._register_all(u32)
                        self.registered_ids = reg
                        self.failed_ids = failed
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
