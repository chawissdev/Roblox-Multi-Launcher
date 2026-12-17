"""Compact Settings & FFlags tab view."""

import tkinter as tk

from app.config import FONTS, THEME
from app.core.profiles import PROFILE_ORDER, PROFILES
from app.platform import USER_PROTECTION_NAME, feature_unavailable
from app.ui.scrolling import make_scroll_area
from app.ui.theme import (
    attach_tooltip,
    disable_unavailable,
    hide_unavailable,
    make_btn,
    make_check,
    make_entry,
    make_section,
    restrict_number_entry,
    set_btn_colors,
)

PROFILE_TOOLTIPS = {
    "eco": "30 FPS · lowest graphics · muted · auto-trim RAM (10m)",
    "balanced": "60 FPS · lowest graphics · sound on · no auto-trim",
    "max": "240 FPS · automatic graphics · sound on · no auto-trim",
}


class SettingsView(tk.Frame):
    """Compact scrollable Settings & FFlags view."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self.profile_btns = {}
        self.fps_preset_btns = {}
        self._build_ui()

    def _build_ui(self):
        # Scrollable container so compact/resized heights never clip settings
        self.canvas, self.inner = make_scroll_area(self, THEME["bg"])
        # Profiles only set FFlags/FPS and Trim RAM: on macOS neither exists, so both sections are left out.
        fflags_here = not feature_unavailable(self.app.win_utils, "fflags")
        if fflags_here:
            self._build_profile_section()
        self._build_launch_section()
        if fflags_here:
            self._build_fflags_section()
        self._build_discord_section()
        self._build_privacy_section()

    def _build_profile_section(self):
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
            p_sec, textvariable=self.app.profile_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]
        ).pack(anchor="w", pady=(4, 0))

    def _build_launch_section(self):
        # Section 1: Multi-Client & Stability
        s_sec = make_section(self.inner, "MULTI-CLIENT & LAUNCH")

        r1 = tk.Frame(s_sec, bg=THEME["card"])
        r1.pack(fill="x", pady=1)
        multi_chk = make_check(r1, "Multi-Roblox Mutex", self.app.multi_var, cmd=self.app._toggle_multi, font_size=8)
        multi_chk.pack(side="left", padx=(0, 14))
        attach_tooltip(
            multi_chk, "Lets more than one Roblox client run at the same time. Needed to play several accounts at once."
        )
        lock_chk = make_check(r1, "Error 773 File Lock", self.app.fix_773_var, cmd=self.app._toggle_773_fix, font_size=8)
        lock_chk.pack(side="left")
        attach_tooltip(
            lock_chk,
            "Locks RobloxCookies.dat so running clients can't overwrite each other's login. "
            "Prevents Error 773 when teleporting between places with several accounts.",
        )
        retry_btn = make_btn(r1, "Retry Lock", self.app._retry_773_lock, padx=7, pady=1, font_size=8)
        retry_btn.pack(side="right")
        attach_tooltip(retry_btn, "Try to lock RobloxCookies.dat again (e.g. after launching Roblox for the first time).")
        self.status_773_lbl = tk.Label(
            r1, textvariable=self.app.status_773_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]
        )
        self.status_773_lbl.pack(side="right", padx=(0, 6))
        disable_unavailable(multi_chk, feature_unavailable(self.app.win_utils, "multi_instance"))
        for widget in (lock_chk, retry_btn, self.status_773_lbl):
            hide_unavailable(widget, feature_unavailable(self.app.win_utils, "fix_773"))
        self._build_launch_delay_row(s_sec)
        self._build_presence_row(s_sec)

    def _build_launch_delay_row(self, s_sec):
        r2 = tk.Frame(s_sec, bg=THEME["card"])
        r2.pack(fill="x", pady=1)
        dup_chk = make_check(
            r2, "Auto-Close Duplicate Instance", self.app.auto_close_dup_var, cmd=self.app._on_setting_changed, font_size=8
        )
        dup_chk.pack(side="left", padx=(0, 14))
        attach_tooltip(dup_chk, "Before launching an account, close any Roblox client that account already has open.")
        tk.Label(r2, text="Launch Delay:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        d_ent = make_entry(r2, self.app.delay_var, width=4, justify="center")
        d_ent.pack(side="left", padx=(4, 3), ipady=1)
        d_ent.bind("<FocusOut>", lambda _e: self.app._on_setting_changed())
        d_ent.bind("<Return>", lambda _e: self.app._on_setting_changed())
        attach_tooltip(d_ent, "Seconds to wait between accounts when launching several at once.")
        restrict_number_entry(d_ent, max_len=4, allow_decimal=True)
        self.delay_entry = d_ent
        tk.Label(r2, text="s", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")

    def _build_presence_row(self, s_sec):
        r3 = tk.Frame(s_sec, bg=THEME["card"])
        r3.pack(fill="x", pady=1)
        pres_chk = make_check(
            r3, "Auto-Refresh Presence every", self.app.auto_presence_var, cmd=self.app._toggle_auto_presence, font_size=8
        )
        pres_chk.pack(side="left")
        attach_tooltip(pres_chk, "Refresh which accounts are running / in-game on a timer (same as ↻ or F5).")
        p_ent = make_entry(r3, self.app.presence_interval_var, width=4, justify="center")
        p_ent.pack(side="left", padx=(5, 4), ipady=1)
        p_ent.bind("<FocusOut>", lambda _e: self.app._toggle_auto_presence())
        p_ent.bind("<Return>", lambda _e: self.app._toggle_auto_presence())
        restrict_number_entry(p_ent, max_len=4, allow_decimal=True)
        self.presence_entry = p_ent
        tk.Label(r3, text="seconds", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")

    def _build_fflags_section(self):
        # Section 2: FPS Cap, Low-Graphics & FFlags
        f_sec = make_section(self.inner, "FPS CAP, LOW-GRAPHICS & FFLAGS")

        ver_row = tk.Frame(f_sec, bg=THEME["card"])
        ver_row.pack(fill="x", pady=(0, 4))
        tk.Label(ver_row, textvariable=self.app.roblox_ver_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]).pack(
            side="left"
        )
        rescan_btn = make_btn(ver_row, "Rescan", self.app._rescan_roblox_version, padx=7, pady=1, font_size=8)
        rescan_btn.pack(side="right")
        attach_tooltip(rescan_btn, "Re-read the current Roblox version and its FPS / graphics / volume settings.")
        self._build_fps_row(f_sec)
        self._build_graphics_rows(f_sec)
        self._build_fflags_actions(f_sec)

    def _build_fps_row(self, f_sec):
        fps_row = tk.Frame(f_sec, bg=THEME["card"])
        fps_row.pack(fill="x", pady=(0, 4))
        fps_chk = make_check(fps_row, "FPS Cap:", self.app.fps_enabled_var, cmd=self.app._on_fflags_toggle, font_size=8)
        fps_chk.pack(side="left")
        attach_tooltip(fps_chk, "Limit Roblox's frame rate. FPS, graphics and audio options take effect when you click Apply Now.")
        fps_ent = make_entry(fps_row, self.app.fps_value_var, width=5, justify="center")
        fps_ent.pack(side="left", padx=(4, 8), ipady=1)
        fps_ent.bind("<FocusOut>", lambda _e: self.app._on_fflags_toggle())
        fps_ent.bind("<Return>", lambda _e: self.app._on_fflags_toggle())
        restrict_number_entry(fps_ent, max_len=4)  # parsed with int()
        self.fps_entry = fps_ent

        for label, val in [("15", 15), ("30", 30), ("60", 60), ("120", 120), ("240", 240)]:
            btn = make_btn(
                fps_row,
                label,
                lambda v=val: self.app._set_fps_preset(v),
                bg=THEME["surface"],
                fg=THEME["fg_dim"],
                padx=7,
                pady=1,
                font_size=8,
            )
            btn.pack(side="left", padx=2)
            self.fps_preset_btns[val] = btn

    def _build_graphics_rows(self, f_sec):
        """Low-graphics / mute switches and the custom FFlags JSON file."""
        gfx_row = tk.Frame(f_sec, bg=THEME["card"])
        gfx_row.pack(fill="x", pady=(0, 4))
        make_check(
            gfx_row, "Lowest Graphics (Quality 1/10, Windowed)", self.app.low_gfx_var, cmd=self.app._on_fflags_toggle, font_size=8
        ).pack(side="left", padx=(0, 12))
        make_check(gfx_row, "Mute Audio", self.app.mute_vol_var, cmd=self.app._on_fflags_toggle, font_size=8).pack(side="left")

        cust_row = tk.Frame(f_sec, bg=THEME["card"])
        cust_row.pack(fill="x", pady=(0, 5))
        tk.Label(cust_row, text="Custom JSON:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        cust_ent = make_entry(cust_row, self.app.custom_fflags_var, width=28)
        cust_ent.pack(side="left", fill="x", expand=True, padx=(5, 4), ipady=1)
        cust_ent.bind("<FocusOut>", lambda _e: self.app._on_setting_changed())
        cust_ent.bind("<Return>", lambda _e: self.app._on_setting_changed())
        attach_tooltip(
            cust_ent, "Path to your own ClientAppSettings.json (extra FFlags) to apply to the active Roblox version."
        )
        make_btn(cust_row, "Browse", self.app._browse_custom_fflags, padx=7, pady=1, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(cust_row, "Clear", self.app._clear_custom_fflags, padx=7, pady=1, font_size=8).pack(side="left")

    def _build_fflags_actions(self, f_sec):
        act_row = tk.Frame(f_sec, bg=THEME["card"])
        act_row.pack(fill="x")
        apply_btn = make_btn(
            act_row, "Apply Now", self.app._apply_fflags_now, bg=THEME["blue"], bold=True, padx=10, pady=2, font_size=8
        )
        apply_btn.pack(side="left", padx=(0, 6))
        attach_tooltip(apply_btn, "Write the options above into Roblox's settings files now.")
        reset_btn = make_btn(
            act_row, "Reset Default", self.app._reset_fflags_now, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8
        )
        reset_btn.pack(side="left")
        attach_tooltip(reset_btn, "Remove the launcher's FPS / graphics / FFlag changes from Roblox and untick these options.")

    def _discord_entry_row(self, parent, label: str, var, tooltip: str, secret: bool = False) -> tk.Entry:
        row = tk.Frame(parent, bg=THEME["card"])
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label, width=14, anchor="w", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(
            side="left"
        )
        ent = make_entry(row, var, width=28)
        if secret:
            ent.configure(show="•")
        ent.pack(side="left", fill="x", expand=True, padx=(4, 0), ipady=1)
        ent.bind("<FocusOut>", lambda _e: self.app._on_discord_setting_changed())
        ent.bind("<Return>", lambda _e: self.app._on_discord_setting_changed())
        attach_tooltip(ent, tooltip)
        return ent

    def _build_discord_section(self):
        """Webhook notifications and the remote-control bot."""
        d_sec = make_section(self.inner, "DISCORD")
        hook_ent = self._discord_entry_row(
            d_sec,
            "Webhook URL:",
            self.app.discord_webhook_var,
            "Channel settings → Integrations → Webhooks → New Webhook → Copy Webhook URL.\n"
            "Watcher events (relaunches, internet down, Roblox updating, signed-out accounts) are posted there.",
            secret=True,
        )
        self.discord_webhook_entry = hook_ent
        n_row = tk.Frame(d_sec, bg=THEME["card"])
        n_row.pack(fill="x", pady=(2, 4))
        make_check(
            n_row, "Relaunches", self.app.discord_notify_relaunch_var, cmd=self.app._on_discord_setting_changed, font_size=8
        ).pack(side="left", padx=(0, 10))
        prob_chk = make_check(
            n_row, "Problems", self.app.discord_notify_problems_var, cmd=self.app._on_discord_setting_changed, font_size=8
        )
        prob_chk.pack(side="left")
        attach_tooltip(prob_chk, "Watcher paused (internet / Roblox down, Roblox updating), crash loops, signed-out accounts.")
        test_btn = make_btn(n_row, "Send Test", self.app._discord_test_webhook, padx=7, pady=1, font_size=8)
        test_btn.pack(side="right")
        attach_tooltip(test_btn, "Post a test message to the webhook.")
        self._build_discord_bot_rows(d_sec)

    def _build_discord_bot_rows(self, d_sec):
        bot_chk = make_check(
            d_sec,
            "Remote control bot (!status, !launch, !stop, !relaunch, !watcher)",
            self.app.discord_bot_enabled_var,
            cmd=self.app._on_discord_setting_changed,
            font_size=8,
        )
        bot_chk.pack(anchor="w", pady=(2, 1))
        attach_tooltip(
            bot_chk,
            "Control the launcher from Discord (e.g. your phone). Create a bot in the Discord Developer Portal, "
            "turn on Bot → Message Content Intent, invite it to a private server, then fill in the fields below. "
            "Only the user IDs you allow can run commands.",
        )
        self._discord_entry_row(
            d_sec, "Bot token:", self.app.discord_bot_token_var, "Developer Portal → your app → Bot → Reset Token.", secret=True
        )
        self._discord_entry_row(
            d_sec,
            "Channel ID:",
            self.app.discord_channel_var,
            "Turn on Discord's Developer Mode, then right-click the channel → Copy Channel ID. Use a private channel.",
        )
        self._discord_entry_row(
            d_sec,
            "Allowed users:",
            self.app.discord_allowed_var,
            "Your Discord user ID (right-click your name → Copy User ID). Separate several with commas.",
        )
        tk.Label(
            d_sec, textvariable=self.app.discord_status_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]
        ).pack(anchor="w", pady=(3, 0))

    def _build_privacy_section(self):
        # Section 3: Privacy & Security
        sec_sec = make_section(self.inner, "PRIVACY & SECURITY")
        sec_row = tk.Frame(sec_sec, bg=THEME["card"])
        sec_row.pack(fill="x")
        hide_chk = make_check(
            sec_row, "Hide Usernames (Streamer Mode)", self.app.hide_user_var, cmd=self.app._toggle_hide_usernames, font_size=8
        )
        hide_chk.pack(side="left")
        attach_tooltip(hide_chk, "Mask usernames in the account list, for streaming or screenshots.")
        pw_btn = make_btn(sec_row, "🔑 Change Password", self.app._change_password, padx=9, pady=2, font_size=8)
        pw_btn.pack(side="right")
        attach_tooltip(
            pw_btn,
            "Set a master password for the saved accounts file, "
            f"or leave it blank to protect it with your {USER_PROTECTION_NAME} instead.",
        )
        tk.Label(
            sec_row, textvariable=self.app.protection_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]
        ).pack(side="right", padx=(0, 8))

    def highlight_profile(self, active_key):
        """Show which profile matches the current settings (None = Custom, nothing highlighted)."""
        for key, btn in self.profile_btns.items():
            if key == active_key:
                set_btn_colors(btn, THEME["blue"], THEME["white"])
            else:
                set_btn_colors(btn, THEME["surface"], THEME["fg_dim"])

    def highlight_fps_preset(self, fps_enabled: bool, fps_value: str):
        """Highlight the active FPS preset chip when FPS Cap matches one of the presets."""
        active_val = None
        if fps_enabled:
            try:
                active_val = int(str(fps_value).strip())
            except ValueError:
                active_val = None
        for val, btn in self.fps_preset_btns.items():
            if val == active_val:
                set_btn_colors(btn, THEME["blue"], THEME["white"])
            else:
                set_btn_colors(btn, THEME["surface"], THEME["fg_dim"])

    def set_773_status_color(self, color: str):
        if hasattr(self, "status_773_lbl"):
            self.status_773_lbl.configure(fg=color)

