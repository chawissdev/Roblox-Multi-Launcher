"""Unit tests for MacroScheduler (interval, daily HH:MM, midnight wrap, sleep skip, no stacking)."""

import datetime
import unittest

from app.core.macro_model import Macro, MacroSchedule
from app.core.macro_scheduler import MacroScheduler


def _dt_ts(year, month, day, hour, minute, second=0) -> float:
    return datetime.datetime(year, month, day, hour, minute, second, tzinfo=datetime.timezone.utc).timestamp()


def _utc_scheduler() -> MacroScheduler:
    return MacroScheduler(
        tz_local_fn=lambda ts: datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
    )


class MacroSchedulerTests(unittest.TestCase):
    def test_interval_waits_full_period_and_no_catchup_after_sleep(self):
        sched = _utc_scheduler()
        m = Macro(
            name="Every10s",
            schedule=MacroSchedule(enabled=True, mode="interval", interval_sec=10),
        )
        t0 = _dt_ts(2026, 12, 3, 10, 0, 0)
        # First call anchors at t0
        self.assertEqual(sched.due([m], t0), [])
        self.assertEqual(sched.due([m], t0 + 9.9), [])
        self.assertEqual([x.id for x in sched.due([m], t0 + 10.0)], [m.id])

        # PC sleeps for 1 hour -> fires at most ONCE, not 360 times
        self.assertEqual([x.id for x in sched.due([m], t0 + 3610.0)], [m.id])
        self.assertEqual(sched.due([m], t0 + 3615.0), [])

    def test_interval_clock_backwards_reanchors_cleanly(self):
        sched = _utc_scheduler()
        m = Macro(
            name="Every10s",
            schedule=MacroSchedule(enabled=True, mode="interval", interval_sec=10),
        )
        t0 = _dt_ts(2026, 12, 3, 10, 0, 0)
        sched.due([m], t0)
        # Clock moves back 60 seconds -> no trigger, re-anchors to t0 - 60
        self.assertEqual(sched.due([m], t0 - 60), [])
        self.assertEqual(sched.due([m], t0 - 51), [])
        self.assertEqual([x.id for x in sched.due([m], t0 - 50)], [m.id])

    def test_running_macro_skipped_without_stacking(self):
        sched = _utc_scheduler()
        m = Macro(
            name="Every5s",
            schedule=MacroSchedule(enabled=True, mode="interval", interval_sec=5),
        )
        t0 = _dt_ts(2026, 12, 3, 10, 0, 0)
        sched.due([m], t0)
        # Still running when due -> skipped and anchor moves to t0 + 5
        self.assertEqual(sched.due([m], t0 + 5, running_ids={m.id}), [])
        # Even after it finishes 1s later, does not fire immediately
        self.assertEqual(sched.due([m], t0 + 6, running_ids=set()), [])
        self.assertEqual([x.id for x in sched.due([m], t0 + 10, running_ids=set())], [m.id])

    def test_daily_runs_once_per_day_and_handles_midnight_wrap(self):
        sched = _utc_scheduler()
        m_late = Macro(
            name="Late",
            schedule=MacroSchedule(enabled=True, mode="daily", daily_time="23:59"),
        )
        m_zero = Macro(
            name="Midnight",
            schedule=MacroSchedule(enabled=True, mode="daily", daily_time="00:00"),
        )
        macros = [m_late, m_zero]

        self.assertEqual(sched.due(macros, _dt_ts(2026, 12, 3, 23, 58, 59)), [])
        self.assertEqual([x.id for x in sched.due(macros, _dt_ts(2026, 12, 3, 23, 59, 0))], [m_late.id])
        # Second tick in same minute must NOT re-trigger
        self.assertEqual(sched.due(macros, _dt_ts(2026, 12, 3, 23, 59, 30)), [])

        # Next day 00:00 triggers midnight macro once
        self.assertEqual([x.id for x in sched.due(macros, _dt_ts(2026, 12, 4, 0, 0, 5))], [m_zero.id])
        self.assertEqual(sched.due(macros, _dt_ts(2026, 12, 4, 0, 0, 45)), [])

        # Missed daily run after PC sleep (e.g., woke up at 00:05) -> skipped, no catch-up
        m_missed = Macro(
            name="Missed",
            schedule=MacroSchedule(enabled=True, mode="daily", daily_time="00:02"),
        )
        self.assertEqual(sched.due([m_missed], _dt_ts(2026, 12, 4, 0, 5, 0)), [])

        # Next day 23:59 triggers m_late again
        self.assertEqual([x.id for x in sched.due(macros, _dt_ts(2026, 12, 4, 23, 59, 10))], [m_late.id])


if __name__ == "__main__":
    unittest.main()
