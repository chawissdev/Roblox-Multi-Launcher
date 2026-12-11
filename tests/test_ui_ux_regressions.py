"""Regression tests for UX/UI layout, clipping, state feedback, hover safety, and dialog polish."""

import json
import os
import re
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from app.core.macro_model import Macro, MacroSchedule, MacroStep
from app.ui.theme import _shade_hex, make_btn, set_btn_colors
from app.ui.views.accounts_view import AccountsView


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
        return True

    def get_roblox_window_info(self):
        return []

    def _enum_roblox_windows(self):
        return []


def _seed_accounts(data_dir: str, accounts=None, settings=None) -> None:
    payload = {
        "encrypted": False,
        "accounts": accounts or [],
        "settings": settings or {},
    }
    with open(os.path.join(data_dir, "accounts.enc.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f)


class UiUxRegressionTests(unittest.TestCase):
    def _boot_app(self, td: str, accounts=None, settings=None):
        from app.ui.main_window import RobloxLauncherApp

        _seed_accounts(td, accounts=accounts, settings=settings)
        app_config.configure_data_dir(td)
        patches = [
            mock.patch("app.ui.main_window.WindowsUtils", _NoOpWinUtils),
            mock.patch.object(RobloxLauncherApp, "_rescan_roblox_version", lambda self, silent=False: None),
            mock.patch.object(RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None),
        ]
        for p in patches:
            p.start()
        app = RobloxLauncherApp()
        app.withdraw()
        app.update_idletasks()
        return app, patches

    def _teardown_app(self, app, patches, orig_dir: str):
        try:
            app._on_close()
        finally:
            for p in reversed(patches):
                p.stop()
            app_config.configure_data_dir(orig_dir)

    def test_shade_hex_clamps_and_handles_non_hex(self):
        self.assertEqual(_shade_hex("#102030", 16), "#203040")
        self.assertEqual(_shade_hex("#f8f8f8", 20), "#ffffff")
        self.assertEqual(_shade_hex("#050505", -20), "#000000")
        self.assertIsNone(_shade_hex("SystemButtonFace", 16))
        self.assertIsNone(_shade_hex("#abc", 16))

    def test_make_btn_hover_does_not_clobber_dynamic_bg_change(self):
        root = tk.Tk()
        root.geometry("+2500+100")
        try:
            btn = make_btn(root, "Launch", lambda: None, bg="#16a34a")
            btn.pack()
            root.update()
            # Simulate hover enter
            btn.event_generate("<Enter>")
            root.update()
            hovered_bg = str(btn.cget("bg")).lower()
            self.assertNotEqual(hovered_bg, "#16a34a")

            # External controller switches button color while mouse is still over it (e.g. Launch -> Stop)
            btn.configure(bg="#dc2626")
            btn.event_generate("<Leave>")
            root.update()
            self.assertEqual(str(btn.cget("bg")).lower(), "#dc2626")

            # Normal hover cycle restores cleanly
            btn.event_generate("<Enter>")
            root.update()
            btn.event_generate("<Leave>")
            root.update()
            self.assertEqual(str(btn.cget("bg")).lower(), "#dc2626")

            # Disabled button ignores hover enter
            btn.configure(state="disabled")
            btn.event_generate("<Enter>")
            root.update()
            self.assertEqual(str(btn.cget("bg")).lower(), "#dc2626")
        finally:
            root.destroy()

    def test_log_drawer_opens_above_pinned_status_bar(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.geometry("660x440")
                app.update_idletasks()
                app._toggle_log_drawer()
                app.update_idletasks()
                self.assertTrue(app._log_visible)
                self.assertLessEqual(
                    app.log_drawer.winfo_y() + app.log_drawer.winfo_height(),
                    app.status_bar.winfo_y() + 1,
                )
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_ultra_mini_preserves_log_button_scrollbar_and_restores_normal_geometry(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            accts = [
                {"username": f"Player{i}", "user_id": str(i), "alias": "", "target": "", "job_id": "", "cookie": "c", "enabled": True}
                for i in range(6)
            ]
            app, patches = self._boot_app(td, accounts=accts)
            try:
                app.deiconify()
                app.geometry("760x520+2500+100")
                app.update()
                app.status_var.set("A very long status message " * 5)
                app._toggle_mini_mode()
                app.geometry("+2500+100")
                app.update()

                # Status bar Log button stays fully inside the Ultra-Mini window
                btn_right = app.log_toggle_btn.winfo_x() + app.log_toggle_btn.winfo_width()
                self.assertGreater(app.log_toggle_btn.winfo_width(), 20)
                self.assertLessEqual(btn_right, app.status_bar.winfo_width() + 2)

                # Accounts scrollbar stays visible inside its parent container
                sb = app.accounts_view.scrollbar
                self.assertGreater(sb.winfo_width(), 4)
                self.assertLessEqual(sb.winfo_x() + sb.winfo_width(), sb.master.winfo_width() + 2)

                # Leaving Ultra-Mini restores the user's normal size
                app._toggle_mini_mode()
                app.update()
                self.assertFalse(app._mini_mode)
                self.assertIn("760x520", app.geometry())
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_servers_tab_footer_buttons_stay_visible_at_default_and_min_height(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.deiconify()
                app._switch_tab("servers")
                for w, h in ((660, 520), (600, 360)):
                    app.geometry(f"{w}x{h}+2500+100")
                    app.update()
                    sv = app.servers_view
                    # Find Join Smallest button inside servers_view and ensure it is mapped inside the window
                    found = []

                    def walk(widget):
                        for ch in widget.winfo_children():
                            try:
                                if "Join Smallest" in str(ch.cget("text")):
                                    found.append(ch)
                            except Exception:
                                pass
                            walk(ch)

                    walk(sv)
                    self.assertEqual(len(found), 1)
                    btn = found[0]
                    btn_bottom = btn.winfo_rooty() + btn.winfo_height()
                    bar_top = app.status_bar.winfo_rooty()
                    self.assertGreater(btn.winfo_height(), 10)
                    self.assertLessEqual(btn_bottom, bar_top + 2)
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_macros_view_field_enabling_execution_states_and_zero_horizontal_overflow(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app._switch_tab("macros")
                app.geometry("660x520")
                app.update_idletasks()

                # Empty state: no macro disables profile actions and leaves step_tree empty
                self.assertEqual(len(app.macros_view.step_tree.get_children()), 0)
                self.assertEqual(str(app.macros_view.dup_btn.cget("state")), "disabled")
                self.assertEqual(str(app.macros_view.loop_count_ent.cget("state")), "disabled")

                # Add a macro with loop_mode="once", schedule off
                m = Macro(
                    name="Test",
                    delivery_mode="foreground",
                    loop_mode="once",
                    schedule=MacroSchedule(enabled=False, mode="interval", interval_sec=300),
                    steps=[],
                )
                app.macros.append(m)
                app._selected_macro_id = m.id
                app._sync_macro_ui()
                app.update_idletasks()

                self.assertEqual(str(app.macros_view.dup_btn.cget("state")), "normal")
                self.assertEqual(str(app.macros_view.loop_count_ent.cget("state")), "disabled")
                self.assertEqual(str(app.macros_view.loop_delay_ent.cget("state")), "disabled")
                self.assertEqual(str(app.macros_view.sched_val_ent.cget("state")), "disabled")
                self.assertEqual(len(app.macros_view.step_tree.get_children()), 0)

                # Switch to Count loop + Schedule enabled -> fields become enabled
                m.loop_mode = "count"
                m.loop_count = 5
                m.schedule = MacroSchedule(enabled=True, mode="interval", interval_sec=120)
                m.steps = [MacroStep("key_tap", {"key": "Space", "hold_ms": 40})]
                app._sync_macro_ui()
                app.update_idletasks()

                self.assertEqual(str(app.macros_view.loop_count_ent.cget("state")), "normal")
                self.assertEqual(str(app.macros_view.loop_delay_ent.cget("state")), "normal")
                self.assertEqual(str(app.macros_view.sched_val_ent.cget("state")), "normal")
                self.assertEqual(len(app.macros_view.step_tree.get_children()), 1)

                # Execution visual states reflect running & recording
                app.macros_view.update_execution_states(
                    selected_running=True, any_running=True, recording=False, rec_hotkey="F11"
                )
                self.assertIn("Running", app.macros_view.run_btn.cget("text"))
                self.assertEqual(str(app.macros_view.stop_btn.cget("bg")).lower(), app_config.THEME["red"].lower())
                self.assertEqual(str(app.macros_view.stop_all_btn.cget("bg")).lower(), app_config.THEME["red"].lower())

                app.macros_view.update_execution_states(
                    selected_running=False, any_running=False, recording=True, rec_hotkey="F11"
                )
                self.assertEqual(str(app.macros_view.rec_btn.cget("bg")).lower(), app_config.THEME["red"].lower())
                self.assertIn("Stop Rec", app.macros_view.rec_btn.cget("text"))

                # No horizontal overflow in Macros canvas at default 660x520
                self.assertLessEqual(
                    app.macros_view._scroll_body.winfo_reqwidth(),
                    app.macros_view._scroll_canvas.winfo_width() + 2,
                )
                # Heading alignment matches left-aligned columns (L3)
                self.assertEqual(str(app.macros_view.step_tree.heading("action", "anchor")), "w")
                self.assertEqual(str(app.macros_view.step_tree.heading("details", "anchor")), "w")
                # Dynamic button color helper keeps activebackground in sync (L8)
                self.assertEqual(
                    str(app.macros_view.stop_btn.cget("activebackground")).lower(),
                    _shade_hex(app_config.THEME["surface"], 24).lower(),
                )
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_accounts_error_truncation_keyboard_nav_and_settings_highlights(self):
        _, txt, _, _ = AccountsView._status_presentation(
            {"_status": "Error: Authentication ticket expired (401)"}, mini=False
        )
        self.assertTrue(txt.startswith("Error:"))
        self.assertTrue(txt.endswith("…"))
        self.assertLessEqual(len(txt), 17)

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            accts = [
                {"username": "Acc1", "user_id": "1", "alias": "VeryLongAliasName", "target": "", "job_id": "", "cookie": "c", "enabled": True},
                {"username": "Acc2", "user_id": "2", "alias": "", "target": "", "job_id": "", "cookie": "c", "enabled": False},
            ]
            app, patches = self._boot_app(
                td, accounts=accts, settings={"fps_enabled": True, "fps_value": "60", "fix_773": True}
            )
            try:
                # Keyboard Up/Down and Space toggle check on AccountsView
                app.accounts_view._move_selection(1)
                self.assertEqual(app.accounts_view.get_selected_indices(), [0])
                app.accounts_view._move_selection(1)
                self.assertEqual(app.accounts_view.get_selected_indices(), [1])
                app.accounts_view._on_space_key()
                self.assertTrue(app.accounts[1]["enabled"])

                # Settings highlights active 60 FPS preset and colors Error 773 label green when active
                self.assertEqual(
                    str(app.settings_view.fps_preset_btns[60].cget("bg")).lower(),
                    app_config.THEME["blue"].lower(),
                )
                self.assertEqual(
                    str(app.settings_view.fps_preset_btns[30].cget("bg")).lower(),
                    app_config.THEME["surface"].lower(),
                )
                self.assertEqual(
                    str(app.settings_view.status_773_lbl.cget("fg")).lower(),
                    app_config.THEME["green_fg"].lower(),
                )
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_step_dialog_enter_captures_enter_key_without_closing(self):
        from app.ui.dialogs.macro_step_dialog import ask_macro_step

        root = tk.Tk()
        root.geometry("300x200+2500+100")
        captured = {}

        def _drive():
            top = next((w for w in root.winfo_children() if isinstance(w, tk.Toplevel)), None)
            if top is None:
                root.after(20, _drive)
                return
            top.update()
            cap_btn = None

            def find_btn(w):
                nonlocal cap_btn
                for ch in w.winfo_children():
                    try:
                        if isinstance(ch, tk.Button) and ch.cget("text") == "Capture":
                            cap_btn = ch
                            return
                    except tk.TclError:
                        pass
                    find_btn(ch)

            find_btn(top)
            self.assertIsNotNone(cap_btn)
            # Start key capture
            cap_btn.invoke()
            top.update()
            captured["during_text"] = cap_btn.cget("text")
            # Simulate pressing Return while capture is active
            top.focus_force()
            top.event_generate("<Return>")
            top.update()
            captured["alive_after_enter_capture"] = bool(top.winfo_exists())
            captured["after_text"] = cap_btn.cget("text")
            # Now press Return again (not capturing) -> saves the step with key == "Enter"
            top.event_generate("<Return>")
            top.update()

        try:
            root.after(40, _drive)
            step = ask_macro_step(root, initial_step=MacroStep("key_tap", {"key": "Space", "hold_ms": 40}))
            self.assertEqual(captured.get("during_text"), "Press key...")
            self.assertTrue(captured.get("alive_after_enter_capture"))
            self.assertEqual(captured.get("after_text"), "Capture")
            self.assertIsNotNone(step)
            self.assertEqual(step.type, "key_tap")
            self.assertEqual(step.params["key"], "Enter")
        finally:
            root.destroy()

    def test_account_dialog_enter_ignored_while_browser_login_running(self):
        from app.ui.dialogs.account_dialog import AccountDialog

        root = tk.Tk()
        root.geometry("300x200+2500+100")
        observed = {}

        def _drive():
            top = next((w for w in root.winfo_children() if isinstance(w, AccountDialog)), None)
            if top is None:
                root.after(20, _drive)
                return
            top.update()
            top._login_running = True
            top.focus_force()
            top.event_generate("<Return>")
            top.update()
            observed["alive_while_login"] = bool(top.winfo_exists())
            observed["result_while_login"] = top.result
            top._login_running = False
            top._on_cancel()

        try:
            root.after(40, _drive)
            AccountDialog(
                root,
                "Edit Account",
                initial={"username": "OldUser", "cookie": "old_cookie", "target": "", "job_id": ""},
            )
            self.assertTrue(observed.get("alive_while_login"))
            self.assertIsNone(observed.get("result_while_login"))
        finally:
            root.destroy()

    def test_accounts_keyboard_nav_scrolls_summary_ellipsis_and_servers_polish(self):
        orig_dir = app_config.DATA_DIR
        self.assertEqual(app_config.WINDOW_NORMAL_SIZE, (660, 520))
        self.assertEqual(app_config.WINDOW_NORMAL_MIN, (560, 360))
        with tempfile.TemporaryDirectory() as td:
            accts = [
                {
                    "username": "AltHelperVeryLongUsernameThatExceedsColumnWidth" if i == 0 else f"Player{i:02d}",
                    "user_id": str(i + 1),
                    "alias": "MainFarm" if i == 0 else "",
                    "target": "107573139811370",
                    "job_id": "",
                    "cookie": "c",
                    "enabled": True,
                }
                for i in range(15)
            ]
            app, patches = self._boot_app(td, accounts=accts)
            try:
                app.deiconify()
                app.geometry("660x520+2500+100")
                app.update()

                # Summary does NOT show "selected" when 0 accounts highlighted (Q2)
                self.assertNotIn("selected", app.accounts_view.summary_var.get())
                self.assertIn("none highlighted", app.servers_view._selected_accounts_suffix())

                # Long username is ellipsized cleanly with "…" (L9)
                row0_text = app.accounts_view._row_refs[0]["name_lbl"].cget("text")
                self.assertTrue(row0_text.endswith("…"), f"Expected ellipsis on long name, got: {row0_text!r}")

                # Keyboard Down moves down past viewport and scrolls canvas (M1)
                for _ in range(15):
                    app.accounts_view._move_selection(1)
                app.update()
                self.assertEqual(app.accounts_view.get_selected_indices(), [14])
                self.assertIn("· 1 selected", app.accounts_view.summary_var.get())
                self.assertIn("1 highlighted: Player14", app.servers_view._selected_accounts_suffix())
                self.assertGreater(app.accounts_view.canvas.yview()[0], 0.0)

                # Keyboard Up all the way back to row 0 scrolls back to top (M1)
                for _ in range(15):
                    app.accounts_view._move_selection(-1)
                app.update()
                self.assertEqual(app.accounts_view.get_selected_indices(), [0])
                self.assertAlmostEqual(app.accounts_view.canvas.yview()[0], 0.0, places=3)

                # Servers heading alignment (L3), disabled Fetch Enter guard (L1), empty hint text (L2)
                self.assertEqual(str(app.servers_view.server_tree.heading("job_id", "anchor")), "w")
                app.servers_view.update_empty_hint(text="No public servers found for this place.")
                self.assertEqual(app.servers_view._empty_lbl.cget("text"), "No public servers found for this place.")

                app.servers_view.fetch_srv_btn.configure(state="disabled")
                with mock.patch.object(app, "_fetch_public_servers") as m_fetch:
                    app.servers_view._on_place_return()
                    m_fetch.assert_not_called()
                app.servers_view.fetch_srv_btn.configure(state="normal")

                # Watcher button text cleanup (L5, L6)
                watcher_texts = []

                def collect_btn_texts(w):
                    for ch in w.winfo_children():
                        if isinstance(ch, tk.Button):
                            watcher_texts.append(str(ch.cget("text")))
                        collect_btn_texts(ch)

                collect_btn_texts(app.watcher_view)
                self.assertIn("Trim RAM (F4)", watcher_texts)
                self.assertIn("— Minimize All (F9)", watcher_texts)
                self.assertIn("□ Restore All (F10)", watcher_texts)
                self.assertFalse(any("⚡" in t for t in watcher_texts))
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_set_btn_colors_updates_activebackground_and_clears_hover_state(self):
        root = tk.Tk()
        root.geometry("+2500+100")
        try:
            btn = make_btn(root, "Run", lambda: None, bg="#16a34a")
            btn.pack()
            root.update()
            btn.event_generate("<Enter>")
            root.update()
            set_btn_colors(btn, "#dc2626", "#ffffff", text="Stop")
            self.assertEqual(str(btn.cget("bg")).lower(), "#dc2626")
            self.assertEqual(str(btn.cget("activebackground")).lower(), _shade_hex("#dc2626", 24).lower())
            btn.event_generate("<Leave>")
            root.update()
            self.assertEqual(str(btn.cget("bg")).lower(), "#dc2626")
        finally:
            root.destroy()


class TabShortcutAndTooltipTests(unittest.TestCase):
    """Phase 3: Ctrl+1..5 tab shortcuts, tooltips on tabs / Watcher / Settings, clearer hotkey failure text."""

    _boot_app = UiUxRegressionTests._boot_app
    _teardown_app = UiUxRegressionTests._teardown_app

    class _Evt:
        def __init__(self, keycode, state=0x0004):
            self.keycode = keycode
            self.state = state

    @staticmethod
    def _tooltip_text(widget, wait_s=0.6):
        """Hover a widget and return the tooltip text that attach_tooltip shows ('' if none)."""
        widget.event_generate("<Enter>")
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            widget.update()
            time.sleep(0.02)
        texts = []
        for top in widget.winfo_children():
            if isinstance(top, tk.Toplevel):
                texts += [str(lbl.cget("text")) for lbl in top.winfo_children() if isinstance(lbl, tk.Label)]
        widget.event_generate("<Leave>")
        widget.update()
        return "\n".join(texts)

    @staticmethod
    def _find_by_text(root, needle):
        found = []

        def walk(w):
            for ch in w.winfo_children():
                try:
                    if needle in str(ch.cget("text")):
                        found.append(ch)
                except tk.TclError:
                    pass
                walk(ch)

        walk(root)
        return found

    def test_ctrl_digit_switches_tabs_by_keycode(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                self.assertIn("_on_tab_shortcut", app.bind("<Control-KeyPress>"))
                # A real Tk key event reaches the binding. (Tk on Windows derives the keycode from the
                # keysym for generated events, so a non-Latin layout can't be simulated here; the
                # keycode-only logic is covered with fake events below.)
                app.deiconify()
                app.geometry("+2500+100")
                app.update()
                # Tk delivers generated key events only to a focused window, and Windows may refuse
                # focus while another app is in front, so wait briefly and skip this part if refused.
                end = time.monotonic() + 1.0
                while app.focus_get() is None and time.monotonic() < end:
                    app.focus_force()
                    app.update()
                    time.sleep(0.02)
                if app.focus_get() is not None:
                    app.event_generate("<Control-KeyPress>", keycode=0x32, keysym="2", state=0x0004)
                    app.update()
                    self.assertEqual(app._active_tab, "watcher")
                expected =["accounts", "watcher", "macros", "servers", "settings"]
                for i, key in enumerate(expected):
                    self.assertEqual(app._on_tab_shortcut(self._Evt(0x31 + i)), "break")
                    self.assertEqual(app._active_tab, key)
                # Shift+Ctrl+digit and keys outside 1..5 are left alone
                self.assertIsNone(app._on_tab_shortcut(self._Evt(0x32, state=0x0005)))
                self.assertIsNone(app._on_tab_shortcut(self._Evt(0x36)))
                self.assertIsNone(app._on_tab_shortcut(self._Evt(67)))  # Ctrl+C keeps working
                self.assertEqual(app._active_tab, "settings")
                # From Ultra-Mini, a shortcut to another tab leaves mini mode (same as clicking the tab)
                app._switch_tab("accounts")
                app._toggle_mini_mode()
                app._on_tab_shortcut(self._Evt(0x33))
                self.assertFalse(app._mini_mode)
                self.assertEqual(app._active_tab, "macros")
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_tab_buttons_have_tooltips_with_shortcut(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.deiconify()
                app.geometry("660x520+2500+100")
                app.update()
                for i, key in enumerate(["accounts", "watcher", "macros", "servers", "settings"]):
                    tip = self._tooltip_text(app._nav_buttons[key])
                    self.assertIn(f"(Ctrl+{i + 1})", tip, key)
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_watcher_tools_and_settings_controls_have_tooltips(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.deiconify()
                app.geometry("660x520+2500+100")
                app._switch_tab("watcher")
                app.update()
                for label in ("Tiny 320", "Arrange Grid", "Trim RAM (F4)", "Minimize All", "Restore All",
                              "Close All Roblox", "Check Now", "Auto-Minimize on Launch"):
                    widgets = self._find_by_text(app.watcher_view, label)
                    self.assertEqual(len(widgets), 1, label)
                    self.assertTrue(self._tooltip_text(widgets[0]), f"no tooltip on {label!r}")
                app._switch_tab("settings")
                app.update()
                for label in ("Multi-Roblox Mutex", "Error 773 File Lock", "Auto-Close Duplicate Instance",
                              "Apply Now", "Reset Default", "Hide Usernames", "Change Password"):
                    widgets = self._find_by_text(app.settings_view, label)
                    self.assertEqual(len(widgets), 1, label)
                    self.assertTrue(self._tooltip_text(widgets[0]), f"no tooltip on {label!r}")
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_hotkey_failure_message_names_busy_keys(self):
        from app.ui.controllers.tools import WindowToolsMixin

        labels = {1: "F4 (Trim)", 2: "F6 (Tiny)", 3: "F7 (Grid)"}
        msg = WindowToolsMixin._hotkeys_failed_message([1, 3], labels)
        self.assertIn("F4 (Trim), F7 (Grid)", msg)
        self.assertNotIn("F6", msg)
        self.assertIn("Global Hotkeys", msg)
        # Unknown ids / no info → the old generic text
        self.assertEqual(
            WindowToolsMixin._hotkeys_failed_message([], labels),
            "Could not register Global Hotkeys (keys may be in use by another app).",
        )
        self.assertIn("Could not register", WindowToolsMixin._hotkeys_failed_message([9], labels))
        many = {i: f"K{i}" for i in range(10)}
        self.assertIn("+4 more", WindowToolsMixin._hotkeys_failed_message(list(range(10)), many))


class UiTokenGuardTests(unittest.TestCase):
    """Phase 2: colors and fonts come only from app.config THEME / FONTS / ui_font."""

    UI_DIR = os.path.join(os.path.dirname(os.path.abspath(app_config.__file__)), "ui")
    ALLOWED = {"icons.py"}  # app-logo pixel palette

    def _scan(self, pattern):
        rx = re.compile(pattern)
        hits = []
        for dirpath, _dirs, files in os.walk(self.UI_DIR):
            for name in files:
                if not name.endswith(".py") or name in self.ALLOWED:
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as f:
                    for lineno, line in enumerate(f, 1):
                        if rx.search(line):
                            hits.append(f"{os.path.relpath(path, self.UI_DIR)}:{lineno}: {line.strip()}")
        return hits

    def test_no_hex_color_literals_in_ui(self):
        hits = self._scan(r"""["']#[0-9a-fA-F]{3,8}["']""")
        self.assertEqual(hits, [], "Use a THEME key from app/config.py instead of hex literals:\n" + "\n".join(hits))

    def test_no_inline_font_tuples_in_ui(self):
        hits = self._scan(r"""\(\s*["'](?:Segoe UI|Consolas)["']""")
        self.assertEqual(hits, [], "Use FONTS[...] / ui_font() from app/config.py:\n" + "\n".join(hits))

    def test_font_tokens_keep_previous_values(self):
        f = app_config.FONTS
        self.assertEqual(f["xs"], ("Segoe UI", 7))
        self.assertEqual(f["xs_bold"], ("Segoe UI", 7, "bold"))
        self.assertEqual(f["sm"], ("Segoe UI", 8))
        self.assertEqual(f["sm_bold"], ("Segoe UI", 8, "bold"))
        self.assertEqual(f["base"], ("Segoe UI", 9))
        self.assertEqual(f["md"], ("Segoe UI", 10))
        self.assertEqual(f["lg_bold"], ("Segoe UI", 12, "bold"))
        self.assertEqual(f["title"], ("Segoe UI", 13, "bold"))
        self.assertEqual(f["mono"], ("Consolas", 8))
        self.assertEqual(app_config.ui_font(8, "normal"), ("Segoe UI", 8))

    def test_theme_values_are_valid_hex(self):
        for key, val in app_config.THEME.items():
            self.assertRegex(val, r"^#[0-9a-f]{6}$", key)


class AccountDialogResponsivenessTests(unittest.TestCase):
    """Phase 1: cookie verification must never block the Tk thread."""

    FAKE_USER = {"name": "Alice", "id": 42}

    def _blocking_api(self):
        gate = threading.Event()
        calls = []

        def fake_get_authenticated_user(cookie):
            calls.append(cookie)
            gate.wait(5)
            return dict(self.FAKE_USER)

        return gate, calls, fake_get_authenticated_user

    def _run_dialog_script(self, script, api, initial=None, timeout=5.0):
        """Open AccountDialog and drive it with a generator that yields wait-predicates.

        Returns (dialog, errors); errors collects assertion failures from the script and
        any exception raised inside Tk callbacks (including late worker callbacks).
        """
        from app.ui.dialogs.account_dialog import AccountDialog

        root = tk.Tk()
        root.geometry("300x200+2500+100")
        errors = []
        root.report_callback_exception = lambda _exc, val, _tb: errors.append(val)
        state = {"gen": None, "wait": None}
        deadline = time.monotonic() + timeout

        def cancel(top):
            try:
                if top is not None and top.winfo_exists():
                    top._on_cancel()
            except tk.TclError:
                pass

        def pump():
            top = next((w for w in root.winfo_children() if isinstance(w, AccountDialog)), None)
            if state["gen"] is None:
                if top is None:
                    root.after(20, pump)
                    return
                top.update()
                state["gen"] = script(top)
                state["wait"] = lambda: True
            if time.monotonic() > deadline:
                errors.append(AssertionError("dialog script timed out"))
                cancel(top)
                return
            try:
                if state["wait"]():
                    state["wait"] = next(state["gen"])
            except StopIteration:
                return
            except Exception as e:  # assertion inside the script
                errors.append(e)
                cancel(top)
                return
            root.after(20, pump)

        try:
            with mock.patch("app.ui.dialogs.account_dialog.RobloxAPI.get_authenticated_user", api), mock.patch(
                "app.ui.dialogs.account_dialog.messagebox"
            ):
                root.after(40, pump)
                dlg = AccountDialog(root, "Add Account", initial=initial)
                # Keep pumping briefly so late worker callbacks run (and would surface errors)
                end = time.monotonic() + 0.3
                while time.monotonic() < end:
                    root.update()
                    time.sleep(0.02)
        finally:
            root.destroy()
        return dlg, errors

    def test_set_busy_swaps_text_disables_and_restores(self):
        from app.ui.theme import set_busy

        root = tk.Tk()
        root.geometry("+2500+100")
        try:
            btn = make_btn(root, "↻ Fetch", lambda: None, bg=app_config.THEME["blue"])
            btn.pack()
            orig_dfg = str(btn.cget("disabledforeground"))
            set_busy(btn, True, "Fetching…")
            set_busy(btn, True, "Fetching…")  # repeated call must not overwrite the saved state
            self.assertEqual(btn.cget("text"), "Fetching…")
            self.assertEqual(str(btn.cget("state")), "disabled")
            # Readable while busy: darker fill + light label instead of muted-on-blue
            self.assertEqual(str(btn.cget("bg")).lower(), _shade_hex(app_config.THEME["blue"], -28))
            self.assertEqual(str(btn.cget("disabledforeground")).lower(), app_config.THEME["slate_light"])
            set_busy(btn, False)
            self.assertEqual(btn.cget("text"), "↻ Fetch")
            self.assertEqual(str(btn.cget("state")), "normal")
            self.assertEqual(str(btn.cget("bg")).lower(), app_config.THEME["blue"])
            self.assertEqual(str(btn.cget("disabledforeground")), orig_dfg)

            # Unchanged label = merely unavailable: neutral grey, not a "working" look
            set_busy(btn, True, "↻ Fetch")
            self.assertEqual(str(btn.cget("bg")).lower(), app_config.THEME["surface_alt"])
            self.assertEqual(str(btn.cget("disabledforeground")).lower(), app_config.THEME["fg_dim"])
            set_busy(btn, False)
            self.assertEqual(str(btn.cget("bg")).lower(), app_config.THEME["blue"])

            # A fill changed by other code while busy survives the restore
            set_busy(btn, True)
            set_btn_colors(btn, app_config.THEME["red"])
            set_busy(btn, False)
            self.assertEqual(str(btn.cget("bg")).lower(), app_config.THEME["red"])
            btn.destroy()
            set_busy(btn, False)  # destroyed widget: no exception
        finally:
            root.destroy()

    def test_verify_runs_off_ui_thread_and_applies_result(self):
        gate, calls, api = self._blocking_api()
        seen = {}

        def script(top):
            top.cookie_var.set("FAKE-COOKIE")
            top._fetch_username()  # returns immediately even though the API is blocked
            top.update()
            self.assertTrue(top._api_busy)
            self.assertEqual(str(top.verify_btn.cget("state")), "disabled")
            self.assertEqual(str(top.save_btn.cget("state")), "disabled")
            self.assertEqual(top.verify_btn.cget("text"), "Verifying…")
            top.event_generate("<Return>")  # Enter must not save mid-verification
            top.update()
            self.assertIsNone(top.result)
            self.assertTrue(top.winfo_exists())
            gate.set()
            yield lambda: not top._api_busy
            seen["user"] = top.user_var.get()
            seen["uid"] = top._user_id
            seen["verify_text"] = top.verify_btn.cget("text")
            seen["save_state"] = str(top.save_btn.cget("state"))
            top._on_cancel()

        _dlg, errors = self._run_dialog_script(script, api)
        self.assertEqual(errors, [])
        self.assertEqual(calls, ["FAKE-COOKIE"])
        self.assertEqual(seen, {"user": "Alice", "uid": "42", "verify_text": "Verify", "save_state": "normal"})

    def test_save_without_username_resolves_in_background_then_closes(self):
        gate, _calls, api = self._blocking_api()

        def script(top):
            top.cookie_var.set("FAKE-COOKIE")
            top.alias_var.set("Main")
            top._save()
            top.update()
            self.assertTrue(top.winfo_exists())
            self.assertIsNone(top.result)
            self.assertEqual(top.save_btn.cget("text"), "Saving…")
            top._save()  # double-click while busy is ignored
            gate.set()
            yield lambda: not top.winfo_exists()

        dlg, errors = self._run_dialog_script(script, api)
        self.assertEqual(errors, [])
        self.assertIsNotNone(dlg.result)
        self.assertEqual(dlg.result["username"], "Alice")
        self.assertEqual(dlg.result["user_id"], "42")
        self.assertEqual(dlg.result["alias"], "Main")
        self.assertEqual(dlg.result["cookie"], "FAKE-COOKIE")

    def test_late_verify_result_after_cancel_is_ignored(self):
        gate, _calls, api = self._blocking_api()

        def script(top):
            top.cookie_var.set("FAKE-COOKIE")
            top._fetch_username()
            top._on_cancel()  # user closes the dialog while the request is in flight
            gate.set()
            return
            yield  # pragma: no cover - makes this a generator

        dlg, errors = self._run_dialog_script(script, api)
        self.assertEqual(errors, [])
        self.assertIsNone(dlg.result)


class LayoutPolishTests(unittest.TestCase):
    """Phase 4: no clipping at minimum width, numeric entries, resizable dialogs, elided status text."""

    _boot_app = UiUxRegressionTests._boot_app
    _teardown_app = UiUxRegressionTests._teardown_app

    def test_macros_coords_wraps_at_min_width_without_overflow(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.deiconify()
                app._switch_tab("macros")
                mv = app.macros_view
                min_w, min_h = app_config.WINDOW_NORMAL_MIN
                for (w, h), wrapped in (((660, 520), False), ((min_w, min_h), True), ((660, 520), False)):
                    app.geometry(f"{w}x{h}+2500+100")
                    app.update()
                    app.update()  # second pass: Coords placement reacts to the first layout
                    self.assertEqual(mv._coord_wrapped, wrapped, f"at {w}x{h}")
                    self.assertLessEqual(mv._scroll_body.winfo_reqwidth(), mv._scroll_canvas.winfo_width() + 2)
                    # The Coords combobox is fully inside its section, not clipped on the right
                    cb = mv.coord_cb
                    cb_right = cb.winfo_rootx() + cb.winfo_width()
                    sec = mv._coord_row1.master
                    self.assertLessEqual(cb_right, sec.winfo_rootx() + sec.winfo_width())
                    self.assertGreater(cb.winfo_width(), 40)
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_number_text_validation_rules(self):
        from app.ui.theme import is_valid_number_text

        for text in ("", "0", "30", "9999"):
            self.assertTrue(is_valid_number_text(text), text)
        for text in ("abc", "1a", "-5", "12345", "1.5", "๕"):  # last one: Thai digit five
            self.assertFalse(is_valid_number_text(text), text)
        for text in ("1.5", "2.", ".5", "12.5"):
            self.assertTrue(is_valid_number_text(text, allow_decimal=True), text)
        for text in ("1..5", "1.2.3", "12.55"):
            self.assertFalse(is_valid_number_text(text, allow_decimal=True), text)

    def test_watcher_and_settings_number_entries_reject_non_numbers(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                entries = {
                    "watcher interval": (app.watcher_view.interval_entry, app.watcher_interval_var),
                    "cooldown": (app.watcher_view.cooldown_entry, app.relaunch_cooldown_var),
                    "launch delay": (app.settings_view.delay_entry, app.delay_var),
                    "presence": (app.settings_view.presence_entry, app.presence_interval_var),
                    "fps": (app.settings_view.fps_entry, app.fps_value_var),
                }
                for name, (ent, var) in entries.items():
                    ent.delete(0, "end")
                    ent.insert(0, "12")
                    ent.insert("end", "x")  # letters are refused
                    ent.insert("end", "345")  # would exceed 4 characters
                    self.assertEqual(var.get(), "12", name)
                    ent.insert("end", "0")
                    self.assertEqual(var.get(), "120", name)
                    ent.delete(0, "end")  # clearing the field is allowed while typing
                    self.assertEqual(var.get(), "", name)
                    var.set("60")  # values loaded from settings bypass key validation
                    self.assertEqual(ent.get(), "60", name)
                    self.assertEqual(str(ent.cget("validate")), "key", name)
                ent = app.settings_view.delay_entry
                ent.delete(0, "end")
                ent.insert(0, "2.5")
                self.assertEqual(app.delay_var.get(), "2.5")
                ent = app.settings_view.fps_entry  # parsed with int(): no decimal point
                ent.delete(0, "end")
                ent.insert(0, "60.5")
                self.assertEqual(app.fps_value_var.get(), "")
            finally:
                self._teardown_app(app, patches, orig_dir)

    def test_step_dialog_widens_and_height_follows_action_fields(self):
        from tkinter import ttk

        from app.ui.dialogs.macro_step_dialog import ask_macro_step

        root = tk.Tk()
        root.geometry("300x200+2500+100")
        seen = {}

        def _drive():
            top = next((w for w in root.winfo_children() if isinstance(w, tk.Toplevel)), None)
            if top is None:
                root.after(20, _drive)
                return
            try:
                top.update()
                seen["resizable"] = tuple(bool(v) for v in top.resizable())
                min_w, min_h = top.minsize()
                seen["min_matches_req"] = (min_w, min_h) == (top.winfo_reqwidth(), top.winfo_reqheight())
                wide = min_w + 120
                top.geometry(f"{wide}x{min_h}")
                top.update()
                cb = next(
                    w for w in top.winfo_children()[0].winfo_children()[0].winfo_children()
                    if isinstance(w, ttk.Combobox)
                )
                sizes = []
                for action in ("loop_end", "mouse_click"):
                    cb.set(action)
                    cb.event_generate("<<ComboboxSelected>>")
                    top.update()
                    sizes.append((top.winfo_width(), top.winfo_height(), top.winfo_reqheight()))
                seen["sizes"] = sizes
                seen["wide"] = wide
            finally:
                top.focus_force()  # generated key events only reach the focused window
                top.event_generate("<Escape>")

        try:
            root.after(40, _drive)
            step = ask_macro_step(root, initial_step=MacroStep("key_tap", {"key": "Space", "hold_ms": 40}))
            self.assertIsNone(step)
            self.assertEqual(seen.get("resizable"), (True, False))
            self.assertTrue(seen.get("min_matches_req"))
            (w1, h1, req1), (w2, h2, req2) = seen["sizes"]
            # The user's width is kept; the height always equals the content's height
            self.assertEqual((w1, w2), (seen["wide"], seen["wide"]))
            self.assertEqual((h1, h2), (req1, req2))
            self.assertLess(h1, h2)  # loop_end has fewer fields than mouse_click
        finally:
            root.destroy()

    def test_account_dialog_is_width_resizable_and_refits_on_advanced_toggle(self):
        seen = {}

        def script(top):
            seen["resizable"] = tuple(bool(v) for v in top.resizable())
            h0 = top.winfo_height()
            top._toggle_manual_cookie()
            top.update()
            h1 = top.winfo_height()
            seen["grew"] = h1 > h0
            seen["fits"] = top.winfo_height() == top.winfo_reqheight()
            seen["min_h"] = top.minsize()[1] == top.winfo_reqheight()
            wide = top.winfo_reqwidth() + 150
            top.geometry(f"{wide}x{top.winfo_height()}")
            top.update()
            top._toggle_manual_cookie()
            top.update()
            seen["kept_width"] = top.winfo_width() == wide
            seen["refit_shorter"] = top.winfo_height() == top.winfo_reqheight() == h0 < h1
            top._on_cancel()
            return
            yield  # pragma: no cover - makes this a generator

        _dlg, errors = AccountDialogResponsivenessTests._run_dialog_script(self, script, lambda _c: {})
        self.assertEqual(errors, [])
        self.assertEqual(
            seen,
            {"resizable": (True, False), "grew": True, "fits": True, "min_h": True, "kept_width": True, "refit_shorter": True},
        )

    def test_status_bar_text_is_elided_but_full_text_kept(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                app.deiconify()
                app.geometry("660x520+2500+100")
                app.update()
                short = "Ready"
                app.status_var.set(short)
                app.update()
                self.assertEqual(app.status_lbl.cget("text"), short)

                long_msg = "Launched account Player1 into server 1234 and waiting for the window " * 3
                app.status_var.set(long_msg)
                app._toggle_mini_mode()
                app.geometry("+2500+100")
                app.update()
                shown = app.status_lbl.cget("text")
                self.assertTrue(shown.endswith("…"), shown)
                self.assertTrue(long_msg.startswith(shown[:-1].rstrip()))
                self.assertLessEqual(app._status_font.measure(shown), app.status_lbl.winfo_width())
                self.assertEqual(app.status_var.get(), long_msg)  # full text kept for tooltip / log

                app._toggle_mini_mode()  # wider again: more of the message fits
                app.update()
                self.assertGreater(len(app.status_lbl.cget("text")), len(shown))
            finally:
                self._teardown_app(app, patches, orig_dir)


if __name__ == "__main__":
    unittest.main()
