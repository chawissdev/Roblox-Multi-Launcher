"""Failures that used to be swallowed without a trace now leave a WARNING (which reaches error.log).

Each case also checks that the outcome is otherwise what it was: the error is still not raised.
"""

import tempfile
import threading
import types
import unittest

from app.core.cdp_login import _LoginSession
from app.core.macro_model import Macro, MacroStep
from app.services.macro_engine import MacroEngine
from app.system.bg_input import ForegroundInput
from app.system.hotkeys import GlobalHotkeyManager
from app.ui.dialogs.monitor_window import MonitorWindow
from tests import test_hotkeys as hotkey_tests  # module import: don't re-collect its test classes here


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


class ErrorTraceTests(unittest.TestCase):
    def assert_one_trace(self, logs, text):
        hits = [r for r in logs.records if text in r.getMessage()]
        self.assertEqual(len(hits), 1, [r.getMessage() for r in logs.records])
        self.assertEqual(hits[0].levelname, "WARNING")
        self.assertIsNotNone(hits[0].exc_info, "the trace should carry the traceback")

    def test_macro_target_lookup_failure_skips_only_that_account(self):
        def find(tracked_pids, tracker_id, user_id):
            if user_id == "1":
                raise OSError("process gone")
            return [200]

        win_utils = types.SimpleNamespace(
            is_windows=True,
            _enum_roblox_windows=lambda: [(11, 100), (22, 200)],
            find_roblox_pids_for_account=find,
        )
        eng = MacroEngine(win_utils=win_utils)
        self.addCleanup(eng.close)
        macro = Macro(name="M", steps=[MacroStep("wait", {"ms": 10})], target_scope="checked")
        accounts = [{"username": "bad", "user_id": 1}, {"username": "good", "user_id": 2}]
        with self.assertLogs("app.services.macro_engine", "WARNING") as logs:
            hwnds = eng.resolve_target_hwnds(macro, accounts=accounts)
        self.assertEqual(hwnds, [22])
        self.assert_one_trace(logs, "Could not find the Roblox process")

    def test_failing_hotkey_error_handler_keeps_the_loop_running(self):
        wu = hotkey_tests._FakeWinUtils()
        done = threading.Event()
        mgr = GlobalHotkeyManager(wu, {1: (0x73, _boom), 2: (0x74, done.set)}, on_error=_boom)
        with self.assertLogs("app.system.hotkeys", "WARNING") as logs:
            mgr.start()
            wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, 1, 0)
            wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, 2, 0)
            self.assertTrue(done.wait(timeout=1.5), "the next hotkey still runs")
            mgr.stop()
        self.assert_one_trace(logs, "Hotkey error handler failed for id=1")

    def test_failing_monitor_close_callback_still_closes(self):
        win = types.SimpleNamespace(_closed=False, _cancel_timer=lambda: None, destroy=lambda: None, _on_close_cb=_boom)
        with self.assertLogs("app.ui.dialogs.monitor_window", "WARNING") as logs:
            MonitorWindow.close(win)
        self.assertTrue(win._closed)
        self.assert_one_trace(logs, "Resource Monitor close callback failed")

    def test_failing_login_status_callback_does_not_stop_the_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = _LoginSession("Microsoft Edge", 0, tmp, on_status=_boom)
            with self.assertLogs("app.core.cdp_login", "WARNING") as logs:
                session.notify("Waiting for sign-in...")
        self.assert_one_trace(logs, "Login status callback failed")

    def test_failing_focus_skip_callback_is_traced_once_per_throttle_window(self):
        fg = ForegroundInput(on_focus_skip=_boom)
        with self.assertLogs("app.system.bg_input", "WARNING") as logs:
            fg._notify_focus_skip(5, "focus_refused", now=10.0)
            fg._notify_focus_skip(5, "focus_refused", now=11.0)  # same reason within 3 s: not called again
        self.assert_one_trace(logs, "Focus-skip callback failed (reason=focus_refused)")


if __name__ == "__main__":
    unittest.main()
