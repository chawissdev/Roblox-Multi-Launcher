"""Minimal & Ultra-Mini Main Window for Roblox Multi-Account Launcher."""

import os
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from app.config import (
    APP_TITLE,
    DATA_FILE,
    THEME,
    WINDOW_MINI_MIN,
    WINDOW_MINI_SIZE,
    WINDOW_NORMAL_MIN,
    WINDOW_NORMAL_SIZE,
)
from app.core.cdp_login import BrowserLoginHelper
from app.core.fflags import ClientSettingsPatcher
from app.core.profiles import PROFILES, detect_profile
from app.core.roblox_api import RobloxAPI
from app.core.storage import AccountStorage
from app.services.launcher_service import (
    apply_presence_to_account,
    launch_single_account,
    prepare_launch_environment,
)
from app.system.hotkeys import GlobalHotkeyManager
from app.system.win_utils import WindowsUtils, apply_dark_titlebar
from app.ui.dialogs.account_dialog import AccountDialog
from app.ui.dialogs.monitor_window import MonitorWindow
from app.ui.icons import make_monitor_icon, make_multi_icon, make_watcher_icon
from app.ui.theme import attach_tooltip, make_btn, make_text_readonly_copyable, setup_minimal_styles
from app.ui.views.accounts_view import AccountsView
from app.ui.views.servers_view import ServersView
from app.ui.views.settings_view import SettingsView
from app.ui.views.watcher_view import WatcherView
from app.ui.visibility import is_hidden


class RobloxLauncherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(f"{WINDOW_NORMAL_SIZE[0]}x{WINDOW_NORMAL_SIZE[1]}")
        self.minsize(*WINDOW_NORMAL_MIN)
        self.configure(bg=THEME["bg"])
        apply_dark_titlebar(self)

        self.storage = AccountStorage(DATA_FILE)
        self.win_utils = WindowsUtils()
        self.accounts = []
        self.master_password = None
        self.is_launching = False
        self.stop_flag = False
        self._launch_lock = threading.Lock()
        self._watcher_busy = False
        self._presence_busy = False
        self._presence_stale = False
        self._watcher_timer_id = None
        self._presence_timer_id = None
        self._maint_timer_id = None
        self._maint_countdown_id = None
        self._maint_countdown_val = 0
        self._toast_win = None
        self._toast_after_id = None
        self._monitor_win = None
        self._add_login_running = False
        self._add_login_cancel = threading.Event()
        self._tiny_mode_active = False
        self._settings_loaded = False
        self._server_list_cache = []
        self._log_visible = False
        self._mini_mode = False
        self._active_tab = "accounts"

        # Core settings variables (keys match accounts.enc.json 100%)
        self.delay_var = tk.StringVar(value="2")
        self.hide_user_var = tk.BooleanVar(value=False)
        self.auto_min_var = tk.BooleanVar(value=True)
        self.auto_trim_var = tk.BooleanVar(value=True)
        self.multi_var = tk.BooleanVar(value=True)
        self.fix_773_var = tk.BooleanVar(value=True)
        self.auto_close_dup_var = tk.BooleanVar(value=True)
        self.auto_trim_10m_var = tk.BooleanVar(value=True)
        self.hotkeys_var = tk.BooleanVar(value=True)

        # Watcher settings
        self.auto_relaunch_var = tk.BooleanVar(value=False)
        self.watcher_interval_var = tk.StringVar(value="30")
        self.relaunch_cooldown_var = tk.StringVar(value="90")
        self.watcher_mode_var = tk.StringVar(value="Process + Log + Presence")
        self.watcher_scope_var = tk.StringVar(value="Checked Accounts")
        self.watcher_status_var = tk.StringVar(value="Watcher is OFF.")

        # Live Presence settings
        self.auto_presence_var = tk.BooleanVar(value=True)
        self.presence_interval_var = tk.StringVar(value="60")

        # FPS Cap, Low-Graphics & FFlags settings
        self.fps_enabled_var = tk.BooleanVar(value=False)
        self.fps_value_var = tk.StringVar(value="60")
        self.low_gfx_var = tk.BooleanVar(value=False)
        self.mute_vol_var = tk.BooleanVar(value=False)
        self.custom_fflags_var = tk.StringVar(value="")
        self.potato_fflags_var = tk.BooleanVar(value=False)
        self.profile_var = tk.StringVar(value="Profile: Custom")
        self.roblox_ver_var = tk.StringVar(value="Scanning Roblox settings...")
        self.status_773_var = tk.StringVar(value="")

        # Server Browser & Follow User variables
        self.shuffle_server_var = tk.BooleanVar(value=False)
        self.prefer_smallest_var = tk.BooleanVar(value=True)
        self.server_place_var = tk.StringVar(value="")
        self.server_sort_var = tk.StringVar(value="Smallest First")
        self.server_count_var = tk.StringVar(value="")
        self.follow_user_var = tk.StringVar(value="")
        self.follow_info_var = tk.StringVar(value="Enter a username to check presence or follow.")

        # Global Hotkey Manager (F4=Trim, F6=Tiny, F7=Grid, F8=Show/Hide, F9=Minimize, F10=Restore)
        self.hotkey_mgr = GlobalHotkeyManager(
            self.win_utils,
            {
                1: (0x73, lambda: self.after(0, lambda: self._trim_ram(show_toast=True))),
                2: (0x75, lambda: self.after(0, lambda: self._arrange_tiny_windows(show_toast=True))),
                3: (0x76, lambda: self.after(0, lambda: self._arrange_windows(show_toast=True))),
                4: (0x77, lambda: self.after(0, self._toggle_launcher_window)),
                5: (0x78, lambda: self.after(0, lambda: self._minimize_all(show_toast=True))),
                6: (0x79, lambda: self.after(0, lambda: self._restore_all(show_toast=True))),
            },
        )

        setup_minimal_styles(self)
        self._build_ui()
        self._load_accounts()
        self._settings_loaded = True

        # Initialize background protections based on loaded settings
        if self.multi_var.get():
            ok, msg = self.win_utils.enable_multi_roblox()
            self._set_status(msg, log=True)
        if self.fix_773_var.get():
            ok, msg = self.win_utils.enable_773_fix()
            self._append_log(msg)
        self._update_773_status_label()
        self._rescan_roblox_version(silent=True)

        if self.hotkeys_var.get():
            self._toggle_hotkeys(save=False)
        if self.auto_trim_10m_var.get():
            self._toggle_auto_trim_10m(save=False)
        if self.auto_relaunch_var.get():
            self._toggle_auto_relaunch(save=False)
        if self.auto_presence_var.get():
            self._schedule_next_presence_refresh()
        self._update_header_pills()
        self._update_profile_indicator()

        self.after(600, lambda: self._refresh_statuses(silent=True))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Map>", self._on_main_map, add="+")

    def _on_main_map(self, event):
        """Launcher shown again: catch up on a presence refresh skipped while it was hidden."""
        if event.widget is self and self._presence_stale:
            self._presence_stale = False
            self.after(300, lambda: self._refresh_statuses(silent=True))

    # -----------------------------
    # Window Focus & Visibility
    # -----------------------------
    def _bring_to_front(self):
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.after(150, lambda: self.attributes("-topmost", False))
            self.focus_force()
            if sys.platform == "win32":
                hwnd = self.winfo_id()
                if hwnd:
                    self.win_utils.user32.ShowWindow(hwnd, 9)
                    self.win_utils.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _toggle_launcher_window(self):
        try:
            if self.state() == "iconic" or not self.winfo_viewable():
                self._bring_to_front()
                self._show_toast("Launcher shown (F8)", duration_ms=900)
            else:
                self.iconify()
                self._show_toast("Launcher minimized (F8)", duration_ms=900)
        except Exception:
            pass

    # -----------------------------
    # Minimal & Ultra-Mini UI Shell
    # -----------------------------
    def _build_ui(self):
        # 1) Unified Compact Top Bar
        self.header = tk.Frame(
            self,
            bg=THEME["card"],
            padx=8,
            pady=6,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.header.pack(fill="x")

        self.launch_all_btn = make_btn(
            self.header,
            "▶ Launch",
            self._on_launch_or_stop_click,
            bg=THEME["green"],
            bold=True,
            padx=10,
            pady=3,
        )
        self.launch_all_btn.pack(side="left", padx=(0, 4))

        self.refresh_btn = make_btn(
            self.header,
            "↻",
            self._refresh_statuses,
            bg=THEME["surface_alt"],
            padx=8,
            pady=3,
        )
        self.refresh_btn.pack(side="left", padx=(0, 8))
        self.bind("<F5>", lambda _e: self._refresh_statuses())

        # Segmented Navigation Tabs
        self.nav_box = tk.Frame(
            self.header,
            bg=THEME["bg"],
            padx=2,
            pady=2,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.nav_box.pack(side="left")

        self._nav_buttons = {}
        for key, label in [
            ("accounts", "Accounts"),
            ("watcher", "Watcher"),
            ("servers", "Servers"),
            ("settings", "Settings"),
        ]:
            btn = tk.Button(
                self.nav_box,
                text=label,
                command=lambda k=key: self._switch_tab(k),
                bg=THEME["bg"],
                fg=THEME["fg_dim"],
                activebackground=THEME["surface_alt"],
                activeforeground="#ffffff",
                relief="flat",
                borderwidth=0,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
                padx=8,
                pady=2,
            )
            btn.pack(side="left", padx=1)
            self._nav_buttons[key] = btn

        # Right-side Compact Status Pills + Mini-Mode Toggle
        self.right_bar = tk.Frame(self.header, bg=THEME["card"])
        self.right_bar.pack(side="right")

        self.mini_btn = make_btn(
            self.right_bar,
            "◱",
            self._toggle_mini_mode,
            bg=THEME["surface"],
            fg=THEME["fg_dim"],
            padx=6,
            pady=2,
            font_size=9,
        )
        self.mini_btn.pack(side="right", padx=(5, 0))

        # Crisp pixel icons for M (Multi-Roblox), W (Watcher), and Monitor pills
        self._icons = {
            "multi_on": make_multi_icon(self, "#bbf7d0"),
            "multi_off": make_multi_icon(self, THEME["fg_muted"]),
            "watcher_on": make_watcher_icon(self, "#ede9fe"),
            "watcher_off": make_watcher_icon(self, THEME["fg_muted"]),
            "monitor_on": make_monitor_icon(self, "#e0f2fe"),
            "monitor_off": make_monitor_icon(self, THEME["fg_dim"]),
        }

        self.monitor_btn = tk.Label(
            self.right_bar,
            image=self._icons["monitor_off"],
            bg=THEME["surface"],
            cursor="hand2",
            padx=6,
            pady=3,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.monitor_btn.pack(side="right", padx=(4, 0))
        self.monitor_btn.bind("<Button-1>", lambda _e: self._toggle_monitor_window())

        def make_pill(on_click, text="", image=None):
            kwargs = {
                "bg": THEME["surface"],
                "fg": THEME["fg_dim"],
                "cursor": "hand2",
                "highlightthickness": 1,
                "highlightbackground": THEME["border"],
            }
            if image is not None:
                kwargs.update({"image": image, "padx": 6, "pady": 3})
            else:
                kwargs.update({"text": text, "font": ("Segoe UI", 8, "bold"), "padx": 6, "pady": 2})
            lbl = tk.Label(self.right_bar, **kwargs)
            lbl.pack(side="left", padx=(3, 0))
            lbl.bind("<Button-1>", lambda _e: on_click())
            return lbl

        self.pill_multi = make_pill(self._pill_toggle_multi, image=self._icons["multi_on"])
        self.pill_773 = make_pill(lambda: self._switch_tab("settings"), text="773")
        self.pill_watcher = make_pill(self._pill_toggle_watcher, image=self._icons["watcher_off"])
        self.pill_fps = make_pill(lambda: self._switch_tab("settings"), text="FPS")

        attach_tooltip(
            self.pill_multi,
            lambda: f"Multi-Roblox Mutex: {'ON' if self.multi_var.get() else 'OFF'} (click to toggle)",
        )
        attach_tooltip(
            self.pill_773,
            lambda: f"Error 773 File Lock: {'Locked ✓' if self.win_utils.is_773_fix_active() else 'Unlocked'} (Settings)",
        )
        attach_tooltip(
            self.pill_watcher,
            lambda: f"Auto-Relaunch Watcher: {'ON' if self.auto_relaunch_var.get() else 'OFF'} (click to toggle)",
        )
        attach_tooltip(
            self.pill_fps,
            lambda: f"FPS Cap: {self.fps_value_var.get().strip() or '60'} FPS" if self.fps_enabled_var.get() else "FPS Cap: Default (Settings)",
        )
        attach_tooltip(
            self.monitor_btn,
            lambda: "Close Resource Monitor" if self._monitor_win else "Open Resource Monitor (CPU / RAM / Temp)",
        )
        attach_tooltip(
            self.mini_btn,
            lambda: "Expand to Minimal Mode (700×440)" if self._mini_mode else "Switch to Ultra-Mini Mode (380×320)",
        )

        # 2) Slim Bottom Status Bar (pinned at bottom — click to toggle Log drawer)
        self.status_bar = tk.Frame(
            self,
            bg=THEME["status_bg"],
            padx=8,
            pady=4,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.status_bar.pack(fill="x", side="bottom")

        self.status_var = tk.StringVar(value="Ready · Double-click row to toggle ✓ · F5 Refresh")
        self.status_lbl = tk.Label(
            self.status_bar,
            textvariable=self.status_var,
            bg=THEME["status_bg"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8),
            anchor="w",
            cursor="hand2",
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.status_lbl.bind("<Button-1>", lambda _e: self._toggle_log_drawer())

        self.log_toggle_btn = tk.Button(
            self.status_bar,
            text="▲ Log",
            command=self._toggle_log_drawer,
            bg=THEME["surface"],
            fg=THEME["fg_dim"],
            activebackground=THEME["surface_alt"],
            activeforeground="#ffffff",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 8, "bold"),
            padx=7,
            pady=1,
            cursor="hand2",
        )
        self.log_toggle_btn.pack(side="right", padx=(6, 0))

        # 3) Collapsible Activity Log Drawer (hidden by default for minimal footprint)
        self.log_drawer = tk.Frame(
            self,
            bg=THEME["status_bg"],
            height=115,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.log_drawer.pack_propagate(False)

        log_hdr = tk.Frame(self.log_drawer, bg=THEME["card"], padx=8, pady=3)
        log_hdr.pack(fill="x")
        tk.Label(
            log_hdr,
            text="ACTIVITY LOG",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=("Segoe UI", 7, "bold"),
        ).pack(side="left")
        make_btn(log_hdr, "Clear", self._clear_log, padx=6, pady=0, font_size=8).pack(side="right", padx=(4, 0))
        make_btn(log_hdr, "Copy All", self._copy_all_log, padx=6, pady=0, font_size=8).pack(side="right")

        log_body = tk.Frame(self.log_drawer, bg=THEME["status_bg"])
        log_body.pack(fill="both", expand=True)

        self.log_text = tk.Text(
            log_body,
            bg=THEME["status_bg"],
            fg="#cbd5e1",
            insertbackground="#ffffff",
            selectbackground=THEME["blue"],
            selectforeground="#ffffff",
            font=("Consolas", 8),
            relief="flat",
            wrap="word",
            padx=8,
            pady=4,
        )
        from tkinter import ttk

        log_scroll = ttk.Scrollbar(log_body, orient="vertical", command=self.log_text.yview, style="Minimal.Vertical.TScrollbar")
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")
        make_text_readonly_copyable(
            self.log_text,
            on_copy=lambda t: self._copy_to_clipboard(t, silent=True),
            on_clear=self._clear_log,
        )

        # 4) Main Content Area (swaps views cleanly)
        self.content = tk.Frame(self, bg=THEME["bg"], padx=8, pady=6)
        self.content.pack(fill="both", expand=True)

        self.accounts_view = AccountsView(self.content, self)
        self.watcher_view = WatcherView(self.content, self)
        self.servers_view = ServersView(self.content, self)
        self.settings_view = SettingsView(self.content, self)

        self._views = {
            "accounts": self.accounts_view,
            "watcher": self.watcher_view,
            "servers": self.servers_view,
            "settings": self.settings_view,
        }
        self._switch_tab("accounts")

    def _switch_tab(self, tab_key: str):
        if self._mini_mode and tab_key != "accounts":
            self._toggle_mini_mode()
        self._active_tab = tab_key
        for k, view in self._views.items():
            if k == tab_key:
                view.pack(fill="both", expand=True)
            else:
                view.pack_forget()
        for k, btn in self._nav_buttons.items():
            if k == tab_key:
                btn.configure(bg=THEME["surface_alt"], fg=THEME["fg"])
            else:
                btn.configure(bg=THEME["bg"], fg=THEME["fg_dim"])

    def _toggle_mini_mode(self):
        self._mini_mode = not self._mini_mode
        if self._mini_mode:
            # Collapse log if open, stay on Accounts view, shrink window to Ultra-Mini
            if self._log_visible:
                self._toggle_log_drawer()
            self._switch_tab("accounts")
            self.nav_box.pack_forget()
            self.pill_773.pack_forget()
            self.pill_fps.pack_forget()
            self.launch_all_btn.configure(text="■" if self.is_launching else "▶", padx=8)
            self.mini_btn.configure(text="⤢", fg=THEME["fg"])
            self.minsize(*WINDOW_MINI_MIN)
            self.geometry(f"{WINDOW_MINI_SIZE[0]}x{WINDOW_MINI_SIZE[1]}")
            self.accounts_view.set_mini_mode(True)
        else:
            self.nav_box.pack(side="left", after=self.refresh_btn)
            self.pill_773.pack(side="left", padx=(3, 0), after=self.pill_multi)
            self.pill_fps.pack(side="left", padx=(3, 0), after=self.pill_watcher)
            self.launch_all_btn.configure(text="■ Stop" if self.is_launching else "▶ Launch", padx=10)
            self.mini_btn.configure(text="◱", fg=THEME["fg_dim"])
            self.minsize(*WINDOW_NORMAL_MIN)
            self.geometry(f"{WINDOW_NORMAL_SIZE[0]}x{WINDOW_NORMAL_SIZE[1]}")
            self.accounts_view.set_mini_mode(False)

    def _pill_toggle_multi(self):
        self.multi_var.set(not self.multi_var.get())
        self._toggle_multi()

    def _pill_toggle_watcher(self):
        self.auto_relaunch_var.set(not self.auto_relaunch_var.get())
        self._toggle_auto_relaunch()

    def _toggle_monitor_window(self):
        if self._monitor_win is not None:
            try:
                self._monitor_win.close()
            except Exception:
                pass
            self._monitor_win = None
            self._update_monitor_btn_style()
            return

        def on_mon_closed():
            self._monitor_win = None
            self._update_monitor_btn_style()

        self._monitor_win = MonitorWindow(self, on_close=on_mon_closed)
        self._update_monitor_btn_style()

    def _update_monitor_btn_style(self):
        if not hasattr(self, "monitor_btn"):
            return
        try:
            if self._monitor_win is not None:
                self.monitor_btn.config(
                    image=self._icons["monitor_on"],
                    bg="#0369a1",
                    highlightbackground="#0369a1",
                )
            else:
                self.monitor_btn.config(
                    image=self._icons["monitor_off"],
                    bg=THEME["surface"],
                    highlightbackground=THEME["border"],
                )
        except tk.TclError:
            pass

    def _update_header_pills(self):
        def style_text_pill(lbl, text, active, color_on="#166534", fg_on="#bbf7d0"):
            if active:
                lbl.config(text=text, bg=color_on, fg=fg_on, highlightbackground=color_on)
            else:
                lbl.config(text=text, bg=THEME["surface"], fg=THEME["fg_muted"], highlightbackground=THEME["border"])

        def style_icon_pill(lbl, icon_on, icon_off, active, color_on="#166534"):
            if active:
                lbl.config(image=icon_on, bg=color_on, highlightbackground=color_on)
            else:
                lbl.config(image=icon_off, bg=THEME["surface"], highlightbackground=THEME["border"])

        style_icon_pill(
            self.pill_multi,
            self._icons["multi_on"],
            self._icons["multi_off"],
            self.multi_var.get(),
            color_on="#166534",
        )
        locked_773 = self.win_utils.is_773_fix_active()
        style_text_pill(
            self.pill_773,
            "773",
            locked_773,
            color_on="#0f766e",
            fg_on="#ccfbf1",
        )
        style_icon_pill(
            self.pill_watcher,
            self._icons["watcher_on"],
            self._icons["watcher_off"],
            self.auto_relaunch_var.get(),
            color_on="#5b21b6",
        )
        fps_on = self.fps_enabled_var.get()
        fps_val = self.fps_value_var.get().strip() or "60"
        style_text_pill(
            self.pill_fps,
            f"{fps_val}fps" if fps_on else "FPS",
            fps_on,
            color_on="#1e3a8a",
            fg_on="#dbeafe",
        )

    # -----------------------------
    # Collapsible Log & Clipboard
    # -----------------------------
    def _toggle_log_drawer(self):
        if self._log_visible:
            self.log_drawer.pack_forget()
            self._log_visible = False
            self.log_toggle_btn.config(text="▲ Log")
        else:
            self.log_drawer.pack(fill="x", side="bottom", before=self.status_bar)
            self._log_visible = True
            self.log_toggle_btn.config(text="▼ Log")
            self.log_text.see("end")

    def _append_log(self, msg: str):
        ts = time.strftime("%H:%M:%S")

        def _do():
            self.log_text.insert("end", f"[{ts}] {msg}\n")
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 500:
                self.log_text.delete("1.0", f"{lines - 400}.0")
            self.log_text.see("end")

        self.after(0, _do)

    def _clear_log(self):
        self.log_text.delete("1.0", "end")

    def _copy_all_log(self):
        text = self.log_text.get("1.0", "end-1c").strip()
        if text:
            self._copy_to_clipboard(text)

    def _copy_to_clipboard(self, text: str, silent: bool = False):
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            if not silent:
                preview = text.replace("\n", " | ")
                self._set_status(f"Copied: {preview[:55]}{'…' if len(preview) > 55 else ''}", log=False)
        except tk.TclError:
            pass

    def _copy_tree_field(self, field: str):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        values = []
        for idx in sel:
            acc = self.accounts[idx]
            if field == "status":
                values.append(str(acc.get("_status", "Idle")))
            elif field == "presence":
                values.append(str(acc.get("_presence_text", "—")))
            else:
                values.append(str(acc.get(field, "")))
        self._copy_to_clipboard("\n".join(values))

    def _copy_selected_rows(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        lines = []
        for idx in sel:
            acc = self.accounts[idx]
            uname = f"Account #{idx + 1}" if self.hide_user_var.get() else acc.get("username", "Unknown")
            alias = acc.get("alias", "")
            target = acc.get("target", "")
            pres = acc.get("_presence_text", "—")
            st = acc.get("_status", "Idle")
            lines.append(f"{uname}\t{alias}\t{target}\t{pres}\t{st}")
        self._copy_to_clipboard("\n".join(lines))

    # -----------------------------
    # Persistence (100% compatible with accounts.enc.json)
    # -----------------------------
    def _collect_settings(self) -> dict:
        return {
            "delay": self.delay_var.get().strip() or "2",
            "hide_usernames": bool(self.hide_user_var.get()),
            "auto_min": bool(self.auto_min_var.get()),
            "auto_trim": bool(self.auto_trim_var.get()),
            "multi_roblox": bool(self.multi_var.get()),
            "fix_773": bool(self.fix_773_var.get()),
            "auto_close_dup": bool(self.auto_close_dup_var.get()),
            "auto_trim_10m": bool(self.auto_trim_10m_var.get()),
            "hotkeys": bool(self.hotkeys_var.get()),
            "auto_relaunch": bool(self.auto_relaunch_var.get()),
            "watcher_interval": self.watcher_interval_var.get().strip() or "30",
            "relaunch_cooldown": self.relaunch_cooldown_var.get().strip() or "90",
            "watcher_mode": self.watcher_mode_var.get() or "Process + Log + Presence",
            "watcher_scope": self.watcher_scope_var.get() or "Checked Accounts",
            "auto_presence": bool(self.auto_presence_var.get()),
            "presence_interval": self.presence_interval_var.get().strip() or "60",
            "fps_enabled": bool(self.fps_enabled_var.get()),
            "fps_value": self.fps_value_var.get().strip() or "60",
            "low_gfx": bool(self.low_gfx_var.get()),
            "mute_volume": bool(self.mute_vol_var.get()),
            "custom_fflags": self.custom_fflags_var.get().strip(),
            "potato_fflags": bool(self.potato_fflags_var.get()),
            "shuffle_server": bool(self.shuffle_server_var.get()),
            "prefer_smallest": bool(self.prefer_smallest_var.get()),
        }

    def _apply_settings(self, s: dict):
        if not isinstance(s, dict):
            return
        mapping = [
            ("delay", self.delay_var, str),
            ("hide_usernames", self.hide_user_var, bool),
            ("auto_min", self.auto_min_var, bool),
            ("auto_trim", self.auto_trim_var, bool),
            ("multi_roblox", self.multi_var, bool),
            ("fix_773", self.fix_773_var, bool),
            ("auto_close_dup", self.auto_close_dup_var, bool),
            ("auto_trim_10m", self.auto_trim_10m_var, bool),
            ("hotkeys", self.hotkeys_var, bool),
            ("auto_relaunch", self.auto_relaunch_var, bool),
            ("watcher_interval", self.watcher_interval_var, str),
            ("relaunch_cooldown", self.relaunch_cooldown_var, str),
            ("watcher_mode", self.watcher_mode_var, str),
            ("watcher_scope", self.watcher_scope_var, str),
            ("auto_presence", self.auto_presence_var, bool),
            ("presence_interval", self.presence_interval_var, str),
            ("fps_enabled", self.fps_enabled_var, bool),
            ("fps_value", self.fps_value_var, str),
            ("low_gfx", self.low_gfx_var, bool),
            ("mute_volume", self.mute_vol_var, bool),
            ("custom_fflags", self.custom_fflags_var, str),
            ("potato_fflags", self.potato_fflags_var, bool),
            ("shuffle_server", self.shuffle_server_var, bool),
            ("prefer_smallest", self.prefer_smallest_var, bool),
        ]
        for key, var, cast in mapping:
            if key in s:
                var.set(cast(s[key]))
        if "auto_trim_10m" not in s and "auto_afk" in s:
            self.auto_trim_10m_var.set(bool(s["auto_afk"]))

    def _on_setting_changed(self):
        self._update_header_pills()
        self._update_profile_indicator()
        if self._settings_loaded and self.master_password is not None:
            try:
                self._save_accounts()
            except Exception:
                pass

    def _load_accounts(self):
        if not self.storage.exists():
            pw = simpledialog.askstring(
                "Create Master Password",
                "Set a master password to encrypt your cookies locally\n(Leave blank to save without password):",
                show="*",
                parent=self,
            )
            self.master_password = pw or ""
            self._save_accounts()
            self._refresh_table()
            return

        raw = self.storage.read_raw()
        if raw.get("encrypted"):
            for _ in range(3):
                pw = simpledialog.askstring("Unlock Accounts", "Enter Master Password:", show="*", parent=self)
                if pw is None:
                    self.destroy()
                    sys.exit(0)
                try:
                    data = self.storage.decrypt(raw, pw)
                    self.master_password = pw
                    self.accounts = data.get("accounts", [])
                    self._apply_settings(data.get("settings") or {})
                    self._refresh_table()
                    return
                except Exception:
                    messagebox.showerror("Wrong Password", "Incorrect password. Try again.", parent=self)
            self.destroy()
            sys.exit(0)
        else:
            self.master_password = ""
            self.accounts = raw.get("accounts", [])
            self._apply_settings(raw.get("settings") or {})
            self._refresh_table()

    def _save_accounts(self):
        self.storage.save(self.accounts, self._collect_settings(), self.master_password or "")

    # -----------------------------
    # Account Actions
    # -----------------------------
    def _refresh_table(self):
        self.accounts_view.refresh()

    def _toggle_hide_usernames(self):
        self._refresh_table()
        self._on_setting_changed()

    def _toggle_all_checks(self):
        if not self.accounts:
            return
        all_checked = all(acc.get("enabled", True) for acc in self.accounts)
        new_state = not all_checked
        for acc in self.accounts:
            acc["enabled"] = new_state
        self._save_accounts()
        self._refresh_table()
        self._set_status("Checked all accounts." if new_state else "Unchecked all accounts.")

    def _add_account(self):
        """Launch Private Browser (InPrivate / Incognito) directly to roblox.com/login and auto-add account."""
        if self._add_login_running:
            self._add_login_cancel.set()
            self._set_status("Cancelling browser login...", log=False)
            return

        browser_name, exe_path = BrowserLoginHelper.find_browser()
        if not exe_path:
            messagebox.showwarning(
                "Browser Not Found",
                "Microsoft Edge, Google Chrome, or Brave not found.\nOpening manual cookie dialog instead.",
                parent=self,
            )
            self._add_account_manual()
            return

        self._add_login_running = True
        self._add_login_cancel.clear()
        self.accounts_view.add_btn.configure(text="✕ Cancel", bg=THEME["red"])

        def on_status(msg: str):
            self._set_status(msg, log=False)

        def worker():
            try:
                res = BrowserLoginHelper.login_and_get_cookie(self._add_login_cancel, on_status=on_status)

                def on_success():
                    self._add_login_running = False
                    self.accounts_view.add_btn.configure(text="+ Add", bg=THEME["blue"])
                    uname = res.get("username", "Unknown")
                    uid = str(res.get("user_id", ""))
                    cookie = res.get("cookie", "")

                    # Update existing account if already in list, otherwise append new
                    existing = None
                    for acc in self.accounts:
                        if (uid and str(acc.get("user_id") or "") == uid) or (
                            uname and str(acc.get("username") or "").lower() == uname.lower()
                        ):
                            existing = acc
                            break

                    if existing is not None:
                        existing["cookie"] = cookie
                        existing["username"] = uname
                        if uid:
                            existing["user_id"] = uid
                        action_msg = f"Updated cookie for existing account: {uname}"
                    else:
                        self.accounts.append(
                            {
                                "username": uname,
                                "user_id": uid,
                                "alias": "",
                                "target": "",
                                "job_id": "",
                                "cookie": cookie,
                                "enabled": True,
                            }
                        )
                        action_msg = f"Added account via {browser_name}: {uname}"

                    self._save_accounts()
                    self._refresh_table()
                    self._bring_to_front()
                    self._set_status(action_msg, log=True)

                self.after(0, on_success)
            except Exception as e:
                err_msg = str(e)

                def on_error():
                    self._add_login_running = False
                    self.accounts_view.add_btn.configure(text="+ Add", bg=THEME["blue"])
                    self._set_status(f"Browser login: {err_msg}", log=True)

                self.after(0, on_error)

        threading.Thread(target=worker, daemon=True).start()

    def _add_account_manual(self):
        dlg = AccountDialog(self, "Add Roblox Account")
        self._bring_to_front()
        if dlg.result:
            self.accounts.append(dlg.result)
            self._save_accounts()
            self._refresh_table()
            self._set_status(f"Added account: {dlg.result['username']}", log=True)

    def _edit_selected(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Account", "Please select an account to edit.", parent=self)
            return
        idx = sel[0]
        dlg = AccountDialog(self, "Edit Roblox Account", initial=self.accounts[idx])
        self._bring_to_front()
        if dlg.result:
            old = self.accounts[idx]
            dlg.result["enabled"] = old.get("enabled", True)
            for k in list(old.keys()):
                if k.startswith("_"):
                    dlg.result[k] = old[k]
            self.accounts[idx] = dlg.result
            self._save_accounts()
            self._refresh_table()
            self._set_status(f"Updated account: {dlg.result['username']}", log=True)

    def _remove_selected(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        if not messagebox.askyesno("Confirm", f"Remove {len(sel)} selected account(s)?", parent=self):
            return
        for idx in sorted(sel, reverse=True):
            self.accounts.pop(idx)
        self._save_accounts()
        self._refresh_table()
        self._set_status("Removed selected account(s).", log=True)

    def _toggle_selected_check(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        for idx in sel:
            self.accounts[idx]["enabled"] = not self.accounts[idx].get("enabled", True)
        self._save_accounts()
        self._refresh_table()

    def _bulk_set_map(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo(
                "Select Account(s)",
                "Highlight one or more accounts first (Ctrl+Click, Shift+Click, or Ctrl+A).",
                parent=self,
            )
            return
        target = simpledialog.askstring(
            f"+MAP ({len(sel)} account{'s' if len(sel) > 1 else ''})",
            f"Set Map / Server Link for {len(sel)} highlighted account(s):\n(Place ID, Game URL, or Private Server Share Link)",
            parent=self,
        )
        self._bring_to_front()
        if target is None:
            return
        target = target.strip()
        if target:
            try:
                RobloxAPI.parse_target(target)
            except Exception as e:
                messagebox.showerror("Invalid Format", str(e), parent=self)
                return
        for idx in sel:
            self.accounts[idx]["target"] = target
        self._save_accounts()
        self._refresh_table()
        self._set_status(f"Updated map for {len(sel)} account(s).", log=True)

    def _get_any_cookie(self) -> str:
        for acc in self.accounts:
            c = (acc.get("cookie") or "").strip()
            if c:
                return c
        return ""

    # -----------------------------
    # Launch & Close Handlers
    # -----------------------------
    def _on_launch_or_stop_click(self):
        if self.is_launching:
            self._stop_launch()
        else:
            self._start_batch_launch()

    def _set_launch_button_state(self, launching: bool):
        if launching:
            self.launch_all_btn.configure(
                text="■" if self._mini_mode else "■ Stop",
                bg=THEME["red"],
            )
        else:
            self.launch_all_btn.configure(
                text="▶" if self._mini_mode else "▶ Launch",
                bg=THEME["green"],
            )

    def _start_batch_launch(self):
        indices = [i for i, a in enumerate(self.accounts) if a.get("enabled", True)]
        if not indices:
            messagebox.showwarning("No Accounts Checked", "Check at least one account (☑) first.", parent=self)
            return
        self._run_launch_thread(indices)

    def _launch_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showwarning("No Selection", "Select one or more accounts to launch.", parent=self)
            return
        self._run_launch_thread(sel)

    def _close_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showwarning("No Selection", "Select one or more accounts to close.", parent=self)
            return
        total_closed = 0
        closed_names = []
        not_found_names = []

        for idx in sel:
            acc = self.accounts[idx]
            uname = acc.get("username", "Unknown")
            uid = str(acc.get("user_id") or "")
            tracker_id = acc.get("_tracker_id") or ""
            tracked_pids = acc.get("_pids") or []

            candidate_pids = self.win_utils.find_roblox_pids_for_account(
                tracked_pids=tracked_pids,
                tracker_id=tracker_id,
                username=uname,
                user_id=uid,
            )

            if not candidate_pids and not uid and acc.get("cookie"):
                try:
                    info = RobloxAPI.get_authenticated_user(acc["cookie"])
                    uid = str(info.get("id") or "")
                    if uid:
                        acc["user_id"] = uid
                        self._save_accounts()
                        candidate_pids = self.win_utils.find_roblox_pids_for_account(
                            tracked_pids=tracked_pids,
                            tracker_id=tracker_id,
                            username=uname,
                            user_id=uid,
                        )
                except Exception:
                    pass

            if candidate_pids:
                closed = self.win_utils.close_roblox_pids_graceful(candidate_pids, wait_sec=0.8)
                if closed:
                    total_closed += len(closed)
                    closed_names.append(uname)
                    acc["_pids"] = []
                    acc["_was_launched"] = False
                    acc["_status"] = "Closed"
                else:
                    not_found_names.append(uname)
            else:
                not_found_names.append(uname)

        self._refresh_table()
        if total_closed > 0:
            msg = f"Closed {total_closed} Roblox client(s) for: {', '.join(closed_names)}"
            if not_found_names:
                msg += f" (not running: {', '.join(not_found_names)})"
            self._set_status(msg, log=True)
        else:
            self._set_status(f"No running Roblox client found for: {', '.join(not_found_names)}.", log=True)

    def _run_launch_thread(self, indices, override_target: str = "", override_job_id: str = "", follow_user_id: str = ""):
        if self.is_launching:
            return
        try:
            delay = max(1, int(float(self.delay_var.get() or "2")))
        except ValueError:
            delay = 2

        self.is_launching = True
        self.stop_flag = False
        self._set_launch_button_state(True)

        def worker():
            with self._launch_lock:
                prepare_launch_environment(self)
                total = len(indices)
                errors = 0
                used_shuffle_jobs = set()

                for pos, idx in enumerate(indices, start=1):
                    if self.stop_flag:
                        self._set_status("Batch launch stopped by user.", log=True)
                        break
                    if idx >= len(self.accounts):
                        continue
                    acc = self.accounts[idx]
                    acc["_status"] = "Launching..."
                    self._set_status(f"[{pos}/{total}] Launching {acc['username']}...", log=True)
                    self.after(0, self._refresh_table)

                    launch_elapsed = 0.0
                    try:
                        ok, launch_elapsed, details = launch_single_account(
                            self,
                            acc,
                            override_target=override_target,
                            override_job_id=override_job_id,
                            follow_user_id=follow_user_id,
                            used_shuffle_jobs=used_shuffle_jobs,
                            allow_shuffle=not bool(override_job_id),
                            log_prefix=f"[{pos}/{total}] ",
                        )
                        if ok:
                            self._append_log(f"[{pos}/{total}] Launched {acc['username']} ({details})")
                        else:
                            self._append_log(f"[{pos}/{total}] Skipped {acc['username']}: {details}")
                            self.after(0, self._refresh_table)
                            continue
                    except Exception as e:
                        errors += 1
                        acc["_status"] = f"Error: {str(e)[:40]}"
                        self._set_status(f"Error on {acc['username']}: {e}", log=True)

                    self.after(0, self._refresh_table)

                    if pos < total and not self.stop_flag:
                        remaining_wait = max(1, int(round(delay - launch_elapsed)))
                        for sec in range(remaining_wait, 0, -1):
                            if self.stop_flag:
                                break
                            self._set_status(f"[{pos}/{total}] Waiting {sec}s before next account...", log=False)
                            time.sleep(1)
                        if self.auto_min_var.get():
                            self.win_utils.minimize_all_roblox()
                        if self.auto_trim_var.get():
                            self.win_utils.trim_ram_roblox()

                if (self.auto_min_var.get() or self.auto_trim_var.get()) and not self.stop_flag:
                    # Pass 1 (5s) + Pass 2 (10s) so slower-loading Roblox windows still get minimized/trimmed
                    for _ in range(2):
                        for _ in range(5):
                            if self.stop_flag:
                                break
                            time.sleep(1)
                        if self.stop_flag:
                            break
                        if self.auto_min_var.get():
                            self.win_utils.minimize_all_roblox()
                        if self.auto_trim_var.get():
                            self.win_utils.trim_ram_roblox()

                self.is_launching = False
                self.after(0, lambda: self._set_launch_button_state(False))
                if not self.stop_flag:
                    summary = f"Finished launching {total} account(s)."
                    if errors:
                        summary += f" ({errors} error(s) — see Log)"
                    self._set_status(summary, log=True)

        threading.Thread(target=worker, daemon=True).start()

    def _stop_launch(self):
        self.stop_flag = True
        self._set_status("Stopping after current launch...", log=True)

    def _set_status(self, msg: str, log: bool = False):
        self.after(0, lambda: self.status_var.set(msg))
        if log:
            self._append_log(msg)

    # -----------------------------
    # Auto-Relaunch Watcher
    # -----------------------------
    def _cancel_watcher_timer(self):
        if self._watcher_timer_id:
            try:
                self.after_cancel(self._watcher_timer_id)
            except Exception:
                pass
            self._watcher_timer_id = None

    def _toggle_auto_relaunch(self, save: bool = True):
        self._cancel_watcher_timer()
        if self.auto_relaunch_var.get():
            self._schedule_next_watcher_cycle()
            interval = self.watcher_interval_var.get().strip() or "30"
            mode = self.watcher_mode_var.get()
            self.watcher_status_var.set(f"Watcher ON · every {interval}s ({mode})")
            self._set_status(f"Auto-Relaunch Watcher enabled (every {interval}s, {mode}).", log=True)
        else:
            self.watcher_status_var.set("Watcher is OFF.")
            self._set_status("Auto-Relaunch Watcher disabled.", log=True)
        if save:
            self._on_setting_changed()
        else:
            self._update_header_pills()

    def _schedule_next_watcher_cycle(self):
        self._cancel_watcher_timer()
        if not self.auto_relaunch_var.get():
            return
        try:
            interval = max(10, int(float(self.watcher_interval_var.get() or "30")))
        except ValueError:
            interval = 30
        self._watcher_timer_id = self.after(interval * 1000, self._run_watcher_cycle)

    def _run_watcher_cycle_now(self):
        self._run_watcher_cycle(manual=True)

    def _run_watcher_cycle(self, manual: bool = False):
        if not manual:
            self._watcher_timer_id = None
            if not self.auto_relaunch_var.get():
                return
            self._schedule_next_watcher_cycle()

        if self._watcher_busy or self.is_launching:
            return
        self._watcher_busy = True

        mode = self.watcher_mode_var.get()
        scope = self.watcher_scope_var.get()
        try:
            cooldown = max(30.0, float(self.relaunch_cooldown_var.get() or "90"))
        except ValueError:
            cooldown = 90.0

        def worker():
            try:
                candidates = []
                for idx, acc in enumerate(list(self.accounts)):
                    if not (acc.get("target") or "").strip():
                        continue
                    if scope == "Previously Launched Only":
                        if not acc.get("_was_launched"):
                            continue
                    else:
                        if not acc.get("enabled", True):
                            continue
                    candidates.append((idx, acc))

                if not candidates:
                    self.after(0, lambda: self.watcher_status_var.set(f"Last check {time.strftime('%H:%M:%S')}: No eligible accounts."))
                    return

                presences = {}
                if "Presence" in mode:
                    uids = [str(a.get("user_id") or "") for _, a in candidates if str(a.get("user_id") or "").isdigit()]
                    if uids:
                        try:
                            presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
                        except Exception as e:
                            self._append_log(f"[Watcher] Presence API skipped: {e}")

                now = time.time()
                relaunch_queue = []

                for idx, acc in candidates:
                    uname = acc.get("username", "Unknown")
                    uid = str(acc.get("user_id") or "")
                    pids = self.win_utils.find_roblox_pids_for_account(
                        tracked_pids=acc.get("_pids") or [],
                        tracker_id=acc.get("_tracker_id") or "",
                        username=uname,
                        user_id=uid,
                    )
                    acc["_pids"] = pids

                    if uid in presences:
                        apply_presence_to_account(acc, presences[uid])

                    last_ts = float(acc.get("_last_launch_ts") or 0.0)
                    in_cooldown = (now - last_ts) < cooldown

                    reason = ""
                    if not pids:
                        reason = "Process closed / crashed"
                    else:
                        acc["_status"] = "Running ✓"
                        if "Log" in mode:
                            for pid in pids:
                                disc, log_reason = self.win_utils.check_process_log_disconnected(pid)
                                if disc:
                                    reason = log_reason or "Disconnected in log"
                                    break
                        if not reason and "Presence" in mode and uid in presences:
                            p = presences[uid]
                            if p["type"] != 2 and (now - last_ts) > 75.0:
                                reason = f"Presence={p['label']} (not In-Game)"

                    if reason:
                        acc["_status"] = "Disconnected"
                        if not in_cooldown:
                            relaunch_queue.append((idx, acc, reason, pids))
                        else:
                            rem = int(cooldown - (now - last_ts))
                            self._append_log(f"[Watcher] {uname}: {reason} (cooldown {rem}s left)")

                self.after(0, self._refresh_table)

                relaunched = 0
                if relaunch_queue and not self.is_launching:
                    try:
                        delay = max(1.0, float(self.delay_var.get() or "2"))
                    except ValueError:
                        delay = 2.0
                    with self._launch_lock:
                        prepare_launch_environment(self)
                        used_jobs = set()
                        total_q = len(relaunch_queue)
                        for pos, (_, acc, reason, pids) in enumerate(relaunch_queue, start=1):
                            if not self.auto_relaunch_var.get() and not manual:
                                break
                            uname = acc.get("username", "Unknown")
                            acc["_status"] = "Relaunching..."
                            self.after(0, self._refresh_table)
                            self._append_log(f"[Auto-Relaunch] {uname}: {reason} -> Relaunching...")
                            if pids:
                                self.win_utils.close_roblox_pids_graceful(pids, wait_sec=0.8)
                                acc["_pids"] = []
                            launch_elapsed = 0.0
                            try:
                                ok, launch_elapsed, details = launch_single_account(
                                    self, acc, used_shuffle_jobs=used_jobs, log_prefix="[Auto-Relaunch] "
                                )
                                if ok:
                                    relaunched += 1
                                    self._append_log(f"[Auto-Relaunch] Relaunched {uname} ({details})")
                            except Exception as e:
                                acc["_status"] = f"Error: {str(e)[:40]}"
                                self._append_log(f"[Auto-Relaunch] Error on {uname}: {e}")
                            self.after(0, self._refresh_table)

                            if pos < total_q:
                                remaining_wait = max(1, int(round(delay - launch_elapsed)))
                                time.sleep(remaining_wait)
                                if self.auto_min_var.get():
                                    self.win_utils.minimize_all_roblox()
                                if self.auto_trim_var.get():
                                    self.win_utils.trim_ram_roblox()

                        if relaunched > 0 and (self.auto_min_var.get() or self.auto_trim_var.get()):
                            do_min = bool(self.auto_min_var.get())
                            do_trim = bool(self.auto_trim_var.get())
                            for wait_sec in (5, 5):
                                time.sleep(wait_sec)
                                if do_min:
                                    self.win_utils.minimize_all_roblox()
                                if do_trim:
                                    self.win_utils.trim_ram_roblox()
                            actions = []
                            if do_min:
                                actions.append("Auto-Minimized")
                            if do_trim:
                                actions.append("Auto-Trimmed RAM")
                            self._append_log(f"[Auto-Relaunch] Post-launch: {' & '.join(actions)}.")

                ts = time.strftime("%H:%M:%S")
                msg = f"Last check {ts}: {len(candidates)} monitored · {relaunched} relaunched."
                self.after(0, lambda m=msg: self.watcher_status_var.set(m))
            finally:
                self._watcher_busy = False

        threading.Thread(target=worker, daemon=True).start()

    # -----------------------------
    # Live Presence & Status Refresh
    # -----------------------------
    def _cancel_presence_timer(self):
        if self._presence_timer_id:
            try:
                self.after_cancel(self._presence_timer_id)
            except Exception:
                pass
            self._presence_timer_id = None

    def _toggle_auto_presence(self):
        self._cancel_presence_timer()
        if self.auto_presence_var.get():
            self._schedule_next_presence_refresh()
        self._on_setting_changed()

    def _schedule_next_presence_refresh(self):
        self._cancel_presence_timer()
        if not self.auto_presence_var.get():
            return
        try:
            interval = max(15, int(float(self.presence_interval_var.get() or "60")))
        except ValueError:
            interval = 60
        self._presence_timer_id = self.after(interval * 1000, lambda: self._refresh_statuses(silent=True))

    def _refresh_statuses(self, silent: bool = False):
        if self.auto_presence_var.get():
            self._schedule_next_presence_refresh()
        if silent and is_hidden(self):
            # Launcher minimized: skip the presence API call; refresh once it is shown again.
            # (The Watcher does its own presence checks, so auto-rejoin is unaffected.)
            self._presence_stale = True
            return
        if self._presence_busy:
            return
        self._presence_busy = True
        if not silent:
            self.refresh_btn.config(state="disabled")
            self._set_status("Refreshing local clients & Live Presence...", log=False)

        def worker():
            try:
                running_count = 0
                idle_count = 0
                ingame_count = 0
                uid_resolved = False

                for acc in list(self.accounts):
                    uname = acc.get("username", "Unknown")
                    uid = str(acc.get("user_id") or "")
                    if not uid and acc.get("cookie"):
                        try:
                            info = RobloxAPI.get_authenticated_user(acc["cookie"])
                            uid = str(info.get("id") or "")
                            if uid:
                                acc["user_id"] = uid
                                uid_resolved = True
                        except Exception:
                            pass

                    pids = self.win_utils.find_roblox_pids_for_account(
                        tracked_pids=acc.get("_pids") or [],
                        tracker_id=acc.get("_tracker_id") or "",
                        username=uname,
                        user_id=uid,
                    )
                    if pids:
                        acc["_pids"] = pids
                        acc["_status"] = "Running ✓"
                        running_count += 1
                    else:
                        acc["_pids"] = []
                        if not str(acc.get("_status", "")).startswith("Error"):
                            acc["_status"] = "Idle"
                        idle_count += 1

                uids = [str(a.get("user_id") or "") for a in self.accounts if str(a.get("user_id") or "").isdigit()]
                presence_err = ""
                if uids:
                    try:
                        presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
                        for acc in self.accounts:
                            uid = str(acc.get("user_id") or "")
                            if uid in presences:
                                apply_presence_to_account(acc, presences[uid])
                                if presences[uid].get("type") == 2:
                                    ingame_count += 1
                    except Exception as e:
                        presence_err = str(e)

                if uid_resolved:
                    self.after(0, self._save_accounts)

                def finish():
                    self._refresh_table()
                    self.refresh_btn.config(state="normal")
                    if not silent:
                        msg = f"Refreshed: {running_count} running locally, {ingame_count} in-game, {idle_count} idle."
                        if presence_err:
                            msg += f" (Presence API: {presence_err[:60]})"
                        self._set_status(msg, log=True)

                self.after(0, finish)
            finally:
                self._presence_busy = False

        threading.Thread(target=worker, daemon=True).start()

    # -----------------------------
    # Public Server Browser & Follow User
    # -----------------------------
    def _extract_place_id_from_target(self, target: str) -> str:
        t = (target or "").strip()
        if not t:
            return ""
        try:
            parsed = RobloxAPI.parse_target(t)
            return str(parsed.get("place_id") or "")
        except Exception:
            m = re.search(r"(\d{5,})", t)
            return m.group(1) if m else ""

    def _fill_place_from_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("No Selection", "Select an account in the Accounts tab first.", parent=self)
            return
        acc = self.accounts[sel[0]]
        pid = self._extract_place_id_from_target(acc.get("target", ""))
        if not pid:
            messagebox.showwarning("No Place ID", "Selected account does not have a numeric Place ID / Game URL.", parent=self)
            return
        self.server_place_var.set(pid)

    def _open_highlighted_in_server_browser(self):
        self._fill_place_from_highlighted()
        self._switch_tab("servers")
        if self.server_place_var.get().strip().isdigit():
            self._fetch_public_servers()

    def _fetch_public_servers(self):
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        if not place_id.isdigit():
            messagebox.showwarning("Invalid Place ID", "Enter a valid numeric Place ID (or click 'From Acc').", parent=self)
            return
        self.server_place_var.set(place_id)
        sort_order = "Desc" if self.server_sort_var.get() == "Largest First" else "Asc"
        self.servers_view.fetch_srv_btn.config(state="disabled")
        self.server_count_var.set("Fetching...")

        def worker():
            try:
                servers = RobloxAPI.get_public_servers(
                    place_id, cookie=self._get_any_cookie(), sort_order=sort_order, limit=100, max_pages=2
                )

                def finish():
                    self._server_list_cache = servers
                    tree = self.servers_view.server_tree
                    tree.delete(*tree.get_children())
                    for idx, s in enumerate(servers):
                        players_txt = f"{s['playing']}/{s['maxPlayers']}"
                        fps_txt = f"{s['fps']:.1f}" if s["fps"] else "—"
                        tree.insert("", "end", iid=str(idx), values=(s["id"], players_txt, f"{s['ping']}ms", fps_txt))
                    self.server_count_var.set(f"{len(servers)} servers")
                    self.servers_view.fetch_srv_btn.config(state="normal")
                    self._set_status(f"Loaded {len(servers)} public servers for PlaceId={place_id}.", log=True)

                self.after(0, finish)
            except Exception as e:
                def on_err():
                    self.server_count_var.set("Load failed")
                    self.servers_view.fetch_srv_btn.config(state="normal")
                    messagebox.showerror("Server List Error", str(e), parent=self)

                self.after(0, on_err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_server_tree_right_click(self, event):
        tree = self.servers_view.server_tree
        row = tree.identify_row(event.y)
        if row:
            tree.selection_set(row)
            self.servers_view.server_menu.tk_popup(event.x_root, event.y_root)

    def _get_selected_server(self):
        sel = self.servers_view.server_tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if 0 <= idx < len(self._server_list_cache):
            return self._server_list_cache[idx]
        return None

    def _copy_selected_server_job(self):
        srv = self._get_selected_server()
        if srv:
            self._copy_to_clipboard(srv["id"])

    def _apply_server_job_to_selected(self):
        srv = self._get_selected_server()
        if not srv:
            messagebox.showinfo("Select Server", "Click a server in the Server Browser list first.", parent=self)
            return
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=self)
            return
        place_id = self.server_place_var.get().strip()
        for idx in sel:
            acc = self.accounts[idx]
            if place_id.isdigit():
                acc["target"] = place_id
            acc["job_id"] = srv["id"]
        self._save_accounts()
        self._refresh_table()
        self._set_status(f"Assigned JobId {srv['id'][:12]}… to {len(sel)} account(s).", log=True)

    def _launch_selected_to_server(self):
        srv = self._get_selected_server()
        if not srv:
            messagebox.showinfo("Select Server", "Click a server in the Server Browser list first.", parent=self)
            return
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=self)
            return
        place_id = self.server_place_var.get().strip()
        if not place_id.isdigit():
            messagebox.showwarning("Place ID Missing", "Enter a numeric Place ID first.", parent=self)
            return
        self._run_launch_thread(sel, override_target=place_id, override_job_id=srv["id"])

    def _join_smallest_server(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=self)
            return
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        if not place_id.isdigit():
            place_id = self._extract_place_id_from_target(self.accounts[sel[0]].get("target", ""))
        if not place_id.isdigit():
            messagebox.showwarning("Place ID Missing", "Enter a numeric Place ID (or set one on the selected account).", parent=self)
            return

        self._set_status(f"Finding smallest server for PlaceId={place_id}...", log=True)

        def worker():
            try:
                job_id, srv = RobloxAPI.pick_server_job_id(
                    place_id, cookie=self._get_any_cookie(), exact_smallest=True
                )
                if not job_id:
                    self.after(0, lambda: messagebox.showwarning("No Servers", "No non-full public servers found.", parent=self))
                    return
                info = f"Smallest server found ({srv['playing']}/{srv['maxPlayers']}, ping {srv['ping']}ms)"
                self._append_log(f"{info}: {job_id}")
                self.after(0, lambda: self._run_launch_thread(sel, override_target=place_id, override_job_id=job_id))
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror("Join Smallest Error", err, parent=self))

        threading.Thread(target=worker, daemon=True).start()

    def _check_follow_target(self):
        uname = self.follow_user_var.get().strip()
        if not uname:
            messagebox.showwarning("Username Required", "Enter a Roblox username to check.", parent=self)
            return
        self.follow_info_var.set(f"Looking up '{uname}'...")

        def worker():
            try:
                user = RobloxAPI.get_user_id_by_username(uname, cookie=self._get_any_cookie())
                uid = user["id"]
                pres_map = RobloxAPI.get_presences([uid], cookie=self._get_any_cookie())
                p = pres_map.get(uid, {})
                loc = p.get("lastLocation") or ""
                label = p.get("label", "Offline")
                detail = f"{user['name']} (ID: {uid}) — {label}"
                if loc and p.get("type") == 2:
                    detail += f" ({loc})"
                self.after(0, lambda d=detail: self.follow_info_var.set(d))
                self._set_status(f"Follow check: {detail}", log=True)
            except Exception as e:
                self.after(0, lambda err=str(e): self.follow_info_var.set(f"Lookup error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _quick_follow_dialog(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        uname = simpledialog.askstring("Follow User", "Enter Roblox username to follow:", parent=self)
        self._bring_to_front()
        if uname and uname.strip():
            self.follow_user_var.set(uname.strip())
            self._launch_follow_user(use_checked=False)

    def _launch_follow_user(self, use_checked: bool = False):
        uname = self.follow_user_var.get().strip()
        if not uname:
            messagebox.showwarning("Username Required", "Enter a target Roblox username to follow.", parent=self)
            return
        if use_checked:
            indices = [i for i, a in enumerate(self.accounts) if a.get("enabled", True)]
        else:
            indices = self.accounts_view.get_selected_indices()
        if not indices:
            msg = "Check at least one account first." if use_checked else "Select one or more accounts in the Accounts tab first."
            messagebox.showwarning("No Accounts Selected", msg, parent=self)
            return

        self.follow_info_var.set(f"Resolving '{uname}'...")

        def worker():
            try:
                user = RobloxAPI.get_user_id_by_username(uname, cookie=self._get_any_cookie())
                uid = user["id"]
                self.after(0, lambda: self.follow_info_var.set(f"Following {user['name']} (ID: {uid}) with {len(indices)} account(s)..."))
                self.after(0, lambda: self._run_launch_thread(indices, follow_user_id=uid))
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror("Follow User Error", err, parent=self))

        threading.Thread(target=worker, daemon=True).start()

    # -----------------------------
    # Error 773 & FFlags / FPS Handlers
    # -----------------------------
    def _update_773_status_label(self):
        if self.win_utils.is_773_fix_active():
            self.status_773_var.set("Locked ✓")
        elif self.fix_773_var.get():
            self.status_773_var.set("Pending")
        else:
            self.status_773_var.set("Off")

    def _toggle_773_fix(self):
        if self.fix_773_var.get():
            _, msg = self.win_utils.enable_773_fix()
            self._set_status(msg, log=True)
        else:
            self.win_utils.disable_773_fix()
            self._set_status("Error 773 Fix disabled (RobloxCookies.dat unlocked).", log=True)
        self._update_773_status_label()
        self._on_setting_changed()

    def _retry_773_lock(self):
        self.fix_773_var.set(True)
        _, msg = self.win_utils.enable_773_fix()
        self._set_status(msg, log=True)
        self._update_773_status_label()
        self._on_setting_changed()

    def _rescan_roblox_version(self, silent: bool = False):
        xml_path = ClientSettingsPatcher.get_global_settings_path()
        summary = ClientSettingsPatcher.read_global_settings_summary(xml_path)
        ver_dir = ClientSettingsPatcher.get_active_version_dir()

        parts = []
        if summary:
            fps_cur = summary.get("FramerateCap", "?")
            qual_cur = summary.get("SavedQualityLevel", "?")
            vol_cur = summary.get("MasterVolume", "?")
            try:
                vol_pct = f"{int(round(float(vol_cur) * 100))}%"
            except Exception:
                vol_pct = vol_cur
            parts.append(f"XML [FPS: {fps_cur} · Qual: {qual_cur}/10 · Vol: {vol_pct}]")
        else:
            parts.append("GlobalBasicSettings_13.xml: Not found")

        if ver_dir:
            parts.append(os.path.basename(ver_dir))

        text = " | ".join(parts)
        self.roblox_ver_var.set(text)
        if not silent:
            self._set_status(f"Scanned Roblox settings: {text}", log=True)

    def _set_fps_preset(self, fps_val: int):
        self.fps_enabled_var.set(True)
        self.fps_value_var.set(str(fps_val))
        self._on_fflags_toggle()

    def _on_fflags_toggle(self):
        self._on_setting_changed()

    def _profile_vars(self) -> dict:
        return {
            "fps_enabled": self.fps_enabled_var,
            "fps_value": self.fps_value_var,
            "low_gfx": self.low_gfx_var,
            "potato_fflags": self.potato_fflags_var,
            "mute_volume": self.mute_vol_var,
            "auto_trim_10m": self.auto_trim_10m_var,
        }

    def _apply_profile(self, key: str):
        """Set every toggle a profile controls, then apply it to Roblox right away."""
        profile = PROFILES[key]
        variables = self._profile_vars()
        for name, value in profile.settings.items():
            variables[name].set(value)
        self._toggle_auto_trim_10m(save=False)
        self._apply_fflags_now(auto_graphics=profile.auto_graphics, restore_volume=not profile.settings["mute_volume"])
        self._show_toast(f"Profile: {profile.label}", duration_ms=1200)

    def _update_profile_indicator(self):
        key = detect_profile(self._collect_settings())
        self.profile_var.set(f"Profile: {PROFILES[key].label}" if key else "Profile: Custom")
        view = getattr(self, "settings_view", None)
        if view is not None:
            view.highlight_profile(key)

    def _browse_custom_fflags(self):
        path = filedialog.askopenfilename(
            title="Select Custom ClientAppSettings.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            parent=self,
        )
        self._bring_to_front()
        if path:
            self.custom_fflags_var.set(path)
            self._on_setting_changed()

    def _clear_custom_fflags(self):
        self.custom_fflags_var.set("")
        self._on_setting_changed()

    def _apply_fflags_now(self, auto_graphics: bool = False, restore_volume: bool = False):
        try:
            fps_val = int(self.fps_value_var.get().strip() or "60")
        except ValueError:
            messagebox.showwarning("Invalid FPS", "Enter a valid number for Framerate Cap.", parent=self)
            return

        msgs = []
        all_ok = True

        if self.fps_enabled_var.get() or self.low_gfx_var.get() or self.mute_vol_var.get() or auto_graphics or restore_volume:
            ok, msg = ClientSettingsPatcher.apply_global_settings(
                fps_enabled=self.fps_enabled_var.get(),
                fps_value=fps_val,
                low_gfx=self.low_gfx_var.get(),
                mute_volume=self.mute_vol_var.get(),
                auto_graphics=auto_graphics,
                restore_volume=restore_volume,
            )
            msgs.append(msg)
            if not ok:
                all_ok = False

        # ClientAppSettings.json: potato preset and/or custom JSON. Also runs when both are off
        # but a file exists, so unticking Potato FFlags removes them again.
        potato = self.potato_fflags_var.get()
        custom_path = self.custom_fflags_var.get().strip()
        ver_dir = ClientSettingsPatcher.get_active_version_dir()
        has_json = bool(ver_dir) and os.path.isfile(ClientSettingsPatcher.get_settings_path(ver_dir))
        if potato or custom_path or has_json:
            if ver_dir:
                ok2, msg2 = ClientSettingsPatcher.apply_settings(ver_dir, potato=potato, custom_json_path=custom_path)
                msgs.append(msg2)
                if not ok2:
                    all_ok = False
            else:
                msgs.append("Roblox version folder not found for FFlags.")
                all_ok = False

        if not msgs:
            messagebox.showinfo(
                "Nothing Enabled",
                "Check at least one option (FPS Cap, Lowest Graphics, Potato FFlags, Mute Audio, or Custom JSON) first.",
                parent=self,
            )
            return

        combined = " | ".join(msgs)
        self._set_status(combined, log=True)
        self._rescan_roblox_version(silent=True)
        self._on_setting_changed()
        if not all_ok:
            messagebox.showerror("Settings Error", combined, parent=self)

    def _reset_fflags_now(self):
        msgs = []
        _, msg_xml = ClientSettingsPatcher.reset_global_settings()
        msgs.append(msg_xml)
        ver_dir = ClientSettingsPatcher.get_active_version_dir()
        if ver_dir:
            _, msg_json = ClientSettingsPatcher.reset_settings(ver_dir)
            if "Removed" in msg_json:
                msgs.append(msg_json)
        self.fps_enabled_var.set(False)
        self.low_gfx_var.set(False)
        self.mute_vol_var.set(False)
        self.potato_fflags_var.set(False)
        self.custom_fflags_var.set("")
        self._set_status(" | ".join(msgs), log=True)
        self._rescan_roblox_version(silent=True)
        self._on_setting_changed()

    # -----------------------------
    # Multi-Roblox, Hotkeys, Window Tools & Security
    # -----------------------------
    def _toggle_multi(self):
        if self.multi_var.get():
            ok, msg = self.win_utils.enable_multi_roblox()
            self._set_status(msg, log=True)
            if not ok:
                self.multi_var.set(False)
                messagebox.showwarning("Multi-Roblox", msg, parent=self)
        else:
            self.win_utils.disable_multi_roblox()
            self._set_status("Multi-Roblox disabled.", log=True)
        self._on_setting_changed()

    def _show_toast(self, msg: str, duration_ms: int = 1400):
        def _do():
            self._hide_toast()
            try:
                tw = tk.Toplevel(self)
                tw.overrideredirect(True)
                tw.attributes("-topmost", True)
                tw.configure(bg="#111827")
                lbl = tk.Label(
                    tw,
                    text=msg,
                    bg="#111827",
                    fg="#f8fafc",
                    font=("Segoe UI", 8, "bold"),
                    padx=10,
                    pady=5,
                    highlightthickness=1,
                    highlightbackground=THEME["blue"],
                )
                lbl.pack()
                tw.update_idletasks()
                x = self.winfo_pointerx() + 16
                y = self.winfo_pointery() + 16
                tw.geometry(f"+{x}+{y}")
                self._toast_win = tw
                if duration_ms > 0:
                    self._toast_after_id = self.after(duration_ms, self._hide_toast)
            except tk.TclError:
                pass

        self.after(0, _do)

    def _hide_toast(self):
        if self._toast_after_id:
            try:
                self.after_cancel(self._toast_after_id)
            except Exception:
                pass
            self._toast_after_id = None
        if self._toast_win:
            try:
                self._toast_win.destroy()
            except Exception:
                pass
            self._toast_win = None

    def _toggle_hotkeys(self, save: bool = True):
        if self.hotkeys_var.get():
            reg = self.hotkey_mgr.start()
            if reg:
                self._set_status("Global Hotkeys active: F4=Trim, F6=Tiny, F7=Grid, F8=Show/Hide, F9=Min, F10=Restore", log=True)
            else:
                self._set_status("Could not register Global Hotkeys (keys may be in use by another app).", log=True)
        else:
            self.hotkey_mgr.stop()
            self._set_status("Global Hotkeys disabled.", log=True)
        if save:
            self._on_setting_changed()

    def _toggle_auto_trim_10m(self, save: bool = True):
        self._cancel_maintenance_timers()
        if self.auto_trim_10m_var.get():
            self._schedule_next_maintenance()
            self._set_status("Auto Trim RAM enabled (every 10 minutes).", log=True)
        else:
            self._set_status("Auto Trim RAM (10m) disabled.", log=True)
        if save:
            self._on_setting_changed()

    def _cancel_maintenance_timers(self):
        if self._maint_timer_id:
            try:
                self.after_cancel(self._maint_timer_id)
            except Exception:
                pass
            self._maint_timer_id = None
        if self._maint_countdown_id:
            try:
                self.after_cancel(self._maint_countdown_id)
            except Exception:
                pass
            self._maint_countdown_id = None
        self._maint_countdown_val = 0

    def _schedule_next_maintenance(self):
        self._cancel_maintenance_timers()
        if self.auto_trim_10m_var.get():
            self._maint_timer_id = self.after(600_000, self._run_scheduled_trim_ram)

    def _run_scheduled_trim_ram(self):
        self._maint_timer_id = None
        if not self.auto_trim_10m_var.get():
            return
        self._schedule_next_maintenance()

        def worker():
            n = self.win_utils.trim_ram_roblox()
            if n > 0:
                self._set_status(f"Auto Trim RAM (10m): trimmed RAM for {n} Roblox client(s).", log=True)

        threading.Thread(target=worker, daemon=True).start()

    def _arrange_tiny_windows(self, show_toast: bool = False):
        self._tiny_mode_active = True
        n = self.win_utils.arrange_roblox_windows(width=320, height=240)
        msg = f"Shrunk {n} Roblox client(s) to Tiny 320x240." if n > 0 else "No Roblox clients found."
        self._set_status(msg, log=True)
        if show_toast:
            self._show_toast(msg, duration_ms=1200)

    def _arrange_windows(self, show_toast: bool = False):
        self._tiny_mode_active = False
        n = self.win_utils.arrange_roblox_windows(width=800, height=600)
        msg = f"Arranged {n} Roblox client(s) in 800x600 grid." if n > 0 else "No Roblox clients found."
        self._set_status(msg, log=True)
        if show_toast:
            self._show_toast(msg, duration_ms=1200)

    def _minimize_all(self, show_toast: bool = False):
        n = self.win_utils.minimize_all_roblox()
        msg = f"Minimized {n} Roblox window(s)." if n > 0 else "No Roblox clients found."
        self._set_status(msg, log=True)
        if show_toast:
            self._show_toast(msg, duration_ms=1200)

    def _restore_all(self, show_toast: bool = False):
        n = self.win_utils.restore_all_roblox()
        if n > 0 and self._tiny_mode_active:
            self.after(80, lambda: self.win_utils.arrange_roblox_windows(width=320, height=240))
            self.after(220, lambda: self.win_utils.arrange_roblox_windows(width=320, height=240))
            msg = f"Restored {n} Roblox window(s) in Tiny 320x240."
        else:
            msg = f"Restored {n} Roblox window(s)." if n > 0 else "No Roblox clients found."
        self._set_status(msg, log=True)
        if show_toast:
            self._show_toast(msg, duration_ms=1200)

    def _trim_ram(self, show_toast: bool = False):
        n = self.win_utils.trim_ram_roblox()
        msg = f"Trimmed RAM for {n} Roblox client(s)." if n > 0 else "No Roblox clients found."
        self._set_status(msg, log=True)
        if show_toast:
            self._show_toast(msg, duration_ms=1200)

    def _close_all_roblox(self):
        n = self.win_utils.close_all_roblox()
        if n > 0:
            for acc in self.accounts:
                acc["_pids"] = []
                acc["_was_launched"] = False
                if acc.get("_status") in ("Launched ✓", "Running ✓", "Launching...", "Relaunching..."):
                    acc["_status"] = "Closed"
            self._refresh_table()
        self._set_status(f"Closed {n} Roblox process(es).", log=True)

    def _change_password(self):
        pw = simpledialog.askstring(
            "Change Master Password",
            "Enter new master password (leave blank to disable encryption):",
            show="*",
            parent=self,
        )
        self._bring_to_front()
        if pw is None:
            return
        self.master_password = pw
        self._save_accounts()
        self._set_status("Master password updated and accounts saved.", log=True)

    def _on_close(self):
        self._add_login_cancel.set()
        self._cancel_maintenance_timers()
        self._cancel_watcher_timer()
        self._cancel_presence_timer()
        self._hide_toast()
        if self._monitor_win is not None:
            try:
                self._monitor_win.close()
            except Exception:
                pass
            self._monitor_win = None
        self.hotkey_mgr.stop()
        self.win_utils.disable_773_fix()
        self.win_utils.disable_multi_roblox()
        self.destroy()
