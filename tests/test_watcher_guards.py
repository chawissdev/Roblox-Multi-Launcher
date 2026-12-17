"""Watcher pause (offline / Roblox down / updating) and crash breaker, end to end through one check."""

import time
import unittest
import urllib.error
from unittest import mock

from app.core.roblox_api import AuthExpiredError
from tests.test_watcher import _FakeWatcherApp, _run_sync


def _dropped_acc(name="Alt1", uid="1001", ago=300):
    return {
        "username": name,
        "user_id": uid,
        "target": "12345",
        "cookie": "C",
        "enabled": True,
        "_last_launch_ts": time.time() - ago,
    }


def _app(accs, connectivity="online", updater=()):
    win_utils = mock.Mock()
    win_utils.find_roblox_pids_for_account.return_value = []  # every client is gone
    win_utils.roblox_updater_processes.return_value = set(updater)
    app = _FakeWatcherApp(accs, win_utils, mode="Process Only")
    app.connectivity = connectivity
    app.events = []
    app._notify_event = lambda kind, text: app.events.append(kind)
    return app


def _patches(launch):
    return (
        mock.patch("app.ui.controllers.watcher.launch_single_account", side_effect=launch),
        mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
    )


class WatcherPauseTests(unittest.TestCase):
    def test_offline_relaunches_nothing_and_resumes_when_back(self):
        acc = _dropped_acc()
        app = _app([acc], connectivity="offline")
        launches = []
        p1, p2 = _patches(lambda *a, **k: launches.append(1) or (True, 0.1, "ok"))
        with p1, p2:
            _run_sync(app)
            _run_sync(app)  # still offline: reported once
            self.assertEqual(launches, [])
            self.assertEqual(acc["_status"], "Waiting: offline")
            self.assertEqual(app.events, ["paused"])
            self.assertIn("paused", app.watcher_status_var.get())
            app.win_utils.close_roblox_pids_graceful.assert_not_called()

            app.connectivity = "online"
            _run_sync(app)
        self.assertEqual(launches, [1])
        self.assertEqual(app.events, ["paused", "resumed", "relaunch"])
        self.assertTrue(any("Connection is back" in m for m in app.logs))

    def test_roblox_update_pauses_until_installer_exits(self):
        acc = _dropped_acc()
        app = _app([acc], updater={"robloxplayerinstaller.exe"})
        launches = []
        p1, p2 = _patches(lambda *a, **k: launches.append(1) or (True, 0.1, "ok"))
        with p1, p2:
            _run_sync(app)
            self.assertEqual(launches, [])
            self.assertEqual(acc["_status"], "Waiting: update")
            app.win_utils.roblox_updater_processes.return_value = set()
            _run_sync(app)
        self.assertEqual(launches, [1])
        self.assertTrue(any("Roblox update finished" in m for m in app.logs))

    def test_installer_open_too_long_is_reported_once(self):
        acc = _dropped_acc()
        app = _app([acc], updater={"robloxplayerinstaller.exe"})
        p1, p2 = _patches(lambda *a, **k: (True, 0.1, "ok"))
        with p1, p2:
            _run_sync(app)
            app._watcher_guards().pause.since -= 601  # still open ten minutes later
            _run_sync(app)
            _run_sync(app)
        hints = [m for m in app.logs if "installer has been open" in m]
        self.assertEqual(len(hints), 1)
        self.assertEqual(app.events, ["paused", "paused"])

    def test_network_error_during_launch_pauses_and_is_not_a_crash(self):
        accs = [_dropped_acc("A", "1"), _dropped_acc("B", "2")]
        app = _app(accs)
        calls = []

        def launch(_app, acc, **kw):
            calls.append(acc["username"])
            raise urllib.error.URLError("getaddrinfo failed")

        p1, p2 = _patches(launch)
        with p1, p2, mock.patch("app.ui.controllers.watcher.time.sleep"):
            _run_sync(app)
        self.assertEqual(calls, ["A"])  # the rest of the queue waits for the connection
        self.assertEqual(accs[0]["_status"], "Waiting: offline")
        self.assertEqual(app._watcher_guards().pause.reason, "offline")
        self.assertEqual(app._watcher_guards().breaker._states[f"1:A"].streak, 0)

    def test_paused_watcher_does_not_probe_when_nothing_dropped(self):
        acc = _dropped_acc()
        app = _app([acc])
        app.win_utils.find_roblox_pids_for_account.return_value = [4242]  # healthy
        with mock.patch.object(app, "_watcher_connectivity") as probe:
            _run_sync(app)
        probe.assert_not_called()


class WatcherBreakerTests(unittest.TestCase):
    def test_crash_loop_backs_off_and_notifies_once(self):
        acc = _dropped_acc()
        app = _app([acc])
        app.relaunch_cooldown_var.set("30")
        launches = []

        def launch(_app, a, **kw):
            launches.append(1)
            a["_last_launch_ts"] = time.time()
            return True, 0.1, "ok"

        p1, p2 = _patches(launch)
        with p1, p2:
            for _ in range(2):
                _run_sync(app)
                acc["_last_launch_ts"] -= 40  # it dropped again 40 s later
            _run_sync(app)
            _run_sync(app)
        self.assertEqual(len(launches), 2)
        self.assertTrue(acc["_status"].startswith("Retry in"))
        self.assertEqual(app.events.count("backoff"), 1)

    def test_signed_out_account_is_stopped(self):
        acc = _dropped_acc()
        app = _app([acc])
        calls = []

        def launch(*a, **k):
            calls.append(1)
            raise AuthExpiredError("Signed out (HTTP 401)")

        p1, p2 = _patches(launch)
        with p1, p2:
            _run_sync(app)
            _run_sync(app)
        self.assertEqual(calls, [1])
        self.assertEqual(acc["_status"], "Signed out ✕")
        self.assertEqual(app.events, ["signed_out"])

    def test_signed_out_account_leaves_the_queue_until_launched_by_hand(self):
        acc = _dropped_acc()
        app = _app([acc])
        calls = []

        def launch(*a, **k):
            calls.append(1)
            raise AuthExpiredError("Signed out (HTTP 401)")

        p1, p2 = _patches(launch)
        with p1, p2:
            _run_sync(app)
            with mock.patch.object(app, "_watcher_connectivity", return_value="online") as probe:
                _run_sync(app)  # nothing to relaunch: no outage probe either
            probe.assert_not_called()
            self.assertEqual(acc["_status"], "Signed out ✕")
            # Later the user launched it again by hand (new cookie), and that client dropped too.
            app._watcher_guards().breaker._states["1001:Alt1"].stopped_ts -= 1000
            acc["_last_launch_ts"] = time.time() - 300
            _run_sync(app)
        self.assertEqual(calls, [1, 1])


if __name__ == "__main__":
    unittest.main()
