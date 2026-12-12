"""Error 773 lock, FPS cap / graphics / FFlags settings and performance profiles."""

import os
from tkinter import filedialog, messagebox

from app.config import THEME
from app.core.fflags import ClientSettingsPatcher
from app.core.profiles import PROFILES, detect_profile
from app.platform import feature_unavailable


class FFlagsMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    # -----------------------------
    # Error 773 & FFlags / FPS Handlers
    # -----------------------------
    def _update_773_status_label(self):
        view = getattr(self, "settings_view", None)
        if self.win_utils.is_773_fix_active():
            self.status_773_var.set("Locked ✓")
            if view is not None and hasattr(view, "set_773_status_color"):
                view.set_773_status_color(THEME["green_fg"])
        elif self.fix_773_var.get():
            self.status_773_var.set("Pending")
            if view is not None and hasattr(view, "set_773_status_color"):
                view.set_773_status_color(THEME["amber_fg"])
        else:
            self.status_773_var.set("Off")
            if view is not None and hasattr(view, "set_773_status_color"):
                view.set_773_status_color(THEME["fg_muted"])

    def _hidden_here(self, feature: str) -> bool:
        """macOS: the 773 fix and FFlags are hidden there, so their handlers do nothing (always False on Windows)."""
        return bool(feature_unavailable(getattr(self, "win_utils", None), feature))

    def _toggle_773_fix(self):
        if self._hidden_here("fix_773"):
            self.fix_773_var.set(False)
            return
        if self.fix_773_var.get():
            _, msg = self.win_utils.enable_773_fix()
            self._set_status(msg, log=True)
        else:
            self.win_utils.disable_773_fix()
            self._set_status("Error 773 Fix disabled (RobloxCookies.dat unlocked).", log=True)
        self._update_773_status_label()
        self._on_setting_changed()

    def _retry_773_lock(self):
        if self._hidden_here("fix_773"):
            return
        self.fix_773_var.set(True)
        _, msg = self.win_utils.enable_773_fix()
        self._set_status(msg, log=True)
        self._update_773_status_label()
        self._on_setting_changed()

    def _rescan_roblox_version(self, silent: bool = False, ver_dir=None):
        if self._hidden_here("fflags"):
            return
        xml_path = ClientSettingsPatcher.get_global_settings_path()
        summary = ClientSettingsPatcher.read_global_settings_summary(xml_path)
        if ver_dir is None:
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
            "mute_volume": self.mute_vol_var,
            "auto_trim_10m": self.auto_trim_10m_var,
        }

    def _apply_profile(self, key: str):
        """Set every toggle a profile controls, then apply it to Roblox right away."""
        if self._hidden_here("fflags"):
            return
        profile = PROFILES[key]
        variables = self._profile_vars()
        for name, value in profile.settings.items():
            variables[name].set(value)
        self._schedule_next_periodic()
        self._apply_fflags_now(auto_graphics=profile.auto_graphics, restore_volume=not profile.settings["mute_volume"])

    def _update_profile_indicator(self):
        key = detect_profile(self._collect_settings())
        self.profile_var.set(f"Profile: {PROFILES[key].label}" if key else "Profile: Custom")
        view = getattr(self, "settings_view", None)
        if view is not None:
            view.highlight_profile(key)
            if hasattr(view, "highlight_fps_preset"):
                view.highlight_fps_preset(bool(self.fps_enabled_var.get()), self.fps_value_var.get())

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
        if self._hidden_here("fflags"):
            return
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

        # ClientAppSettings.json: custom JSON on active version, or clean up legacy flags across all versions.
        ok2, fflag_msgs, ver_dirs = ClientSettingsPatcher.sync_client_settings(self.custom_fflags_var.get())
        msgs.extend(fflag_msgs)
        if not ok2:
            all_ok = False

        if not msgs:
            messagebox.showinfo(
                "Nothing Enabled",
                "Check at least one option (FPS Cap, Lowest Graphics, Mute Audio, or Custom JSON) first.",
                parent=self,
            )
            return

        combined = " | ".join(msgs)
        self._set_status(combined, log=True)
        self._rescan_roblox_version(silent=True, ver_dir=(ver_dirs[0] if ver_dirs else None))
        self._on_setting_changed()
        if not all_ok:
            messagebox.showerror("Settings Error", combined, parent=self)

    def _reset_fflags_now(self):
        if self._hidden_here("fflags"):
            return
        msgs = []
        _, msg_xml = ClientSettingsPatcher.reset_global_settings()
        msgs.append(msg_xml)
        ver_dirs = ClientSettingsPatcher.find_roblox_version_dirs()
        for ver_dir in ver_dirs:
            _, msg_json = ClientSettingsPatcher.reset_settings(ver_dir)
            if "Removed" in msg_json:
                msgs.append(msg_json)
        self.fps_enabled_var.set(False)
        self.low_gfx_var.set(False)
        self.mute_vol_var.set(False)
        self.custom_fflags_var.set("")
        self._set_status(" | ".join(msgs), log=True)
        self._rescan_roblox_version(silent=True, ver_dir=(ver_dirs[0] if ver_dirs else None))
        self._on_setting_changed()
