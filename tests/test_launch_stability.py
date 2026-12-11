"""Stability Phase 2: batch launch always resets, launches the accounts that were picked, and
Close Selected never blocks the Tk thread on a network lookup."""

import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import app.config as app_config
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here


class _FakeWinUtils(ui_tests._NoOpWinUtils):
    def __init__(self):
        self.minimize_error = None
        self.closed = []
        self.pids_by_uid = {}

    def minimize_all_roblox(self):
        if self.minimize_error:
            raise self.minimize_error
        return 0

    def find_roblox_pids_for_account(self, tracked_pids=None, tracker_id="", user_id=""):
        return list(self.pids_by_uid.get(user_id, []))

    def close_roblox_pids_graceful(self, pids, cleanup_tray=True):
        self.closed.extend(pids)
        return list(pids)

    def cleanup_idle_tray_roblox(self):
        return 0


def _accounts(*names):
    return [
        {"username": n, "user_id": "", "alias": "", "target": "", "job_id": "", "cookie": f"c-{n}", "enabled": True}
        for n in names
    ]


class _LaunchTestBase(unittest.TestCase):
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.orig_dir = app_config.DATA_DIR
        self.app = None
        self.patches = []

    def tearDown(self):
        if self.app is not None:
            self._teardown_app(self.app, self.patches, self.orig_dir)
        self.td.cleanup()

    def boot(self, *names):
        self.app, self.patches = self._boot_app(self.td.name, accounts=_accounts(*names))
        self.app.win_utils = _FakeWinUtils()
        return self.app

    def pump_until(self, cond, timeout=5.0):
        """Run the real Tk mainloop until `cond()` holds (or timeout).

        Workers report back with `after()`, which tkinter only accepts from another thread while
        the main thread is inside mainloop() (as in the real app); update() alone is not enough.
        """
        end = time.monotonic() + timeout
        result = {"ok": False}

        def check():
            if cond():
                result["ok"] = True
                self.app.quit()
            elif time.monotonic() > end:
                self.app.quit()
            else:
                self.app.after(10, check)

        self.app.after(0, check)
        self.app.mainloop()
        return result["ok"]


class BatchLaunchStabilityTests(_LaunchTestBase):
    """Findings 1 and 3."""

    def _launch_patches(self, launch_fn, post_fn=None):
        fast_time = types.SimpleNamespace(time=time.time, sleep=lambda _s: None, monotonic=time.monotonic)
        ps = [
            mock.patch("app.ui.controllers.launch.launch_single_account", launch_fn),
            mock.patch("app.ui.controllers.launch.prepare_launch_environment", lambda app, opts=None: None),
            mock.patch("app.ui.controllers.launch.run_post_launch_tasks", post_fn or (lambda *a, **k: [])),
            mock.patch("app.ui.controllers.launch.time", fast_time),
        ]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)

    def wait_batch_done(self):
        """Wait until launch state is released and the worker's final summary has arrived."""
        return self.pump_until(
            lambda: not self.app.is_launching and "Finished launching" in self.app.status_var.get()
        )

    @staticmethod
    def _ok_launch(launched):
        def fake(app, acc, **_kw):
            launched.append(acc["username"])
            return True, 0.0, "stub"

        return fake

    def test_post_launch_error_still_resets_launch_state(self):
        app = self.boot("Alpha")
        launched = []

        def boom(*_a, **_k):
            raise RuntimeError("trim failed")

        self._launch_patches(self._ok_launch(launched), post_fn=boom)
        app._run_launch_thread([0])
        self.assertTrue(self.wait_batch_done(), "is_launching never reset")
        self.pump_until(lambda: "Launch" in app.launch_all_btn.cget("text"))
        self.assertIn("Launch", app.launch_all_btn.cget("text"))
        self.assertEqual(launched, ["Alpha"])
        self.assertTrue(app._launch_lock.acquire(timeout=2))  # worker finished and released the lock
        app._launch_lock.release()
        self.assertIn("trim failed", app.log_text.get("1.0", "end"))

    def test_auto_minimize_error_does_not_stop_the_batch(self):
        app = self.boot("Alpha", "Bravo")
        app.auto_min_var.set(True)
        app.win_utils.minimize_error = OSError("ShowWindow failed")
        launched = []
        self._launch_patches(self._ok_launch(launched))
        app._run_launch_thread([0, 1])
        self.assertTrue(self.wait_batch_done(), "is_launching never reset")
        self.assertEqual(launched, ["Alpha", "Bravo"])

    def test_account_without_username_does_not_wedge_the_batch(self):
        app = self.boot("Alpha")
        del app.accounts[0]["username"]
        self._launch_patches(lambda app_, acc, **_kw: (True, 0.0, "stub"))
        app._run_launch_thread([0])
        self.assertTrue(self.wait_batch_done(), "is_launching never reset")

    def test_removing_accounts_mid_batch_launches_the_original_picks(self):
        app = self.boot("Alpha", "Bravo", "Charlie")
        launched = []
        first_done = threading.Event()
        removed = threading.Event()

        def fake(app_, acc, **_kw):
            launched.append(acc["username"])
            if len(launched) == 1:
                first_done.set()
                removed.wait(5)
            return True, 0.0, "stub"

        self._launch_patches(fake)
        app._run_launch_thread([0, 1, 2])
        self.assertTrue(self.pump_until(first_done.is_set))
        # The user removes Alpha (already launched) and Charlie (not yet) while the batch waits.
        alpha, _bravo, charlie = app.accounts
        app.accounts.remove(alpha)
        app.accounts.remove(charlie)
        removed.set()
        self.assertTrue(self.wait_batch_done())
        self.assertEqual(launched, ["Alpha", "Bravo"])  # Charlie was removed, so it is skipped


class CloseSelectedResponsivenessTests(_LaunchTestBase):
    """Finding 9."""

    def test_user_id_lookup_runs_off_the_ui_thread(self):
        app = self.boot("Alpha")
        app.win_utils.pids_by_uid = {"42": [4242]}
        gate = threading.Event()
        calls = []

        def slow_lookup(cookie):
            calls.append((cookie, threading.current_thread() is threading.main_thread()))
            gate.wait(3)
            return {"id": 42, "name": "Alpha"}

        with mock.patch("app.ui.controllers.launch.RobloxAPI.get_authenticated_user", slow_lookup), mock.patch.object(
            app.accounts_view, "get_selected_indices", lambda: [0]
        ):
            started = time.monotonic()
            app._close_highlighted()
            self.assertLess(time.monotonic() - started, 1.0, "Close Selected blocked the Tk thread")
            self.assertTrue(self.pump_until(lambda: bool(calls)))
            self.assertFalse(calls[0][1], "lookup ran on the Tk thread")
            app._close_highlighted()  # a second click while busy is ignored
            gate.set()
            self.assertTrue(self.pump_until(lambda: app.win_utils.closed == [4242]))
            self.assertTrue(self.pump_until(lambda: "Closed 1" in app.status_var.get()))
        self.assertEqual(len(calls), 1)
        self.assertEqual(app.accounts[0]["user_id"], "42")
        self.assertEqual(app.accounts[0]["_status"], "Closed")

    def test_failed_lookup_is_reported_not_swallowed(self):
        app = self.boot("Alpha")

        def failing_lookup(_cookie):
            raise ConnectionError("network down")

        with mock.patch("app.ui.controllers.launch.RobloxAPI.get_authenticated_user", failing_lookup), mock.patch.object(
            app.accounts_view, "get_selected_indices", lambda: [0]
        ):
            app._close_highlighted()
            self.assertTrue(self.pump_until(lambda: "No running Roblox client" in app.status_var.get()))
        log = app.log_text.get("1.0", "end")
        self.assertIn("Alpha", log)
        self.assertIn("network down", log)


if __name__ == "__main__":
    unittest.main()
