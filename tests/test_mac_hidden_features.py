"""macOS: Trim RAM, the Error 773 fix and FPS/FFlags are hidden (user decision), and never run.

The real app is built with the macOS window backend (fake window server, no commands run) and a
settings file made on Windows with every one of those options turned on. Synthetic data only.
"""

import os
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from app.services import launcher_service
from app.system.mac import window_utils as wu
from app.system.mac.window_utils import MacUtils
from app.ui.controllers.macros import LAUNCHER_HOTKEYS, launcher_hotkeys
from tests.test_mac_windows import _FakeQuartz
from tests.test_ui_ux_regressions import _seed_accounts

WINDOWS_MADE_SETTINGS = {
    "fix_773": True,
    "auto_trim": True,
    "auto_trim_10m": True,
    "fps_enabled": True,
    "fps_value": "30",
    "low_gfx": True,
    "mute_volume": True,
    "custom_fflags": "C:/flags/custom.json",
}


def _shown_texts(widget) -> list:
    """Text of every widget under `widget` that is placed by a geometry manager (hidden ones are not)."""
    texts = []
    for child in widget.winfo_children():
        if not child.winfo_manager():
            continue
        try:
            text = child.cget("text")
        except tk.TclError:
            text = ""
        if text:
            texts.append(str(text))
        texts.extend(_shown_texts(child))
    return texts


class MacHiddenFeatureUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.ui.main_window import RobloxLauncherApp

        cls.orig_dir = app_config.DATA_DIR
        cls.tmp = tempfile.TemporaryDirectory()
        _seed_accounts(cls.tmp.name, settings=WINDOWS_MADE_SETTINGS)
        app_config.configure_data_dir(cls.tmp.name)
        cls.patches = [
            mock.patch.object(wu, "_run", return_value=""),
            mock.patch("app.ui.main_window.WindowsUtils", lambda: MacUtils(quartz=_FakeQuartz())),
            mock.patch.object(RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None),
            mock.patch("app.ui.controllers.fflags.ClientSettingsPatcher"),
        ]
        for p in cls.patches:
            p.start()
        cls.app = RobloxLauncherApp()
        cls.app.withdraw()
        cls.app.update_idletasks()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app._on_close()
        finally:
            for p in reversed(cls.patches):
                p.stop()
            app_config.configure_data_dir(cls.orig_dir)
            cls.tmp.cleanup()

    def test_windows_made_settings_are_switched_off(self):
        app = self.app
        self.assertEqual(
            [app.fix_773_var.get(), app.auto_trim_var.get(), app.auto_trim_10m_var.get(), app.fps_enabled_var.get(),
             app.low_gfx_var.get(), app.mute_vol_var.get(), app.custom_fflags_var.get()],
            [False, False, False, False, False, False, ""],
        )

    def test_settings_tab_has_no_profile_773_or_fflags_controls(self):
        texts = " | ".join(_shown_texts(self.app.settings_view))
        for gone in ("PERFORMANCE PROFILE", "Error 773", "Retry Lock", "FPS CAP", "FPS Cap", "Lowest Graphics", "Apply Now"):
            self.assertNotIn(gone, texts)
        self.assertIn("Multi-Roblox Mutex", texts)  # still shown, greyed out (decided in Phase 4)
        self.assertEqual(self.app.settings_view.profile_btns, {})

    def test_watcher_tab_has_no_trim_controls(self):
        texts = " | ".join(_shown_texts(self.app.watcher_view))
        self.assertNotIn("Trim", texts)
        self.assertNotIn("F4", texts)
        self.assertIn("WINDOW MANAGER", texts)
        self.assertIn("Arrange Grid (F7)", texts)
        self.assertIn("Anti-AFK", texts)

    def test_header_fps_pill_stays_hidden_after_mini_mode(self):
        self.assertEqual(self.app.pill_fps.winfo_manager(), "")
        self.app._toggle_mini_mode()
        self.app._toggle_mini_mode()
        self.assertEqual(self.app.pill_fps.winfo_manager(), "")

    def test_resource_monitor_has_no_trim_button(self):
        self.app._toggle_monitor_window()
        try:
            win = self.app._monitor_win
            win.update_idletasks()
            self.assertNotIn("Trim", " | ".join(_shown_texts(win)))
        finally:
            self.app._toggle_monitor_window()

    def test_handlers_never_touch_roblox_files_or_locks(self):
        from app.ui.controllers import fflags as fflags_ctrl

        app = self.app
        with mock.patch.object(app.win_utils, "enable_773_fix") as lock:
            app.fix_773_var.set(True)
            app._toggle_773_fix()
            app._retry_773_lock()
            lock.assert_not_called()
            self.assertFalse(app.fix_773_var.get())
        patcher = fflags_ctrl.ClientSettingsPatcher
        patcher.reset_mock()
        app._apply_profile("eco")
        app._apply_fflags_now()
        app._reset_fflags_now()
        app._rescan_roblox_version()
        self.assertEqual(patcher.method_calls, [])

    def test_f4_is_not_registered(self):
        bindings, labels = self.app._build_all_hotkey_bindings(include_launcher=True)
        self.assertNotIn(1, bindings)
        self.assertNotIn(1, labels)
        self.assertIn(3, bindings)  # F7 Arrange Grid stays


class MacHiddenFeatureServiceTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(wu, "_run", return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.utils = MacUtils(quartz=_FakeQuartz())

    def test_launch_skips_773_and_fflags_even_if_options_say_on(self):
        app = mock.MagicMock()
        app.win_utils = self.utils
        opts = dict(WINDOWS_MADE_SETTINGS, multi_roblox=False, fps_value=30)
        with mock.patch.object(launcher_service, "ClientSettingsPatcher") as patcher, \
                mock.patch.object(self.utils, "enable_773_fix") as lock:
            launcher_service.prepare_launch_environment(app, opts)
        lock.assert_not_called()
        self.assertEqual(patcher.method_calls, [])

    def test_post_launch_never_trims(self):
        app = mock.MagicMock()
        app.win_utils = self.utils
        with mock.patch.object(self.utils, "trim_ram_roblox") as trim, mock.patch.object(launcher_service.time, "sleep"):
            actions = launcher_service.run_post_launch_tasks(app, {"auto_trim": True, "auto_min": False})
        self.assertEqual(actions, [])
        trim.assert_not_called()

    def test_launcher_hotkeys_drop_f4_on_mac_only(self):
        self.assertEqual([hk[2] for hk in launcher_hotkeys(self.utils)], ["F6", "F7", "F8", "F9", "F10"])
        self.assertEqual(launcher_hotkeys(mock.MagicMock()), LAUNCHER_HOTKEYS)
        self.assertEqual(launcher_hotkeys(None), LAUNCHER_HOTKEYS)


if __name__ == "__main__":
    unittest.main()
