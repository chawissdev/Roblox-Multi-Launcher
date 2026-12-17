"""Auto-Relaunch Watcher guards (pure logic, no Tk): the crash breaker and the pause state.

Crash breaker: an account whose client keeps dying soon after each launch is relaunched less and
less often instead of every Watcher check: the first FREE_RETRIES relaunches go at once, the next
ones wait BACKOFF_SECS[0], [1], ... after the previous attempt (the last step repeats). A run that
lasted STABLE_SECS counts as healthy and starts the count again. A signed-out account (cookie
rejected with HTTP 401) is stopped until it is launched by hand again: retrying can't fix it.

Pause: while the internet or Roblox is down, or Roblox is installing an update, the Watcher
relaunches nothing (and closes nothing). Relaunch attempts during an outage would only fail, and
the disconnects an outage causes say nothing about the account, so the breaker forgets them.
"""

import time
from dataclasses import dataclass

FREE_RETRIES = 2
BACKOFF_SECS = (120, 300, 900, 1800)
STABLE_SECS = 300

PAUSE_OFFLINE = "offline"
PAUSE_ROBLOX_DOWN = "roblox_down"
PAUSE_UPDATING = "updating"

# Row status of an account whose cookie Roblox rejected (Watcher, startup sign-in check, table colours).
SIGNED_OUT_STATUS = "Signed out ✕"

PAUSE_TEXT = {
    PAUSE_OFFLINE: "no internet connection",
    PAUSE_ROBLOX_DOWN: "Roblox is not responding",
    PAUSE_UPDATING: "Roblox is installing an update",
}
PAUSE_STATUS = {
    PAUSE_OFFLINE: "Waiting: offline",
    PAUSE_ROBLOX_DOWN: "Waiting: Roblox down",
    PAUSE_UPDATING: "Waiting: update",
}


def account_key(acc: dict) -> str:
    """Stable key for an account: user ID and username (two rows for one user stay separate)."""
    return f"{acc.get('user_id') or ''}:{acc.get('username', '')}"


def format_wait(seconds: float) -> str:
    """'45s', '3m', '1h 5m'."""
    s = max(0, int(round(seconds)))
    if s < 60:
        return f"{s}s"
    m = (s + 59) // 60
    if m < 60:
        return f"{m}m"
    return f"{m // 60}h {m % 60}m" if m % 60 else f"{m // 60}h"


@dataclass
class _BreakerState:
    streak: int = 0  # relaunches in a row whose previous run did not last STABLE_SECS
    last_attempt_ts: float = 0.0  # last relaunch attempt that reached Roblox (ok or failed)
    drop_seen_ts: float = 0.0  # when the Watcher first found this run dropped (measures how long it ran)
    stopped_reason: str = ""  # set when retrying can't help (signed out)
    stopped_ts: float = 0.0
    notified_backoff: bool = False  # the "backing off" notice was sent for the current streak


class RelaunchBreaker:
    """Per-account relaunch limiter. Used by the Watcher worker (one check runs at a time)."""

    def __init__(self, free_retries: int = FREE_RETRIES, backoff=BACKOFF_SECS, stable_secs: float = STABLE_SECS):
        self.free_retries = free_retries
        self.backoff = tuple(backoff)
        self.stable_secs = stable_secs
        self._states: dict = {}

    def _state(self, key: str) -> _BreakerState:
        st = self._states.get(key)
        if st is None:
            st = self._states[key] = _BreakerState()
        return st

    @staticmethod
    def _ref_ts(st: _BreakerState, last_launch_ts: float) -> float:
        return max(float(last_launch_ts or 0.0), st.last_attempt_ts)

    def _effective_streak(self, st: _BreakerState, now: float, last_launch_ts: float) -> int:
        """The streak so far, or 0 when the last run lasted STABLE_SECS. A run lasts from its launch
        until the drop was first seen; time spent waiting out a backoff afterwards doesn't count."""
        ref = self._ref_ts(st, last_launch_ts)
        if not ref:
            return 0
        if st.drop_seen_ts <= ref:
            st.drop_seen_ts = now
        return 0 if st.drop_seen_ts - ref >= self.stable_secs else st.streak

    def delay_for(self, attempt: int) -> float:
        """Seconds the `attempt`-th relaunch in a row (1-based) must wait after the previous attempt."""
        extra = attempt - self.free_retries
        if extra <= 0 or not self.backoff:
            return 0.0
        return float(self.backoff[min(extra - 1, len(self.backoff) - 1)])

    def check(self, acc: dict, now: float = None) -> tuple:
        """`(allowed, wait_seconds, stopped_reason)` for relaunching `acc` now."""
        now = time.time() if now is None else now
        key = account_key(acc)
        st = self._state(key)
        last_launch = float(acc.get("_last_launch_ts") or 0.0)
        if st.stopped_reason:
            if last_launch <= st.stopped_ts:
                return False, 0.0, st.stopped_reason
            # Launched by hand since it was stopped (new cookie?): start from scratch.
            st = self._states[key] = _BreakerState()
        attempt = self._effective_streak(st, now, last_launch) + 1
        wait = self.delay_for(attempt) - (now - self._ref_ts(st, last_launch))
        if wait > 0:
            return False, wait, ""
        return True, 0.0, ""

    def record_attempt(self, acc: dict, prev_launch_ts: float, now: float = None) -> int:
        """Count a relaunch that reached Roblox (launched, or failed with an answer). Returns the streak."""
        now = time.time() if now is None else now
        st = self._state(account_key(acc))
        streak = self._effective_streak(st, now, prev_launch_ts) + 1
        if streak <= self.free_retries:
            st.notified_backoff = False
        st.streak = streak
        st.last_attempt_ts = now
        return streak

    def take_backoff_notice(self, acc: dict) -> bool:
        """True once per streak, when the account first has to wait: time to tell the user."""
        st = self._state(account_key(acc))
        if st.streak >= self.free_retries and not st.notified_backoff and not st.stopped_reason:
            st.notified_backoff = True
            return True
        return False

    def stop(self, acc: dict, reason: str, now: float = None) -> None:
        st = self._state(account_key(acc))
        st.stopped_reason = reason
        st.stopped_ts = time.time() if now is None else now

    def is_stopped(self, acc: dict) -> bool:
        """Held back for good (signed out), and not launched by hand since it was stopped."""
        st = self._states.get(account_key(acc))
        if not (st and st.stopped_reason):
            return False
        return float(acc.get("_last_launch_ts") or 0.0) <= st.stopped_ts

    def forgive_all(self) -> None:
        """Forget crash streaks (an outage caused them); signed-out stops stay."""
        for st in self._states.values():
            st.streak = 0
            st.last_attempt_ts = 0.0
            st.drop_seen_ts = 0.0
            st.notified_backoff = False


class PauseTracker:
    """Remembers why the Watcher is paused, so each change is reported once."""

    def __init__(self):
        self.reason = ""
        self.since = 0.0
        self._long_noticed = False

    def update(self, reason: str, now: float = None) -> tuple:
        """Set the current pause reason ("" = not paused). Returns `(changed, previous, paused_secs)`."""
        now = time.time() if now is None else now
        prev = self.reason
        if reason == prev:
            return False, prev, 0.0
        paused_secs = (now - self.since) if prev else 0.0
        self.reason = reason
        self.since = now if reason else 0.0
        self._long_noticed = False
        return True, prev, paused_secs

    def take_long_pause_notice(self, reason: str, min_secs: float, now: float = None) -> bool:
        """True once per pause, when it has been paused for `reason` at least `min_secs`."""
        now = time.time() if now is None else now
        if self.reason != reason or self._long_noticed or now - self.since < min_secs:
            return False
        self._long_noticed = True
        return True


class UpdateDetector:
    """Roblox installing an update: its installer is running, or its launcher stays open for a while.

    RobloxPlayerLauncher also runs for a few seconds on every normal launch, so it only counts once
    it has been seen for LAUNCHER_GRACE_SECS in a row.
    """

    LAUNCHER_GRACE_SECS = 25.0
    INSTALLER_NAMES = frozenset({"robloxplayerinstaller.exe", "robloxplayerinstallerbeta.exe"})
    LAUNCHER_NAMES = frozenset({"robloxplayerlauncher.exe", "robloxplayerlauncherbeta.exe"})

    def __init__(self):
        self._launcher_since = 0.0

    def update(self, procs, now: float = None) -> bool:
        now = time.time() if now is None else now
        names = {str(p).lower() for p in procs or ()}
        if names & self.INSTALLER_NAMES:
            return True
        if names & self.LAUNCHER_NAMES:
            if not self._launcher_since:
                self._launcher_since = now
            return now - self._launcher_since >= self.LAUNCHER_GRACE_SECS
        self._launcher_since = 0.0
        return False
