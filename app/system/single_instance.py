"""One running copy of the app per data dir.

Two copies on the same data dir each keep their own account list and save the whole list on
every change, so an account added in one copy disappears when the other saves. A named mutex
(one per data dir, so `--data-dir` profiles still run side by side) detects the second copy,
which then brings the existing window forward instead of opening.
"""

import ctypes
import hashlib
import os
import sys

ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9


class InstanceLock:
    """Holds the mutex handle for the life of the app. `acquired` is False for a second copy."""

    def __init__(self, handle, acquired: bool):
        self._handle = handle
        self.acquired = acquired

    def release(self) -> None:
        if self._handle:
            try:
                _kernel32().CloseHandle(self._handle)
            except Exception:  # already closed; Windows frees it on exit anyway
                pass
            self._handle = None


def mutex_name(data_dir: str) -> str:
    key = os.path.normcase(os.path.abspath(data_dir))
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return f"Local\\RobloxMultiLauncher-{digest}"


def _kernel32():
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


def acquire(data_dir: str) -> InstanceLock:
    """Claim the data dir. Never blocks startup: if the mutex can't be created, act as the only copy."""
    if sys.platform != "win32":
        return InstanceLock(None, True)
    try:
        k32 = _kernel32()
        ctypes.set_last_error(0)
        handle = k32.CreateMutexW(None, False, mutex_name(data_dir))
        err = ctypes.get_last_error()
    except Exception:
        return InstanceLock(None, True)
    if not handle:
        return InstanceLock(None, True)
    return InstanceLock(handle, err != ERROR_ALREADY_EXISTS)


def focus_existing_window(title: str) -> bool:
    """Restore and focus the running copy's main window. False if it can't be found or is hidden."""
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u32.FindWindowW.restype = wintypes.HWND
        hwnd = u32.FindWindowW(None, title)
        if not hwnd or not u32.IsWindowVisible(hwnd):
            return False
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, SW_RESTORE)
        u32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _show_already_running(text: str) -> None:
    import tkinter as tk
    from tkinter import messagebox

    from app.config import APP_TITLE

    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showinfo(APP_TITLE, text, parent=root)
    finally:
        root.destroy()
