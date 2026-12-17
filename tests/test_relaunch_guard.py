"""Crash breaker, pause tracker and Roblox-update detection (app/core/relaunch_guard.py)."""

import unittest

from app.core.relaunch_guard import (
    PauseTracker,
    RelaunchBreaker,
    UpdateDetector,
    account_key,
    format_wait,
)

T0 = 1_000_000.0


def _acc(last_launch=0.0, uid="1", name="Alt1"):
    return {"user_id": uid, "username": name, "_last_launch_ts": last_launch}


class BreakerTests(unittest.TestCase):
    def setUp(self):
        self.b = RelaunchBreaker(free_retries=2, backoff=(120, 300), stable_secs=300)

    def _crash_cycle(self, acc, now):
        """One relaunch that reached Roblox: what the Watcher records, then the client starts."""
        allowed, wait, stopped = self.b.check(acc, now)
        if not allowed:
            return False, wait, stopped
        self.b.record_attempt(acc, acc["_last_launch_ts"], now)
        acc["_last_launch_ts"] = now
        return True, 0.0, ""

    def test_first_relaunches_go_at_once_then_backoff_grows(self):
        acc = _acc(T0 - 1000)
        self.assertTrue(self._crash_cycle(acc, T0)[0])  # 1
        self.assertTrue(self._crash_cycle(acc, T0 + 30)[0])  # 2 (crashed after 30 s)
        allowed, wait, _ = self._crash_cycle(acc, T0 + 60)  # 3rd quick crash: must wait 120 s
        self.assertFalse(allowed)
        self.assertAlmostEqual(wait, 120 - 30)
        self.assertTrue(self._crash_cycle(acc, T0 + 30 + 120)[0])
        allowed, wait, _ = self._crash_cycle(acc, T0 + 150 + 10)  # 4th: the next step, 300 s
        self.assertFalse(allowed)
        self.assertAlmostEqual(wait, 300 - 10)
        self.assertTrue(self._crash_cycle(acc, T0 + 150 + 300)[0])
        allowed, wait, _ = self._crash_cycle(acc, T0 + 450 + 1)  # the last step repeats
        self.assertFalse(allowed)
        self.assertAlmostEqual(wait, 299)

    def test_a_stable_run_resets_the_count(self):
        acc = _acc(T0 - 1000)
        for t in (T0, T0 + 10, T0 + 140):
            self.assertTrue(self._crash_cycle(acc, t)[0])
        # Ran 10 minutes this time: next drop relaunches at once again.
        self.assertTrue(self._crash_cycle(acc, T0 + 140 + 600)[0])
        self.assertTrue(self._crash_cycle(acc, T0 + 140 + 610)[0])

    def test_launch_errors_count_even_without_a_new_launch_timestamp(self):
        acc = _acc(T0 - 5000)  # an error never stamps _last_launch_ts
        for t in (T0, T0 + 30):
            self.assertTrue(self.b.check(acc, t)[0])
            self.b.record_attempt(acc, acc["_last_launch_ts"], t)
        allowed, wait, _ = self.b.check(acc, T0 + 60)
        self.assertFalse(allowed)
        self.assertAlmostEqual(wait, 90)

    def test_forgive_all_clears_streaks_but_not_sign_outs(self):
        acc, out = _acc(T0 - 1000), _acc(T0 - 1000, uid="2", name="Alt2")
        for t in (T0, T0 + 10, T0 + 20):
            self._crash_cycle(acc, t)
        self.b.stop(out, "Signed out", T0)
        self.b.forgive_all()
        self.assertTrue(self.b.check(acc, T0 + 21)[0])
        self.assertEqual(self.b.check(out, T0 + 21), (False, 0.0, "Signed out"))

    def test_signed_out_until_launched_by_hand(self):
        acc = _acc(T0 - 1000)
        self.b.stop(acc, "Signed out", T0)
        self.assertTrue(self.b.is_stopped(acc))
        self.assertEqual(self.b.check(acc, T0 + 9999), (False, 0.0, "Signed out"))
        acc["_last_launch_ts"] = T0 + 50  # the user re-added it and launched it
        self.assertTrue(self.b.check(acc, T0 + 60)[0])
        self.assertFalse(self.b.is_stopped(acc))

    def test_backoff_notice_once_per_streak(self):
        acc = _acc(T0 - 1000)
        self._crash_cycle(acc, T0)
        self.assertFalse(self.b.take_backoff_notice(acc))
        self._crash_cycle(acc, T0 + 10)
        self.assertTrue(self.b.take_backoff_notice(acc))
        self.assertFalse(self.b.take_backoff_notice(acc))
        self._crash_cycle(acc, T0 + 10 + 2000)  # stable: new streak
        self._crash_cycle(acc, T0 + 2020)
        self.assertTrue(self.b.take_backoff_notice(acc))

    def test_accounts_are_kept_apart(self):
        a, b = _acc(T0 - 1000, uid="1", name="A"), _acc(T0 - 1000, uid="1", name="B")
        self.assertNotEqual(account_key(a), account_key(b))
        for t in (T0, T0 + 10, T0 + 20):
            self._crash_cycle(a, t)
        self.assertTrue(self.b.check(b, T0 + 21)[0])


class PauseAndUpdateTests(unittest.TestCase):
    def test_pause_tracker_reports_changes_once(self):
        p = PauseTracker()
        self.assertEqual(p.update("", T0), (False, "", 0.0))
        self.assertEqual(p.update("offline", T0), (True, "", 0.0))
        self.assertEqual(p.update("offline", T0 + 60), (False, "offline", 0.0))
        self.assertEqual(p.update("", T0 + 600), (True, "offline", 600.0))

    def test_long_pause_notice_once_per_pause(self):
        p = PauseTracker()
        p.update("updating", T0)
        self.assertFalse(p.take_long_pause_notice("updating", 600, T0 + 599))
        self.assertFalse(p.take_long_pause_notice("offline", 600, T0 + 700))  # another reason
        self.assertTrue(p.take_long_pause_notice("updating", 600, T0 + 600))
        self.assertFalse(p.take_long_pause_notice("updating", 600, T0 + 900))  # once
        p.update("", T0 + 1000)
        p.update("updating", T0 + 2000)  # a new pause can notify again
        self.assertTrue(p.take_long_pause_notice("updating", 600, T0 + 2600))

    def test_installer_means_updating_at_once(self):
        d = UpdateDetector()
        self.assertTrue(d.update({"RobloxPlayerInstaller.exe"}, T0))
        self.assertFalse(d.update(set(), T0 + 1))

    def test_launcher_counts_only_after_its_grace_time(self):
        d = UpdateDetector()
        self.assertFalse(d.update({"robloxplayerlauncher.exe"}, T0))
        self.assertFalse(d.update({"robloxplayerlauncher.exe"}, T0 + 10))
        self.assertTrue(d.update({"robloxplayerlauncher.exe"}, T0 + 30))
        self.assertFalse(d.update(set(), T0 + 31))
        self.assertFalse(d.update({"robloxplayerlauncher.exe"}, T0 + 40))  # timer restarted

    def test_format_wait(self):
        self.assertEqual(format_wait(45), "45s")
        self.assertEqual(format_wait(120), "2m")
        self.assertEqual(format_wait(121), "3m")
        self.assertEqual(format_wait(3600), "1h")
        self.assertEqual(format_wait(3900), "1h 5m")


if __name__ == "__main__":
    unittest.main()
