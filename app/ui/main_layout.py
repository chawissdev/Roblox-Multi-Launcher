"""Main window layout: header (tabs, status pills), status bar, log drawer and the tab views."""

import tkinter as tk
import tkinter.font as tkfont

from app.config import (
    FONTS,
    THEME,
    WINDOW_MINI_SIZE,
    WINDOW_NORMAL_SIZE,
    ui_font,
)
from app.ui.icons import (
    make_expand_icon,
    make_macro_icon,
    make_mini_icon,
    make_monitor_icon,
    make_multi_icon,
    make_watcher_icon,
)
from app.platform import feature_unavailable
from app.ui.theme import (
    ButtonWidget,
    attach_tooltip,
    hide_unavailable,
    make_btn,
    make_text_readonly_copyable,
)
from app.ui.keys import SHORTCUT_LABEL, shortcut_sequence
from app.ui.views.accounts_view import AccountsView
from app.ui.views.macros_view import MacrosView
from app.ui.views.servers_view import ServersView
from app.ui.views.settings_view import SettingsView
from app.ui.views.watcher_view import WatcherView

# Header tab order; Ctrl+1..5 follow this order.
TAB_ORDER = ("accounts", "watcher", "macros", "servers", "settings")
TAB_LABELS = {
    "accounts": "Accounts",
    "watcher": "Watcher",
    "macros": "Macros",
    "servers": "Servers",
    "settings": "Settings",
}
TAB_TOOLTIPS = {
    "accounts": "Saved accounts, maps and per-account launch",
    "watcher": "Auto-relaunch watcher, every-10-minute tasks, window & RAM tools",
    "macros": "Record, edit, run and schedule input macros",
    "servers": "Follow a user into their game, or browse public servers",
    "settings": "Performance profile, multi-client options, FPS/FFlags, privacy",
}


class MainLayoutMixin:
    """Mixed into RobloxLauncherApp: builds its widgets; the callbacks are the app's own methods."""

    # -----------------------------
    # Minimal & Ultra-Mini UI Shell
    # -----------------------------
    def _build_ui(self):
        self._build_header()
        self._build_status_bar()
        self._build_log_drawer()
        self._build_content()

    def _build_header(self):
        """Top bar: Launch / Refresh, the tab buttons, then the status pills on the right."""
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
        attach_tooltip(
            self.launch_all_btn,
            lambda: "Stop current batch launch" if self.is_launching else "Launch all checked accounts (☑)",
        )

        self.refresh_btn = make_btn(
            self.header,
            "↻",
            self._refresh_statuses,
            bg=THEME["surface_alt"],
            padx=6,
            pady=3,
        )
        self.refresh_btn.pack(side="left", padx=(0, 6))
        attach_tooltip(self.refresh_btn, "Refresh running clients & Live Presence (F5)")
        self.bind("<F5>", lambda _e: self._refresh_statuses())
        # Ctrl+1..5 (Cmd on macOS) switch tabs (keycode-based so it also works with a Thai keyboard layout)
        self.bind(shortcut_sequence(), self._on_tab_shortcut, add="+")
        self._build_nav_tabs()
        self._build_right_bar()

    def _build_nav_tabs(self):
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
        for key in TAB_ORDER:
            label = TAB_LABELS[key]
            btn = ButtonWidget(
                self.nav_box,
                text=label,
                command=lambda k=key: self._switch_tab(k),
                bg=THEME["bg"],
                fg=THEME["fg_dim"],
                activebackground=THEME["surface_alt"],
                activeforeground=THEME["white"],
                relief="flat",
                borderwidth=0,
                cursor="hand2",
                font=FONTS["sm_bold"],
                padx=6,
                pady=2,
            )
            btn.pack(side="left", padx=1)
            self._nav_buttons[key] = btn
            attach_tooltip(btn, f"{TAB_TOOLTIPS[key]} ({SHORTCUT_LABEL}+{TAB_ORDER.index(key) + 1})")

    def _build_right_bar(self):
        """Mini-mode and monitor toggles, the status pills and their tooltips."""
        # Right-side Compact Status Pills + Mini-Mode Toggle
        self.right_bar = tk.Frame(self.header, bg=THEME["card"])
        self.right_bar.pack(side="right")

        # Crisp pixel icons for M (Multi-Roblox), W (Watcher), Macro, Monitor, and Mini/Expand pills
        self._icons = {
            "multi_on": make_multi_icon(self, THEME["green_soft"]),
            "multi_off": make_multi_icon(self, THEME["fg_muted"]),
            "watcher_on": make_watcher_icon(self, THEME["purple_soft"]),
            "watcher_off": make_watcher_icon(self, THEME["fg_muted"]),
            "macro_on": make_macro_icon(self, THEME["amber_soft"]),
            "macro_off": make_macro_icon(self, THEME["fg_muted"]),
            "monitor_on": make_monitor_icon(self, THEME["sky_soft"]),
            "monitor_off": make_monitor_icon(self, THEME["fg_dim"]),
            "mini": make_mini_icon(self, THEME["fg_dim"]),
            "expand": make_expand_icon(self, THEME["fg"]),
        }

        self.mini_btn = ButtonWidget(
            self.right_bar,
            image=self._icons["mini"],
            command=self._toggle_mini_mode,
            bg=THEME["surface"],
            activebackground=THEME["surface_alt"],
            relief="flat",
            borderwidth=0,
            cursor="hand2",
            padx=5,
            pady=3,
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        self.mini_btn.pack(side="right", padx=(3, 0))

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
        self._build_status_pills()
        self._attach_header_tooltips()

    def _build_status_pills(self):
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
                    "font": ui_font(font_size, "bold"),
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
        hide_unavailable(self.pill_fps, feature_unavailable(self.win_utils, "fflags"))  # macOS: no FPS cap

    def _attach_header_tooltips(self):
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

    def _build_status_bar(self):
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

        self.log_toggle_btn = make_btn(
            self.status_bar,
            "▲ Log",
            self._toggle_log_drawer,
            bg=THEME["surface"],
            fg=THEME["fg_dim"],
            bold=True,
            padx=7,
            pady=1,
            font_size=8,
        )
        # Pack right-side toggle FIRST so long status messages never push it off-screen (especially in Ultra-Mini)
        self.log_toggle_btn.pack(side="right", padx=(6, 0))

        self.status_var = tk.StringVar(value="Ready · Double-click row to toggle ✓ · F5 Refresh")
        # The label shows status_var shortened with "…" to the space available (Ultra-Mini is
        # narrow); the full text stays in status_var, the tooltip and the Activity Log.
        self.status_lbl = tk.Label(
            self.status_bar,
            text=self.status_var.get(),
            bg=THEME["status_bg"],
            fg=THEME["fg_dim"],
            font=FONTS["sm"],
            anchor="w",
            width=1,
            cursor="hand2",
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self._status_font = tkfont.Font(font=self.status_lbl.cget("font"))
        self.status_var.trace_add("write", lambda *_a: self._fit_status_text())
        self.status_lbl.bind("<Configure>", lambda _e: self._fit_status_text(), add="+")
        self.status_lbl.bind("<Button-1>", lambda _e: self._toggle_log_drawer())
        attach_tooltip(self.status_lbl, lambda: f"{self.status_var.get()}\n(Click to toggle Activity Log)")

    def _build_log_drawer(self):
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
            font=FONTS["xs_bold"],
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
            fg=THEME["slate_light"],
            insertbackground=THEME["white"],
            selectbackground=THEME["blue"],
            selectforeground=THEME["white"],
            font=FONTS["mono"],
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

    def _build_content(self):
        """The five tab views; Accounts is shown first."""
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
