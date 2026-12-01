"""Windows global hotkey manager using RegisterHotKey + GetMessageW."""

import ctypes
import ctypes.wintypes as wintypes
import threading

from app.system.win_utils import WindowsUtils


class GlobalHotkeyManager:
    """
    Lightweight Windows global hotkey listener using user32.RegisterHotKey + GetMessageW.
    Uses ~0% CPU while idle and cleanly unregisters all hotkeys on stop.
    """
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(self, win_utils: WindowsUtils, bindings: dict):
        """
        bindings: dict[int, tuple[int, callable]] mapping hotkey_id -> (vk_code, callback)
        """
        self.win_utils = win_utils
        self.bindings = bindings
        self._thread = None
        self._thread_id = None
        self._ready = threading.Event()
        self.registered_ids = []

    def start(self) -> list:
        if not self.win_utils.is_windows or (self._thread and self._thread.is_alive()):
            return self.registered_ids
        self._ready.clear()
        self.registered_ids = []
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return list(self.registered_ids)

    def _loop(self):
        u32 = self.win_utils.user32
        k32 = self.win_utils.kernel32
        self._thread_id = k32.GetCurrentThreadId()
        reg = []
        for hk_id, (vk_code, _) in self.bindings.items():
            if u32.RegisterHotKey(None, hk_id, 0, vk_code):
                reg.append(hk_id)
        self.registered_ids = reg
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    hk_id = msg.wParam
                    entry = self.bindings.get(hk_id)
                    if entry:
                        try:
                            entry[1]()
                        except Exception:
                            pass
        finally:
            for hk_id in reg:
                u32.UnregisterHotKey(None, hk_id)
            self._thread_id = None

    def stop(self):
        if self._thread and self._thread.is_alive() and self._thread_id:
            self.win_utils.user32.PostThreadMessageW(self._thread_id, self.WM_QUIT, 0, 0)
            self._thread.join(timeout=1.5)
        self._thread = None
        self.registered_ids = []

