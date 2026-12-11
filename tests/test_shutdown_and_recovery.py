"""Stability Phase 4: the window always closes, a failed macros backup is not hidden, browser
login retries a cookie that failed to verify once, and user-id lookup failures are logged."""

import tempfile
import threading
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here


class _RecordingWinUtils(ui_tests._NoOpWinUtils):
    calls = []

    def disable_773_fix(self):
        self.calls.append("disable_773_fix")
        raise OSError("773 lock busy")

    def disable_multi_roblox(self):
        self.calls.append("disable_multi_roblox")


class CloseAlwaysDestroysTests(unittest.TestCase):
    """Finding 7."""

    _boot_app = ui_tests.UiUxRegressionTests._boot_app

    def test_failing_shutdown_steps_do_not_keep_the_window_open(self):
        orig_dir = app_config.DATA_DIR
        _RecordingWinUtils.calls = []
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("app.ui.main_window.WindowsUtils", _RecordingWinUtils):
                app, patches = self._boot_app(td)
            try:
                app.win_utils = _RecordingWinUtils()
                app.hotkey_mgr.stop()  # stop the real listener first; then make the close-time call fail
                with mock.patch.object(app.hotkey_mgr, "stop", side_effect=RuntimeError("hook gone")), mock.patch.object(
                    app, "_shutdown_macros", side_effect=RuntimeError("engine stuck")
                ), self.assertLogs("app.ui.main_window", level="ERROR") as logs:
                    app._on_close()
                with self.assertRaises(tk.TclError):
                    app.winfo_exists()  # destroyed
                self.assertEqual(_RecordingWinUtils.calls, ["disable_773_fix", "disable_multi_roblox"])
                text = "\n".join(logs.output)
                for step in ("hook gone", "engine stuck", "773 lock busy"):
                    self.assertIn(step, text)
            finally:
                for p in reversed(patches):
                    p.stop()
                app_config.configure_data_dir(orig_dir)


class MacroBackupFailureTests(unittest.TestCase):
    """Finding 10."""

    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def test_start_fresh_is_refused_when_the_backup_fails(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app._macro_save_blocked = True
                app._macro_corrupt_backup = None
                app.macro_storage._blocked_newer_version = None
                errors = []
                with mock.patch("app.ui.controllers.macros.messagebox.askyesno", lambda *a, **k: True), mock.patch(
                    "app.ui.controllers.macros.messagebox.showerror", lambda t, m, **k: errors.append(m)
                ), mock.patch.object(app.macro_storage, "exists", lambda: True), mock.patch.object(
                    app.macro_storage, "_backup_corrupt_file", side_effect=OSError(28, "No space left on device")
                ), mock.patch.object(app, "_save_macros_to_disk") as save:
                    allowed = app._guard_macro_writable()
                self.assertFalse(allowed)
                save.assert_not_called()
                self.assertTrue(app._macro_save_blocked)
                status = app.macro_status_var.get()
                self.assertIn("Could not back up macros.json", status)
                self.assertNotIn("backup preserved", status)
                self.assertEqual(len(errors), 1)
                self.assertIn("No space left on device", errors[0])
            finally:
                self._teardown_app(app, patches, orig_dir)


class _FakeProc:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


class _FakeCookieSocket:
    """Page-level CDP socket that always reports the same signed-in cookie."""

    cookie = "_|WARNING:-DO-NOT-SHARE-THIS.--" + "F" * 60

    def __init__(self, url, timeout=5.0):
        pass

    def call(self, method, params=None, timeout=5.0):
        if method == "Network.getAllCookies":
            return {"cookies": [{"name": ".ROBLOSECURITY", "domain": ".roblox.com", "value": self.cookie}]}
        return {}

    def close(self):
        pass


class LoginCookieRetryTests(unittest.TestCase):
    """Finding 11."""

    def _login(self, verify_side_effect, timeout_sec=10.0):
        from app.core import cdp_login
        from app.core.cdp_login import BrowserLoginHelper

        page = [{"type": "page", "url": "https://www.roblox.com/login", "webSocketDebuggerUrl": "ws://127.0.0.1:1/page"}]
        with mock.patch.object(BrowserLoginHelper, "find_browser", staticmethod(lambda: ("Microsoft Edge", "edge.exe"))), mock.patch.object(
            BrowserLoginHelper, "_pick_free_port", staticmethod(lambda: 1)
        ), mock.patch.object(BrowserLoginHelper, "_http_get_json", staticmethod(lambda url, timeout=1.5: page)), mock.patch(
            "app.core.cdp_login.subprocess.Popen", lambda *a, **k: _FakeProc()
        ), mock.patch.object(cdp_login, "_MiniCDPWebSocket", _FakeCookieSocket), mock.patch.object(
            cdp_login, "_VERIFY_RETRY_DELAY", 0.0, create=True
        ), mock.patch(
            "app.core.cdp_login.RobloxAPI.get_authenticated_user", side_effect=verify_side_effect
        ) as verify:
            try:
                return BrowserLoginHelper.login_and_get_cookie(threading.Event(), timeout_sec=timeout_sec), verify
            except RuntimeError as e:
                return e, verify

    def test_cookie_that_fails_to_verify_once_is_tried_again(self):
        result, verify = self._login([ConnectionError("HTTP 429"), {"name": "DemoUser", "id": 42}])
        self.assertIsInstance(result, dict, result)
        self.assertEqual(result["username"], "DemoUser")
        self.assertEqual(result["user_id"], "42")
        self.assertEqual(verify.call_count, 2)

    def test_retries_are_capped_and_the_timeout_names_the_verify_error(self):
        result, verify = self._login(ConnectionError("HTTP 429"), timeout_sec=7.0)
        self.assertIsInstance(result, RuntimeError)
        self.assertIn("HTTP 429", str(result))
        self.assertEqual(verify.call_count, 5)


class PresenceUidLookupLoggingTests(unittest.TestCase):
    """Finding 8 (presence.py): a failing user-id lookup is logged once per account."""

    def test_lookup_failure_is_logged_once_per_account(self):
        from app.ui.controllers.presence import PresenceMixin

        class _Var:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

        class _Harness(PresenceMixin):
            def __init__(self):
                self.accounts = [{"username": "Expired", "user_id": "", "cookie": "C", "_status": "Idle", "_pids": []}]
                self.auto_presence_var = _Var(False)
                self.auto_relaunch_var = _Var(False)
                self.watcher_mode_var = _Var("")
                self.presence_interval_var = _Var("60")
                self._presence_timer_id = None
                self._presence_busy = False
                self._presence_stale = False
                self.refresh_btn = mock.Mock()
                self.win_utils = mock.Mock()
                self.win_utils.find_roblox_pids_for_account.return_value = []
                self.log = []

            def after(self, _ms, fn):
                fn()

            def _get_any_cookie(self):
                return "C"

            def _save_accounts(self):
                pass

            def _refresh_table(self):
                pass

            def _set_status(self, _msg, log=False):
                pass

            def _append_log(self, text):
                self.log.append(text)

            def state(self):
                return "normal"

            def winfo_viewable(self):
                return True

        class _SyncThread:
            def __init__(self, target=None, daemon=True):
                self._target = target

            def start(self):
                self._target()

        h = _Harness()
        with mock.patch("app.ui.controllers.presence.threading.Thread", _SyncThread), mock.patch(
            "app.ui.controllers.presence.RobloxAPI.get_authenticated_user", side_effect=ValueError("401 Unauthorized")
        ), mock.patch("app.ui.controllers.presence.RobloxAPI.get_presences", return_value={}):
            h._refresh_statuses(silent=True)
            h._refresh_statuses(silent=True)
        lines = [line for line in h.log if "Could not look up user ID" in line]
        self.assertEqual(len(lines), 1, h.log)
        self.assertIn("Expired", lines[0])
        self.assertIn("401 Unauthorized", lines[0])


if __name__ == "__main__":
    unittest.main()
