"""Multi-Roblox toggle, toasts, hotkeys, auto-trim timer, window arrange and password."""

import threading
import tkinter as tk
from tkinter import messagebox, simpledialog

from app.config import THEME


class WindowToolsMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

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
