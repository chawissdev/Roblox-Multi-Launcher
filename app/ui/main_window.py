"""Minimal & Ultra-Mini Main Window for Roblox Multi-Account Launcher."""

import sys
import threading
import time
import tkinter as tk

import app.config as app_config
from app.config import (
    APP_TITLE,
    THEME,
    WINDOW_MINI_MIN,
    WINDOW_MINI_SIZE,
    WINDOW_NORMAL_MIN,
    WINDOW_NORMAL_SIZE,
)
from app.core.storage import AccountStorage
from app.system.hotkeys import GlobalHotkeyManager
from app.system.win_utils import WindowsUtils, apply_dark_titlebar
from app.ui.controllers.accounts import AccountsMixin
from app.ui.controllers.fflags import FFlagsMixin
from app.ui.controllers.launch import LaunchMixin
from app.ui.controllers.macros import MacrosMixin
from app.ui.controllers.presence import PresenceMixin
from app.ui.controllers.servers import ServersMixin
from app.ui.controllers.tools import WindowToolsMixin
from app.ui.controllers.watcher import WatcherMixin
from app.ui.dialogs.monitor_window import MonitorWindow
from app.ui.icons import make_macro_icon, make_monitor_icon, make_multi_icon, make_watcher_icon
from app.ui.theme import (
    attach_tooltip,
    make_btn,
    make_text_readonly_copyable,
    setup_minimal_styles,
)
from app.ui.views.accounts_view import AccountsView
from app.ui.views.macros_view import MacrosView
from app.ui.views.servers_view import ServersView
from app.ui.views.settings_view import SettingsView
from app.ui.views.watcher_view import WatcherView


class RobloxLauncherApp(
    AccountsMixin,
    LaunchMixin,
    WatcherMixin,
    MacrosMixin,
    PresenceMixin,
    ServersMixin,
    FFlagsMixin,
    WindowToolsMixin,
    tk.Tk,
):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(f"{WINDOW_NORMAL_SIZE[0]}x{WINDOW_NORMAL_SIZE[1]}")
        self.minsize(*WINDOW_NORMAL_MIN)
        self.configure(bg=THEME["bg"])
        apply_dark_titlebar(self)

        self.storage = AccountStorage(app_config.DATA_FILE)
        self.win_utils = WindowsUtils()
        self.accounts = []
        self.master_password = None
        self.is_launching = False
        self.stop_flag = False
        self._launch_lock = threading.Lock()
        self._watcher_busy = False
        self._presence_busy = False
        self._presence_stale = False
        self._last_presence_ts = 0.0
        self._last_watcher_checked_all = False
        self._watcher_timer_id = None
        self._presence_timer_id = None
        self._periodic_timer_id = None
        self._periodic_next_ts = None
        self._toast_win = None
        self._toast_after_id = None
        self._monitor_win = None
        self._add_login_running = False
        self._add_login_cancel = threading.Event()
        self._tiny_mode_active = False
        self._settings_loaded = False
        self._server_list_cache = []
        self._log_visible = False
        self._log_expanded = False
        self._mini_mode = False
        self._active_tab = "accounts"
        self._pre_mini_tab = "accounts"

        # Core settings variables (keys match accounts.enc.json 100%)
        self.delay_var = tk.StringVar(value="5")
        self.hide_user_var = tk.BooleanVar(value=False)
        self.auto_min_var = tk.BooleanVar(value=True)
        self.auto_trim_var = tk.BooleanVar(value=False)
        self.multi_var = tk.BooleanVar(value=True)
        self.fix_773_var = tk.BooleanVar(value=True)
        self.auto_close_dup_var = tk.BooleanVar(value=True)
        self.auto_trim_10m_var = tk.BooleanVar(value=False)
        self.anti_afk_10m_var = tk.BooleanVar(value=False)
        self.periodic_status_var = tk.StringVar(value="Off")
        self.protection_var = tk.StringVar(value="")
        self.hotkeys_var = tk.BooleanVar(value=True)

        # Watcher settings
        self.auto_relaunch_var = tk.BooleanVar(value=False)
        self.watcher_interval_var = tk.StringVar(value="30")
        self.relaunch_cooldown_var = tk.StringVar(value="90")
        self.watcher_mode_var = tk.StringVar(value="Process + Log + Presence")
        self.watcher_scope_var = tk.StringVar(value="Checked Accounts")
        self.watcher_server_var = tk.StringVar(value="Account Default")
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

        self._init_macro_vars()

        # Global Hotkey Manager (launcher F4, F6-F10 + Macro hotkeys reloaded dynamically)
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
            relaxed_modifier_ids=set(),
        )

        setup_minimal_styles(self)
        self._build_ui()
        self._load_accounts()
        self._load_macros_from_disk()
        self._sync_macro_ui()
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
        else:
            self._reload_all_hotkeys()
        self._schedule_macro_poll()
        self._schedule_macro_scheduler_tick()
        self._schedule_next_periodic()
        if self.auto_relaunch_var.get():
            self._toggle_auto_relaunch(save=False)
        self._update_header_pills()
        self._update_profile_indicator()
        self._sync_normal_minsize(ensure_geometry=True)

        self.after(600, lambda: self._refresh_statuses(silent=True))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Map>", self._on_main_map, add="+")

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
            padx=6,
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
            padx=8,
            pady=3,
        )
        self.launch_all_btn.pack(side="left", padx=(0, 3))

        self.refresh_btn = make_btn(
            self.header,
            "↻",
            self._refresh_statuses,
            bg=THEME["surface_alt"],
            padx=6,
            pady=3,
        )
        self.refresh_btn.pack(side="left", padx=(0, 6))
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
            ("macros", "Macros"),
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
                padx=6,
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
            padx=5,
            pady=2,
            font_size=9,
        )
        self.mini_btn.pack(side="right", padx=(4, 0))

        # Crisp pixel icons for M (Multi-Roblox), W (Watcher), Macro, and Monitor pills
        self._icons = {
            "multi_on": make_multi_icon(self, "#bbf7d0"),
            "multi_off": make_multi_icon(self, THEME["fg_muted"]),
            "watcher_on": make_watcher_icon(self, "#ede9fe"),
            "watcher_off": make_watcher_icon(self, THEME["fg_muted"]),
            "macro_on": make_macro_icon(self, "#fef3c7"),
            "macro_off": make_macro_icon(self, THEME["fg_muted"]),
            "monitor_on": make_monitor_icon(self, "#e0f2fe"),
            "monitor_off": make_monitor_icon(self, THEME["fg_dim"]),
        }

        self.monitor_btn = tk.Label(
            self.right_bar,
            image=self._icons["monitor_off"],
            bg=THEME["surface"],
            cursor="hand2",
            padx=5,
            pady=3,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.monitor_btn.pack(side="right", padx=(3, 0))
        self.monitor_btn.bind("<Button-1>", lambda _e: self._toggle_monitor_window())

        def make_pill(on_click, text="", image=None, width=None, padx=5, pady=None, font_size=8):
            kwargs = {
                "bg": THEME["surface"],
                "fg": THEME["fg_dim"],
                "cursor": "hand2",
                "highlightthickness": 1,
                "highlightbackground": THEME["border"],
            }
            if image is not None:
                kwargs.update({"image": image, "padx": padx, "pady": 3 if pady is None else pady})
            else:
                kwargs.update({
                    "text": text,
                    "font": ("Segoe UI", font_size, "bold"),
                    "padx": padx,
                    "pady": 2 if pady is None else pady,
                    "anchor": "center",
                })
                if width is not None:
                    kwargs["width"] = width
            lbl = tk.Label(self.right_bar, **kwargs)
            lbl.pack(side="left", padx=(2, 0))
            lbl.bind("<Button-1>", lambda _e: on_click())
            return lbl

        self.pill_multi = make_pill(self._pill_toggle_multi, image=self._icons["multi_on"])
        self.pill_watcher = make_pill(self._pill_toggle_watcher, image=self._icons["watcher_off"])
        self.pill_macro = make_pill(lambda: self._switch_tab("macros"), image=self._icons["macro_off"])
        self.pill_fps = make_pill(
            lambda: self._switch_tab("settings"),
            text="FPS",
            padx=5,
            pady=1,
            font_size=7,
        )

        attach_tooltip(
            self.pill_multi,
            lambda: f"Multi-Roblox Mutex: {'ON' if self.multi_var.get() else 'OFF'} (click to toggle)",
        )
        attach_tooltip(
            self.pill_watcher,
            lambda: f"Auto-Relaunch Watcher: {'ON' if self.auto_relaunch_var.get() else 'OFF'} (click to toggle)",
        )
        attach_tooltip(
            self.pill_macro,
            lambda: (
                "Macro Recording active (click to open Macros)"
                if self.input_recorder.is_recording
                else (
                    f"Macros running: {len(self.macro_engine.running_macro_ids())} (click to open Macros)"
                    if self.macro_engine.running_macro_ids()
                    else "Macros: Idle (click to open Macros)"
                )
            ),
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
            lambda: (
                f"Expand to Minimal Mode ({WINDOW_NORMAL_SIZE[0]}×{WINDOW_NORMAL_SIZE[1]})"
                if self._mini_mode
                else f"Switch to Ultra-Mini Mode ({WINDOW_MINI_SIZE[0]}×{WINDOW_MINI_SIZE[1]})"
            ),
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

        # 3) Collapsible Activity Log Drawer (hidden by default; 1-click Compact / Expand)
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
        make_btn(log_hdr, "Copy All", self._copy_all_log, padx=6, pady=0, font_size=8).pack(side="right", padx=(4, 0))
        self.log_expand_btn = make_btn(log_hdr, "⤢ Expand", self._toggle_expand_log, padx=6, pady=0, font_size=8)
        self.log_expand_btn.pack(side="right")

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
        self.macros_view = MacrosView(self.content, self)
        self.servers_view = ServersView(self.content, self)
        self.settings_view = SettingsView(self.content, self)

        self._views = {
            "accounts": self.accounts_view,
            "watcher": self.watcher_view,
            "macros": self.macros_view,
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

    def _sync_normal_minsize(self, ensure_geometry: bool = False):
        """Ensure normal-mode minimum width never clips top-bar pills (e.g. FPS box)."""
        if self._mini_mode or not hasattr(self, "header"):
            return
        self.update_idletasks()
        min_w = max(WINDOW_NORMAL_MIN[0], self.header.winfo_reqwidth() + 6)
        self.minsize(min_w, WINDOW_NORMAL_MIN[1])
        if ensure_geometry and WINDOW_NORMAL_SIZE[0] < min_w:
            self.geometry(f"{min_w}x{WINDOW_NORMAL_SIZE[1]}")

    def _toggle_mini_mode(self):
        self._mini_mode = not self._mini_mode
        if self._mini_mode:
            # Collapse log if open, remember active tab, stay on Accounts view, shrink window to Ultra-Mini
            self._pre_mini_tab = self._active_tab
            if self._log_visible:
                self._toggle_log_drawer()
            self._switch_tab("accounts")
            self.nav_box.pack_forget()
            self.pill_macro.pack_forget()
            self.pill_fps.pack_forget()
            self.launch_all_btn.configure(text="■" if self.is_launching else "▶", padx=8)
            self.mini_btn.configure(text="⤢", fg=THEME["fg"])
            self.minsize(*WINDOW_MINI_MIN)
            self.geometry(f"{WINDOW_MINI_SIZE[0]}x{WINDOW_MINI_SIZE[1]}")
            self.accounts_view.set_mini_mode(True)
        else:
            self.nav_box.pack(side="left", after=self.refresh_btn)
            self.pill_macro.pack(side="left", padx=(2, 0), after=self.pill_watcher)
            self.pill_fps.pack(side="left", padx=(2, 0), after=self.pill_macro)
            self.launch_all_btn.configure(text="■ Stop" if self.is_launching else "▶ Launch", padx=8)
            self.mini_btn.configure(text="◱", fg=THEME["fg_dim"])
            self._sync_normal_minsize()
            norm_w = max(WINDOW_NORMAL_SIZE[0], self.header.winfo_reqwidth() + 6)
            self.geometry(f"{norm_w}x{WINDOW_NORMAL_SIZE[1]}")
            self.accounts_view.set_mini_mode(False)
            if self._pre_mini_tab in self._views:
                self._switch_tab(self._pre_mini_tab)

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
            f"{fps_val} fps" if fps_on else "FPS",
            fps_on,
            color_on="#1e3a8a",
            fg_on="#dbeafe",
        )

    # -----------------------------
    # Collapsible Log & Clipboard
    # -----------------------------
    def _apply_log_height(self):
        if self._log_expanded:
            max_h = max(140, self.winfo_height() - 220)
            h = min(220, max_h)
            self.log_drawer.configure(height=h)
            self.log_expand_btn.configure(text="⤡ Compact")
        else:
            self.log_drawer.configure(height=115)
            self.log_expand_btn.configure(text="⤢ Expand")

    def _toggle_expand_log(self):
        """Clean 1-click toggle between compact (115px) and expanded Activity Log."""
        if not self._log_visible:
            return
        self._log_expanded = not self._log_expanded
        self._apply_log_height()

    def _toggle_log_drawer(self):
        if self._log_visible:
            self.log_drawer.pack_forget()
            self._log_visible = False
            self.log_toggle_btn.config(text="▲ Log")
        else:
            self._apply_log_height()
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

    def _set_status(self, msg: str, log: bool = False):
        self.after(0, lambda: self.status_var.set(msg))
        if log:
            self._append_log(msg)

    def _on_close(self):
        self._add_login_cancel.set()
        self._shutdown_macros()
        self._cancel_periodic_timer()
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
