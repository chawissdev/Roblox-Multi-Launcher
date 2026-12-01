"""Regression tests for Auto-Relaunch Watcher race conditions and duplicate-tab cascades."""

import threading
import time
import unittest
from unittest import mock

from app.ui.controllers.watcher import WatcherMixin


class _FakeVar:
    def __init__(self, value):
        self._v = value

    def get(self):
        return self._v

    def set(self, v):
        self._v = v


class _FakeWatcherApp(WatcherMixin):
    def __init__(self, accounts, win_utils, mode="Process + Log + Presence", cooldown="90"):
        self.accounts = accounts
        self.win_utils = win_utils
        self.is_launching = False
        self.stop_flag = False
        self._watcher_busy = False
        self._watcher_timer_id = None
        self._launch_lock = threading.Lock()
        self.logs = []

        self.auto_relaunch_var = _FakeVar(True)
        self.watcher_interval_var = _FakeVar("30")
        self.relaunch_cooldown_var = _FakeVar(cooldown)
        self.watcher_mode_var = _FakeVar(mode)
        self.watcher_scope_var = _FakeVar("Checked Accounts")
        self.watcher_status_var = _FakeVar("")

        # Launch option vars for snapshot_launch_options
        self.multi_var = _FakeVar(False)
        self.fix_773_var = _FakeVar(False)
        self.fps_enabled_var = _FakeVar(False)
        self.fps_value_var = _FakeVar("60")
        self.low_gfx_var = _FakeVar(False)
        self.mute_vol_var = _FakeVar(False)
        self.custom_fflags_var = _FakeVar("")
        self.auto_close_dup_var = _FakeVar(True)
        self.shuffle_server_var = _FakeVar(False)
        self.prefer_smallest_var = _FakeVar(True)
        self.auto_min_var = _FakeVar(False)
        self.auto_trim_var = _FakeVar(False)
        self.delay_var = _FakeVar("2")

    def after(self, _ms, fn):
        if callable(fn):
            fn()
        return None

    def after_cancel(self, _id):
        pass

    def _get_any_cookie(self):
        return "FAKE"

    def _append_log(self, msg):
        self.logs.append(msg)

    def _refresh_table(self):
        pass

    def _update_773_status_label(self):
        pass

    def _update_header_pills(self):
        pass

    def _rescan_roblox_version(self, silent=True):
        pass


def _run_sync(app, manual=True):
    """Run _run_watcher_cycle synchronously by intercepting Thread.start."""
    created = []
    orig_thread = threading.Thread

    class _SyncThread:
        def __init__(self, target=None, daemon=True):
            self._target = target
            created.append(self)

        def start(self):
            self._target()

    with mock.patch("app.ui.controllers.watcher.threading.Thread", _SyncThread):
        app._run_watcher_cycle(manual=manual)
    return created


class WatcherCascadeRegressionTests(unittest.TestCase):
    def test_manual_launch_during_watcher_scan_does_not_open_tab_2(self):
        """User closes Roblox and clicks Launch while Watcher is scanning -> Watcher must NOT open Tab 2."""
        acc = {
            "username": "Alt1",
            "user_id": "1001",
            "target": "12345",
            "cookie": "C",
            "enabled": True,
            "_last_launch_ts": time.time() - 300,
        }
        calls = {"find": 0}
        win_utils = mock.Mock()

        def fake_find(**_kw):
            calls["find"] += 1
            if calls["find"] == 1:
                # First scan sees closed process, then user immediately clicks Launch (stamps _last_launch_ts & PID)
                acc["_last_launch_ts"] = time.time()
                return []
            return [2222]

        win_utils.find_roblox_pids_for_account.side_effect = fake_find
        win_utils.check_process_log_disconnected.return_value = (False, "")

        app = _FakeWatcherApp([acc], win_utils, mode="Process + Log")
        with (
            mock.patch("app.ui.controllers.watcher.launch_single_account") as launch_mock,
            mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
        ):
            _run_sync(app)

        launch_mock.assert_not_called()
        win_utils.close_roblox_pids_graceful.assert_not_called()

    def test_healthy_tab_2_prevents_tab_3_even_when_tab_1_has_same_account_error(self):
        """Tab 1 kicked with Same Account + Tab 2 healthy -> Watcher must treat account as Running, not open Tab 3."""
        acc = {
            "username": "Alt1",
            "user_id": "1001",
            "target": "12345",
            "cookie": "C",
            "enabled": True,
            "_pids": [1111, 2222],
            "_last_launch_ts": time.time() - 300,
        }
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = [1111, 2222]
        # PID 1111 (Tab 1) is kicked; PID 2222 (Tab 2) is healthy
        win_utils.check_process_log_disconnected.side_effect = lambda pid: (
            (True, "Error Prompt: Same account") if pid == 1111 else (False, "")
        )

        app = _FakeWatcherApp([acc], win_utils, mode="Process + Log")
        with (
            mock.patch("app.ui.controllers.watcher.launch_single_account") as launch_mock,
            mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
        ):
            _run_sync(app)

        launch_mock.assert_not_called()
        self.assertEqual(acc["_status"], "Running ✓")
        self.assertEqual(acc["_pids"], [2222])

    def test_single_presence_blip_does_not_relaunch_healthy_process(self):
        """One transient Presence != In-Game check (e.g. after closing an old duplicate tab) must not relaunch."""
        acc = {
            "username": "Alt1",
            "user_id": "1001",
            "target": "12345",
            "cookie": "C",
            "enabled": True,
            "_pids": [2222],
            "_last_launch_ts": time.time() - 300,
        }
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = [2222]
        win_utils.check_process_log_disconnected.return_value = (False, "")

        app = _FakeWatcherApp([acc], win_utils, mode="Process + Log + Presence")
        online_pres = {"1001": {"type": 1, "label": "Online", "lastLocation": "Website"}}
        with (
            mock.patch("app.ui.controllers.watcher.RobloxAPI.get_presences", return_value=online_pres),
            mock.patch("app.ui.controllers.watcher.launch_single_account") as launch_mock,
            mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
        ):
            # 1st blip -> ignored (miss count = 1)
            _run_sync(app)
            launch_mock.assert_not_called()
            self.assertEqual(acc["_status"], "Running ✓")
            self.assertEqual(acc["_presence_miss_count"], 1)

            # 2nd consecutive non-In-Game check -> now triggers relaunch
            launch_mock.return_value = (True, 1.0, "PlaceId=12345")
            _run_sync(app)
            launch_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
