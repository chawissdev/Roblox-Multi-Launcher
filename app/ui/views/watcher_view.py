"""Compact Watcher & Window/RAM Tools tab view."""

import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.ui.controllers.watcher import WATCHER_SERVER_OPTIONS
from app.ui.scrolling import make_scroll_area, wheel_steps
from app.ui.theme import attach_tooltip, make_btn, make_check, make_entry, make_section


class WatcherView(tk.Frame):
    """Auto-Relaunch Watcher and Window Manager / RAM tools in a compact layout."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self._build_ui()

    def _build_ui(self):
        # Scrollable container so small window heights never clip the tab
        self.canvas, body = make_scroll_area(self, THEME["bg"])

        def _guard_combo_wheel(cb: ttk.Combobox):
            """Prevent wheel-scrolling over a combobox from flipping Watcher settings."""
            def _on_cb_wheel(event):
                try:
                    if body.winfo_reqheight() > self.canvas.winfo_height():
                        self.canvas.yview_scroll(wheel_steps(event.delta), "units")
                except tk.TclError:
                    pass
                return "break"

            cb.bind("<MouseWheel>", _on_cb_wheel)

        # Section 1: Auto-Relaunch Watcher
        w_sec = make_section(body, "AUTO-RELAUNCH WATCHER")

        row_top = tk.Frame(w_sec, bg=THEME["card"])
        row_top.pack(fill="x", pady=(0, 6))
        make_check(
            row_top,
            "Enable Auto-Relaunch Watcher",
            self.app.auto_relaunch_var,
            cmd=self.app._toggle_auto_relaunch,
        ).pack(side="left")
        make_btn(
            row_top,
            "↻ Check Now",
            self.app._run_watcher_cycle_now,
            bg=THEME["blue"],
            bold=True,
            padx=9,
            pady=2,
        ).pack(side="right")

        row_cfg1 = tk.Frame(w_sec, bg=THEME["card"])
        row_cfg1.pack(fill="x", pady=(0, 5))

        tk.Label(row_cfg1, text="Check (s):", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_int = make_entry(row_cfg1, self.app.watcher_interval_var, width=4, justify="center")
        e_int.pack(side="left", padx=(4, 10), ipady=1)
        e_int.bind("<FocusOut>", lambda _e: self.app._on_watcher_option_changed())

        tk.Label(row_cfg1, text="Cooldown (s):", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_cd = make_entry(row_cfg1, self.app.relaunch_cooldown_var, width=4, justify="center")
        e_cd.pack(side="left", padx=(4, 10), ipady=1)
        e_cd.bind("<FocusOut>", lambda _e: self.app._on_watcher_option_changed())

        tk.Label(row_cfg1, text="Mode:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        mode_cb = ttk.Combobox(
            row_cfg1,
            textvariable=self.app.watcher_mode_var,
            values=["Process + Log + Presence", "Process + Log", "Process Only"],
            state="readonly",
            width=21,
            style="Minimal.TCombobox",
        )
        mode_cb.pack(side="left", padx=(4, 0))
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_watcher_option_changed())
        _guard_combo_wheel(mode_cb)

        row_cfg2 = tk.Frame(w_sec, bg=THEME["card"])
        row_cfg2.pack(fill="x", pady=(0, 4))
        tk.Label(row_cfg2, text="Scope:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        scope_cb = ttk.Combobox(
            row_cfg2,
            textvariable=self.app.watcher_scope_var,
            values=["Checked Accounts", "Previously Launched Only"],
            state="readonly",
            width=21,
            style="Minimal.TCombobox",
        )
        scope_cb.pack(side="left", padx=(4, 12))
        scope_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_watcher_option_changed())
        _guard_combo_wheel(scope_cb)

        tk.Label(row_cfg2, text="Server:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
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
        _guard_combo_wheel(self.watcher_server_cb)
        attach_tooltip(
            self.watcher_server_cb,
            "Choose where Watcher sends disconnected accounts on relaunch:\n"
            "• Account Default: uses each account's Map/Job ID (and Auto-Shuffle if enabled).\n"
            "• Smallest Server: joins the non-full public server with the fewest players "
            "(VIP/Private server links are kept as-is; falls back to default if lookup fails).",
        )

        row_status = tk.Frame(w_sec, bg=THEME["card"])
        row_status.pack(fill="x")
        tk.Label(
            row_status,
            textvariable=self.app.watcher_status_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        # Section 2: Every 10 minutes (Trim RAM / Anti-AFK)
        p_sec = make_section(body, "EVERY 10 MINUTES")
        p_row = tk.Frame(p_sec, bg=THEME["card"])
        p_row.pack(fill="x")
        make_check(p_row, "Trim RAM", self.app.auto_trim_10m_var, cmd=self.app._toggle_periodic_tasks).pack(
            side="left", padx=(0, 14)
        )
        afk_chk = make_check(p_row, "Anti-AFK", self.app.anti_afk_10m_var, cmd=self.app._toggle_periodic_tasks)
        afk_chk.pack(side="left", padx=(0, 14))
        attach_tooltip(
            afk_chk,
            "Presses Esc in each Roblox window so Roblox does not kick you for being idle (20 min). "
            "Minimized windows are restored for a moment, then minimized again; focus returns to your window.",
        )
        make_btn(p_row, "\u25b6 Run Now", self.app._run_periodic_now, padx=9, pady=2).pack(side="right")
        tk.Label(
            p_row, textvariable=self.app.periodic_status_var, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)
        ).pack(side="right", padx=(0, 8))

        # Section 3: Window Manager & RAM Tools
        t_sec = make_section(body, "WINDOW MANAGER & RAM")

        grid = tk.Frame(t_sec, bg=THEME["card"])
        grid.pack(fill="x", pady=(0, 6))
        for c in range(3):
            grid.columnconfigure(c, weight=1, uniform="wtool")

        make_btn(grid, "⊡ Tiny 320×240 (F6)", self.app._arrange_tiny_windows, bg="#0369a1", bold=True, pady=5).grid(
            row=0, column=0, sticky="ew", padx=(0, 4), pady=2
        )
        make_btn(grid, "⊞ Arrange Grid (F7)", self.app._arrange_windows, bg=THEME["teal"], bold=True, pady=5).grid(
            row=0, column=1, sticky="ew", padx=2, pady=2
        )
        make_btn(grid, "🧹 Trim RAM (F4)", self.app._trim_ram, bg=THEME["purple"], bold=True, pady=5).grid(
            row=0, column=2, sticky="ew", padx=(4, 0), pady=2
        )

        make_btn(grid, "🗕 Minimize All (F9)", self.app._minimize_all, pady=5).grid(
            row=1, column=0, sticky="ew", padx=(0, 4), pady=2
        )
        make_btn(grid, "🗖 Restore All (F10)", self.app._restore_all, pady=5).grid(
            row=1, column=1, sticky="ew", padx=2, pady=2
        )
        make_btn(grid, "✕ Close All Roblox", self.app._close_all_roblox, bg=THEME["red_dark"], bold=True, pady=5).grid(
            row=1, column=2, sticky="ew", padx=(4, 0), pady=2
        )

        opt1 = tk.Frame(t_sec, bg=THEME["card"])
        opt1.pack(fill="x", pady=(2, 1))
        make_check(opt1, "Auto-Minimize on Launch", self.app.auto_min_var, cmd=self.app._on_setting_changed, font_size=8).pack(
            side="left", padx=(0, 12)
        )
        make_check(opt1, "Auto-Trim on Launch", self.app.auto_trim_var, cmd=self.app._on_setting_changed, font_size=8).pack(
            side="left"
        )

        opt2 = tk.Frame(t_sec, bg=THEME["card"])
        opt2.pack(fill="x")
        make_check(
            opt2,
            "Global Hotkeys (F4=Trim, F6=Tiny, F7=Grid, F8=Show/Hide, F9=Min, F10=Restore)",
            self.app.hotkeys_var,
            cmd=self.app._toggle_hotkeys,
            font_size=8,
        ).pack(side="left")
