"""Resource monitor on macOS: `/usr/sbin/sysctl`, `/usr/bin/vm_stat` and `/bin/ps`. Same API as SystemMonitor.

- Memory "used" = active + wired + compressed pages, close to Activity Monitor's "Memory Used".
- CPU figures come from `ps %cpu`, which macOS smooths over recent seconds (not an exact interval).
- macOS has no public CPU temperature API, so temperature is reported unavailable and the UI hides it.

Mock-tested only.
"""

from __future__ import annotations

import os
import re
import subprocess

SYSCTL = "/usr/sbin/sysctl"
VM_STAT = "/usr/bin/vm_stat"
PS = "/bin/ps"
TEMPERATURE_SOURCE = "Not available on macOS"


def _run(args, timeout: float = 5.0) -> str:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout or ""


def parse_vm_stat(text: str) -> dict:
    """{"page_size": bytes, "<field name>": pages} from `vm_stat` output."""
    out = {}
    m = re.search(r"page size of (\d+) bytes", text)
    out["page_size"] = int(m.group(1)) if m else 4096
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        value = value.strip().rstrip(".")
        if sep and value.isdigit():
            out[name.strip().strip('"').lower()] = int(value)
    return out


class MacSystemMonitor:
    has_cpu_temperature = False

    def __init__(self):
        self.is_windows = False
        self._cpu_count = max(1, os.cpu_count() or 1)
        self._temp_provider = "unavailable"
        self._last_temp = None
        self._last_temp_source = TEMPERATURE_SOURCE
        self._total_bytes = None

    def reset_deltas(self):
        return None  # ps reports smoothed values: nothing to reset

    def prune_stale_pids(self, active_pids: set):
        return None

    def _total_memory(self) -> int:
        if self._total_bytes is None:
            raw = _run([SYSCTL, "-n", "hw.memsize"]).strip()
            self._total_bytes = int(raw) if raw.isdigit() else 0
        return self._total_bytes

    def get_system_memory(self) -> tuple:
        """Return (used_gb, total_gb, percent)."""
        total = self._total_memory()
        if total <= 0:
            return 0.0, 0.0, 0
        stats = parse_vm_stat(_run([VM_STAT]))
        pages = sum(stats.get(k, 0) for k in ("pages active", "pages wired down", "pages occupied by compressor"))
        used = min(total, pages * stats["page_size"])
        gb = 1024 ** 3
        return used / gb, total / gb, int(round(used * 100 / total))

    def get_system_cpu_percent(self) -> float:
        total = 0.0
        for line in _run([PS, "-A", "-o", "%cpu="]).splitlines():
            try:
                total += float(line.strip().replace(",", "."))
            except ValueError:
                continue
        return max(0.0, min(100.0, total / self._cpu_count))

    def get_process_stats(self, pid: int) -> tuple:
        """Return (cpu_percent of the whole machine, ram_mb) for one PID."""
        if not pid:
            return 0.0, 0.0
        parts = _run([PS, "-o", "%cpu=", "-o", "rss=", "-p", str(int(pid))]).split()
        if len(parts) != 2:
            return 0.0, 0.0
        try:
            cpu = float(parts[0].replace(",", ".")) / self._cpu_count
            ram_mb = int(parts[1]) / 1024.0  # rss is in KiB
        except ValueError:
            return 0.0, 0.0
        return min(100.0, max(0.0, cpu)), ram_mb

    def query_cpu_temperature(self, force_retry: bool = False) -> tuple:
        return None, TEMPERATURE_SOURCE
