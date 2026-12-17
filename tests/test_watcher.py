"""Regression tests for Auto-Relaunch Watcher race conditions and duplicate-tab cascades."""

import threading
import time
import unittest
from unittest import mock

from app.services.launcher_service import launch_single_account
from app.ui.controllers.watcher import (
    WATCHER_SERVER_DEFAULT,
    WATCHER_SERVER_SMALLEST,
    WatcherMixin,
)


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
        self.watcher_server_var = _FakeVar(WATCHER_SERVER_DEFAULT)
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

    def after(self, ms, fn):
        if ms == 0 and callable(fn):
            fn()
            return None
        return "fake-timer"

    def after_cancel(self, _id):
        pass

    def _get_any_cookie(self):
        return "FAKE"

    def _watcher_connectivity(self):
        return getattr(self, "connectivity", "online")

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


class WatcherSmallestServerTests(unittest.TestCase):
    def _make_disconnected_acc(self, target="12345", job_id=""):
        return {
            "username": "Alt1",
            "user_id": "1001",
            "target": target,
            "job_id": job_id,
            "cookie": "FAKE_COOKIE",
            "enabled": True,
            "_last_launch_ts": time.time() - 300,
        }

    def test_watcher_passes_force_smallest_server_flag_based_on_setting(self):
        for setting_val, expected_flag in (
            (WATCHER_SERVER_DEFAULT, False),
            (WATCHER_SERVER_SMALLEST, True),
        ):
            acc = self._make_disconnected_acc()
            win_utils = mock.Mock()
            win_utils.find_roblox_pids_for_account.return_value = []
            app = _FakeWatcherApp([acc], win_utils, mode="Process Only")
            app.watcher_server_var.set(setting_val)

            with (
                mock.patch("app.ui.controllers.watcher.launch_single_account", return_value=(True, 0.5, "ok")) as lm,
                mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
            ):
                _run_sync(app)

            lm.assert_called_once()
            self.assertEqual(lm.call_args.kwargs["force_smallest_server"], expected_flag)

    def test_launch_single_account_smallest_server_overrides_saved_job_id_without_mutating(self):
        acc = self._make_disconnected_acc(
            target="https://www.roblox.com/games/987654/Test-Game",
            job_id="old-dead-job",
        )
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = []
        win_utils._enum_roblox_pids.side_effect = [[], [4321]]
        win_utils.get_process_cmdline.return_value = "browserTrackerId=999"
        app = _FakeWatcherApp([acc], win_utils, mode="Process Only")

        smallest_srv = {"id": "srv-tiny-1", "playing": 1, "maxPlayers": 20, "ping": 42, "fps": 59.9}
        with (
            mock.patch("app.services.launcher_service.RobloxAPI.pick_server_job_id", return_value=("srv-tiny-1", smallest_srv)) as pick_mock,
            mock.patch("app.services.launcher_service.RobloxAPI.launch_account", return_value=("PlaceId=987654, JobId=srv-tiny-1", "999")) as launch_mock,
            mock.patch("app.services.launcher_service.time.sleep"),
        ):
            ok, _elapsed, details = launch_single_account(
                app, acc, force_smallest_server=True, log_prefix="[Auto-Relaunch] "
            )

        self.assertTrue(ok)
        pick_mock.assert_called_once_with(
            "987654", cookie="FAKE_COOKIE", exact_smallest=True, exclude_ids=None
        )
        launch_mock.assert_called_once_with(
            "FAKE_COOKIE",
            target="https://www.roblox.com/games/987654/Test-Game",
            job_id="srv-tiny-1",
            follow_user_id="",
        )
        self.assertIn("[Smallest 1/20, 42ms]", details)
        # Saved account job_id stays intact
        self.assertEqual(acc["job_id"], "old-dead-job")

    def test_launch_single_account_smallest_server_skips_vip_links(self):
        acc = self._make_disconnected_acc(target="https://www.roblox.com/share?code=VIPCODE&type=Server")
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = []
        win_utils._enum_roblox_pids.side_effect = [[], [4321]]
        win_utils.get_process_cmdline.return_value = ""
        app = _FakeWatcherApp([acc], win_utils, mode="Process Only")

        with (
            mock.patch("app.services.launcher_service.RobloxAPI.pick_server_job_id") as pick_mock,
            mock.patch("app.services.launcher_service.RobloxAPI.launch_account", return_value=("VIP Share", "999")) as launch_mock,
            mock.patch("app.services.launcher_service.time.sleep"),
        ):
            ok, _elapsed, _details = launch_single_account(
                app, acc, force_smallest_server=True, log_prefix="[Auto-Relaunch] "
            )

        self.assertTrue(ok)
        pick_mock.assert_not_called()
        launch_mock.assert_called_once_with(
            "FAKE_COOKIE",
            target="https://www.roblox.com/share?code=VIPCODE&type=Server",
            job_id="",
            follow_user_id="",
        )

    def test_launch_single_account_smallest_server_falls_back_on_api_error_or_empty(self):
        for side_effect, return_value in (
            (RuntimeError("HTTP 429"), None),
            (None, ("", None)),
        ):
            acc = self._make_disconnected_acc(target="12345", job_id="")
            win_utils = mock.Mock()
            win_utils.find_roblox_pids_for_account.return_value = []
            win_utils._enum_roblox_pids.side_effect = [[], [4321]]
            win_utils.get_process_cmdline.return_value = ""
            app = _FakeWatcherApp([acc], win_utils, mode="Process Only")

            pick_kwargs = {"side_effect": side_effect} if side_effect else {"return_value": return_value}
            with (
                mock.patch("app.services.launcher_service.RobloxAPI.pick_server_job_id", **pick_kwargs),
                mock.patch("app.services.launcher_service.RobloxAPI.launch_account", return_value=("PlaceId=12345", "999")) as launch_mock,
                mock.patch("app.services.launcher_service.time.sleep"),
            ):
                ok, _elapsed, _details = launch_single_account(
                    app, acc, force_smallest_server=True, log_prefix="[Auto-Relaunch] "
                )

            self.assertTrue(ok)
            launch_mock.assert_called_once_with("FAKE_COOKIE", target="12345", job_id="", follow_user_id="")
            self.assertTrue(any("Smallest" in line or "public servers" in line for line in app.logs))

    def test_smallest_server_capacity_tracking_avoids_filling_1_slot_server(self):
        acc1 = self._make_disconnected_acc(target="12345")
        acc2 = {**self._make_disconnected_acc(target="12345"), "username": "Alt2", "user_id": "1002"}
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = []
        win_utils._enum_roblox_pids.side_effect = [[], [101], [101], [101, 102]]
        win_utils.get_process_cmdline.return_value = ""
        app = _FakeWatcherApp([acc1, acc2], win_utils, mode="Process Only")

        full_jobs = set()
        join_counts = {}
        seen_excludes = []

        def fake_pick(_place_id, cookie="", exact_smallest=False, exclude_ids=None):
            seen_excludes.append(set(exclude_ids or ()))
            if "srv-1slot" not in (exclude_ids or ()):
                return "srv-1slot", {"id": "srv-1slot", "playing": 1, "maxPlayers": 2, "ping": 30}
            return "srv-next", {"id": "srv-next", "playing": 2, "maxPlayers": 10, "ping": 40}

        with (
            mock.patch("app.services.launcher_service.RobloxAPI.pick_server_job_id", side_effect=fake_pick),
            mock.patch("app.services.launcher_service.RobloxAPI.launch_account", return_value=("ok", "999")) as launch_mock,
            mock.patch("app.services.launcher_service.time.sleep"),
        ):
            launch_single_account(
                app, acc1, force_smallest_server=True, smallest_full_jobs=full_jobs, smallest_join_counts=join_counts
            )
            launch_single_account(
                app, acc2, force_smallest_server=True, smallest_full_jobs=full_jobs, smallest_join_counts=join_counts
            )

        self.assertEqual(seen_excludes, [set(), {"srv-1slot"}])
        self.assertEqual(launch_mock.call_args_list[0].kwargs["job_id"], "srv-1slot")
        self.assertEqual(launch_mock.call_args_list[1].kwargs["job_id"], "srv-next")

    def test_watcher_status_reflects_smallest_server_option(self):
        win_utils = mock.Mock()
        app = _FakeWatcherApp([], win_utils, mode="Process + Log")
        app._set_status = mock.Mock()
        app._on_setting_changed = mock.Mock()
        app.watcher_server_var.set(WATCHER_SERVER_SMALLEST)
        app._toggle_auto_relaunch(save=True)
        self.assertIn("Smallest Server", app.watcher_status_var.get())

        app.watcher_server_var.set(WATCHER_SERVER_DEFAULT)
        app._on_watcher_option_changed()
        self.assertNotIn("Smallest Server", app.watcher_status_var.get())

    def test_watcher_server_settings_roundtrip_and_invalid_fallback(self):
        from app.ui.controllers.accounts import AccountsMixin

        class _SettingsHarness(AccountsMixin):
            def __init__(self):
                self.delay_var = _FakeVar("5")
                self.hide_user_var = _FakeVar(False)
                self.auto_min_var = _FakeVar(True)
                self.auto_trim_var = _FakeVar(False)
                self.multi_var = _FakeVar(True)
                self.fix_773_var = _FakeVar(True)
                self.auto_close_dup_var = _FakeVar(True)
                self.auto_trim_10m_var = _FakeVar(False)
                self.anti_afk_10m_var = _FakeVar(False)
                self.hotkeys_var = _FakeVar(True)
                self.auto_relaunch_var = _FakeVar(False)
                self.watcher_interval_var = _FakeVar("30")
                self.relaunch_cooldown_var = _FakeVar("90")
                self.watcher_mode_var = _FakeVar("Process + Log + Presence")
                self.watcher_scope_var = _FakeVar("Checked Accounts")
                self.watcher_server_var = _FakeVar(WATCHER_SERVER_DEFAULT)
                self.auto_presence_var = _FakeVar(True)
                self.presence_interval_var = _FakeVar("60")
                self.fps_enabled_var = _FakeVar(False)
                self.fps_value_var = _FakeVar("60")
                self.low_gfx_var = _FakeVar(False)
                self.mute_vol_var = _FakeVar(False)
                self.custom_fflags_var = _FakeVar("")
                self.shuffle_server_var = _FakeVar(False)
                self.prefer_smallest_var = _FakeVar(True)

        h = _SettingsHarness()
        h.watcher_server_var.set(WATCHER_SERVER_SMALLEST)
        saved = h._collect_settings()
        self.assertEqual(saved["watcher_server"], WATCHER_SERVER_SMALLEST)

        h2 = _SettingsHarness()
        h2._apply_settings(saved)
        self.assertEqual(h2.watcher_server_var.get(), WATCHER_SERVER_SMALLEST)

        h2._apply_settings({"watcher_server": "Unknown Mode"})
        self.assertEqual(h2.watcher_server_var.get(), WATCHER_SERVER_DEFAULT)


if __name__ == "__main__":
    unittest.main()
