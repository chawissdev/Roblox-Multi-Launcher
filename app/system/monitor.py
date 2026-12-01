"""Pure-stdlib Windows CPU, RAM, per-process metrics, and optional CPU temperature reader."""

import ctypes
import ctypes.wintypes as wintypes
import os
import subprocess
import sys
import time


if sys.platform == "win32":
    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]


def _filetime_to_int(ft) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class SystemMonitor:
    """Lightweight on-demand Win32 monitor for system & per-PID CPU/RAM + CPU Temp."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_VM_READ = 0x0010

    def __init__(self):
        self.is_windows = sys.platform == "win32"
        self._cpu_count = max(1, os.cpu_count() or 1)
        self._prev_sys_times = None
        self._prev_proc_times = {}  # pid -> (wall_ts, proc_100ns)
        self._temp_provider = None  # None (unknown), "lhm", "ohm", "acpi", or "unavailable"
        self._last_temp = None
        self._last_temp_source = ""

        if self.is_windows:
            self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.psapi = ctypes.WinDLL("psapi", use_last_error=True)

            self.kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
            self.kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL

            self.kernel32.GetSystemTimes.argtypes = [
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            self.kernel32.GetSystemTimes.restype = wintypes.BOOL

            self.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.kernel32.OpenProcess.restype = wintypes.HANDLE

            self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            self.kernel32.CloseHandle.restype = wintypes.BOOL

            self.kernel32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            self.kernel32.GetProcessTimes.restype = wintypes.BOOL

            self.psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
                wintypes.DWORD,
            ]
            self.psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    def reset_deltas(self):
        self._prev_sys_times = None
        self._prev_proc_times.clear()

    def get_system_memory(self) -> tuple:
        """Return (used_gb, total_gb, percent)."""
        if not self.is_windows:
            return 0.0, 0.0, 0
        mem = _MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if not self.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            return 0.0, 0.0, 0
        total_gb = mem.ullTotalPhys / (1024 ** 3)
        used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024 ** 3)
        return used_gb, total_gb, int(mem.dwMemoryLoad)

    def get_system_cpu_percent(self) -> float:
        """Return overall system CPU usage percentage (0.0 - 100.0) using GetSystemTimes delta."""
        if not self.is_windows:
            return 0.0
        idle_ft = wintypes.FILETIME()
        kernel_ft = wintypes.FILETIME()
        user_ft = wintypes.FILETIME()
        if not self.kernel32.GetSystemTimes(ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)):
            return 0.0

        idle = _filetime_to_int(idle_ft)
        kernel = _filetime_to_int(kernel_ft)
        user = _filetime_to_int(user_ft)
        curr = (idle, kernel, user)

        if self._prev_sys_times is None:
            self._prev_sys_times = curr
            return 0.0

        p_idle, p_kernel, p_user = self._prev_sys_times
        self._prev_sys_times = curr

        d_idle = idle - p_idle
        d_total = (kernel - p_kernel) + (user - p_user)
        if d_total <= 0:
            return 0.0
        busy = max(0.0, float(d_total - d_idle))
        return min(100.0, (busy / float(d_total)) * 100.0)

    def get_process_stats(self, pid: int) -> tuple:
        """Return (cpu_percent, ram_mb) for a single PID using pure Win32 APIs."""
        if not self.is_windows or not pid:
            return 0.0, 0.0
        h_proc = self.kernel32.OpenProcess(
            self.PROCESS_QUERY_LIMITED_INFORMATION | self.PROCESS_VM_READ, False, int(pid)
        )
        if not h_proc:
            h_proc = self.kernel32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h_proc:
            return 0.0, 0.0

        ram_mb = 0.0
        cpu_pct = 0.0
        try:
            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            if self.psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                ram_mb = pmc.WorkingSetSize / (1024.0 * 1024.0)

            c_ft = wintypes.FILETIME()
            e_ft = wintypes.FILETIME()
            k_ft = wintypes.FILETIME()
            u_ft = wintypes.FILETIME()
            if self.kernel32.GetProcessTimes(
                h_proc, ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)
            ):
                now = time.perf_counter()
                proc_100ns = _filetime_to_int(k_ft) + _filetime_to_int(u_ft)
                prev = self._prev_proc_times.get(pid)
                self._prev_proc_times[pid] = (now, proc_100ns)
                if prev is not None:
                    dt = now - prev[0]
                    dp_sec = (proc_100ns - prev[1]) / 1e7
                    if dt > 0.05 and dp_sec >= 0:
                        cpu_pct = min(100.0, (dp_sec / (dt * self._cpu_count)) * 100.0)
        finally:
            self.kernel32.CloseHandle(h_proc)

        return cpu_pct, ram_mb

    def prune_stale_pids(self, active_pids: set):
        for pid in list(self._prev_proc_times.keys()):
            if pid not in active_pids:
                self._prev_proc_times.pop(pid, None)

    def _run_ps_one_liner(self, script: str, timeout: float = 5.0) -> str:
        if not self.is_windows:
            return ""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=flags,
            )
            if res.returncode == 0:
                return (res.stdout or "").strip()
        except Exception:
            pass
        return ""

    def query_cpu_temperature(self, force_retry: bool = False) -> tuple:
        """
        Query overall CPU temperature (°C) on Windows.
        1) LibreHardwareMonitor / OpenHardwareMonitor WMI (most accurate, works non-admin once LHM/OHM runs)
        2) Win32_PerfFormattedData_Counters_ThermalZoneInformation (root/cimv2 — works WITHOUT Admin on many PCs/laptops!)
        3) MSAcpi_ThermalZoneTemperature (root/wmi — works when running as Admin)
        Returns (temp_c: float | None, source_label: str).
        """
        if not self.is_windows:
            return None, "Windows only"
        if force_retry:
            self._temp_provider = None
        if self._temp_provider == "unavailable":
            return None, "No sensor (open LibreHardwareMonitor or run as Admin)"

        providers = {
            "lhm": (
                "LibreHardwareMonitor",
                "$s = Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction Stop "
                "| Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU Package|Core \\(Tctl|CPU Core|CPU' } "
                "| Select-Object -First 1; if ($s) { [math]::Round($s.Value, 1) }",
            ),
            "ohm": (
                "OpenHardwareMonitor",
                "$s = Get-CimInstance -Namespace root/OpenHardwareMonitor -ClassName Sensor -ErrorAction Stop "
                "| Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU Package|CPU Core|CPU' } "
                "| Select-Object -First 1; if ($s) { [math]::Round($s.Value, 1) }",
            ),
            "perf_tz": (
                "Thermal Zone",
                "$zones = Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop; "
                "$vals = foreach ($z in $zones) { "
                "  $c = if ($z.HighPrecisionTemperature -gt 2000) { ($z.HighPrecisionTemperature / 10.0) - 273.15 } "
                "       elseif ($z.Temperature -gt 200) { $z.Temperature - 273.15 } else { $null }; "
                "  if ($c -ne $null -and $c -ge 15 -and $c -le 120) { [PSCustomObject]@{ Name=$z.Name; C=[math]::Round($c,1) } } "
                "}; "
                "$pick = ($vals | Where-Object { $_.Name -match 'CPU|PKG|SOC|THRM|TZ0' } | Select-Object -First 1); "
                "if (-not $pick) { $pick = ($vals | Sort-Object C -Descending | Select-Object -First 1) }; "
                "if ($pick) { $pick.C }",
            ),
            "acpi": (
                "ACPI ThermalZone",
                "$zones = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop; "
                "$vals = foreach ($t in $zones) { "
                "  if ($t.CurrentTemperature -gt 2000) { "
                "    $c = ($t.CurrentTemperature / 10.0) - 273.15; "
                "    if ($c -ge 15 -and $c -le 120) { [math]::Round($c, 1) } "
                "  } "
                "}; "
                "$pick = ($vals | Sort-Object -Descending | Select-Object -First 1); "
                "if ($pick) { $pick }",
            ),
        }

        # Fast single-provider re-poll once we know which provider works
        if self._temp_provider in providers:
            label, cmd = providers[self._temp_provider]
            out = self._run_ps_one_liner(cmd, timeout=4.0)
            if out:
                try:
                    val = float(out.splitlines()[0].strip())
                    if 5.0 <= val <= 125.0:
                        self._last_temp = val
                        self._last_temp_source = label
                        return val, label
                except ValueError:
                    pass
            # Provider stopped responding; fall through to re-probe once
            self._temp_provider = None

        # Combined single PowerShell invocation to probe all providers (avoids 4x startup delay)
        probe_script = (
            "try { "
            "  $s = Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction Stop "
            "  | Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU Package|Core \\(Tctl|CPU Core|CPU' } "
            "  | Select-Object -First 1; "
            "  if ($s -and $s.Value -gt 5) { Write-Output ('lhm|' + [math]::Round($s.Value, 1)); exit 0 } "
            "} catch {}; "
            "try { "
            "  $s = Get-CimInstance -Namespace root/OpenHardwareMonitor -ClassName Sensor -ErrorAction Stop "
            "  | Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU Package|CPU Core|CPU' } "
            "  | Select-Object -First 1; "
            "  if ($s -and $s.Value -gt 5) { Write-Output ('ohm|' + [math]::Round($s.Value, 1)); exit 0 } "
            "} catch {}; "
            "try { "
            "  $zones = Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop; "
            "  $vals = foreach ($z in $zones) { "
            "    $c = if ($z.HighPrecisionTemperature -gt 2000) { ($z.HighPrecisionTemperature / 10.0) - 273.15 } "
            "         elseif ($z.Temperature -gt 200) { $z.Temperature - 273.15 } else { $null }; "
            "    if ($c -ne $null -and $c -ge 15 -and $c -le 120) { [PSCustomObject]@{ Name=$z.Name; C=[math]::Round($c,1) } } "
            "  }; "
            "  $pick = ($vals | Where-Object { $_.Name -match 'CPU|PKG|SOC|THRM|TZ0' } | Select-Object -First 1); "
            "  if (-not $pick) { $pick = ($vals | Sort-Object C -Descending | Select-Object -First 1) }; "
            "  if ($pick) { Write-Output ('perf_tz|' + $pick.C); exit 0 } "
            "} catch {}; "
            "try { "
            "  $zones = Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop; "
            "  $vals = foreach ($t in $zones) { "
            "    if ($t.CurrentTemperature -gt 2000) { "
            "      $c = ($t.CurrentTemperature / 10.0) - 273.15; "
            "      if ($c -ge 15 -and $c -le 120) { [math]::Round($c, 1) } "
            "    } "
            "  }; "
            "  $pick = ($vals | Sort-Object -Descending | Select-Object -First 1); "
            "  if ($pick) { Write-Output ('acpi|' + $pick); exit 0 } "
            "} catch {};"
        )
        out = self._run_ps_one_liner(probe_script, timeout=7.0)
        if out and "|" in out:
            key, val_s = out.splitlines()[0].strip().split("|", 1)
            if key in providers:
                try:
                    val = float(val_s)
                    if 5.0 <= val <= 125.0:
                        self._temp_provider = key
                        self._last_temp = val
                        self._last_temp_source = providers[key][0]
                        return val, providers[key][0]
                except ValueError:
                    pass

        self._temp_provider = "unavailable"
        self._last_temp = None
        self._last_temp_source = "No sensor (open LibreHardwareMonitor or run as Admin)"
        return None, self._last_temp_source
