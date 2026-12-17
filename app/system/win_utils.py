"""Windows Multi-Roblox mutex, Error 773 lock, window manager, RAM trim, and log inspection."""

import contextlib
import ctypes
import ctypes.wintypes as wintypes
import math
import os
import re
import sys
import threading
import time

if sys.platform == "win32":
    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _PROCESS_HANDLE_TABLE_ENTRY_INFO(ctypes.Structure):
        _fields_ = [
            ("HandleValue", ctypes.c_void_p),
            ("HandleCount", ctypes.c_size_t),
            ("PointerCount", ctypes.c_size_t),
            ("GrantedAccess", wintypes.ULONG),
            ("ObjectTypeIndex", wintypes.ULONG),
            ("HandleAttributes", wintypes.ULONG),
            ("Reserved", wintypes.ULONG),
        ]

    class _UNICODE_STRING(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", ctypes.c_void_p),
        ]

    class _POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", _MOUSEINPUT),
            ("ki", _KEYBDINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUT_UNION),
        ]


class WindowsUtils:
    ERROR_INVALID_HANDLE = 6
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    PROCESS_TERMINATE = 0x0001
    PROCESS_DUP_HANDLE = 0x0040
    PROCESS_SET_QUOTA = 0x0100
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    DUPLICATE_CLOSE_SOURCE = 0x00000001
    DUPLICATE_SAME_ACCESS = 0x00000002
    STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
    ProcessHandleInformation = 51
    ProcessCommandLineInformation = 60
    ObjectNameInformation = 1
    ObjectTypeInformation = 2
    MONITOR_DEFAULTTONEAREST = 2
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_NOSENDCHANGING = 0x0400
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    VK_ESCAPE = 0x1B
    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x00000080

    def __init__(self):
        self.mutex_handle = None
        self.event_mutex_handle = None
        self.cookies_lock_handle = None
        self.cookies_lock_path = ""
        self._maint_lock = threading.Lock()
        self._multi_lock = threading.Lock()
        self._multi_keeper_thread: threading.Thread | None = None
        self._multi_keeper_stop: threading.Event | None = None
        self._tls = threading.local()
        self.is_windows = sys.platform == "win32"
        if self.is_windows:
            self._init_winapi()

    @contextlib.contextmanager
    def scan_cache(self):
        """
        Cache process snapshots, command lines, CrashHandler log maps, and log reads
        for the duration of a single multi-account scan cycle on the current thread.
        Nested calls safely reuse the active cache.
        """
        existing = getattr(self._tls, "cache", None)
        if existing is not None:
            yield existing
            return
        cache = {"cmdlines": {}, "log_snippets": {}, "log_tails": {}}
        self._tls.cache = cache
        try:
            yield cache
        finally:
            self._tls.cache = None

    def _init_winapi(self):
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.psapi = ctypes.WinDLL("psapi", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")

        self.kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel32.CreateMutexW.restype = wintypes.HANDLE
        self.kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        self.kernel32.ReleaseMutex.restype = wintypes.BOOL
        self.kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self.kernel32.CreateFileW.restype = wintypes.HANDLE
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel32.CloseHandle.restype = wintypes.BOOL
        self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.kernel32.TerminateProcess.restype = wintypes.BOOL
        self.kernel32.GetCurrentProcess.argtypes = []
        self.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        self.kernel32.GetCurrentThreadId.argtypes = []
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self.kernel32.DuplicateHandle.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self.kernel32.DuplicateHandle.restype = wintypes.BOOL
        self.kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        self.kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        self.kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        self.kernel32.Process32FirstW.restype = wintypes.BOOL
        self.kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        self.kernel32.Process32NextW.restype = wintypes.BOOL

        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.IsWindowVisible.restype = wintypes.BOOL
        self.user32.IsIconic.argtypes = [wintypes.HWND]
        self.user32.IsIconic.restype = wintypes.BOOL
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.IsWindow.restype = wintypes.BOOL
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL
        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wintypes.BOOL
        self.user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
        self.user32.MonitorFromPoint.restype = wintypes.HMONITOR
        self.user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        self.user32.GetMonitorInfoW.restype = wintypes.BOOL
        self.user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        self.user32.SetWindowPos.restype = wintypes.BOOL
        self.user32.GetForegroundWindow.argtypes = []
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.BringWindowToTop.argtypes = [wintypes.HWND]
        self.user32.BringWindowToTop.restype = wintypes.BOOL
        self.user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        self.user32.AttachThreadInput.restype = wintypes.BOOL
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self.user32.MapVirtualKeyW.restype = wintypes.UINT
        if hasattr(self.user32, "MapVirtualKeyExW"):
            self.user32.MapVirtualKeyExW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
            self.user32.MapVirtualKeyExW.restype = wintypes.UINT
        if hasattr(self.user32, "GetKeyboardLayout"):
            self.user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
            self.user32.GetKeyboardLayout.restype = ctypes.c_void_p
        if hasattr(self.user32, "GetAsyncKeyState"):
            self.user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            self.user32.GetAsyncKeyState.restype = ctypes.c_short
        self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self.user32.RegisterHotKey.restype = wintypes.BOOL
        self.user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.UnregisterHotKey.restype = wintypes.BOOL
        self.user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self.user32.GetMessageW.restype = ctypes.c_int
        self.user32.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self.user32.PeekMessageW.restype = wintypes.BOOL
        self.user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.PostThreadMessageW.restype = wintypes.BOOL
        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self.user32.PostMessageW.restype = wintypes.BOOL
        self.user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        self.user32.GetClientRect.restype = wintypes.BOOL
        self.user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
        self.user32.ScreenToClient.restype = wintypes.BOOL
        self.user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_POINT)]
        self.user32.ClientToScreen.restype = wintypes.BOOL
        self.user32.WindowFromPoint.argtypes = [_POINT]
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        if hasattr(self.user32, "SetThreadDpiAwarenessContext"):
            self.user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            self.user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p

        self.psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        self.psapi.EmptyWorkingSet.restype = wintypes.BOOL

        self.ntdll.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE,
            wintypes.ULONG,
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        ]
        self.ntdll.NtQueryInformationProcess.restype = wintypes.ULONG
        self.ntdll.NtQueryObject.argtypes = [
            wintypes.HANDLE,
            wintypes.ULONG,
            ctypes.c_void_p,
            wintypes.ULONG,
            ctypes.POINTER(wintypes.ULONG),
        ]
        self.ntdll.NtQueryObject.restype = wintypes.ULONG

    def _query_object_unicode(self, handle, info_class: int) -> str:
        buf_size = 4096
        buf = ctypes.create_string_buffer(buf_size)
        ret_len = wintypes.ULONG(0)
        status = self.ntdll.NtQueryObject(handle, info_class, buf, buf_size, ctypes.byref(ret_len))
        if status != 0:
            return ""
        us = _UNICODE_STRING.from_buffer_copy(buf)
        if not us.Buffer or us.Length == 0:
            return ""
        return ctypes.wstring_at(us.Buffer, us.Length // 2)

    def _snapshot_roblox_and_crashhandlers(self):
        """
        Collect (roblox_proc_map, crashhandler_pids) in a SINGLE Toolhelp32 snapshot.
        Reuses the thread-local scan_cache() if one is active.
        """
        if not self.is_windows:
            return {}, []
        cache = getattr(self._tls, "cache", None)
        if cache is not None and "proc_snap" in cache:
            return cache["proc_snap"]
        snap = self.kernel32.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0)
        if not snap or snap == self.INVALID_HANDLE_VALUE:
            return {}, []
        proc_map = {}
        ch_pids = []
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = self.kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                exe = entry.szExeFile.lower()
                if exe == "robloxplayerbeta.exe":
                    proc_map[entry.th32ProcessID] = entry.th32ParentProcessID
                elif exe == "robloxcrashhandler.exe":
                    ch_pids.append(entry.th32ProcessID)
                ok = self.kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            self.kernel32.CloseHandle(snap)
        result = (proc_map, ch_pids)
        if cache is not None:
            cache["proc_snap"] = result
        return result

    def _enum_roblox_process_map(self) -> dict:
        """
        Return {pid: parent_pid} for all running RobloxPlayerBeta.exe processes.
        Note: We intentionally do NOT filter out `--launch-to-tray` command lines because
        Roblox's warm-start Systray/NoReload feature turns an existing `--launch-to-tray`
        process directly into an active game window while keeping its original command line.
        Idle tray processes have no user_id/tracker_id in their logs, so they never match accounts.
        """
        return dict(self._snapshot_roblox_and_crashhandlers()[0])

    def _enum_roblox_pids(self) -> list:
        """Return PIDs of all running RobloxPlayerBeta.exe processes."""
        return list(self._enum_roblox_process_map().keys())

    _UPDATER_EXES = frozenset(
        {
            "robloxplayerinstaller.exe",
            "robloxplayerinstallerbeta.exe",
            "robloxplayerlauncher.exe",
            "robloxplayerlauncherbeta.exe",
        }
    )

    def roblox_updater_processes(self) -> set:
        """Lower-case names of running Roblox installer/launcher processes (see relaunch_guard.UpdateDetector)."""
        if not self.is_windows:
            return set()
        snap = self.kernel32.CreateToolhelp32Snapshot(self.TH32CS_SNAPPROCESS, 0)
        if not snap or snap == self.INVALID_HANDLE_VALUE:
            return set()
        found = set()
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = self.kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                exe = entry.szExeFile.lower()
                if exe in self._UPDATER_EXES:
                    found.add(exe)
                ok = self.kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            self.kernel32.CloseHandle(snap)
        return found

    def close_roblox_singleton_handles(self) -> int:
        """Close every single-instance handle inside running Roblox processes.

        Besides the classic `ROBLOX_singletonEvent` / `ROBLOX_singletonMutex`, clients from
        v0.751 (Dec 2026) also hold a mutex + shared-memory pair named after their exe path,
        e.g. `C:_Users_..._version-xxxx_RobloxPlayerBeta.exe.mtx` / `.exe.shm`. A new client
        that finds the `.mtx` hands its launch off through the `.shm` and exits. Both must
        be closed together: with only the `.mtx` gone, the new client still finds the `.shm`
        and both clients exit. Every client creates its own pair, so call this before each launch.
        """
        if not self.is_windows:
            return 0
        target_suffixes = (
            "\\roblox_singletonevent",
            "\\roblox_singletonmutex",
            "robloxplayerbeta.exe.mtx",
            "robloxplayerbeta.exe.shm",
        )
        cur_proc = self.kernel32.GetCurrentProcess()
        closed_total = 0

        for pid in self._enum_roblox_pids():
            h_proc = self.kernel32.OpenProcess(
                self.PROCESS_QUERY_INFORMATION | self.PROCESS_DUP_HANDLE, False, pid
            )
            if not h_proc:
                continue
            try:
                buf_size = 65536
                buf = None
                for _ in range(8):
                    tmp = ctypes.create_string_buffer(buf_size)
                    ret_len = wintypes.ULONG(0)
                    status = self.ntdll.NtQueryInformationProcess(
                        h_proc, self.ProcessHandleInformation, tmp, buf_size, ctypes.byref(ret_len)
                    )
                    if status == 0:
                        buf = tmp
                        break
                    if status == self.STATUS_INFO_LENGTH_MISMATCH:
                        buf_size = max(buf_size * 2, ret_len.value + 4096)
                    else:
                        break
                if buf is None:
                    continue

                count = ctypes.c_size_t.from_buffer(buf, 0).value
                header_size = ctypes.sizeof(ctypes.c_size_t) * 2
                entry_size = ctypes.sizeof(_PROCESS_HANDLE_TABLE_ENTRY_INFO)
                base_addr = ctypes.addressof(buf) + header_size

                for i in range(count):
                    entry = _PROCESS_HANDLE_TABLE_ENTRY_INFO.from_address(base_addr + i * entry_size)
                    h_val = entry.HandleValue
                    if not h_val:
                        continue
                    dup = wintypes.HANDLE()
                    if not self.kernel32.DuplicateHandle(
                        h_proc, h_val, cur_proc, ctypes.byref(dup), 0, False, self.DUPLICATE_SAME_ACCESS
                    ):
                        continue
                    try:
                        # Check object type FIRST so we never block on pipes/files
                        obj_type = self._query_object_unicode(dup, self.ObjectTypeInformation)
                        if obj_type in ("Event", "Mutant", "Section"):
                            obj_name = self._query_object_unicode(dup, self.ObjectNameInformation)
                            if obj_name and obj_name.lower().endswith(target_suffixes):
                                if self.kernel32.DuplicateHandle(
                                    h_proc, h_val, 0, None, 0, False, self.DUPLICATE_CLOSE_SOURCE
                                ):
                                    closed_total += 1
                    finally:
                        self.kernel32.CloseHandle(dup)
            finally:
                self.kernel32.CloseHandle(h_proc)
        return closed_total

    def enable_multi_roblox(self):
        """
        Enable Multi-Roblox by holding BOTH `ROBLOX_singletonEvent` and
        `ROBLOX_singletonMutex` as **Mutex** objects.

        Why Mutex for `ROBLOX_singletonEvent`?
        Roblox calls `CreateEventW(..., "ROBLOX_singletonEvent")`. If an Event
        already exists, Roblox sees ERROR_ALREADY_EXISTS and terminates the other
        instance. If a **Mutex** holds that exact name instead, Windows returns
        NULL (ERROR_INVALID_HANDLE - object type mismatch), so Roblox skips its
        single-instance check cleanly and allows unlimited clients!
        """
        if not self.is_windows:
            return False, "Multi-Roblox is only supported on Windows."

        with self._multi_lock:
            if (
                self.event_mutex_handle
                and self.mutex_handle
                and self._multi_keeper_thread
                and self._multi_keeper_thread.is_alive()
            ):
                return True, "Multi-Roblox active (ROBLOX_singletonEvent mutex locked)."

            # Clean up any partial/stale keeper before creating both owned mutexes on one dedicated thread
            old_stop = self._multi_keeper_stop
            old_thread = self._multi_keeper_thread
            self._multi_keeper_stop = None
            self._multi_keeper_thread = None
            if old_stop is not None:
                old_stop.set()
            if old_thread is not None and old_thread.is_alive() and old_thread is not threading.current_thread():
                old_thread.join(timeout=2.0)

            ready = threading.Event()
            stop_ev = threading.Event()
            result: dict = {"value": (False, "Timed out initializing Multi-Roblox mutex keeper.")}

            def _keeper():
                cleared_handles = 0
                h_ev = None
                h_mu = None
                try:
                    # Own both mutexes (bInitialOwner=True) on a dedicated long-lived thread so
                    # worker-thread exits can never leave ROBLOX_singletonMutex in WAIT_ABANDONED state.
                    h_ev = self.kernel32.CreateMutexW(None, True, "ROBLOX_singletonEvent")
                    err = ctypes.get_last_error()
                    if not h_ev and err == self.ERROR_INVALID_HANDLE:
                        # An already-running Roblox process currently holds ROBLOX_singletonEvent as an Event.
                        cleared_handles = self.close_roblox_singleton_handles()
                        if cleared_handles > 0:
                            h_ev = self.kernel32.CreateMutexW(None, True, "ROBLOX_singletonEvent")
                            err = ctypes.get_last_error()
                    if not h_ev:
                        result["value"] = (
                            False,
                            f"Multi-Roblox failed (err={err}): Roblox is already running and holds "
                            f"ROBLOX_singletonEvent. Close all Roblox clients first, then re-enable Multi-Roblox.",
                        )
                        ready.set()
                        return

                    h_mu = self.kernel32.CreateMutexW(None, True, "ROBLOX_singletonMutex")
                    self.event_mutex_handle = h_ev
                    self.mutex_handle = h_mu
                    if cleared_handles > 0:
                        result["value"] = (
                            True,
                            f"Multi-Roblox active (cleared {cleared_handles} existing Roblox singleton handle(s) & locked mutex).",
                        )
                    else:
                        result["value"] = (True, "Multi-Roblox active (ROBLOX_singletonEvent mutex locked).")
                    ready.set()

                    # Keep owning thread alive at 0% CPU until disable_multi_roblox() signals stop
                    stop_ev.wait()
                finally:
                    release_fn = getattr(self.kernel32, "ReleaseMutex", None)
                    for h in (h_mu, h_ev):
                        if h:
                            if callable(release_fn):
                                try:
                                    release_fn(h)
                                except Exception:  # not owned any more: closing it below is enough
                                    pass
                            try:
                                self.kernel32.CloseHandle(h)
                            except Exception:  # already closed
                                pass
                    if self.event_mutex_handle == h_ev:
                        self.event_mutex_handle = None
                    if self.mutex_handle == h_mu:
                        self.mutex_handle = None
                    ready.set()

            keeper = threading.Thread(target=_keeper, daemon=True, name="MultiRobloxMutexKeeper")
            self._multi_keeper_stop = stop_ev
            self._multi_keeper_thread = keeper
            keeper.start()
            ready.wait(timeout=10.0)
            ok, msg = result["value"]
            if not ok:
                stop_ev.set()
                keeper.join(timeout=2.0)
                self._multi_keeper_stop = None
                self._multi_keeper_thread = None
            return ok, msg

    def disable_multi_roblox(self):
        if not self.is_windows:
            return
        with self._multi_lock:
            stop_ev = self._multi_keeper_stop
            keeper = self._multi_keeper_thread
            self._multi_keeper_stop = None
            self._multi_keeper_thread = None
            if stop_ev is not None:
                stop_ev.set()
            if keeper is not None and keeper.is_alive() and keeper is not threading.current_thread():
                keeper.join(timeout=2.0)
            # Only fallback-close if no live keeper thread still owns the handles (avoids double CloseHandle)
            if keeper is None or not keeper.is_alive():
                if self.event_mutex_handle:
                    self.kernel32.CloseHandle(self.event_mutex_handle)
                    self.event_mutex_handle = None
                if self.mutex_handle:
                    self.kernel32.CloseHandle(self.mutex_handle)
                    self.mutex_handle = None

    def _enum_roblox_windows(self):
        """Return list of (hwnd, pid) for visible Roblox windows without opening unrelated processes."""
        if not self.is_windows:
            return []
        roblox_pids = set(self._enum_roblox_pids())
        if not roblox_pids:
            return []
        results = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _):
            if not self.user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in roblox_pids:
                results.append((hwnd, pid.value))
            return True

        self.user32.EnumWindows(WNDENUMPROC(callback), 0)
        return results

    def get_window_title(self, hwnd: int) -> str:
        if not self.is_windows or not hwnd:
            return ""
        try:
            length = self.user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            self.user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
        except Exception:
            return ""

    def get_client_size(self, hwnd: int) -> tuple:
        """Return (width, height) of the window's client area in pixels, or (0, 0)."""
        if not self.is_windows or not hwnd:
            return (0, 0)
        rect = _RECT()
        if not self.user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return (0, 0)
        return (max(0, int(rect.right - rect.left)), max(0, int(rect.bottom - rect.top)))

    def get_roblox_window_info(self) -> list:
        """Return list of dicts with hwnd, pid, title, width, height, is_minimized."""
        if not self.is_windows:
            return []
        prev_dpi = None
        if hasattr(self.user32, "SetThreadDpiAwarenessContext"):
            try:
                prev_dpi = self.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                prev_dpi = None
        try:
            out = []
            for hwnd, pid in self._enum_roblox_windows():
                w, h = self.get_client_size(hwnd)
                out.append(
                    {
                        "hwnd": int(hwnd),
                        "pid": int(pid),
                        "title": self.get_window_title(hwnd),
                        "width": w,
                        "height": h,
                        "is_minimized": bool(self.user32.IsIconic(hwnd)),
                    }
                )
            return out
        finally:
            if prev_dpi:
                try:
                    self.user32.SetThreadDpiAwarenessContext(prev_dpi)
                except Exception:  # restoring the thread DPI context is best effort
                    pass

    def minimize_all_roblox(self) -> int:
        if not self.is_windows:
            return 0
        windows = self._enum_roblox_windows()
        for hwnd, _ in windows:
            self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        return len(windows)

    def restore_all_roblox(self) -> int:
        if not self.is_windows:
            return 0
        windows = self._enum_roblox_windows()
        for hwnd, _ in windows:
            self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        return len(windows)

    def trim_ram_roblox(self) -> int:
        if not self.is_windows:
            return 0
        pids = self._enum_roblox_pids()
        trimmed = 0
        for pid in set(pids):
            # EmptyWorkingSet needs only these two rights. No fallback to PROCESS_ALL_ACCESS: if the
            # limited open fails (e.g. an elevated Roblox), full access would fail too or be overkill.
            h_proc = self.kernel32.OpenProcess(
                self.PROCESS_QUERY_LIMITED_INFORMATION | self.PROCESS_SET_QUOTA, False, pid
            )
            if h_proc:
                if self.psapi.EmptyWorkingSet(h_proc):
                    trimmed += 1
                self.kernel32.CloseHandle(h_proc)
        return trimmed

    def arrange_roblox_windows(self, width: int = 800, height: int = 600) -> int:
        """
        Arrange all Roblox windows into a clean grid on the monitor where the
        mouse cursor is currently located (default 800x600, or 320x240 in Tiny Window mode).
        """
        if not self.is_windows:
            return 0
        windows = self._enum_roblox_windows()
        count = len(windows)
        if count == 0:
            return 0

        pt = _POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        h_mon = self.user32.MonitorFromPoint(pt, self.MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not self.user32.GetMonitorInfoW(h_mon, ctypes.byref(mi)):
            return 0

        work = mi.rcWork
        offset_left, offset_right, offset_top, offset_bottom = -5, 10, 0, 30
        min_w, min_h = max(160, int(width)), max(120, int(height))

        area_l = work.left + offset_left
        area_r = work.right - offset_right
        area_t = work.top + offset_top
        area_b = work.bottom - offset_bottom

        tw = area_r - area_l
        th = area_b - area_t

        if min_w <= 400:
            # Compact side-by-side tiling for Tiny Window mode
            cols = max(1, min(count, tw // (min_w + 6)))
            h_gap = 6.0
            v_gap = 6.0
        else:
            cols = math.ceil(math.sqrt(count))
            rows = math.ceil(count / cols)
            h_gap = (tw - (cols * min_w)) / (cols - 1) if cols > 1 else 0.0
            v_gap = (th - (rows * min_h)) / (rows - 1) if rows > 1 else 0.0

        restored_any = False
        for hwnd, _ in windows:
            if self.user32.IsIconic(hwnd):
                self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                restored_any = True
        if restored_any and (min_w < 800 or min_h < 600):
            # Allow Windows/DWM to finish un-minimizing before SWP_NOSENDCHANGING resize
            time.sleep(0.06)

        flags = self.SWP_NOZORDER | self.SWP_NOACTIVATE
        if min_w < 800 or min_h < 600:
            # SWP_NOSENDCHANGING suppresses WM_WINDOWPOSCHANGING so Roblox's 800x600 min-size clamp doesn't block resize
            flags |= self.SWP_NOSENDCHANGING

        for idx, (hwnd, _) in enumerate(windows):
            c_col = idx % cols
            c_row = idx // cols
            pos_x = int(area_l + (c_col * min_w) + (c_col * h_gap))
            pos_y = int(area_t + (c_row * min_h) + (c_row * v_gap))
            self.user32.SetWindowPos(hwnd, 0, pos_x, pos_y, min_w, min_h, flags)
        return count

    def _focus_window(self, hwnd):
        """Reliably bring a window to foreground using AttachThreadInput when needed."""
        fg = self.user32.GetForegroundWindow()
        if fg and int(fg) == int(hwnd):
            return
        cur_tid = self.kernel32.GetCurrentThreadId()
        fg_tid = self.user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = self.user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(self.user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(self.user32.AttachThreadInput(cur_tid, tgt_tid, True))
            self.user32.BringWindowToTop(hwnd)
            self.user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                self.user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                self.user32.AttachThreadInput(cur_tid, fg_tid, False)

    def _send_esc_input(self):
        scan = self.user32.MapVirtualKeyW(self.VK_ESCAPE, 0)
        inputs = (_INPUT * 2)()
        inputs[0].type = self.INPUT_KEYBOARD
        inputs[0].u.ki.wVk = self.VK_ESCAPE
        inputs[0].u.ki.wScan = scan
        inputs[0].u.ki.dwFlags = 0
        inputs[1].type = self.INPUT_KEYBOARD
        inputs[1].u.ki.wVk = self.VK_ESCAPE
        inputs[1].u.ki.wScan = scan
        inputs[1].u.ki.dwFlags = self.KEYEVENTF_KEYUP
        self.user32.SendInput(2, ctypes.byref(inputs), ctypes.sizeof(_INPUT))

    def _is_hwnd_focused(self, hwnd) -> bool:
        if not self.is_windows or not hwnd or not hasattr(self, "user32"):
            return False
        fg = int(self.user32.GetForegroundWindow() or 0)
        if not fg:
            return False
        if fg == int(hwnd):
            return True
        get_anc = getattr(self.user32, "GetAncestor", None)
        if callable(get_anc):
            try:
                fg_root = int(get_anc(fg, 2) or fg)
                tgt_root = int(get_anc(hwnd, 2) or hwnd)
                return fg_root == tgt_root
            except Exception:
                return False
        return False

    def anti_afk_roblox(self, mode: str = "normal", skip_hwnds=None) -> int:
        """
        Anti-AFK across Roblox windows (ported from Tab Manager):
        - mode='fast': 2x Esc per window
        - mode='normal' (10-min timer): 4x Esc per window
        Briefly restores minimized windows, verifies foreground focus before sending Esc so
        other apps never receive stray Esc presses, re-minimizes, and restores previous focus.
        Optional `skip_hwnds` excludes windows currently driven by a foreground macro.
        Returns the number of windows handled, or -1 if a previous run is still busy.
        """
        if not self.is_windows:
            return 0
        if not self._maint_lock.acquire(blocking=False):
            return -1  # Already running
        prev_fg = self.user32.GetForegroundWindow()
        focused_any = False
        handled = 0
        skip_set = {int(h) for h in (skip_hwnds or ())}
        try:
            windows = [(h, p) for h, p in self._enum_roblox_windows() if int(h) not in skip_set]
            if not windows:
                return 0

            pre_delay = 0.05
            esc_delay = 0.10
            esc_count = 2 if mode == "fast" else 4

            clients = [(hwnd, pid, bool(self.user32.IsIconic(hwnd))) for hwnd, pid in windows]
            for hwnd, _, was_min in clients:
                if not self.user32.IsWindow(hwnd):
                    continue
                if was_min:
                    self.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    time.sleep(0.05)
                    for _ in range(3):
                        if not self.user32.IsIconic(hwnd):
                            break
                        time.sleep(0.03)
                self._focus_window(hwnd)
                time.sleep(pre_delay)
                if not self._is_hwnd_focused(hwnd):
                    # Focus refused (e.g. foreground lock or elevated window) -> never send Esc to wrong app
                    if was_min and self.user32.IsWindow(hwnd):
                        self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                    continue
                focused_any = True
                # Send an even number of Esc presses (2 or 4) so the Roblox menu opens and
                # closes cleanly; stop immediately if focus is lost mid-sequence.
                sent_any = False
                for _ in range(esc_count):
                    if not self._is_hwnd_focused(hwnd):
                        break
                    self._send_esc_input()
                    sent_any = True
                    time.sleep(esc_delay)
                if sent_any:
                    handled += 1
                if was_min and self.user32.IsWindow(hwnd):
                    self.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE

            return handled
        finally:
            # Hand focus back to whatever the user was doing (if it still exists).
            if focused_any and prev_fg and self.user32.IsWindow(prev_fg):
                try:
                    self._focus_window(prev_fg)
                except Exception:  # the user's window may have closed
                    pass
            self._maint_lock.release()

    def get_process_cmdline(self, pid: int) -> str:
        """Read command line of a process via NtQueryInformationProcess (no admin needed for same-user procs)."""
        if not self.is_windows:
            return ""
        cache = getattr(self._tls, "cache", None)
        if cache is not None and pid in cache["cmdlines"]:
            return cache["cmdlines"][pid]
        h_proc = self.kernel32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h_proc:
            if cache is not None:
                cache["cmdlines"][pid] = ""
            return ""
        result = ""
        try:
            buf_size = 8192
            for _ in range(4):
                buf = ctypes.create_string_buffer(buf_size)
                ret_len = wintypes.ULONG(0)
                status = self.ntdll.NtQueryInformationProcess(
                    h_proc, self.ProcessCommandLineInformation, buf, buf_size, ctypes.byref(ret_len)
                )
                if status == 0:
                    us = _UNICODE_STRING.from_buffer_copy(buf)
                    if us.Buffer and us.Length > 0:
                        result = ctypes.wstring_at(us.Buffer, us.Length // 2)
                    break
                if status == self.STATUS_INFO_LENGTH_MISMATCH:
                    buf_size = max(buf_size * 2, ret_len.value + 512)
                else:
                    break
        finally:
            self.kernel32.CloseHandle(h_proc)
        if cache is not None:
            cache["cmdlines"][pid] = result
        return result

    @staticmethod
    def _parse_crashhandler_cmdline(cmdline: str):
        """
        Extract (roblox_pid, [log_paths]) from a RobloxCrashHandler.exe command line.
        Roblox spawns a Crashpad handler per client with `--annotation=PID=<pid>` and
        `--attachment=<name>=<path_to_log>`, letting us map PID -> log file without ever
        opening RobloxPlayerBeta.exe with PROCESS_DUP_HANDLE.
        """
        if not cmdline:
            return None, []
        pid_m = re.search(r"--annotation=PID=(\d+)\b", cmdline, re.IGNORECASE)
        if not pid_m:
            return None, []
        roblox_pid = int(pid_m.group(1))
        paths = []
        for m in re.finditer(r'--attachment=[^=\s]+=(?:"([^"]+\.log)"|([^\s"]+\.log))', cmdline, re.IGNORECASE):
            fp = (m.group(1) or m.group(2) or "").strip()
            if fp and fp not in paths:
                paths.append(fp)
        return roblox_pid, paths

    def _enum_crashhandler_log_map(self) -> dict:
        """Return {roblox_pid: [log_path, ...]} by inspecting running RobloxCrashHandler.exe command lines."""
        if not self.is_windows:
            return {}
        cache = getattr(self._tls, "cache", None)
        if cache is not None and "log_map" in cache:
            return cache["log_map"]
        _, ch_pids = self._snapshot_roblox_and_crashhandlers()

        log_map = {}
        for ch_pid in ch_pids:
            cmd = self.get_process_cmdline(ch_pid)
            rbx_pid, paths = self._parse_crashhandler_cmdline(cmd)
            if rbx_pid and paths:
                existing = [p for p in paths if os.path.isfile(p)]
                if existing:
                    log_map.setdefault(rbx_pid, []).extend(existing)
        if cache is not None:
            cache["log_map"] = log_map
        return log_map

    def get_process_open_log_files(self, pid: int) -> list:
        """Return active Roblox .log file(s) for `pid` via its RobloxCrashHandler.exe (no handle duplication)."""
        if not self.is_windows or not pid:
            return []
        return self._enum_crashhandler_log_map().get(int(pid), [])

    @staticmethod
    def _log_matches_account(text: str, tracker_id: str = "", user_id: str = "") -> bool:
        """
        Check whether a Roblox client log belongs to a specific account using only
        client-specific identifiers (`browserTrackerId` / `rbxuid` / local `userid`),
        never bare usernames (other players' usernames appear in the same server's logs).
        """
        if not text:
            return False
        if tracker_id and tracker_id in text:
            return True
        if user_id:
            uid_esc = re.escape(str(user_id).strip())
            if uid_esc and re.search(
                rf'(?:\brbxuid={uid_esc}\b|"?userid"?\s*[:=]\s*["\']?{uid_esc}\b)',
                text,
                re.IGNORECASE,
            ):
                return True
        return False

    # Fast path for _log_matches_account, used by the per-account status scan. A scan cycle checks
    # every account against every client log; re-running the user-id regex for each pair cost
    # O(accounts x clients) passes over 256 KB (1.3 s per cycle with 20 clients). Instead, each log
    # is indexed once per cycle and an account check becomes a set lookup.
    _UID_KEYWORD_RE = re.compile(r"rbxuid|userid", re.IGNORECASE)
    _UID_AT_RE = re.compile(r'(?:\brbxuid=(\d+)\b|"?userid"?\s*[:=]\s*["\']?(\d+)\b)', re.IGNORECASE)
    _LONG_DIGITS_RE = re.compile(r"\d{8,}")

    @classmethod
    def _extract_log_user_ids(cls, text: str) -> frozenset:
        """Every user id that `_log_matches_account`'s user-id pattern would match in `text`.

        Each match of that pattern contains "rbxuid" or "userid", so the pattern only needs to be
        tried where one of those words starts (or one character earlier, for a leading quote).
        """
        ids = set()
        for kw in cls._UID_KEYWORD_RE.finditer(text):
            for start in (kw.start() - 1, kw.start()):
                if start < 0:
                    continue
                m = cls._UID_AT_RE.match(text, start)
                if m:
                    ids.add(m.group(1) or m.group(2))
        return frozenset(ids)

    def _log_snippet_matches(self, path: str, tracker_id: str = "", user_id: str = "") -> bool:
        """Same result as `_log_matches_account(_read_log_snippet(path), ...)`, indexed once per scan cycle."""
        text = self._read_log_snippet(path)
        if not text:
            return False
        cache = getattr(self._tls, "cache", None)
        index = cache.setdefault("log_index", {}).setdefault(path, {}) if cache is not None else {}
        if tracker_id:
            if tracker_id.isascii() and tracker_id.isdigit() and len(tracker_id) >= 8:
                # An all-digit id can only occur inside a run of digits.
                runs = index.get("runs")
                if runs is None:
                    runs = index["runs"] = tuple(set(self._LONG_DIGITS_RE.findall(text)))
                if any(tracker_id in run for run in runs):
                    return True
            elif tracker_id in text:
                return True
        uid = str(user_id or "").strip()
        if not uid:
            return False
        if uid.isascii() and uid.isdigit():
            ids = index.get("uids")
            if ids is None:
                ids = index["uids"] = self._extract_log_user_ids(text)
            return uid in ids
        return self._log_matches_account(text, user_id=uid)

    def _read_log_snippet(self, path: str, max_bytes: int = 262144) -> str:
        """
        Read up to `max_bytes` from a Roblox log file. For large logs (e.g. a warm-start
        tray process that sat idle for hours before joining a game), read both the head
        and tail halves so newly written login/join markers are never missed.
        """
        cache = getattr(self._tls, "cache", None)
        key = (path, max_bytes)
        if cache is not None and key in cache["log_snippets"]:
            return cache["log_snippets"][key]
        text = ""
        tail_bytes = None
        half = max_bytes // 2
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                if size <= max_bytes:
                    raw = f.read()
                    text = raw.decode("utf-8", errors="ignore")
                    tail_bytes = raw[-half:] if len(raw) > half else raw
                else:
                    head = f.read(half)
                    f.seek(max(half, size - half))
                    tail_bytes = f.read(half)
                    text = (head + b"\n" + tail_bytes).decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        if cache is not None:
            cache["log_snippets"][key] = text
            if tail_bytes is not None and half > 0 and (path, half) not in cache["log_tails"]:
                cache["log_tails"][(path, half)] = tail_bytes.decode("utf-8", errors="ignore")
        return text

    def find_roblox_pids_for_account(
        self, tracked_pids=None, tracker_id: str = "", user_id: str = "", exclude_pids=None
    ) -> list:
        """
        Robustly find active RobloxPlayerBeta.exe PIDs for a specific account using 3 layers:
        1) Tracked PIDs + child processes spawned by them (parent_pid in tracked_pids)
        2) Command line containing `browserTrackerId`
        3) Roblox `.log` file mapped via RobloxCrashHandler.exe containing `tracker_id` or local `user_id`
        The macOS backend (app/system/mac/window_utils.py) reuses this with its own process and log maps.
        """
        if not (self.is_windows or getattr(self, "is_mac", False)):
            return []
        with self.scan_cache():
            proc_map = self._enum_roblox_process_map()
            if not proc_map:
                return []

            excluded = set(exclude_pids or ())
            active_pids = set(proc_map.keys()) - excluded
            if not active_pids:
                return []
            tracked_set = set(tracked_pids or ()) - excluded
            matched = set()

            # Layer 1: Direct tracked PIDs + any descendant Roblox processes
            if tracked_set:
                matched.update(tracked_set & active_pids)
                changed = True
                known_parents = set(tracked_set) | matched
                while changed:
                    changed = False
                    for pid, ppid in proc_map.items():
                        if pid in active_pids and ppid in known_parents and pid not in matched:
                            matched.add(pid)
                            known_parents.add(pid)
                            changed = True

            # Layer 2: Command line browserTrackerId match
            if tracker_id:
                for pid in active_pids:
                    if pid in matched:
                        continue
                    if tracker_id in self.get_process_cmdline(pid):
                        matched.add(pid)

            # Layer 3: CrashHandler-mapped log file match across any unmatched Roblox processes
            # (only by tracker_id or local user_id; never bare username, which can match other players).
            # Scanning remaining active PIDs even when Layer 1 matched ensures a newly launched
            # healthy tab is still discovered if an older kicked tab is also open.
            remaining_pids = active_pids - matched
            if remaining_pids and (tracker_id or user_id):
                log_map = self._enum_crashhandler_log_map()
                for pid in remaining_pids:
                    for log_path in log_map.get(pid, ()):
                        if self._log_snippet_matches(log_path, tracker_id=tracker_id, user_id=user_id):
                            matched.add(pid)
                            break

            return sorted(matched)

    def terminate_roblox_pids(self, pids) -> list:
        """Terminate only currently active RobloxPlayerBeta.exe processes matching `pids`. Returns closed PIDs."""
        if not self.is_windows or not pids:
            return []
        active_roblox = set(self._enum_roblox_pids())
        closed = []
        for pid in sorted(set(pids)):
            if pid not in active_roblox:
                continue
            h_proc = self.kernel32.OpenProcess(self.PROCESS_TERMINATE, False, pid)
            if h_proc:
                try:
                    if self.kernel32.TerminateProcess(h_proc, 0):
                        closed.append(pid)
                finally:
                    self.kernel32.CloseHandle(h_proc)
        return closed

    def close_all_roblox(self) -> int:
        """Terminate all running RobloxPlayerBeta.exe processes."""
        return len(self.terminate_roblox_pids(self._enum_roblox_pids()))

    def cleanup_idle_tray_roblox(self, exclude_pids=None) -> list:
        """
        Terminate leftover idle Roblox `--launch-to-tray` helper processes (and logged-out
        Lua App login screens that never joined a game) without touching any active game.
        Only terminates a PID when its command line has `--launch-to-tray` AND its
        CrashHandler log confirms it has NOT joined a game and has NO authenticated user_id.
        """
        if not self.is_windows:
            return []
        excluded = set(exclude_pids or [])
        with self.scan_cache():
            rbx_pids = [p for p in self._enum_roblox_pids() if p not in excluded]
            if not rbx_pids:
                return []
            tray_pids = [p for p in rbx_pids if "--launch-to-tray" in self.get_process_cmdline(p).lower()]
            if not tray_pids:
                return []
            log_map = self._enum_crashhandler_log_map()
            idle_pids = []
            for pid in tray_pids:
                paths = log_map.get(pid) or []
                if not paths:
                    continue
                is_active_game = False
                for p in paths:
                    txt = self._read_log_snippet(p)
                    if re.search(r"Joining game|GameJoinLoadTime|\brbxuid=\d+|\"?userid\"?\s*[:=]\s*[\"']?\d+", txt, re.I):
                        is_active_game = True
                        break
                if not is_active_game:
                    idle_pids.append(pid)
        return self.terminate_roblox_pids(idle_pids)

    def close_roblox_pids_graceful(self, pids, cleanup_tray: bool = True) -> list:
        """
        Terminate matching Roblox client PIDs cleanly without triggering Roblox's
        WM_CLOSE stay-in-tray / returnToLuaApp login screen spawn, then optionally clean up
        any idle `--launch-to-tray` helper processes left behind.
        """
        if not self.is_windows or not pids:
            return []
        closed = self.terminate_roblox_pids(pids)
        if closed and cleanup_tray:
            self.cleanup_idle_tray_roblox()
        return closed

    # --- Error 773 Fix (Exclusive Lock on RobloxCookies.dat) ---
    @staticmethod
    def get_roblox_cookies_path() -> str:
        local_app = os.environ.get("LOCALAPPDATA", "")
        if not local_app:
            return ""
        return os.path.join(local_app, "Roblox", "LocalStorage", "RobloxCookies.dat")

    def is_773_fix_active(self) -> bool:
        return bool(self.cookies_lock_handle)

    def enable_773_fix(self, custom_path: str = None):
        """
        Acquire an exclusive Win32 file lock (dwShareMode=0) on RobloxCookies.dat
        to prevent multi-client cookie corruption / Error 773 teleports.
        """
        if not self.is_windows:
            return False, "Error 773 Fix is only supported on Windows."
        if self.cookies_lock_handle:
            return True, "Error 773 Fix active (RobloxCookies.dat locked)."

        path = custom_path or self.get_roblox_cookies_path()
        if not path or not os.path.isfile(path):
            return False, "RobloxCookies.dat not found yet (launch Roblox once first)."

        handle = self.kernel32.CreateFileW(
            path,
            self.GENERIC_READ | self.GENERIC_WRITE,
            0,  # dwShareMode = 0 (exclusive lock)
            None,
            self.OPEN_EXISTING,
            self.FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if not handle or handle == self.INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            if err == 32:
                return False, "RobloxCookies.dat is currently in use (close Roblox or another launcher, then retry)."
            return False, f"Failed to lock RobloxCookies.dat (WinError {err})."

        self.cookies_lock_handle = handle
        self.cookies_lock_path = path
        return True, "Error 773 Fix active (RobloxCookies.dat locked)."

    def disable_773_fix(self):
        if self.is_windows and self.cookies_lock_handle:
            try:
                self.kernel32.CloseHandle(self.cookies_lock_handle)
            except Exception:  # already closed
                pass
            self.cookies_lock_handle = None
            self.cookies_lock_path = ""

    # --- Roblox Log Disconnect Detection (for Auto-Relaunch Watcher) ---
    def _read_log_tail(self, path: str, max_bytes: int = 131072) -> str:
        cache = getattr(self._tls, "cache", None)
        key = (path, max_bytes)
        if cache is not None and key in cache["log_tails"]:
            return cache["log_tails"][key]
        text = ""
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as f:
                if size > max_bytes:
                    f.seek(size - max_bytes)
                text = f.read().decode("utf-8", errors="ignore")
        except Exception:
            text = ""
        if cache is not None:
            cache["log_tails"][key] = text
        return text

    @staticmethod
    def detect_disconnect_in_log_text(text: str):
        """
        Inspect a Roblox client log tail and determine whether the client has
        disconnected or returned to the Lua app AFTER its latest game join.
        Returns (is_disconnected: bool, reason: str).
        """
        if not text:
            return False, ""
        join_matches = list(re.finditer(r"!\s*Joining game|GameJoinLoadTime|\[FLog::GameJoinUtil\]", text, re.IGNORECASE))
        last_join_pos = join_matches[-1].start() if join_matches else -1

        disc_patterns = [
            (r"Sending disconnect with reason:\s*([^\r\n]+)", "Disconnect"),
            (r"Connection lost[^\r\n]*", "Connection lost"),
            (r"Lost connection to the game server[^\r\n]*", "Lost connection"),
            (r"returnToLuaApp:[^\r\n]*", "Returned to Roblox App"),
            (r"ErrorPrompt[^\r\n]*(?:Disconnected|Kick|Same account|Error Code:\s*\d+)[^\r\n]*", "Error Prompt"),
        ]
        latest_pos = -1
        latest_reason = ""
        for pat, label in disc_patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                if m.start() > latest_pos:
                    latest_pos = m.start()
                    snippet = m.group(1).strip() if m.lastindex else m.group(0).strip()
                    latest_reason = f"{label}: {snippet[:60]}" if snippet else label

        if latest_pos > last_join_pos and latest_pos >= 0:
            return True, latest_reason
        return False, ""

    def check_process_log_disconnected(self, pid: int):
        """Check open Roblox .log file(s) of `pid` for disconnect / kick events."""
        if not self.is_windows or not pid:
            return False, ""
        for log_path in self.get_process_open_log_files(pid):
            tail = self._read_log_tail(log_path)
            disc, reason = self.detect_disconnect_in_log_text(tail)
            if disc:
                return True, reason
        return False, ""



def scan_session(win_utils):
    """Enter `win_utils.scan_cache()` if supported (gracefully no-ops for unit-test mocks)."""
    fn = getattr(win_utils, "scan_cache", None)
    if callable(fn):
        cm = fn()
        if hasattr(cm, "__enter__") and hasattr(cm, "__exit__"):
            return cm
    return contextlib.nullcontext()


def apply_dark_titlebar(window) -> bool:
    """Apply Windows 10/11 dark titlebar (DWMWA_USE_IMMERSIVE_DARK_MODE) to a Tk/Toplevel window."""
    if sys.platform != "win32":
        return False
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        val = ctypes.c_int(1)
        for attr in (20, 19):
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
            if res == 0:
                return True
    except Exception:  # older Windows has no dark title bar: keep the default
        pass
    return False
