"""Compact Settings & FFlags tab view."""

import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.core.profiles import PROFILE_ORDER, PROFILES
from app.ui.theme import attach_tooltip, make_btn, make_check, make_entry, make_section

PROFILE_TOOLTIPS = {
    "eco": "30 FPS · lowest graphics · Potato FFlags · muted · auto-trim RAM",
    "balanced": "60 FPS · lowest graphics · sound on · auto-trim RAM",
    "max": "240 FPS · automatic graphics · sound on · no auto-trim",
}


class SettingsView(tk.Frame):
    """Compact scrollable Settings & FFlags view."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self.profile_btns = {}
        self._build_ui()

    def _build_ui(self):
        # Scrollable container so compact/resized heights never clip settings
        self.canvas = tk.Canvas(self, bg=THEME["bg"], highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Minimal.Vertical.TScrollbar")
        self.inner = tk.Frame(self.canvas, bg=THEME["bg"])
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

        # Section 0: One-click performance profiles
        p_sec = make_section(self.inner, "PERFORMANCE PROFILE")
        p_row = tk.Frame(p_sec, bg=THEME["card"])
        p_row.pack(fill="x")
        for col, key in enumerate(PROFILE_ORDER):
            prof = PROFILES[key]
            btn = make_btn(
                p_row,
                f"{prof.label}\n{prof.hint}",
                lambda k=key: self.app._apply_profile(k),
                padx=6,
                pady=3,
                font_size=8,
            )
            p_row.columnconfigure(col, weight=1, uniform="profile")
            btn.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 4, 0))
            attach_tooltip(btn, PROFILE_TOOLTIPS.get(key, ""))
            self.profile_btns[key] = btn
        tk.Label(
            p_sec, textvariable=self.app.profile_var, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)
        ).pack(anchor="w", pady=(4, 0))

        # Section 1: Multi-Client & Stability
        s_sec = make_section(self.inner, "MULTI-CLIENT & LAUNCH")

        r1 = tk.Frame(s_sec, bg=THEME["card"])
        r1.pack(fill="x", pady=1)
        make_check(r1, "Multi-Roblox Mutex", self.app.multi_var, cmd=self.app._toggle_multi, font_size=8).pack(side="left", padx=(0, 14))
        make_check(r1, "Error 773 File Lock", self.app.fix_773_var, cmd=self.app._toggle_773_fix, font_size=8).pack(side="left")
        make_btn(r1, "Retry Lock", self.app._retry_773_lock, padx=7, pady=1, font_size=8).pack(side="right")
        tk.Label(r1, textvariable=self.app.status_773_var, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)).pack(
            side="right", padx=(0, 6)
        )

        r2 = tk.Frame(s_sec, bg=THEME["card"])
        r2.pack(fill="x", pady=1)
        make_check(r2, "Auto-Close Duplicate Instance", self.app.auto_close_dup_var, cmd=self.app._on_setting_changed, font_size=8).pack(
            side="left", padx=(0, 14)
        )
        tk.Label(r2, text="Launch Delay:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        d_ent = make_entry(r2, self.app.delay_var, width=4, justify="center")
        d_ent.pack(side="left", padx=(4, 3), ipady=1)
        d_ent.bind("<FocusOut>", lambda _e: self.app._on_setting_changed())
        tk.Label(r2, text="s", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")

        r3 = tk.Frame(s_sec, bg=THEME["card"])
        r3.pack(fill="x", pady=1)
        make_check(r3, "Auto-Refresh Presence every", self.app.auto_presence_var, cmd=self.app._toggle_auto_presence, font_size=8).pack(
            side="left"
        )
        p_ent = make_entry(r3, self.app.presence_interval_var, width=4, justify="center")
        p_ent.pack(side="left", padx=(5, 4), ipady=1)
        p_ent.bind("<FocusOut>", lambda _e: self.app._toggle_auto_presence())
        tk.Label(r3, text="seconds", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")

        # Section 2: FPS Cap, Low-Graphics & FFlags
        f_sec = make_section(self.inner, "FPS CAP, LOW-GRAPHICS & FFLAGS")

        ver_row = tk.Frame(f_sec, bg=THEME["card"])
        ver_row.pack(fill="x", pady=(0, 4))
        tk.Label(ver_row, textvariable=self.app.roblox_ver_var, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)).pack(
            side="left"
        )
        make_btn(ver_row, "Rescan", self.app._rescan_roblox_version, padx=7, pady=1, font_size=8).pack(side="right")

        fps_row = tk.Frame(f_sec, bg=THEME["card"])
        fps_row.pack(fill="x", pady=(0, 4))
        make_check(fps_row, "FPS Cap:", self.app.fps_enabled_var, cmd=self.app._on_fflags_toggle, font_size=8).pack(side="left")
        fps_ent = make_entry(fps_row, self.app.fps_value_var, width=5, justify="center")
        fps_ent.pack(side="left", padx=(4, 8), ipady=1)
        fps_ent.bind("<FocusOut>", lambda _e: self.app._on_fflags_toggle())

        for label, val in [("15", 15), ("30", 30), ("60", 60), ("120", 120), ("240", 240)]:
            make_btn(
                fps_row,
                label,
                lambda v=val: self.app._set_fps_preset(v),
                bg=THEME["surface"],
                fg=THEME["fg_dim"],
                padx=7,
                pady=1,
                font_size=8,
            ).pack(side="left", padx=2)

        gfx_row = tk.Frame(f_sec, bg=THEME["card"])
        gfx_row.pack(fill="x", pady=(0, 4))
        make_check(
            gfx_row, "Lowest Graphics (Quality 1/10, Windowed)", self.app.low_gfx_var, cmd=self.app._on_fflags_toggle, font_size=8
        ).pack(side="left", padx=(0, 12))
        make_check(gfx_row, "Mute Audio", self.app.mute_vol_var, cmd=self.app._on_fflags_toggle, font_size=8).pack(side="left")

        potato_row = tk.Frame(f_sec, bg=THEME["card"])
        potato_row.pack(fill="x", pady=(0, 4))
        potato_chk = make_check(
            potato_row, "Potato FFlags (allowlisted only)", self.app.potato_fflags_var, cmd=self.app._on_fflags_toggle, font_size=8
        )
        potato_chk.pack(side="left")
        attach_tooltip(
            potato_chk,
            "Lower textures, no grass, simpler parts. Uses only flags on Roblox's allowlist; "
            "re-applied before every launch because Roblox updates wipe them.",
        )

        cust_row = tk.Frame(f_sec, bg=THEME["card"])
        cust_row.pack(fill="x", pady=(0, 5))
        tk.Label(cust_row, text="Custom JSON:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        make_entry(cust_row, self.app.custom_fflags_var, width=28).pack(side="left", fill="x", expand=True, padx=(5, 4), ipady=1)
        make_btn(cust_row, "Browse", self.app._browse_custom_fflags, padx=7, pady=1, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(cust_row, "Clear", self.app._clear_custom_fflags, padx=7, pady=1, font_size=8).pack(side="left")

        act_row = tk.Frame(f_sec, bg=THEME["card"])
        act_row.pack(fill="x")
        make_btn(act_row, "Apply Now", self.app._apply_fflags_now, bg=THEME["blue"], bold=True, padx=10, pady=2, font_size=8).pack(
            side="left", padx=(0, 6)
        )
        make_btn(act_row, "Reset Default", self.app._reset_fflags_now, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8).pack(
            side="left"
        )

        # Section 3: Privacy & Security
        sec_sec = make_section(self.inner, "PRIVACY & SECURITY")
        sec_row = tk.Frame(sec_sec, bg=THEME["card"])
        sec_row.pack(fill="x")
        make_check(
            sec_row, "Hide Usernames (Streamer Mode)", self.app.hide_user_var, cmd=self.app._toggle_hide_usernames, font_size=8
        ).pack(side="left")
        make_btn(sec_row, "🔑 Change Password", self.app._change_password, padx=9, pady=2, font_size=8).pack(side="right")

    def highlight_profile(self, active_key):
        """Show which profile matches the current settings (None = Custom, nothing highlighted)."""
        for key, btn in self.profile_btns.items():
            if key == active_key:
                btn.config(bg=THEME["blue"], fg="#ffffff")
            else:
                btn.config(bg=THEME["surface"], fg=THEME["fg_dim"])

    def _on_mousewheel(self, event):
        if self.inner.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
