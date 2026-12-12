"""Compact Watcher & Window/RAM Tools tab view."""

import tkinter as tk
from tkinter import ttk

from app.config import FONTS, THEME
from app.ui.controllers.watcher import WATCHER_SERVER_OPTIONS
from app.ui.scrolling import guard_combo_wheel, make_scroll_area
from app.platform import feature_unavailable
from app.ui.theme import (
    attach_tooltip,
    hide_unavailable,
    make_btn,
    make_check,
    make_entry,
    make_section,
    restrict_number_entry,
)


class WatcherView(tk.Frame):
    """Auto-Relaunch Watcher and Window Manager / RAM tools in a compact layout."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self._build_ui()

    def _build_ui(self):
        # Scrollable container so small window heights never clip the tab
        self.canvas, body = make_scroll_area(self, THEME["bg"])
        self._build_watcher_section(body)
        self._build_periodic_section(body)
        self._build_tools_section(body)

    def _build_watcher_section(self, body):
        """Section 1: Auto-Relaunch Watcher switch, timing, mode, scope, server and status."""
        # Section 1: Auto-Relaunch Watcher
        w_sec = make_section(body, "AUTO-RELAUNCH WATCHER")
        w_sec.pack_configure(pady=(0, 5))
        w_sec.configure(pady=6)
        self._build_watcher_top_row(w_sec)
        self._build_watcher_timing_row(w_sec, body)
        self._build_watcher_scope_row(w_sec, body)

        row_status = tk.Frame(w_sec, bg=THEME["card"])
        row_status.pack(fill="x")
        tk.Label(
            row_status,
            textvariable=self.app.watcher_status_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

    def _build_watcher_top_row(self, w_sec):
        row_top = tk.Frame(w_sec, bg=THEME["card"])
        row_top.pack(fill="x", pady=(0, 4))
        make_check(
            row_top,
            "Enable Auto-Relaunch Watcher",
            self.app.auto_relaunch_var,
            cmd=self.app._toggle_auto_relaunch,
        ).pack(side="left")
        check_now_btn = make_btn(
            row_top,
            "↻ Check Now",
            self.app._run_watcher_cycle_now,
            bg=THEME["blue"],
            bold=True,
            padx=9,
            pady=2,
        )
        check_now_btn.pack(side="right")
        attach_tooltip(check_now_btn, "Run one watcher check right now (works even when the watcher is off).")

    def _build_watcher_timing_row(self, w_sec, body):
        """Check interval, relaunch cooldown and detection mode."""
        row_cfg1 = tk.Frame(w_sec, bg=THEME["card"])
        row_cfg1.pack(fill="x", pady=(0, 4))

        tk.Label(row_cfg1, text="Check (s):", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        e_int = make_entry(row_cfg1, self.app.watcher_interval_var, width=4, justify="center")
        e_int.pack(side="left", padx=(4, 10), ipady=1)
        e_int.bind("<FocusOut>", lambda _e: self.app._on_watcher_option_changed())
        e_int.bind("<Return>", lambda _e: self.app._on_watcher_option_changed())
        attach_tooltip(e_int, "Seconds between automatic watcher checks.")
        restrict_number_entry(e_int, max_len=4, allow_decimal=True)
        self.interval_entry = e_int

        tk.Label(row_cfg1, text="Cooldown (s):", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        e_cd = make_entry(row_cfg1, self.app.relaunch_cooldown_var, width=4, justify="center")
        e_cd.pack(side="left", padx=(4, 10), ipady=1)
        e_cd.bind("<FocusOut>", lambda _e: self.app._on_watcher_option_changed())
        e_cd.bind("<Return>", lambda _e: self.app._on_watcher_option_changed())
        attach_tooltip(
            e_cd, "After an account is launched, wait at least this many seconds before relaunching it again (minimum 30)."
        )
        restrict_number_entry(e_cd, max_len=4, allow_decimal=True)
        self.cooldown_entry = e_cd

        tk.Label(row_cfg1, text="Mode:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        mode_cb = ttk.Combobox(
            row_cfg1,
            textvariable=self.app.watcher_mode_var,
            values=["Process + Log + Presence", "Process + Log", "Process Only"],
            state="readonly",
            width=25,
            style="Minimal.TCombobox",
        )
        mode_cb.pack(side="left", padx=(4, 0))
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_watcher_option_changed())
        guard_combo_wheel(mode_cb, self.canvas, body)
        attach_tooltip(
            mode_cb,
            "What counts as 'needs a relaunch':\n"
            "• Process Only: the account's Roblox client is no longer running.\n"
            "• + Log: also when the client's log shows a disconnect.\n"
            "• + Presence: also when Roblox reports the account is no longer in a game (checked over several rounds).",
        )

    def _build_watcher_scope_row(self, w_sec, body):
        """Which accounts the Watcher covers and which server it rejoins."""
        row_cfg2 = tk.Frame(w_sec, bg=THEME["card"])
        row_cfg2.pack(fill="x", pady=(0, 3))
        tk.Label(row_cfg2, text="Scope:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        scope_cb = ttk.Combobox(
            row_cfg2,
            textvariable=self.app.watcher_scope_var,
            values=["Checked Accounts", "Previously Launched Only"],
            state="readonly",
            width=24,
            style="Minimal.TCombobox",
        )
        scope_cb.pack(side="left", padx=(4, 10))
        scope_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_watcher_option_changed())
        guard_combo_wheel(scope_cb, self.canvas, body)
        attach_tooltip(
            scope_cb,
            "Which accounts the watcher looks after (only accounts with a Map set):\n"
            "• Checked Accounts: every checked (☑) account.\n"
            "• Previously Launched Only: only accounts launched from this launcher since it opened.",
        )

        tk.Label(row_cfg2, text="Server:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.watcher_server_cb = ttk.Combobox(
            row_cfg2,
            textvariable=self.app.watcher_server_var,
            values=list(WATCHER_SERVER_OPTIONS),
            state="readonly",
            width=16,
            style="Minimal.TCombobox",
        )
        self.watcher_server_cb.pack(side="left", padx=(4, 0))
        self.watcher_server_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_watcher_option_changed())
        guard_combo_wheel(self.watcher_server_cb, self.canvas, body)
        attach_tooltip(
            self.watcher_server_cb,
            "Choose where Watcher sends disconnected accounts on relaunch:\n"
            "• Account Default: uses each account's Map/Job ID (and Auto-Shuffle if enabled).\n"
            "• Smallest Server: joins the non-full public server with the fewest players "
            "(VIP/Private server links are kept as-is; falls back to default if lookup fails).",
        )

    def _build_periodic_section(self, body):
        # Section 2: Every 10 minutes (Trim RAM / Anti-AFK)
        p_sec = make_section(body, "EVERY 10 MINUTES")
        p_sec.pack_configure(pady=(0, 5))
        p_sec.configure(pady=6)
        p_row = tk.Frame(p_sec, bg=THEME["card"])
        p_row.pack(fill="x")
        trim10_chk = make_check(p_row, "Trim RAM", self.app.auto_trim_10m_var, cmd=self.app._toggle_periodic_tasks)
        trim10_chk.pack(side="left", padx=(0, 14))
        attach_tooltip(trim10_chk, "Every 10 minutes, free memory from all Roblox clients (they keep running).")
        hide_unavailable(trim10_chk, feature_unavailable(self.app.win_utils, "trim_ram"))
        afk_chk = make_check(p_row, "Anti-AFK", self.app.anti_afk_10m_var, cmd=self.app._toggle_periodic_tasks)
        afk_chk.pack(side="left", padx=(0, 14))
        attach_tooltip(
            afk_chk,
            "Presses Esc in each Roblox window so Roblox does not kick you for being idle (20 min). "
            "Minimized windows are restored for a moment, then minimized again; focus returns to your window.",
        )
        run_now_btn = make_btn(p_row, "\u25b6 Run Now", self.app._run_periodic_now, padx=9, pady=2)
        run_now_btn.pack(side="right")
        attach_tooltip(run_now_btn, "Run the checked 10-minute tasks once, right now.")
        tk.Label(
            p_row, textvariable=self.app.periodic_status_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]
        ).pack(side="right", padx=(0, 8))

    def _build_tools_section(self, body):
        # Section 3: Window Manager & RAM Tools
        no_trim = feature_unavailable(self.app.win_utils, "trim_ram")  # "" on Windows
        t_sec = make_section(body, "WINDOW MANAGER" if no_trim else "WINDOW MANAGER & RAM")
        t_sec.pack_configure(pady=(0, 0))
        t_sec.configure(pady=6)

        grid = tk.Frame(t_sec, bg=THEME["card"])
        grid.pack(fill="x", pady=(0, 3))
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="wtool")

        # (label, command, fill, bold, tooltip) laid out left-to-right, top-to-bottom in 3 columns
        tools = [
            ("⊡ Tiny 320×240 (F6)", self.app._arrange_tiny_windows, THEME["sky_deep"], True,
             "Shrink every Roblox window to 320×240 and tile them on the monitor under the mouse. "
             "Saves GPU when running many clients."),
            ("⊞ Arrange Grid (F7)", self.app._arrange_windows, THEME["teal"], True,
             "Tile every Roblox window at 800×600 on the monitor under the mouse."),
            ("Trim RAM (F4)", self.app._trim_ram, THEME["purple"], True,
             "Free memory from every Roblox client now (they keep running)."),
            ("— Minimize All (F9)", self.app._minimize_all, None, False, "Minimize every Roblox window."),
            ("□ Restore All (F10)", self.app._restore_all, None, False,
             "Restore every minimized Roblox window (keeps the Tiny layout if it was active)."),
            ("✕ Close All Roblox", self.app._close_all_roblox, THEME["red_dark"], True,
             "Force-close every running Roblox client, for all accounts."),
        ]
        if no_trim:
            tools = [t for t in tools if t[1] != self.app._trim_ram]  # macOS: Trim RAM is hidden
        for i, (label, cmd, fill, bold, tip) in enumerate(tools):
            row, col = divmod(i, 3)
            btn = make_btn(grid, label, cmd, bg=fill, bold=bold, pady=3)
            btn.grid(row=row, column=col, sticky="ew", padx=((0, 4), 2, (4, 0))[col], pady=1)
            attach_tooltip(btn, tip)
        self._build_tools_options(t_sec)

    def _build_tools_options(self, t_sec):
        """Launch options (auto-minimize, auto-trim) and the global hotkeys switch."""
        opt1 = tk.Frame(t_sec, bg=THEME["card"])
        opt1.pack(fill="x", pady=(2, 1))
        auto_min_chk = make_check(
            opt1, "Auto-Minimize on Launch", self.app.auto_min_var, cmd=self.app._on_setting_changed, font_size=8
        )
        auto_min_chk.pack(side="left", padx=(0, 12))
        attach_tooltip(auto_min_chk, "Minimize each Roblox window a few seconds after it launches.")
        auto_trim_chk = make_check(
            opt1, "Auto-Trim on Launch", self.app.auto_trim_var, cmd=self.app._on_setting_changed, font_size=8
        )
        auto_trim_chk.pack(side="left")
        attach_tooltip(auto_trim_chk, "Free memory from each Roblox client during its first seconds after launch.")
        no_trim = hide_unavailable(auto_trim_chk, feature_unavailable(self.app.win_utils, "trim_ram"))

        opt2 = tk.Frame(t_sec, bg=THEME["card"])
        opt2.pack(fill="x")
        hotkeys = "F4=Trim, F6=Tiny, F7=Grid, F8=Show/Hide, F9=Min, F10=Restore"
        make_check(
            opt2,
            f"Global Hotkeys ({hotkeys.replace('F4=Trim, ', '') if no_trim else hotkeys})",
            self.app.hotkeys_var,
            cmd=self.app._toggle_hotkeys,
            font_size=8,
        ).pack(side="left")
