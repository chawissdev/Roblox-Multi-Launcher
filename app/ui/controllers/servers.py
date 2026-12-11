"""Server browser, join-smallest-server and follow-user features."""

import re
import threading
from tkinter import messagebox

from app.core.roblox_api import RobloxAPI
from app.ui.dialogs.input_dialog import ask_string
from app.ui.theme import set_busy


class ServersMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    # -----------------------------
    # Public Server Browser & Follow User
    # -----------------------------
    def _extract_place_id_from_target(self, target: str) -> str:
        t = (target or "").strip()
        if not t:
            return ""
        try:
            parsed = RobloxAPI.parse_target(t)
            return str(parsed.get("place_id") or "")
        except Exception:
            m = re.search(r"(\d{5,})", t)
            return m.group(1) if m else ""

    def _fill_place_from_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("No Selection", "Select an account in the Accounts tab first.", parent=self)
            return
        acc = self.accounts[sel[0]]
        pid = self._extract_place_id_from_target(acc.get("target", ""))
        if not pid:
            messagebox.showwarning("No Place ID", "Selected account does not have a numeric Place ID / Game URL.", parent=self)
            return
        self.server_place_var.set(pid)

    def _open_highlighted_in_server_browser(self):
        self._fill_place_from_highlighted()
        self._switch_tab("servers")
        if self.server_place_var.get().strip().isdigit():
            self._fetch_public_servers()

    def _fetch_public_servers(self):
        if str(self.servers_view.fetch_srv_btn.cget("state")) == "disabled":
            return
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        if not place_id.isdigit():
            messagebox.showwarning("Invalid Place ID", "Enter a valid numeric Place ID (or click 'From Acc').", parent=self)
            return
        self.server_place_var.set(place_id)
        sort_order = "Desc" if self.server_sort_var.get() == "Largest First" else "Asc"
        set_busy(self.servers_view.fetch_srv_btn, True, "Fetching…")
        self.server_count_var.set("Fetching...")
        if not self.servers_view.server_tree.get_children():
            self.servers_view.update_empty_hint(text="Fetching public servers...")

        def worker():
            try:
                servers = RobloxAPI.get_public_servers(
                    place_id, cookie=self._get_any_cookie(), sort_order=sort_order, limit=100, max_pages=2
                )

                def finish():
                    self._server_list_cache = servers
                    tree = self.servers_view.server_tree
                    tree.delete(*tree.get_children())
                    for idx, s in enumerate(servers):
                        players_txt = f"{s['playing']}/{s['maxPlayers']}"
                        fps_txt = f"{s['fps']:.1f}" if s["fps"] else "—"
                        tree.insert("", "end", iid=str(idx), values=(s["id"], players_txt, f"{s['ping']}ms", fps_txt))
                    self.servers_view.update_empty_hint(
                        text="No public servers found for this place." if not servers else None
                    )
                    self.server_count_var.set(f"{len(servers)} servers")
                    set_busy(self.servers_view.fetch_srv_btn, False)
                    self._set_status(f"Loaded {len(servers)} public servers for PlaceId={place_id}.", log=True)

                self.after(0, finish)
            except Exception as e:
                def on_err():
                    self.server_count_var.set("Load failed")
                    set_busy(self.servers_view.fetch_srv_btn, False)
                    if not self.servers_view.server_tree.get_children():
                        self.servers_view.update_empty_hint(text="Failed to load servers. Check Place ID and retry ↻ Fetch.")
                    messagebox.showerror("Server List Error", str(e), parent=self)

                self.after(0, on_err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_server_tree_right_click(self, event):
        tree = self.servers_view.server_tree
        row = tree.identify_row(event.y)
        if row:
            tree.selection_set(row)
            self.servers_view.server_menu.tk_popup(event.x_root, event.y_root)

    def _get_selected_server(self):
        sel = self.servers_view.server_tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if 0 <= idx < len(self._server_list_cache):
            return self._server_list_cache[idx]
        return None

    def _copy_selected_server_job(self):
        srv = self._get_selected_server()
        if srv:
            self._copy_to_clipboard(srv["id"])

    def _server_and_accounts_or_warn(self):
        """(selected server, selected account indices), or None after telling the user what to select."""
        srv = self._get_selected_server()
        if not srv:
            messagebox.showinfo("Select Server", "Click a server in the Server Browser list first.", parent=self)
            return None
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=self)
            return None
        return srv, sel

    def _apply_server_job_to_selected(self):
        picked = self._server_and_accounts_or_warn()
        if picked is None:
            return
        srv, sel = picked
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        for idx in sel:
            acc = self.accounts[idx]
            if place_id.isdigit():
                acc["target"] = place_id
            acc["job_id"] = srv["id"]
        self._save_accounts()
        self._refresh_table()
        self._set_status(f"Assigned JobId {srv['id'][:12]}… to {len(sel)} account(s).", log=True)

    def _launch_selected_to_server(self):
        picked = self._server_and_accounts_or_warn()
        if picked is None:
            return
        srv, sel = picked
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        if not place_id.isdigit():
            messagebox.showwarning("Place ID Missing", "Enter a numeric Place ID first.", parent=self)
            return
        self._run_launch_thread(sel, override_target=place_id, override_job_id=srv["id"])

    def _resolve_live_indices(self, selected_accounts: list) -> list[int]:
        wanted = {id(acc) for acc in selected_accounts}
        return [i for i, acc in enumerate(self.accounts) if id(acc) in wanted]

    def _join_smallest_server(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showinfo("Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=self)
            return
        selected_accs = [self.accounts[i] for i in sel if 0 <= i < len(self.accounts)]
        place_id = self._extract_place_id_from_target(self.server_place_var.get())
        if not place_id.isdigit():
            place_id = self._extract_place_id_from_target(selected_accs[0].get("target", ""))
        if not place_id.isdigit():
            messagebox.showwarning("Place ID Missing", "Enter a numeric Place ID (or set one on the selected account).", parent=self)
            return

        self._set_status(f"Finding smallest server for PlaceId={place_id}...", log=True)

        def worker():
            try:
                job_id, srv = RobloxAPI.pick_server_job_id(
                    place_id, cookie=self._get_any_cookie(), exact_smallest=True
                )
                if not job_id:
                    self.after(0, lambda: messagebox.showwarning("No Servers", "No non-full public servers found.", parent=self))
                    return
                info = f"Smallest server found ({srv['playing']}/{srv['maxPlayers']}, ping {srv['ping']}ms)"
                self._append_log(f"{info}: {job_id}")

                def launch_resolved():
                    live_idx = self._resolve_live_indices(selected_accs)
                    if live_idx:
                        self._run_launch_thread(live_idx, override_target=place_id, override_job_id=job_id)

                self.after(0, launch_resolved)
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror("Join Smallest Error", err, parent=self))

        threading.Thread(target=worker, daemon=True).start()

    def _check_follow_target(self):
        uname = self.follow_user_var.get().strip()
        if not uname:
            messagebox.showwarning("Username Required", "Enter a Roblox username to check.", parent=self)
            return
        self.follow_info_var.set(f"Looking up '{uname}'...")

        def worker():
            try:
                user = RobloxAPI.get_user_id_by_username(uname, cookie=self._get_any_cookie())
                uid = user["id"]
                pres_map = RobloxAPI.get_presences([uid], cookie=self._get_any_cookie())
                p = pres_map.get(uid, {})
                loc = p.get("lastLocation") or ""
                label = p.get("label", "Offline")
                detail = f"{user['name']} (ID: {uid}) — {label}"
                if loc and p.get("type") == 2:
                    detail += f" ({loc})"
                self.after(0, lambda d=detail: self.follow_info_var.set(d))
                self._set_status(f"Follow check: {detail}", log=True)
            except Exception as e:
                self.after(0, lambda err=str(e): self.follow_info_var.set(f"Lookup error: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _quick_follow_dialog(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        uname = ask_string(self, "Follow User", "Enter Roblox username to follow:")
        self._bring_to_front()
        if uname and uname.strip():
            self.follow_user_var.set(uname.strip())
            self._launch_follow_user(use_checked=False)

    def _launch_follow_user(self, use_checked: bool = False):
        uname = self.follow_user_var.get().strip()
        if not uname:
            messagebox.showwarning("Username Required", "Enter a target Roblox username to follow.", parent=self)
            return
        if use_checked:
            indices = [i for i, a in enumerate(self.accounts) if a.get("enabled", True)]
        else:
            indices = self.accounts_view.get_selected_indices()
        if not indices:
            msg = "Check at least one account first." if use_checked else "Select one or more accounts in the Accounts tab first."
            messagebox.showwarning("No Accounts Selected", msg, parent=self)
            return

        selected_accs = [self.accounts[i] for i in indices if 0 <= i < len(self.accounts)]
        self.follow_info_var.set(f"Resolving '{uname}'...")

        def worker():
            try:
                user = RobloxAPI.get_user_id_by_username(uname, cookie=self._get_any_cookie())
                uid = user["id"]

                def launch_resolved():
                    live_idx = self._resolve_live_indices(selected_accs)
                    if not live_idx:
                        return
                    self.follow_info_var.set(f"Following {user['name']} (ID: {uid}) with {len(live_idx)} account(s)...")
                    self._run_launch_thread(live_idx, follow_user_id=uid)

                self.after(0, launch_resolved)
            except Exception as e:
                self.after(0, lambda err=str(e): messagebox.showerror("Follow User Error", err, parent=self))

        threading.Thread(target=worker, daemon=True).start()
