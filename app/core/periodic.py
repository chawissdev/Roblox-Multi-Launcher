"""Pure helpers for the "Every 10 minutes" tasks (Trim RAM, Anti-AFK) on the Watcher tab."""

import time

PERIODIC_INTERVAL_MS = 10 * 60 * 1000


def periodic_enabled(trim: bool, anti_afk: bool) -> bool:
    return bool(trim) or bool(anti_afk)


def periodic_status(trim: bool, anti_afk: bool, next_run_ts: float = None) -> str:
    """Short label such as "Trim RAM + Anti-AFK · next at 14:32", or "Off"."""
    tasks = [name for name, on in (("Trim RAM", trim), ("Anti-AFK", anti_afk)) if on]
    if not tasks:
        return "Off"
    text = " + ".join(tasks)
    if next_run_ts:
        text += " · next at " + time.strftime("%H:%M", time.localtime(next_run_ts))
    return text


def periodic_result_message(trimmed, afk_windows) -> str:
    """Status-bar text after a run. Pass None for a task that did not run; afk_windows=-1 means busy."""
    parts = []
    if afk_windows == -1:
        parts.append("Anti-AFK skipped (previous run still busy)")
    elif afk_windows:
        parts.append(f"Anti-AFK on {afk_windows} window(s)")
    if trimmed:
        parts.append(f"trimmed RAM for {trimmed} client(s)")
    if not parts:
        return "Every 10 min: no Roblox clients found."
    return "Every 10 min: " + ", ".join(parts) + "."
