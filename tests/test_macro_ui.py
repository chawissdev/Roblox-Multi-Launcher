"""Unit tests for Round 1b fixes (N1-N3) and Phase 2 Macros UI / Controller integration."""

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import app.config as app_config
from app.core.macro_model import Macro, MacroStep
from app.core.macro_storage import CorruptMacroFileError, MacroStorage
from app.services.macro_engine import MacroEngine
from app.system.bg_input import (
    FakeInput,
    ForegroundInput,
    compute_approach_points,
)
from app.ui.dialogs.macro_step_dialog import tk_event_to_hotkey, tk_event_to_key_name


class Round1bNewFixesTests(unittest.TestCase):
    def test_n1_compute_approach_points_stays_in_bounds_and_ends_on_target(self):
        pts = compute_approach_points(213, 112, 1002, 750, steps=3)
        self.assertEqual(len(pts), 3)
        self.assertEqual(pts[-1], (213, 112))
        self.assertNotEqual(pts[0], (213, 112))
        for x, y in pts:
            self.assertTrue(0 <= x < 1002 and 0 <= y < 750)

        # Near origin (0, 0) approaches from positive side without going negative
        edge_pts = compute_approach_points(0, 0, 100, 100, steps=3)
        self.assertEqual(edge_pts[-1], (0, 0))
        for x, y in edge_pts:
            self.assertTrue(0 <= x < 100 and 0 <= y < 100)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only SendInput glide test")
    def test_n1_foreground_mouse_down_performs_multiple_moves_before_down(self):
        actions = []

        class _MockWinUtils:
            def get_client_size(self, _h):
                return (800, 600)

        fg = ForegroundInput(
            win_utils=_MockWinUtils(),
            approach_steps=3,
            approach_step_ms=0,
            sleep_fn=lambda _s: None,
        )
        fg.is_window = lambda _h: True
        fg.mouse_move = lambda _h, x, y: (actions.append(("move", x, y)) or True)
        fg._send_inputs = lambda _inps: (actions.append(("down",)) or True)

        ok = fg.mouse_down(1234, "left", 213, 112)
        self.assertTrue(ok)
        moves = [a for a in actions if a[0] == "move"]
        self.assertGreater(len(moves), 1)
        self.assertEqual(moves[-1], ("move", 213, 112))
        self.assertEqual(actions[-1], ("down",))

    def test_n2_single_window_foreground_keeps_one_continuous_session(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="foreground")
        eng = MacroEngine(
            input_factory=lambda _m: fake,
            wait_fn=lambda ev, _sec: ev.is_set(),
        )
        m = Macro(
            name="SingleFG",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=4,
            steps=[MacroStep("key_tap", {"key": "Space", "hold_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        enters = [s for s in fake.sessions if s == ("enter", 1)]
        exits = [s for s in fake.sessions if s == ("exit", 1)]
        self.assertEqual(len(enters), 1)
        self.assertEqual(len(exits), 1)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only foreground refocus test")
    def test_auto_refocus_fast_path_loss_recovery_and_cooldown(self):
        state = {"fg": 222, "iconic": 0, "now": 10.0}
        calls = []
        sleeps = []

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return state["iconic"]

            def GetForegroundWindow(self):
                return state["fg"]

            def ShowWindow(self, h, cmd):
                calls.append(("ShowWindow", h, cmd))
                state["iconic"] = 0
                return 1

            def BringWindowToTop(self, h):
                calls.append(("BringWindowToTop", h))
                return 1

            def SetForegroundWindow(self, h):
                calls.append(("SetForegroundWindow", h))
                if state.get("allow_focus", True):
                    state["fg"] = h
                return 1

        fg = ForegroundInput(user32=_MockU32(), sleep_fn=lambda s: sleeps.append(s))
        clk = lambda: state["now"]

        # 1) Already focused: fast path does zero SetForegroundWindow and zero sleeps
        self.assertTrue(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(calls, [])
        self.assertEqual(sleeps, [])

        # 2) Focus lost + minimized: restores and refocuses cleanly
        state["fg"] = 999
        state["iconic"] = 1
        self.assertTrue(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertIn(("ShowWindow", 222, 9), calls)
        self.assertIn(("SetForegroundWindow", 222), calls)

        # 3) If focus is refused/lost again inside cooldown (<0.75s), skips hammering SetForegroundWindow
        calls.clear()
        state["fg"] = 999
        state["allow_focus"] = False
        state["now"] = 10.2
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(calls, [])

        # 4) Once cooldown elapses (>=0.75s), retries once
        state["now"] = 10.8
        state["allow_focus"] = True
        self.assertTrue(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertIn(("SetForegroundWindow", 222), calls)

    def test_engine_calls_ensure_focus_on_subsequent_single_window_fg_loops(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="foreground")
        ensure_calls = []
        fake.ensure_focus = lambda hwnd, clock=None: (ensure_calls.append(hwnd) or True)
        eng = MacroEngine(
            input_factory=lambda _m: fake,
            wait_fn=lambda ev, _sec: ev.is_set(),
        )
        m = Macro(
            name="RefocusLoop",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=4,
            steps=[MacroStep("key_tap", {"key": "W", "hold_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        # Called before loops 2, 3, 4 (3 times total; loop 1 already focused by session())
        self.assertEqual(ensure_calls, [1, 1, 1])

    def test_n3_fresh_storage_instance_save_refuses_to_overwrite_corrupt_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{corrupt!!")

            # Fresh instance WITHOUT calling load() first
            fresh = MacroStorage(path)
            with self.assertRaises(CorruptMacroFileError):
                fresh.save([])

            with open(path, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "{corrupt!!")


class MacroDialogHelpersTests(unittest.TestCase):
    def test_tk_event_conversions(self):
        ev_w = types.SimpleNamespace(keysym="w", keycode=0x57, state=0)
        self.assertEqual(tk_event_to_key_name(ev_w), "W")
        self.assertEqual(tk_event_to_hotkey(ev_w), "W")

        # Thai layout keysym with Windows VK code for 'E' (0x45)
        ev_thai = types.SimpleNamespace(keysym="Thai_saraam", keycode=0x45, state=0x0004)
        self.assertEqual(tk_event_to_key_name(ev_thai), "E")
        self.assertEqual(tk_event_to_hotkey(ev_thai), "Ctrl+E")

        # Bare modifier ignored
        ev_shift = types.SimpleNamespace(keysym="Shift_L", keycode=0xA0, state=0x0001)
        self.assertIsNone(tk_event_to_key_name(ev_shift))
        self.assertIsNone(tk_event_to_hotkey(ev_shift))

    @unittest.skipUnless(sys.platform == "win32", "Windows Tk NumLock state bit check")
    def test_n4_windows_numlock_bit_not_treated_as_alt(self):
        # On Windows Tk, state=0x0008 is NumLock, NOT Alt (0x20000 is Alt)
        ev_f8_numlock = types.SimpleNamespace(keysym="F8", keycode=0x77, state=0x0008)
        self.assertEqual(tk_event_to_hotkey(ev_f8_numlock), "F8")

        ev_ctrl_f9_numlock = types.SimpleNamespace(keysym="F9", keycode=0x78, state=0x0004 | 0x0008)
        self.assertEqual(tk_event_to_hotkey(ev_ctrl_f9_numlock), "Ctrl+F9")

        ev_alt_f8_numlock = types.SimpleNamespace(keysym="F8", keycode=0x77, state=0x20000 | 0x0008)
        self.assertEqual(tk_event_to_hotkey(ev_alt_f8_numlock), "Alt+F8")


class _NoOpWinUtils:
    is_windows = False
    user32 = None

    def enable_multi_roblox(self):
        return True, "noop"

    def disable_multi_roblox(self):
        pass

    def enable_773_fix(self):
        return True, "noop"

    def disable_773_fix(self):
        pass

    def is_773_fix_active(self):
        return False

    def get_roblox_window_info(self):
        return []

    def _enum_roblox_windows(self):
        return []


def _seed_empty_accounts(data_dir: str) -> None:
    import json

    with open(os.path.join(data_dir, "accounts.enc.json"), "w", encoding="utf-8") as f:
        json.dump({"encrypted": False, "accounts": [], "settings": {}}, f)


class MacroAppIntegrationTests(unittest.TestCase):
    def test_app_boots_with_isolated_data_dir_switches_tabs_and_saves_macros(self):
        from app.ui.main_window import RobloxLauncherApp

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            _seed_empty_accounts(td)
            app_config.configure_data_dir(td)
            try:
                with mock.patch("app.ui.main_window.WindowsUtils", _NoOpWinUtils), mock.patch.object(
                    RobloxLauncherApp, "_rescan_roblox_version", lambda self, silent=False: None
                ), mock.patch.object(
                    RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None
                ):
                    app = RobloxLauncherApp()
                    app.withdraw()
                    try:
                        # Switch to Macros tab and toggle Mini mode back and forth cleanly
                        app._switch_tab("macros")
                        self.assertEqual(app._active_tab, "macros")
                        app._toggle_mini_mode()
                        self.assertTrue(app._mini_mode)
                        app._toggle_mini_mode()
                        self.assertFalse(app._mini_mode)
                        app._switch_tab("macros")

                        # Create a macro with balanced loop + steps and verify persistence in isolated dir
                        m = Macro(
                            name="UI Test Macro",
                            delivery_mode="foreground",
                            hotkey="Ctrl+Shift+1",
                            steps=[
                                MacroStep("loop_start", {"count": 2}),
                                MacroStep("key_tap", {"key": "Space", "hold_ms": 40}),
                                MacroStep("loop_end", {}),
                            ],
                        )
                        app.macros.append(m)
                        app._selected_macro_id = m.id
                        self.assertTrue(app._save_macros_to_disk())
                        app._sync_macro_ui()
                        self.assertEqual(len(app.macros_view.step_tree.get_children()), 3)

                        # Toggle Selected Accounts scope row visibility cleanly
                        app.macro_scope_var.set("Selected Accounts")
                        app._on_macro_config_changed()
                        self.assertEqual(app._get_selected_macro().target_scope, "accounts")

                        # Unified hotkeys include existing F4..F10 (1..6) + Rec (100) + Stop (101) + macro (200)
                        bindings, _ = app._build_all_hotkey_bindings()
                        for hk_id in (1, 2, 3, 4, 5, 6, 100, 101, 200):
                            self.assertIn(hk_id, bindings)

                        # Ensure macros.json saved ONLY in temp dir, never touching real accounts
                        self.assertTrue(os.path.exists(os.path.join(td, "macros.json")))

                        # C3: Speed formatted consistently with 1 decimal
                        self.assertEqual(app.macro_speed_var.get(), "1.0")

                        # C4: Ultra-Mini -> Normal restores previously active 'macros' tab
                        app._switch_tab("macros")
                        app._toggle_mini_mode()
                        self.assertEqual(app._active_tab, "accounts")
                        app._toggle_mini_mode()
                        self.assertEqual(app._active_tab, "macros")

                        # M1: Comboboxes inside MacrosView bind <MouseWheel> directly so wheel cannot flip values
                        self.assertTrue(bool(app.macros_view.macro_cb.bind("<MouseWheel>")))

                        # M2: _pause_hotkeys_for_capture sets flag, stops hotkey_mgr, and restores on exit
                        stop_calls = []
                        reload_calls = []
                        app.hotkey_mgr._thread = mock.MagicMock(is_alive=lambda: True)
                        app.hotkey_mgr.stop = lambda: stop_calls.append(True)
                        orig_reload = app._reload_all_hotkeys
                        app._reload_all_hotkeys = lambda: reload_calls.append(True)
                        try:
                            with app._pause_hotkeys_for_capture():
                                self.assertTrue(app._capture_dialog_open)
                                self.assertEqual(len(stop_calls), 1)
                            self.assertFalse(app._capture_dialog_open)
                            self.assertEqual(len(reload_calls), 1)
                        finally:
                            app._reload_all_hotkeys = orig_reload
                            app.hotkey_mgr._thread = None

                        # M3: Emergency Stop (101) remains in bindings even when Global Hotkeys is OFF
                        app.hotkeys_var.set(False)
                        off_bindings, _ = app._build_all_hotkey_bindings()
                        self.assertEqual(list(off_bindings.keys()), [101])

                        # L2: Scheduler skips while recording or capture dialog open
                        started_sched = []
                        app.macro_engine.start_macro = lambda macro, **kw: (started_sched.append(macro.id) or (True, "ok"))
                        app.macro_scheduler.due = lambda macros, now, running_ids=None: list(macros)
                        app._capture_dialog_open = True
                        app._tick_macro_scheduler()
                        self.assertEqual(started_sched, [])
                        app._capture_dialog_open = False

                        # L3: Emergency Stop hotkey handler also stops active recording
                        rec_stopped = []
                        app.input_recorder._running = True
                        app._toggle_macro_record = lambda: rec_stopped.append(True)
                        app._on_emergency_hotkey_ui(0)
                        self.assertEqual(len(rec_stopped), 1)
                        app.input_recorder._running = False

                        # L6: Duplicate import names get ' (imported)' suffix
                        self.assertEqual(app._unique_import_name("UI Test Macro"), "UI Test Macro (imported)")
                    finally:
                        app._on_close()
            finally:
                app_config.configure_data_dir(orig_dir)

    def test_app_blocks_macro_save_when_disk_file_is_corrupt(self):
        from app.ui.main_window import RobloxLauncherApp

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            _seed_empty_accounts(td)
            corrupt_path = os.path.join(td, "macros.json")
            with open(corrupt_path, "w", encoding="utf-8") as f:
                f.write("{bad json")
            app_config.configure_data_dir(td)
            try:
                with mock.patch("app.ui.main_window.WindowsUtils", _NoOpWinUtils), mock.patch.object(
                    RobloxLauncherApp, "_rescan_roblox_version", lambda self, silent=False: None
                ), mock.patch.object(
                    RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None
                ):
                    app = RobloxLauncherApp()
                    app.withdraw()
                    try:
                        self.assertTrue(app._macro_save_blocked)
                        self.assertFalse(app._save_macros_to_disk())
                        # L1: declining reset refuses _macro_new() so user is never misled into unpersisted edits
                        with mock.patch("app.ui.controllers.macros.messagebox.askyesno", return_value=False):
                            app._macro_new()
                        self.assertEqual(app.macros, [])
                        with open(corrupt_path, "r", encoding="utf-8") as f:
                            self.assertEqual(f.read(), "{bad json")
                    finally:
                        app._on_close()
            finally:
                app_config.configure_data_dir(orig_dir)


if __name__ == "__main__":
    unittest.main()
