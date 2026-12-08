"""Settings persistence and account list actions (add/edit/remove/check)."""

import os
import sys
import threading
import time
from tkinter import messagebox

from app.config import THEME
from app.core import dpapi
from app.core.cdp_login import BrowserLoginHelper
from app.core.roblox_api import RobloxAPI
from app.ui.dialogs.account_dialog import AccountDialog
from app.ui.dialogs.input_dialog import ask_string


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

    def _on_setting_changed(self):
        self._update_header_pills()
        self._update_profile_indicator()
        if self._settings_loaded and self.master_password is not None:
            try:
                self._save_accounts()
            except Exception:
                pass

    def _load_accounts(self):
        if not self.storage.exists():
            pw = ask_string(
                self,
                "Create Master Password",
                "Set a master password to encrypt your cookies,\n"
                "or leave blank to protect them with your Windows account (no password needed):",
                show="*",
            )
            self.master_password = pw or ""
            self._save_accounts()
            self._refresh_table()
            self._update_protection_label()
            return

        raw = self.storage.read_raw()
        scheme = self.storage.scheme(raw)
        if scheme == "dpapi":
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
                self._append_log("Accounts file was not encrypted; it is now protected with your Windows account.")
            except Exception as e:
                self._append_log(f"WARNING: could not protect accounts file: {e}")
        self._update_protection_label()

    def _load_data(self, data: dict):
        self.accounts = data.get("accounts", [])
        self._apply_settings(data.get("settings") or {})
        self._refresh_table()

    def _handle_unreadable_windows_file(self):
        """The file was protected by another Windows user/PC (or Windows was reinstalled)."""
        start_fresh = messagebox.askyesno(
            "Cannot Unlock Accounts",
            "This accounts file was protected by a different Windows account or PC "
            "(or Windows was reinstalled), so it can't be opened here.\n\n"
            "Start with an empty account list? The unreadable file will be kept as a .bak copy.",
            parent=self,
        )
        if not start_fresh:
            self.destroy()
            sys.exit(0)
        backup = f"{self.storage.data_file}.unreadable-{int(time.time())}.bak"
        os.replace(self.storage.data_file, backup)
        self.master_password = ""
        self.accounts = []
        self._save_accounts()
        self._refresh_table()
        self._update_protection_label()
        self._append_log(f"Unreadable accounts file kept as {os.path.basename(backup)}.")

    def _update_protection_label(self):
        if self.master_password:
            text = "Protection: master password"
        elif dpapi.available():
            text = "Protection: Windows account (no password)"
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
        self.accounts_view.add_btn.configure(text="✕ Cancel", bg=THEME["red"])

        def on_status(msg: str):
            self._set_status(msg, log=False)

        def worker():
            try:
                res = BrowserLoginHelper.login_and_get_cookie(self._add_login_cancel, on_status=on_status)

                def on_success():
                    self._add_login_running = False
                    self.accounts_view.add_btn.configure(text="+ Add", bg=THEME["blue"])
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

                    self._save_accounts()
                    self._refresh_table()
                    self._bring_to_front()
                    self._set_status(action_msg, log=True)

                self.after(0, on_success)
            except Exception as e:
                err_msg = str(e)

                def on_error():
                    self._add_login_running = False
                    self.accounts_view.add_btn.configure(text="+ Add", bg=THEME["blue"])
                    self._set_status(f"Browser login: {err_msg}", log=True)

                self.after(0, on_error)

        threading.Thread(target=worker, daemon=True).start()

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
                "Highlight one or more accounts first (Ctrl+Click, Shift+Click, or Ctrl+A).",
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
