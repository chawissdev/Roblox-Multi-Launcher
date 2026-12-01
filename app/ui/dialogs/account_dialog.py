"""Add / Edit Account modal dialog with built-in Browser Login (CDP)."""

import threading
import tkinter as tk
from tkinter import messagebox

from app.config import THEME
from app.core.cdp_login import BrowserLoginHelper
from app.core.roblox_api import RobloxAPI
from app.system.win_utils import apply_dark_titlebar
from app.ui.clipboard import _attach_entry_context_menu


class AccountDialog(tk.Toplevel):
    def __init__(self, parent, title="Add Account", initial=None):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=THEME["card"])
        apply_dark_titlebar(self)
        self.resizable(False, False)
        self.result = None
        self.transient(parent)
        self.grab_set()

        is_edit = bool(initial)
        initial = initial or {}
        self._user_id = str(initial.get("user_id", ""))
        self._login_cancel = threading.Event()
        self._login_running = False
        self._manual_visible = False

        container = tk.Frame(self, bg=THEME["card"], padx=16, pady=14)
        container.pack(fill="both", expand=True)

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
            f"🌐 {'Re-login' if is_edit else 'Login'} with Roblox ({browser_name})"
            if browser_name
            else f"🌐 {'Re-login' if is_edit else 'Login'} with Roblox"
        )

        top_row = tk.Frame(login_box, bg=THEME["surface"])
        top_row.pack(fill="x")

        self.login_btn = tk.Button(
            top_row,
            text=btn_label,
            command=self._start_browser_login,
            bg=THEME["green"] if not is_edit else THEME["blue"],
            fg="#ffffff",
            activebackground=THEME["green_dark"],
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
        )
        self.login_btn.pack(side="left")

        self.cancel_login_btn = tk.Button(
            top_row,
            text="Cancel Login",
            command=self._cancel_browser_login,
            bg=THEME["red_dark"],
            fg="#ffffff",
            relief="flat",
            font=("Segoe UI", 8),
            padx=8,
            pady=6,
            state="disabled",
            cursor="hand2",
        )
        self.cancel_login_btn.pack(side="left", padx=(6, 0))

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
            fg="#4ade80" if (is_edit and initial.get("cookie")) else THEME["fg_dim"],
            font=("Segoe UI", 8),
            anchor="w",
            wraplength=460,
            justify="left",
        )
        self.login_status_lbl.pack(fill="x", pady=(6, 0))

        # --- Account Details Form ---
        form = tk.Frame(container, bg=THEME["card"])
        form.pack(fill="x")

        def make_field(label_text, var, row):
            tk.Label(form, text=label_text, bg=THEME["card"], fg=THEME["fg"], anchor="w", font=("Segoe UI", 9)).grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=5
            )
            e = tk.Entry(
                form,
                textvariable=var,
                width=46,
                bg=THEME["surface"],
                fg=THEME["fg"],
                insertbackground=THEME["fg"],
                relief="flat",
                highlightthickness=1,
                highlightbackground=THEME["border"],
                highlightcolor=THEME["blue"],
            )
            e.grid(row=row, column=1, sticky="ew", ipady=3, pady=5)
            _attach_entry_context_menu(e)
            return e

        self.user_var = tk.StringVar(value=initial.get("username", ""))
        make_field("Username (auto on login):", self.user_var, 0)

        self.alias_var = tk.StringVar(value=initial.get("alias", ""))
        make_field("Alias / Note:", self.alias_var, 1)

        self.target_var = tk.StringVar(value=initial.get("target", ""))
        make_field("Map (Place ID / Link):", self.target_var, 2)

        self.job_var = tk.StringVar(value=initial.get("job_id", ""))
        make_field("Job ID (optional):", self.job_var, 3)

        # --- Collapsible Manual Cookie Section ---
        self.manual_toggle_btn = tk.Button(
            container,
            text="▸ Advanced: Paste .ROBLOSECURITY cookie manually",
            command=self._toggle_manual_cookie,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            activebackground=THEME["card"],
            activeforeground=THEME["fg"],
            relief="flat",
            anchor="w",
            font=("Segoe UI", 8),
            cursor="hand2",
            pady=4,
        )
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
        self.toggle_cookie_btn = tk.Button(
            cookie_row,
            text="Show",
            command=self._toggle_cookie_visibility,
            bg=THEME["surface_alt"],
            fg=THEME["fg"],
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
        )
        self.toggle_cookie_btn.pack(side="left", padx=(6, 0))

        tk.Button(
            cookie_row,
            text="Verify",
            command=self._fetch_username,
            bg=THEME["surface_alt"],
            fg=THEME["fg"],
            relief="flat",
            padx=8,
            pady=2,
            cursor="hand2",
        ).pack(side="left", padx=(4, 0))

        # --- Bottom Action Buttons ---
        btn_frame = tk.Frame(container, bg=THEME["card"])
        btn_frame.pack(pady=(14, 0))

        tk.Button(
            btn_frame, text="Save Account", command=self._save,
            bg=THEME["blue"], fg="#ffffff", relief="flat", padx=20, pady=6, font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=6)
        tk.Button(
            btn_frame, text="Cancel", command=self._on_cancel,
            bg="#374151", fg=THEME["fg"], relief="flat", padx=14, pady=6, cursor="hand2"
        ).pack(side="left", padx=6)

        self.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.wait_window()

    def _toggle_manual_cookie(self):
        self._manual_visible = not self._manual_visible
        if self._manual_visible:
            self.manual_toggle_btn.config(text="▾ Advanced: Paste .ROBLOSECURITY cookie manually")
            self.manual_frame.pack(fill="x", after=self.manual_toggle_btn)
        else:
            self.manual_toggle_btn.config(text="▸ Advanced: Paste .ROBLOSECURITY cookie manually")
            self.manual_frame.pack_forget()

    def _start_browser_login(self):
        if self._login_running:
            return
        self._login_running = True
        self._login_cancel.clear()
        self.login_btn.config(state="disabled")
        self.cancel_login_btn.config(state="normal")
        self.login_status_lbl.config(fg="#fbbf24")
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
                    self.cancel_login_btn.config(state="disabled")
                    self.login_status_lbl.config(fg="#4ade80")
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
                        self.cancel_login_btn.config(state="disabled")
                        self.login_status_lbl.config(fg="#f87171" if "cancelled" not in err_msg.lower() else THEME["fg_dim"])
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

    def _on_cancel(self):
        self._login_cancel.set()
        self.destroy()

    def _toggle_cookie_visibility(self):
        self._show_cookie = not self._show_cookie
        self.cookie_entry.config(show="" if self._show_cookie else "*")
        self.toggle_cookie_btn.config(text="Hide" if self._show_cookie else "Show")

    def _fetch_username(self):
        cookie = self.cookie_var.get().strip()
        if not cookie:
            messagebox.showwarning("Missing Cookie", "Please paste the .ROBLOSECURITY cookie first.", parent=self)
            return
        try:
            info = RobloxAPI.get_authenticated_user(cookie)
            self.user_var.set(info.get("name", ""))
            self._user_id = str(info.get("id", ""))
            self.login_status_lbl.config(fg="#4ade80")
            self.login_status_var.set(f"✓ Verified as {info.get('name')} (ID: {info.get('id')})")
            messagebox.showinfo("Verified", f"Logged in as: {info.get('name')} (ID: {info.get('id')})", parent=self)
        except Exception as e:
            messagebox.showerror("Error", str(e), parent=self)

    def _save(self):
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
            try:
                info = RobloxAPI.get_authenticated_user(cookie)
                username = info.get("name", "Unknown")
                self._user_id = str(info.get("id", ""))
            except Exception:
                username = "Unknown"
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

