"""Pure, deterministic scheduler for interval and daily HH:MM macro triggers."""

from __future__ import annotations

import datetime
import time
from typing import Iterable

from app.core.macro_model import Macro, MIN_INTERVAL_SEC


class MacroScheduler:
    """Determines which scheduled macros are due at a given timestamp `now`.

    Policies:
    - Never stacks: if a macro ID is in `running_ids`, skip that trigger.
    - No catch-up bursts after PC sleep or clock jumps:
      * Interval: fires at most once per `due()` call and re-anchors to `now`.
      * Daily: fires only within the 60-second window of `HH:MM` and at most once
        per local calendar date (handles 23:59 -> 00:00 wrap cleanly).
    - Clock moving backwards re-anchors interval timers safely without firing.
    """

    def __init__(self, tz_local_fn=None):
        # Optional callable(ts) -> datetime.datetime for deterministic tests
        self._to_local_dt = tz_local_fn or (
            lambda ts: datetime.datetime.fromtimestamp(ts)
        )
        self._interval_anchor: dict[str, float] = {}
        self._daily_done_key: dict[str, tuple[str, str]] = {}

    def reset(self, macro_id: str | None = None) -> None:
        if macro_id is None:
            self._interval_anchor.clear()
            self._daily_done_key.clear()
        else:
            self._interval_anchor.pop(macro_id, None)
            self._daily_done_key.pop(macro_id, None)

    def arm(self, macros: Iterable[Macro], now: float) -> None:
        """Initialize interval anchors at `now` so interval macros wait one full period first."""
        for m in macros:
            if m.enabled and m.schedule.enabled and m.schedule.mode == "interval":
                self._interval_anchor.setdefault(m.id, float(now))

    def due(
        self,
        macros: Iterable[Macro],
        now: float,
        running_ids: set[str] | frozenset[str] | None = None,
    ) -> list[Macro]:
        """Return the list of macros due to start at timestamp `now`."""
        running = running_ids or frozenset()
        now_f = float(now)
        local_dt = self._to_local_dt(now_f)
        today_str = local_dt.strftime("%Y-%m-%d")
        active_ids: set[str] = set()
        triggered: list[Macro] = []

        for m in macros:
            active_ids.add(m.id)
            sched = m.schedule
            if not (m.enabled and sched.enabled):
                self._interval_anchor.pop(m.id, None)
                continue

            if sched.mode == "interval":
                interval = max(MIN_INTERVAL_SEC, int(sched.interval_sec))
                anchor = self._interval_anchor.get(m.id)
                if anchor is None:
                    # First time seen: anchor now so it waits one interval instead of firing immediately.
                    self._interval_anchor[m.id] = now_f
                    continue
                if now_f < anchor:
                    # System clock jumped backwards -> re-anchor cleanly.
                    self._interval_anchor[m.id] = now_f
                    continue
                if now_f - anchor >= interval:
                    self._interval_anchor[m.id] = now_f
                    if m.id not in running:
                        triggered.append(m)

            elif sched.mode == "daily":
                hh_s, mm_s = sched.daily_time.split(":")
                target_hh, target_mm = int(hh_s), int(mm_s)
                done_key = (today_str, sched.daily_time)
                if local_dt.hour == target_hh and local_dt.minute == target_mm:
                    if self._daily_done_key.get(m.id) != done_key:
                        self._daily_done_key[m.id] = done_key
                        if m.id not in running:
                            triggered.append(m)

        # Prune state for deleted macros
        for stale in list(self._interval_anchor.keys()):
            if stale not in active_ids:
                del self._interval_anchor[stale]
        for stale in list(self._daily_done_key.keys()):
            if stale not in active_ids:
                del self._daily_done_key[stale]

        return triggered

    def next_run_timestamp(self, macro: Macro, now: float) -> float | None:
        """Compute the next scheduled Unix timestamp for display, or None if disabled."""
        if not (macro.enabled and macro.schedule.enabled):
            return None
        now_f = float(now)
        sched = macro.schedule
        if sched.mode == "interval":
            interval = max(MIN_INTERVAL_SEC, int(sched.interval_sec))
            anchor = self._interval_anchor.get(macro.id, now_f)
            if anchor > now_f:
                anchor = now_f
            return anchor + interval
        if sched.mode == "daily":
            local_dt = self._to_local_dt(now_f)
            today_str = local_dt.strftime("%Y-%m-%d")
            hh_s, mm_s = sched.daily_time.split(":")
            cand = local_dt.replace(hour=int(hh_s), minute=int(mm_s), second=0, microsecond=0)
            if cand <= local_dt or self._daily_done_key.get(macro.id) == (today_str, sched.daily_time):
                cand = cand + datetime.timedelta(days=1)
            return cand.timestamp()
        return None

    def format_next_run(self, macro: Macro, now: float) -> str:
        ts = self.next_run_timestamp(macro, now)
        if ts is None:
            return "Off"
        return "Next at " + time.strftime("%H:%M", time.localtime(ts))
