"""Multi-Roblox toggle, toasts, hotkeys, 10-minute tasks timer, window arrange and password."""

import contextlib
import hmac
import logging
import os
import threading
import time
import tkinter as tk
from tkinter import messagebox

import app.config as app_config
from app.config import FONTS, THEME
from app.core import error_log
from app.system import folder_acl
from app.core.periodic import PERIODIC_INTERVAL_MS, periodic_enabled, periodic_result_message, periodic_status
from app.ui.controllers.accounts import MIN_MASTER_PASSWORD_LEN
from app.ui.dialogs.input_dialog import ask_choice, ask_string

logger = logging.getLogger(__name__)

# The folder-permission warning runs a moment after startup. Tests turn this off (tests/__init__.py)
# because the app they build uses the real project folder as BASE_DIR.
FOLDER_ACCESS_STARTUP_CHECK = True
FOLDER_ACCESS_CHECK_DELAY_MS = 2000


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
        msg = error_log.mask_secrets(str(msg))

        def _do():
            self._hide_toast()
            try:
                tw = tk.Toplevel(self)
                tw.overrideredirect(True)
                tw.attributes("-topmost", True)
                tw.configure(bg=THEME["ink"])
                lbl = tk.Label(
                    tw,
                    text=msg,
                    bg=THEME["ink"],
                    fg=THEME["fg_bright"],
                    font=FONTS["sm_bold"],
                    padx=10,
                    pady=5,
                    highlightthickness=1,
                    highlightbackground=THEME["blue"],
                )
                lbl.pack()
                tw.update_idletasks()
                tw_w = tw.winfo_reqwidth()
                tw_h = tw.winfo_reqheight()
                sw = self.winfo_screenwidth()
                sh = self.winfo_screenheight()
                x = self.winfo_pointerx() + 16
                y = self.winfo_pointery() + 16
                if x + tw_w + 8 > sw:
                    x = max(8, sw - tw_w - 8)
                if y + tw_h + 8 > sh:
                    y = max(8, self.winfo_pointery() - tw_h - 12)
                tw.geometry(f"+{max(8, x)}+{max(8, y)}")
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
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._toast_after_id = None
        if self._toast_win:
            try:
                self._toast_win.destroy()
            except Exception:  # toast already destroyed
                pass
            self._toast_win = None

    @staticmethod
    def _hotkeys_failed_message(failed, labels) -> str:
        """Status text when no global hotkey could be registered, naming the busy keys when known."""
        names = []
        for i in failed or []:
            name = (labels or {}).get(i, "")
            if name and name not in names:
                names.append(name)
        if not names:
            return "Could not register Global Hotkeys (keys may be in use by another app)."
        shown = ", ".join(names[:6]) + (f" +{len(names) - 6} more" if len(names) > 6 else "")
        return (
            f"Global Hotkeys unavailable: {shown} already in use "
            "(another launcher window or app may hold them). Close it, then toggle Global Hotkeys in Watcher."
        )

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
                    self._set_status(self._hotkeys_failed_message(failed, labels), log=True)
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
            except Exception:  # timer already fired, or Tk is gone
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

    # -----------------------------
    # Folder permissions (other Windows accounts on this PC)
    # -----------------------------
    def _schedule_folder_access_check(self):
        if FOLDER_ACCESS_STARTUP_CHECK:
            self._folder_access_check_id = self.after(FOLDER_ACCESS_CHECK_DELAY_MS, self._check_folder_access)

    def _folder_access_targets(self) -> list:
        """The app folder (code + default data) and the data folder, if it is somewhere else."""
        dirs = [app_config.BASE_DIR]
        if os.path.normcase(os.path.abspath(app_config.DATA_DIR)) != os.path.normcase(os.path.abspath(app_config.BASE_DIR)):
            dirs.append(app_config.DATA_DIR)
        return dirs

    def _check_folder_access(self):
        """Warn once per start if other local users can change the app or data folder. Nothing is
        changed unless the user clicks "Restrict now" and then confirms."""
        self._folder_access_check_id = None
        if getattr(self, "_folder_acl_ignore", False):
            return
        loose = {}
        for d in self._folder_access_targets():
            try:
                found = folder_acl.find_loose_write_access(d)
            except Exception as e:
                logger.warning("Could not check permissions of %s: %s", d, e)
                continue
            if found:
                loose[d] = found
        if not loose:
            return
        who = sorted({a.name for found in loose.values() for a in found})
        where = "\n".join(f"  {d}" for d in loose)
        message = (
            f"Other Windows accounts on this PC ({', '.join(who)}) can change files in:\n{where}\n\n"
            "They can't read your cookies (those are encrypted), but they could change the app's code "
            "or copy the encrypted accounts file to try passwords on it.\n\n"
            "Restrict the folder so only your account (plus SYSTEM and Administrators) can use it?"
        )
        choice = ask_choice(
            self,
            "Folder Access Warning",
            message,
            [("restrict", "Restrict now"), ("later", "Not now"), ("never", "Don't ask again")],
        )
        if choice == "never":
            self._folder_acl_ignore = True
            try:
                self._save_accounts()
            except Exception as e:
                logger.exception("Could not save the folder warning setting")
                self._append_log(f"Could not save settings: {error_log.summary(e)}")
            self._append_log("Folder access warning turned off.")
        elif choice == "restrict":
            self._confirm_and_restrict_folders(list(loose))

    def _confirm_and_restrict_folders(self, dirs: list):
        undo = "\n".join(f'  icacls "{d}" /reset /T' for d in dirs)
        if not messagebox.askyesno(
            "Restrict Folder Access",
            "Only your Windows account, SYSTEM and Administrators will be able to open or change:\n"
            + "\n".join(f"  {d}" for d in dirs)
            + "\n\nOther accounts on this PC lose access to it (including any second account of yours). "
            f"To undo later, run in a terminal:\n{undo}\n\nContinue?",
            parent=self,
        ):
            return
        self._set_status("Restricting folder access...")

        def work():
            results = []
            for d in dirs:
                try:
                    results.append((d,) + tuple(folder_acl.restrict_to_current_user(d)))
                except Exception as e:  # never let a worker exception vanish
                    results.append((d, False, error_log.summary(e)))
            self.after(0, lambda: self._on_folders_restricted(results))

        threading.Thread(target=work, daemon=True).start()

    def _on_folders_restricted(self, results: list):
        failed = [(d, msg) for d, ok, msg in results if not ok]
        for d, ok, msg in results:
            if ok:
                self._append_log(f"Folder access restricted: {d}")
        if failed:
            details = "\n".join(f"{d}: {msg}" for d, msg in failed)
            self._set_status("Could not restrict folder access.", log=True)
            messagebox.showerror("Folder Access Not Changed", details, parent=self)
        else:
            self._set_status("Folder access restricted to your account.", log=True)

    def _change_password(self):
        """Needs the current password (if one is set) and the new one typed twice. The new password
        becomes active only after the file was saved with it, so a failed save locks nobody out."""
        title = "Change Master Password"
        old = self.master_password or ""
        if old:
            current = ask_string(self, title, "Enter your current master password:", show="*")
            if current is None:
                self._bring_to_front()
                return
            if not hmac.compare_digest(current.encode("utf-8"), old.encode("utf-8")):
                messagebox.showerror("Wrong Password", "That is not the current master password. Nothing was changed.", parent=self)
                self._bring_to_front()
                return
        pw = self._ask_new_master_password(
            title,
            f"Enter a new master password (at least {MIN_MASTER_PASSWORD_LEN} characters),\n"
            "or leave blank to protect accounts with your Windows account instead (no password):",
        )
        self._bring_to_front()
        if pw is None:
            return
        self.master_password = pw
        try:
            self._save_accounts()
        except Exception as e:
            self.master_password = old
            logger.exception("Could not save the accounts file with the new master password")
            messagebox.showerror(
                "Password Not Changed",
                f"Could not save the accounts file ({error_log.summary(e)}).\nYour old password is still in use.",
                parent=self,
            )
            return
        self._update_protection_label()
        if pw:
            self._set_status("Master password updated and accounts saved.", log=True)
        else:
            self._set_status("Accounts are now protected by your Windows account (no password).", log=True)
