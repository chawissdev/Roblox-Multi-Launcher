"""Add / Edit Account modal dialog with built-in Browser Login (CDP)."""

import threading
import tkinter as tk
from tkinter import messagebox

from app.config import FONTS, THEME
from app.core.cdp_login import BrowserLoginHelper
from app.core.roblox_api import RobloxAPI
from app.system.win_utils import apply_dark_titlebar
from app.ui.clipboard import _attach_entry_context_menu
from app.ui.theme import center_dark_dialog, fit_dialog_height, make_btn, make_entry, set_busy


class AccountDialog(tk.Toplevel):
    def __init__(self, parent, title="Add Account", initial=None):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=THEME["card"])
        apply_dark_titlebar(self)
        self.resizable(True, False)  # can be widened for long links/cookies; height follows content
        self.result = None
        self.transient(parent)
        self.grab_set()

        is_edit = bool(initial)
        initial = initial or {}
        self._user_id = str(initial.get("user_id", ""))
        self._login_cancel = threading.Event()
        self._login_running = False
        self._api_busy = False  # True while a cookie verification request runs off the Tk thread
        self._manual_visible = False

        container = tk.Frame(self, bg=THEME["card"], padx=16, pady=14)
        container.pack(fill="both", expand=True)
        self._build_login_card(container, is_edit, initial)
        self._build_details_form(container, initial)
        self._build_manual_cookie(container, initial)
        self._build_action_buttons(container)

        self.bind("<Return>", self._on_return)
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        center_dark_dialog(self, parent)
        fit_dialog_height(self)
        self.wait_window()

    def _build_login_card(self, container, is_edit: bool, initial: dict):
        # --- Top Card: Login with Roblox (Browser) ---
        login_box = tk.Frame(
            container,
            bg=THEME["surface"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
            padx=12,
            pady=10,
        )
        login_box.pack(fill="x", pady=(0, 12))

        browser_name, _ = BrowserLoginHelper.find_browser()
        btn_label = (
            f"{'Re-login' if is_edit else 'Login'} with Roblox ({browser_name})"
            if browser_name
            else f"{'Re-login' if is_edit else 'Login'} with Roblox"
        )

        top_row = tk.Frame(login_box, bg=THEME["surface"])
        top_row.pack(fill="x")

        self.login_btn = make_btn(
            top_row,
            btn_label,
            self._start_browser_login,
            bg=THEME["green"] if not is_edit else THEME["blue"],
            bold=True,
            padx=14,
            pady=5,
            font_size=9,
        )
        self.login_btn.pack(side="left")

        self.cancel_login_btn = make_btn(
            top_row,
            "Cancel Login",
            self._cancel_browser_login,
            bg=THEME["red_dark"],
            padx=10,
            pady=5,
            font_size=8,
        )
        # Shown only while browser login is actively running (avoids dark-on-dark disabled button)

        default_status = (
            f"✓ Account linked: {initial.get('username', 'Unknown')}"
            if is_edit and initial.get("cookie")
            else "Opens official roblox.com/login (supports Password, 2FA & Quick Login — no cookie copying needed)"
        )
        self.login_status_var = tk.StringVar(value=default_status)
        self.login_status_lbl = tk.Label(
            login_box,
            textvariable=self.login_status_var,
            bg=THEME["surface"],
            fg=THEME["green_fg"] if (is_edit and initial.get("cookie")) else THEME["fg_dim"],
            font=FONTS["sm"],
            anchor="w",
            wraplength=460,
            justify="left",
        )
        self.login_status_lbl.pack(fill="x", pady=(6, 0))

    def _build_details_form(self, container, initial: dict):
        # --- Account Details Form ---
        form = tk.Frame(container, bg=THEME["card"])
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        def make_field(label_text, var, row):
            tk.Label(form, text=label_text, bg=THEME["card"], fg=THEME["fg"], anchor="w", font=FONTS["base"]).grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=5
            )
            e = make_entry(form, var, width=44)
            e.grid(row=row, column=1, sticky="ew", ipady=3, pady=5)
            return e

        self.user_var = tk.StringVar(value=initial.get("username", ""))
        make_field("Username (auto on login):", self.user_var, 0)

        self.alias_var = tk.StringVar(value=initial.get("alias", ""))
        make_field("Alias / Note:", self.alias_var, 1)

        self.target_var = tk.StringVar(value=initial.get("target", ""))
        make_field("Map (Place ID / Link):", self.target_var, 2)

        self.job_var = tk.StringVar(value=initial.get("job_id", ""))
        make_field("Job ID (optional):", self.job_var, 3)

    def _build_manual_cookie(self, container, initial: dict):
        # --- Collapsible Manual Cookie Section ---
        self.manual_toggle_btn = make_btn(
            container,
            "▸ Advanced: Paste .ROBLOSECURITY cookie manually",
            self._toggle_manual_cookie,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            padx=4,
            pady=4,
            font_size=8,
        )
        self.manual_toggle_btn.config(anchor="w")
        self.manual_toggle_btn.pack(fill="x", pady=(8, 0))

        self.cookie_var = tk.StringVar(value=initial.get("cookie", ""))
        self.manual_frame = tk.Frame(container, bg=THEME["card"], pady=4)
        cookie_row = tk.Frame(self.manual_frame, bg=THEME["card"])
        cookie_row.pack(fill="x")
        self.cookie_entry = tk.Entry(
            cookie_row,
            textvariable=self.cookie_var,
            width=46,
            bg=THEME["surface"],
            fg=THEME["fg"],
            insertbackground=THEME["fg"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=THEME["border"],
            highlightcolor=THEME["blue"],
            show="*",
        )
        self.cookie_entry.pack(side="left", fill="x", expand=True, ipady=3)
        _attach_entry_context_menu(self.cookie_entry)

        self._show_cookie = False
        self.toggle_cookie_btn = make_btn(
            cookie_row, "Show", self._toggle_cookie_visibility, bg=THEME["surface_alt"], fg=THEME["fg"], padx=8, pady=2
        )
        self.toggle_cookie_btn.pack(side="left", padx=(6, 0))

        self.verify_btn = make_btn(
            cookie_row, "Verify", self._fetch_username, bg=THEME["surface_alt"], fg=THEME["fg"], padx=8, pady=2
        )
        self.verify_btn.pack(side="left", padx=(4, 0))

    def _build_action_buttons(self, container):
        # --- Bottom Action Buttons ---
        btn_frame = tk.Frame(container, bg=THEME["card"])
        btn_frame.pack(anchor="e", pady=(14, 0))

        self.save_btn = make_btn(btn_frame, "Save Account", self._save, bg=THEME["blue"], bold=True, padx=18, pady=5)
        self.save_btn.pack(side="left", padx=(0, 6))
        make_btn(btn_frame, "Cancel", self._on_cancel, bg=THEME["surface_alt"], padx=14, pady=5).pack(side="left")

    def _toggle_manual_cookie(self):
        self._manual_visible = not self._manual_visible
        if self._manual_visible:
            self.manual_toggle_btn.config(text="▾ Advanced: Paste .ROBLOSECURITY cookie manually")
            self.manual_frame.pack(fill="x", after=self.manual_toggle_btn)
        else:
            self.manual_toggle_btn.config(text="▸ Advanced: Paste .ROBLOSECURITY cookie manually")
            self.manual_frame.pack_forget()
        fit_dialog_height(self)

    def _start_browser_login(self):
        if self._login_running:
            return
        self._login_running = True
        self._login_cancel.clear()
        self.login_btn.config(state="disabled")
        if not self.cancel_login_btn.winfo_manager():
            self.cancel_login_btn.pack(side="left", padx=(6, 0))
        self.login_status_lbl.config(fg=THEME["amber_fg"])
        self.login_status_var.set("Launching Roblox login window...")

        def on_status(msg: str):
            try:
                self.after(0, lambda m=msg: self.login_status_var.set(m))
            except tk.TclError:
                pass

        def worker():
            try:
                info = BrowserLoginHelper.login_and_get_cookie(self._login_cancel, on_status=on_status)

                def on_success():
                    self._login_running = False
                    self.cookie_var.set(info["cookie"])
                    self.user_var.set(info["username"])
                    self._user_id = info["user_id"]
                    self.login_btn.config(state="normal")
                    self.cancel_login_btn.pack_forget()
                    self.login_status_lbl.config(fg=THEME["green_fg"])
                    self.login_status_var.set(f"✓ Logged in as {info['username']} (ID: {info['user_id']}) — Click Save Account!")
                    try:
                        self.lift()
                        self.focus_force()
                    except tk.TclError:
                        pass

                self.after(0, on_success)
            except Exception as e:
                err_msg = str(e)

                def on_fail():
                    self._login_running = False
                    try:
                        self.login_btn.config(state="normal")
                        self.cancel_login_btn.pack_forget()
                        self.login_status_lbl.config(fg=THEME["red_fg"] if "cancelled" not in err_msg.lower() else THEME["fg_dim"])
                        self.login_status_var.set(err_msg)
                    except tk.TclError:
                        pass

                try:
                    self.after(0, on_fail)
                except tk.TclError:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _cancel_browser_login(self):
        self._login_cancel.set()
        self.login_status_lbl.config(fg=THEME["fg_dim"])
        self.login_status_var.set("Cancelling login window...")

    def _on_return(self, _event=None):
        if self._login_running or self._api_busy:
            return "break"
        self._save()
        return "break"

    def _on_cancel(self):
        self._login_cancel.set()
        self.destroy()

    def _toggle_cookie_visibility(self):
        self._show_cookie = not self._show_cookie
        self.cookie_entry.config(show="" if self._show_cookie else "*")
        self.toggle_cookie_btn.config(text="Hide" if self._show_cookie else "Show")

    def _alive(self) -> bool:
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _set_api_busy(self, busy: bool, save_text: str = "Saving…"):
        self._api_busy = busy
        set_busy(self.verify_btn, busy, "Verifying…")
        set_busy(self.save_btn, busy, save_text)

    _POLL_MS = 50

    def _lookup_user_async(self, cookie: str, on_ok, on_err):
        """Run RobloxAPI.get_authenticated_user off the Tk thread; callbacks run on the Tk thread.

        The worker never touches Tk: it only fills `box`, and the Tk thread polls it with
        after(). Cross-thread Tk calls raise "main thread is not in main loop" whenever
        mainloop() is not running (e.g. under tests), so polling is the safe direction.
        Polling stops (and callbacks are skipped) once the dialog is destroyed.
        """
        box = {}

        def worker():
            try:
                box["ok"] = RobloxAPI.get_authenticated_user(cookie)
            except Exception as e:  # network/auth errors are shown to the user, never raised
                box["err"] = e

        def poll():
            self._poll_after = None
            if not self._alive():
                return
            if "ok" not in box and "err" not in box:
                self._poll_after = self.after(self._POLL_MS, poll)
                return
            self._set_api_busy(False)
            if "ok" in box:
                on_ok(box["ok"])
            else:
                on_err(box["err"])

        threading.Thread(target=worker, daemon=True, name="AccountVerify").start()
        self._poll_after = self.after(self._POLL_MS, poll)

    def destroy(self):
        pending = getattr(self, "_poll_after", None)
        if pending:
            try:
                self.after_cancel(pending)
            except tk.TclError:
                pass
            self._poll_after = None
        super().destroy()

    def _fetch_username(self):
        if self._api_busy:
            return
        cookie = self.cookie_var.get().strip()
        if not cookie:
            messagebox.showwarning("Missing Cookie", "Please paste the .ROBLOSECURITY cookie first.", parent=self)
            return
        self._set_api_busy(True, save_text="Save Account")
        self.login_status_lbl.config(fg=THEME["amber_fg"])
        self.login_status_var.set("Verifying cookie with Roblox…")

        def on_ok(info):
            self.user_var.set(info.get("name", ""))
            self._user_id = str(info.get("id", ""))
            self.login_status_lbl.config(fg=THEME["green_fg"])
            self.login_status_var.set(f"✓ Verified as {info.get('name')} (ID: {info.get('id')})")
            messagebox.showinfo("Verified", f"Logged in as: {info.get('name')} (ID: {info.get('id')})", parent=self)

        def on_err(e):
            self.login_status_lbl.config(fg=THEME["red_fg"])
            self.login_status_var.set(f"Verification failed: {e}")
            messagebox.showerror("Error", str(e), parent=self)

        self._lookup_user_async(cookie, on_ok, on_err)

    def _save(self):
        if self._api_busy:
            return
        cookie = self.cookie_var.get().strip()
        target = self.target_var.get().strip()
        username = self.user_var.get().strip()
        if not cookie:
            messagebox.showwarning(
                "Login Required",
                "Please click 'Login with Roblox' first (or expand Advanced to paste a cookie).",
                parent=self,
            )
            return
        if target:
            try:
                RobloxAPI.parse_target(target)
            except Exception as e:
                messagebox.showwarning("Invalid Map/Link", str(e), parent=self)
                return
        if not username:
            # Resolve the username off the Tk thread so the dialog stays responsive.
            self._set_api_busy(True)
            self.login_status_lbl.config(fg=THEME["amber_fg"])
            self.login_status_var.set("Looking up username…")

            def on_ok(info):
                self._user_id = str(info.get("id", ""))
                self._finish_save(cookie, target, info.get("name", "Unknown"))

            self._lookup_user_async(cookie, on_ok, lambda _e: self._finish_save(cookie, target, "Unknown"))
            return
        self._finish_save(cookie, target, username)

    def _finish_save(self, cookie: str, target: str, username: str):
        self._login_cancel.set()
        self.result = {
            "username": username,
            "user_id": self._user_id,
            "alias": self.alias_var.get().strip(),
            "target": target,
            "job_id": self.job_var.get().strip(),
            "cookie": cookie,
            "enabled": True,
        }
        self.destroy()

