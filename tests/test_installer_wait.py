"""Roblox runs one RobloxPlayerInstaller at a time: launches wait while it updates Roblox.

Without this, a batch launch during a Roblox update starts a second installer, which fails with
"Cannot continue installation because another RobloxPlayerInstaller is running."
"""

import unittest
from unittest import mock

from app.services import launcher_service as ls


class _Clock:
    """Fake `time` module for launcher_service: sleep() only moves the clock."""

    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, secs):
        self.now += secs


def _app(installer_until: float, clock: _Clock, pids_at: float = None):
    """An app whose Roblox installer runs until `installer_until` (fake time); a client PID
    shows up from `pids_at` on (never when None)."""
    app = mock.MagicMock()
    app.stop_flag = False
    app.accounts = []
    app.win_utils.roblox_updater_processes.side_effect = lambda: (
        {"robloxplayerinstaller.exe"} if clock.now < installer_until else set()
    )
    app.win_utils._enum_roblox_pids.side_effect = lambda: [4242] if pids_at is not None and clock.now >= pids_at else []
    app.win_utils.get_process_cmdline.return_value = ""
    return app


class InstallerRunningTests(unittest.TestCase):
    def test_detects_installer_and_bootstrapper_names(self):
        app = mock.MagicMock()
        for procs, expected in (
            ({"RobloxPlayerInstaller.exe"}, True),
            ({"robloxplayerlauncher.exe"}, True),
            ({"robloxplayerbeta.exe"}, False),
            (set(), False),
        ):
            app.win_utils.roblox_updater_processes.return_value = procs
            self.assertEqual(ls.roblox_installer_running(app), expected, procs)

    def test_backend_without_the_probe_counts_as_not_running(self):
        app = mock.MagicMock()
        app.win_utils = object()  # e.g. the macOS backend
        self.assertFalse(ls.roblox_installer_running(app))

    def test_odd_probe_answer_counts_as_not_running(self):
        app = mock.MagicMock()  # MagicMock returns a MagicMock, not a set
        self.assertFalse(ls.roblox_installer_running(app))


class WaitBeforeLaunchTests(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock()
        patcher = mock.patch.object(ls, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_installer_no_wait(self):
        app = _app(0, self.clock)
        acc = {"_status": "Idle"}
        self.assertEqual(ls._wait_for_roblox_installer(app, acc, "Alt", ""), 0.0)
        app._append_log.assert_not_called()

    def test_waits_until_the_update_is_done_and_restores_the_status(self):
        app = _app(self.clock.now + 42, self.clock)
        acc = {"_status": "Launching..."}
        waited = ls._wait_for_roblox_installer(app, acc, "Alt", "")
        self.assertGreaterEqual(waited, 42)
        self.assertLess(waited, 50)
        self.assertEqual(acc["_status"], "Launching...")
        self.assertIn("installing an update", app._append_log.call_args_list[0][0][0])

    def test_gives_up_after_the_timeout(self):
        app = _app(self.clock.now + 10_000, self.clock)
        waited = ls._wait_for_roblox_installer(app, {}, "Alt", "", timeout=30)
        self.assertGreaterEqual(waited, 30)
        self.assertLess(waited, 32)
        self.assertIn("Launching Alt anyway", app._append_log.call_args_list[-1][0][0])

    def test_stuck_installer_is_waited_out_only_once(self):
        # An installer left showing "another RobloxPlayerInstaller is running" until OK is clicked.
        app = _app(self.clock.now + 10_000, self.clock)
        first = ls._wait_for_roblox_installer(app, {}, "A", "", timeout=30)
        second = ls._wait_for_roblox_installer(app, {}, "B", "", timeout=30)
        self.assertGreaterEqual(first, 30)
        self.assertEqual(second, 0.0)
        self.assertIn("error dialog", app._append_log.call_args_list[-1][0][0])

    def test_waits_again_for_a_new_update_after_the_stuck_one_closed(self):
        app = _app(self.clock.now + 40, self.clock)
        ls._wait_for_roblox_installer(app, {}, "A", "", timeout=30)  # gives up, marks it stuck
        self.clock.now += 100  # the user clicked OK; the installer is gone
        self.assertFalse(ls.roblox_installer_running(app))
        until = self.clock.now + 15  # a new update starts
        app.win_utils.roblox_updater_processes.side_effect = lambda: (
            {"robloxplayerinstaller.exe"} if self.clock.now < until else set()
        )
        self.assertGreaterEqual(ls._wait_for_roblox_installer(app, {}, "B", ""), 15)

    def test_stop_button_ends_the_wait(self):
        app = _app(self.clock.now + 10_000, self.clock)
        orig_sleep = self.clock.sleep

        def sleep(secs):
            orig_sleep(secs)
            if self.clock.now > 1005:
                app.stop_flag = True

        self.clock.sleep = sleep
        waited = ls._wait_for_roblox_installer(app, {}, "Alt", "")
        self.assertLess(waited, 10)


class WaitForClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock()
        patcher = mock.patch.object(ls, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_normal_launch_still_gives_up_after_5s(self):
        app = _app(0, self.clock)
        pids, elapsed = ls._wait_for_new_pids(app, "tr", set(), set())
        self.assertEqual(pids, set())
        self.assertLess(elapsed, 6)

    def test_update_started_by_the_launch_is_waited_out(self):
        start = self.clock.now
        # The launch made Roblox update for 60 s; the installer then starts the client.
        app = _app(start + 60, self.clock, pids_at=start + 63)
        pids, elapsed = ls._wait_for_new_pids(app, "tr", set(), set())
        self.assertEqual(pids, {4242})
        self.assertGreaterEqual(elapsed, 63)

    def test_update_wait_log_names_the_account(self):
        start = self.clock.now
        app = _app(start + 30, self.clock, pids_at=start + 32)
        ls._wait_for_new_pids(app, "tr", set(), set(), label="[Auto-Relaunch] Alt: ")
        self.assertTrue(app._append_log.call_args_list[0][0][0].startswith("[Auto-Relaunch] Alt: Roblox is updating"))

    def test_stuck_installer_stops_the_client_wait_and_is_remembered(self):
        app = _app(self.clock.now + 10_000, self.clock)
        _, elapsed = ls._wait_for_new_pids(app, "tr", set(), set())
        self.assertLess(elapsed, ls.INSTALLER_WAIT_SECS + 1)
        _, elapsed2 = ls._wait_for_new_pids(app, "tr", set(), set())
        self.assertLess(elapsed2, 6)  # the next account isn't held up for it again

    def test_after_the_update_waits_only_a_short_while_for_the_client(self):
        start = self.clock.now
        app = _app(start + 30, self.clock)  # update, but no client ever shows up
        pids, elapsed = ls._wait_for_new_pids(app, "tr", set(), set())
        self.assertEqual(pids, set())
        self.assertLess(elapsed, 30 + ls.CLIENT_AFTER_UPDATE_SECS + 1)


class LaunchSingleAccountTests(unittest.TestCase):
    def test_launch_happens_after_the_installer_has_finished(self):
        clock = _Clock()
        app = _app(clock.now + 20, clock)
        acc = {"username": "u", "user_id": "1", "cookie": "c", "target": "123"}
        opts = {"multi_roblox": False, "auto_close_dup": False, "shuffle_server": False}
        launched_at = []

        def launch(*_a, **_k):
            launched_at.append(clock.now)
            return "ok", "t"

        with (
            mock.patch.object(ls, "time", clock),
            mock.patch.object(ls.RobloxAPI, "launch_account", side_effect=launch),
            mock.patch.object(ls, "_wait_for_new_pids", return_value=(set(), 0.0)),
        ):
            ok, _, _ = ls.launch_single_account(app, acc, opts=opts)
        self.assertTrue(ok)
        self.assertGreaterEqual(launched_at[0], 1020)


if __name__ == "__main__":
    unittest.main()
