"""Multi-Roblox toggle, toasts, hotkeys, 10-minute tasks timer, window arrange and password."""

import contextlib
import threading
import time
import tkinter as tk
from tkinter import messagebox

from app.config import THEME
from app.core.periodic import PERIODIC_INTERVAL_MS, periodic_enabled, periodic_result_message, periodic_status
from app.ui.dialogs.input_dialog import ask_string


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
        if hasattr(self, "_build_all_hotkey_bindings"):
            bindings, labels = self._build_all_hotkey_bindings(include_launcher=bool(self.hotkeys_var.get()))
            relaxed_ids = self._desired_relaxed_hotkey_ids() if hasattr(self, "_desired_relaxed_hotkey_ids") else set()
            self._fg_relaxed_active = bool(relaxed_ids)
            self._hotkey_labels = labels
            if self.hotkey_mgr._thread and self.hotkey_mgr._thread.is_alive():
                reg, failed = self.hotkey_mgr.reload(bindings, relaxed_modifier_ids=relaxed_ids)
            else:
                self.hotkey_mgr.reload(bindings, relaxed_modifier_ids=relaxed_ids)
                reg = self.hotkey_mgr.start() if bindings else []
                failed = list(self.hotkey_mgr.failed_ids)
            rec_hk = self.macro_settings.get("record_hotkey") or "F11"
            play_stop_hk = (
                self._get_play_stop_hotkey()
                if hasattr(self, "_get_play_stop_hotkey")
                else (self.macro_settings.get("play_stop_hotkey") or "Ctrl+Shift+P")
            )
            if self.hotkeys_var.get():
                if reg:
                    msg = f"Hotkeys ON: F4/F6–F10 · {rec_hk}=Rec · {play_stop_hk}=Play/Stop"
                    if failed:
                        bad = ", ".join(labels.get(i, str(i)) for i in failed)
                        msg += f" (busy: {bad})"
                    self._set_status(msg, log=True)
                else:
                    self._set_status("Could not register Global Hotkeys (keys may be in use by another app).", log=True)
            else:
                self._set_status(
                    f"Launcher hotkeys OFF (Stop {play_stop_hk} stays active).",
                    log=True,
                )
        else:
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

    # -----------------------------
    # Every 10 minutes: Trim RAM and/or Anti-AFK (Watcher tab)
    # -----------------------------
    def _toggle_periodic_tasks(self, save: bool = True):
        self._schedule_next_periodic()
        trim, afk = self.auto_trim_10m_var.get(), self.anti_afk_10m_var.get()
        if periodic_enabled(trim, afk):
            self._set_status(f"Every 10 minutes: {periodic_status(trim, afk)} enabled.", log=True)
        else:
            self._set_status("Every 10 minutes tasks disabled.", log=True)
        if save:
            self._on_setting_changed()

    def _cancel_periodic_timer(self):
        if self._periodic_timer_id:
            try:
                self.after_cancel(self._periodic_timer_id)
            except Exception:
                pass
            self._periodic_timer_id = None
        self._periodic_next_ts = None

    def _schedule_next_periodic(self):
        """(Re)start the 10-minute countdown if any task is ticked and refresh the status label."""
        self._cancel_periodic_timer()
        trim, afk = self.auto_trim_10m_var.get(), self.anti_afk_10m_var.get()
        if periodic_enabled(trim, afk):
            self._periodic_next_ts = time.time() + PERIODIC_INTERVAL_MS / 1000
            self._periodic_timer_id = self.after(PERIODIC_INTERVAL_MS, self._run_periodic_tasks)
        self.periodic_status_var.set(periodic_status(trim, afk, self._periodic_next_ts))

    def _run_periodic_now(self):
        self._run_periodic_tasks(manual=True)

    def _run_periodic_tasks(self, manual: bool = False):
        if not manual:
            self._periodic_timer_id = None
        trim, afk = self.auto_trim_10m_var.get(), self.anti_afk_10m_var.get()
        self._schedule_next_periodic()  # a manual run also restarts the countdown
        if not periodic_enabled(trim, afk):
            if manual:
                self._set_status("Tick Trim RAM and/or Anti-AFK first.", log=False)
            return

        def worker():
            macro_eng = getattr(self, "macro_engine", None)
            afk_windows = None
            if afk:
                fg_hwnds: set[int] = set()
                fg_active = False
                if macro_eng is not None:
                    active_hwnds_fn = getattr(macro_eng, "active_foreground_hwnds", None)
                    if callable(active_hwnds_fn):
                        raw_hwnds = active_hwnds_fn()
                        if isinstance(raw_hwnds, (set, list, tuple)):
                            fg_hwnds = {int(h) for h in raw_hwnds}
                    has_fg_fn = getattr(macro_eng, "has_running_foreground_macro", None)
                    fg_active = bool(fg_hwnds or (callable(has_fg_fn) and has_fg_fn()))

                if fg_active:
                    enum_fn = getattr(self.win_utils, "_enum_roblox_windows", None)
                    all_win = enum_fn() if callable(enum_fn) else None
                    # If all visible Roblox windows are already driven by the FG macro (or window list unavailable),
                    # skip Anti-AFK cleanly; otherwise service ONLY non-target windows under maintenance pause.
                    if not isinstance(all_win, list) or not fg_hwnds:
                        self._append_log("[Periodic] Skipped Anti-AFK while a foreground macro is active.")
                    else:
                        non_target = [int(h) for h, _ in all_win if int(h) not in fg_hwnds]
                        if not non_target:
                            self._append_log("[Periodic] Skipped Anti-AFK (all Roblox windows driven by active foreground macro).")
                        else:
                            pause_fn = getattr(macro_eng, "foreground_maintenance_pause", None)
                            pause_cm = pause_fn() if callable(pause_fn) else contextlib.nullcontext()
                            with pause_cm:
                                afk_windows = self.win_utils.anti_afk_roblox(skip_hwnds=fg_hwnds)
                else:
                    afk_windows = self.win_utils.anti_afk_roblox()
            trimmed = self.win_utils.trim_ram_roblox() if trim else None
            if (manual or afk_windows or trimmed) and (afk_windows is not None or trimmed is not None):
                self._set_status(periodic_result_message(trimmed, afk_windows), log=True)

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
        pw = ask_string(
            self,
            "Change Master Password",
            "Enter a new master password,\n"
            "or leave blank to protect accounts with your Windows account instead (no password):",
            show="*",
        )
        self._bring_to_front()
        if pw is None:
            return
        self.master_password = pw
        self._save_accounts()
        self._update_protection_label()
        if pw:
            self._set_status("Master password updated and accounts saved.", log=True)
        else:
            self._set_status("Accounts are now protected by your Windows account (no password).", log=True)
