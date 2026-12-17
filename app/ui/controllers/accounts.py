"""Settings persistence and account list actions (add/edit/remove/check)."""

import hmac
import logging
import os
import sys
import threading
import time
from tkinter import messagebox

from app.config import THEME
from app.core import error_log
from app.core.cdp_login import BrowserLoginHelper
from app.core.roblox_api import RobloxAPI
from app.core.storage import USER_SCHEMES, DamagedFileError
from app.platform import IS_MAC, USER_PROTECTION_NAME
from app.platform import user_protect as dpapi  # per-user key protection (DPAPI on Windows)
from app.ui.dialogs.account_dialog import AccountDialog
from app.ui.dialogs.input_dialog import ask_string
from app.ui.keys import SHORTCUT_LABEL
from app.ui.theme import set_btn_colors

logger = logging.getLogger(__name__)

MIN_MASTER_PASSWORD_LEN = 8  # for new passwords; an existing shorter one still unlocks

class AccountsMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    # -----------------------------
    # Persistence (100% compatible with accounts.enc.json)
    # -----------------------------
    def _collect_settings(self) -> dict:
        return {
            "delay": self.delay_var.get().strip() or "5",
            "hide_usernames": bool(self.hide_user_var.get()),
            "auto_min": bool(self.auto_min_var.get()),
            "auto_trim": bool(self.auto_trim_var.get()),
            "multi_roblox": bool(self.multi_var.get()),
            "fix_773": bool(self.fix_773_var.get()),
            "auto_close_dup": bool(self.auto_close_dup_var.get()),
            "auto_trim_10m": bool(self.auto_trim_10m_var.get()),
            "anti_afk_10m": bool(self.anti_afk_10m_var.get()),
            "hotkeys": bool(self.hotkeys_var.get()),
            "auto_relaunch": bool(self.auto_relaunch_var.get()),
            "watcher_interval": self.watcher_interval_var.get().strip() or "30",
            "relaunch_cooldown": self.relaunch_cooldown_var.get().strip() or "90",
            "watcher_mode": self.watcher_mode_var.get() or "Process + Log + Presence",
            "watcher_scope": self.watcher_scope_var.get() or "Checked Accounts",
            "watcher_server": self.watcher_server_var.get() or "Account Default",
            "auto_presence": bool(self.auto_presence_var.get()),
            "presence_interval": self.presence_interval_var.get().strip() or "60",
            "fps_enabled": bool(self.fps_enabled_var.get()),
            "fps_value": self.fps_value_var.get().strip() or "60",
            "low_gfx": bool(self.low_gfx_var.get()),
            "mute_volume": bool(self.mute_vol_var.get()),
            "custom_fflags": self.custom_fflags_var.get().strip(),
            "shuffle_server": bool(self.shuffle_server_var.get()),
            "prefer_smallest": bool(self.prefer_smallest_var.get()),
            "folder_acl_ignore": bool(getattr(self, "_folder_acl_ignore", False)),
            **(self._discord_settings() if hasattr(self, "_discord_settings") else {}),
        }

    def _apply_settings(self, s: dict):
        if not isinstance(s, dict):
            return
        mapping = [
            ("delay", self.delay_var, str),
            ("hide_usernames", self.hide_user_var, bool),
            ("auto_min", self.auto_min_var, bool),
            ("auto_trim", self.auto_trim_var, bool),
            ("multi_roblox", self.multi_var, bool),
            ("fix_773", self.fix_773_var, bool),
            ("auto_close_dup", self.auto_close_dup_var, bool),
            ("auto_trim_10m", self.auto_trim_10m_var, bool),
            ("anti_afk_10m", self.anti_afk_10m_var, bool),
            ("hotkeys", self.hotkeys_var, bool),
            ("auto_relaunch", self.auto_relaunch_var, bool),
            ("watcher_interval", self.watcher_interval_var, str),
            ("relaunch_cooldown", self.relaunch_cooldown_var, str),
            ("watcher_mode", self.watcher_mode_var, str),
            ("watcher_scope", self.watcher_scope_var, str),
            ("watcher_server", self.watcher_server_var, str),
            ("auto_presence", self.auto_presence_var, bool),
            ("presence_interval", self.presence_interval_var, str),
            ("fps_enabled", self.fps_enabled_var, bool),
            ("fps_value", self.fps_value_var, str),
            ("low_gfx", self.low_gfx_var, bool),
            ("mute_volume", self.mute_vol_var, bool),
            ("custom_fflags", self.custom_fflags_var, str),
            ("shuffle_server", self.shuffle_server_var, bool),
            ("prefer_smallest", self.prefer_smallest_var, bool),
        ]
        for key, var, cast in mapping:
            if key in s:
                var.set(cast(s[key]))
        if self.watcher_server_var.get() not in ("Account Default", "Smallest Server"):
            self.watcher_server_var.set("Account Default")
        # Legacy "auto_afk" meant the old combined Anti-AFK + trim cycle.
        if "auto_trim_10m" not in s and "auto_afk" in s:
            self.auto_trim_10m_var.set(bool(s["auto_afk"]))
        if "anti_afk_10m" not in s and "auto_afk" in s:
            self.anti_afk_10m_var.set(bool(s["auto_afk"]))
        self._watcher_enabled = bool(self.auto_relaunch_var.get())
        self._folder_acl_ignore = bool(s.get("folder_acl_ignore", False))
        if hasattr(self, "_apply_discord_loaded_settings"):
            self._apply_discord_loaded_settings(s)

    def _on_setting_changed(self):
        self._update_header_pills()
        self._update_profile_indicator()
        if self._settings_loaded and self.master_password is not None:
            try:
                self._save_accounts()
                self._last_settings_save_error = None
            except Exception as e:
                # Report each distinct failure once (this runs on every setting change), so the user
                # isn't told "saved" when the disk is full, the file is locked or access is denied.
                key = f"{type(e).__name__}: {e}"
                if key != getattr(self, "_last_settings_save_error", None):
                    self._last_settings_save_error = key
                    logger.exception("Could not save settings")
                    self._set_status(f"Could not save settings: {e}")
                    self._append_log(f"Could not save settings: {e} (details in error.log)")

    def _load_accounts(self):
        if not self.storage.exists():
            pw = self._ask_new_master_password(
                "Create Master Password",
                f"Set a master password (at least {MIN_MASTER_PASSWORD_LEN} characters) to encrypt your cookies,\n"
                f"or leave blank to protect them with your {USER_PROTECTION_NAME} (no password needed):",
            )
            self.master_password = pw or ""
            self._save_accounts()
            self._refresh_table()
            self._update_protection_label()
            return

        try:
            raw = self.storage.read_raw()
        except DamagedFileError as e:
            self._handle_damaged_file(e)
            return
        scheme = self.storage.scheme(raw)
        if scheme in USER_SCHEMES:
            try:
                data = self.storage.decrypt_windows(raw)
            except ValueError:
                self._handle_unreadable_windows_file()
                return
            self.master_password = ""
            self._load_data(data)
        elif scheme == "password":
            for _ in range(3):
                pw = ask_string(self, "Unlock Accounts", "Enter Master Password:", show="*")
                if pw is None:
                    self.destroy()
                    sys.exit(0)
                try:
                    data = self.storage.decrypt(raw, pw)
                except Exception:
                    messagebox.showerror("Wrong Password", "Incorrect password. Try again.", parent=self)
                    continue
                self.master_password = pw
                self._load_data(data)
                if self.storage.needs_upgrade(raw):
                    try:
                        self._save_accounts()
                        self._append_log("Accounts file upgraded to the stronger encryption format (v2).")
                    except Exception as e:
                        logger.exception("Could not upgrade the accounts file to format v2")
                        self._append_log(f"WARNING: could not upgrade the accounts file: {e}")
                break
            else:
                self.destroy()
                sys.exit(0)
        else:
            # Legacy unencrypted file: load it, then re-save protected by the Windows account.
            self.master_password = ""
            self._load_data(raw)
            try:
                self._save_accounts()
                self._append_log(f"Accounts file was not encrypted; it is now protected with your {USER_PROTECTION_NAME}.")
            except Exception as e:
                self._append_log(f"WARNING: could not protect accounts file: {e}")
        self._update_protection_label()

    def _ask_new_master_password(self, title: str, prompt: str):
        """Ask for a new master password twice. Returns the password, "" for Windows protection
        (blank), or None if cancelled. A typo here would lock the user out of their accounts, so a
        non-blank password must be typed twice and be at least MIN_MASTER_PASSWORD_LEN long."""
        while True:
            pw = ask_string(self, title, prompt, show="*")
            if pw is None or pw == "":
                return pw
            if len(pw) < MIN_MASTER_PASSWORD_LEN:
                messagebox.showerror(
                    "Password Too Short",
                    f"Use at least {MIN_MASTER_PASSWORD_LEN} characters, "
                    f"or leave it blank to use your {USER_PROTECTION_NAME} instead.",
                    parent=self,
                )
                continue
            again = ask_string(self, title, "Type the new master password again:", show="*")
            if again is None:
                return None
            if not hmac.compare_digest(pw.encode("utf-8"), again.encode("utf-8")):
                messagebox.showerror("Passwords Don't Match", "The two passwords are different. Try again.", parent=self)
                continue
            return pw

    def _load_data(self, data: dict):
        self.accounts = data.get("accounts", [])
        self._apply_settings(data.get("settings") or {})
        self._refresh_table()

    def _handle_unreadable_windows_file(self):
        """The file was protected by another Windows user/PC (or Windows was reinstalled)."""
        if IS_MAC:
            why = (
                "This accounts file was protected by a different Mac user, Keychain or computer "
                "(or on Windows), so it can't be opened here.\n\n"
            )
        else:
            why = (
                "This accounts file was protected by a different Windows account or PC "
                "(or Windows was reinstalled), so it can't be opened here.\n\n"
            )
        self._start_fresh_with_backup(
            "Cannot Unlock Accounts",
            why + "Start with an empty account list? The unreadable file will be kept as a .bak copy.",
            suffix="unreadable",
            log_label="Unreadable",
        )

    def _handle_damaged_file(self, err: Exception):
        """The file is truncated, not JSON or missing fields (e.g. cut off by a crash or a sync tool)."""
        self._start_fresh_with_backup(
            "Accounts File Damaged",
            f"The accounts file is damaged and can't be read ({err}).\n\n"
            "Start with an empty account list? The damaged file will be kept as a .bak copy, "
            "so nothing is deleted.",
            suffix="corrupt",
            log_label="Damaged",
        )

    def _start_fresh_with_backup(self, title: str, message: str, suffix: str, log_label: str):
        """Ask to start with no accounts; keep the old file as <name>.<suffix>-<time>.bak, or exit."""
        start_fresh = messagebox.askyesno(title, message, parent=self)
        if not start_fresh:
            self.destroy()
            sys.exit(0)
        backup = f"{self.storage.data_file}.{suffix}-{int(time.time())}.bak"
        os.replace(self.storage.data_file, backup)
        self.master_password = ""
        self.accounts = []
        self._save_accounts()
        self._refresh_table()
        self._update_protection_label()
        self._append_log(f"{log_label} accounts file kept as {os.path.basename(backup)}.")

    def _update_protection_label(self):
        if self.master_password:
            text = "Protection: master password"
        elif dpapi.available():
            text = f"Protection: {USER_PROTECTION_NAME} (no password)"
        else:
            text = "Protection: none (file is not encrypted)"
        self.protection_var.set(text)

    def _save_accounts(self):
        self.storage.save(self.accounts, self._collect_settings(), self.master_password or "")

    # -----------------------------
    # Account Actions
    # -----------------------------
    def _refresh_table(self):
        self.accounts_view.refresh()

    def _toggle_hide_usernames(self):
        self._refresh_table()
        self._on_setting_changed()

    def _toggle_all_checks(self):
        if not self.accounts:
            return
        all_checked = all(acc.get("enabled", True) for acc in self.accounts)
        new_state = not all_checked
        for acc in self.accounts:
            acc["enabled"] = new_state
        self._save_accounts()
        self._refresh_table()
        self._set_status("Checked all accounts." if new_state else "Unchecked all accounts.")

    def _add_account(self):
        """Launch Private Browser (InPrivate / Incognito) directly to roblox.com/login and auto-add account."""
        if self._add_login_running:
            self._add_login_cancel.set()
            self._set_status("Cancelling browser login...", log=False)
            return

        browser_name, exe_path = BrowserLoginHelper.find_browser()
        if not exe_path:
            messagebox.showwarning(
                "Browser Not Found",
                "Microsoft Edge, Google Chrome, or Brave not found.\nOpening manual cookie dialog instead.",
                parent=self,
            )
            self._add_account_manual()
            return

        self._add_login_running = True
        self._add_login_cancel.clear()
        set_btn_colors(self.accounts_view.add_btn, THEME["red"], text="✕ Cancel")

        def on_status(msg: str):
            self._set_status(msg, log=False)

        def worker():
            try:
                res = BrowserLoginHelper.login_and_get_cookie(self._add_login_cancel, on_status=on_status)
                self.after(0, lambda: self._finish_browser_login(res, browser_name))
            except Exception as e:
                err_msg = str(e)

                def on_error():
                    self._add_login_running = False
                    set_btn_colors(self.accounts_view.add_btn, THEME["blue"], text="+ Add")
                    self._set_status(f"Browser login: {err_msg}", log=True)

                self.after(0, on_error)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_browser_login(self, res: dict, browser_name: str):
        """Tk thread: add (or update) the signed-in account and save. A failed save is reported, not lost."""
        self._add_login_running = False
        set_btn_colors(self.accounts_view.add_btn, THEME["blue"], text="+ Add")
        uname = res.get("username", "Unknown")
        uid = str(res.get("user_id", ""))
        cookie = res.get("cookie", "")

        # Update existing account if already in list, otherwise append new
        existing = None
        for acc in self.accounts:
            if (uid and str(acc.get("user_id") or "") == uid) or (
                uname and str(acc.get("username") or "").lower() == uname.lower()
            ):
                existing = acc
                break

        if existing is not None:
            existing["cookie"] = cookie
            existing["username"] = uname
            if uid:
                existing["user_id"] = uid
            action_msg = f"Updated cookie for existing account: {uname}"
        else:
            self.accounts.append(
                {
                    "username": uname,
                    "user_id": uid,
                    "alias": "",
                    "target": "",
                    "job_id": "",
                    "cookie": cookie,
                    "enabled": True,
                }
            )
            action_msg = f"Added account via {browser_name}: {uname}"

        try:
            self._save_accounts()
        except Exception as exc:  # e.g. the macOS Keychain refused: say so instead of failing silently
            reason = error_log.summary(exc)
            logger.warning("Browser login: signed in as %s, but saving the accounts file failed: %s", uname, reason)
            self._refresh_table()
            self._set_status(f"Signed in as {uname}, but the accounts file could not be saved: {reason}", log=True)
            return
        self._refresh_table()
        self._bring_to_front()
        self._set_status(action_msg, log=True)

    def _add_account_manual(self):
        dlg = AccountDialog(self, "Add Roblox Account")
        self._bring_to_front()
        if dlg.result:
            self.accounts.append(dlg.result)
            self._save_accounts()
            self._refresh_table()
            self._set_status(f"Added account: {dlg.result['username']}", log=True)

    def _edit_selected(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Account", "Please select an account to edit.", parent=self)
            return
        idx = sel[0]
        dlg = AccountDialog(self, "Edit Roblox Account", initial=self.accounts[idx])
        self._bring_to_front()
        if dlg.result:
            old = self.accounts[idx]
            dlg.result["enabled"] = old.get("enabled", True)
            for k in list(old.keys()):
                if k.startswith("_"):
                    dlg.result[k] = old[k]
            self.accounts[idx] = dlg.result
            self._save_accounts()
            self._refresh_table()
            self._set_status(f"Updated account: {dlg.result['username']}", log=True)

    def _remove_selected(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        if not messagebox.askyesno("Confirm", f"Remove {len(sel)} selected account(s)?", parent=self):
            return
        for idx in sorted(sel, reverse=True):
            self.accounts.pop(idx)
        self._save_accounts()
        self._refresh_table()
        self._set_status("Removed selected account(s).", log=True)

    def _toggle_selected_check(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        for idx in sel:
            self.accounts[idx]["enabled"] = not self.accounts[idx].get("enabled", True)
        self._save_accounts()
        self._refresh_table()

    def _bulk_set_map(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo(
                "Select Account(s)",
                f"Highlight one or more accounts first ({SHORTCUT_LABEL}+Click, Shift+Click, or {SHORTCUT_LABEL}+A).",
                parent=self,
            )
            return
        target = ask_string(
            self,
            f"+ Map ({len(sel)} account{'s' if len(sel) > 1 else ''})",
            f"Set Map / Server Link for {len(sel)} highlighted account(s):\n(Place ID, Game URL, or Private Server Share Link)",
        )
        self._bring_to_front()
        if target is None:
            return
        target = target.strip()
        if target:
            try:
                RobloxAPI.parse_target(target)
            except Exception as e:
                messagebox.showerror("Invalid Format", str(e), parent=self)
                return
        for idx in sel:
            self.accounts[idx]["target"] = target
        self._save_accounts()
        self._refresh_table()
        self._set_status(f"Updated map for {len(sel)} account(s).", log=True)
