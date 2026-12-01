"""Compact Minimal & Ultra-Mini Accounts view with inline row actions and context menu."""

import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.ui.theme import format_short_target, make_btn


class AccountsView(tk.Frame):
    """Displays the compact account toolbar and minimal account rows."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self.selected_indices = set()
        self._last_clicked_idx = None
        self._mini_mode = False
        self._built_mini_mode = None
        self._row_refs = []

        self._build_ui()

    def _build_ui(self):
        # Slim context toolbar (hidden in Ultra-Mini mode)
        self.toolbar = tk.Frame(
            self,
            bg=THEME["card"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
            padx=8,
            pady=5,
        )
        self.toolbar.pack(fill="x", pady=(0, 6))

        self.add_btn = make_btn(self.toolbar, "+ Add", self.app._add_account, bg=THEME["blue"], bold=True, padx=9, pady=2)
        self.add_btn.pack(side="left", padx=(0, 4))
        make_btn(self.toolbar, "+MAP", self.app._bulk_set_map, padx=8, pady=2).pack(side="left", padx=(0, 4))
        make_btn(self.toolbar, "🗕 Min All", self.app._minimize_all, padx=8, pady=2).pack(side="left", padx=(0, 4))
        make_btn(self.toolbar, "🧹 Trim", self.app._trim_ram, padx=8, pady=2).pack(side="left", padx=(0, 4))
        make_btn(self.toolbar, "✕ All", self.app._close_all_roblox, bg=THEME["surface"], fg=THEME["red_fg"], padx=8, pady=2).pack(side="left", padx=(0, 4))

        self.tools_btn = make_btn(self.toolbar, "⋯", self._show_more_menu, padx=7, pady=2)
        self.tools_btn.pack(side="left")

        self.more_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground="#ffffff",
        )
        self.more_menu.add_command(label="➕ Add Account (Manual Cookie)...", command=self.app._add_account_manual)
        self.more_menu.add_command(label="✎ Edit Selected", command=self.app._edit_selected)
        self.more_menu.add_command(label="🗑 Remove Selected", command=self.app._remove_selected)
        self.more_menu.add_command(label="☑ Toggle Check on Selected", command=self.app._toggle_selected_check)
        self.more_menu.add_command(label="☑ Toggle Check All", command=self.app._toggle_all_checks)
        self.more_menu.add_separator()
        self.more_menu.add_command(label="⊡ Tiny 320×240 (F6)", command=self.app._arrange_tiny_windows)
        self.more_menu.add_command(label="⊞ Arrange Grid 800×600 (F7)", command=self.app._arrange_windows)
        self.more_menu.add_command(label="🗖 Restore All (F10)", command=self.app._restore_all)
        self.more_menu.add_separator()
        self.more_menu.add_checkbutton(
            label="Hide Usernames (Streamer Mode)",
            variable=self.app.hide_user_var,
            command=self.app._toggle_hide_usernames,
        )

        self.summary_var = tk.StringVar(value="0 accounts")
        tk.Label(
            self.toolbar,
            textvariable=self.summary_var,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8),
        ).pack(side="right")

        # Account List Container (bordered dark card with clean scrollable rows)
        list_card = tk.Frame(
            self,
            bg=THEME["card"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        list_card.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(
            list_card,
            bg=THEME["card"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.scrollbar = ttk.Scrollbar(
            list_card,
            orient="vertical",
            command=self.canvas.yview,
            style="Minimal.Vertical.TScrollbar",
        )
        self.rows_frame = tk.Frame(self.canvas, bg=THEME["card"])
        self._canvas_win = self.canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")

        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.rows_frame.bind("<Configure>", self._on_rows_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Control-KeyPress>", self._on_ctrl_key)

        # Right-click context menu for account rows
        self.row_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground="#ffffff",
        )
        self.row_menu.add_command(label="▶ Launch Selected", command=self.app._launch_highlighted)
        self.row_menu.add_command(label="✕ Close Selected", command=self.app._close_highlighted)
        self.row_menu.add_command(label="✎ Edit Selected", command=self.app._edit_selected)
        self.row_menu.add_command(label="🗑 Remove Selected", command=self.app._remove_selected)
        self.row_menu.add_command(label="☑ Toggle Check", command=self.app._toggle_selected_check)
        self.row_menu.add_command(label="🗺 +MAP (Set Map)...", command=self.app._bulk_set_map)
        self.row_menu.add_separator()
        self.row_menu.add_command(label="🌐 Browse Servers for Map", command=self.app._open_highlighted_in_server_browser)
        self.row_menu.add_command(label="👤 Follow User with Selected...", command=self.app._quick_follow_dialog)
        self.row_menu.add_separator()
        self.row_menu.add_command(label="Copy Username", command=lambda: self.app._copy_tree_field("username"))
        self.row_menu.add_command(label="Copy Alias", command=lambda: self.app._copy_tree_field("alias"))
        self.row_menu.add_command(label="Copy Map / Server Link", command=lambda: self.app._copy_tree_field("target"))
        self.row_menu.add_command(label="Copy Presence", command=lambda: self.app._copy_tree_field("presence"))
        self.row_menu.add_command(label="Copy Client Status", command=lambda: self.app._copy_tree_field("status"))
        self.row_menu.add_command(label="Copy Full Row(s) (Ctrl+C)", command=self.app._copy_selected_rows)

    def _on_rows_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._canvas_win, width=event.width)

    def _on_mousewheel(self, event):
        if self.rows_frame.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_ctrl_key(self, event):
        if event.keycode == 67:  # Ctrl+C
            self.app._copy_selected_rows()
            return "break"
        if event.keycode == 65:  # Ctrl+A
            self.selected_indices = set(range(len(self.app.accounts)))
            self.refresh()
            return "break"
        return None

    def _show_more_menu(self):
        x = self.tools_btn.winfo_rootx()
        y = self.tools_btn.winfo_rooty() + self.tools_btn.winfo_height() + 2
        self.more_menu.tk_popup(x, y)

    def set_mini_mode(self, mini: bool):
        self._mini_mode = bool(mini)
        if self._mini_mode:
            self.toolbar.pack_forget()
        else:
            if not self.toolbar.winfo_manager():
                self.toolbar.pack(fill="x", pady=(0, 6), before=self.canvas.master)
        self.refresh()

    def get_selected_indices(self) -> list:
        valid = sorted(i for i in self.selected_indices if 0 <= i < len(self.app.accounts))
        return valid

    def _select_row(self, idx: int, event=None):
        self.canvas.focus_set()
        ctrl = bool(event and (event.state & 0x4))
        shift = bool(event and (event.state & 0x1))
        if shift and self._last_clicked_idx is not None:
            lo, hi = sorted((self._last_clicked_idx, idx))
            self.selected_indices = set(range(lo, hi + 1))
        elif ctrl:
            if idx in self.selected_indices:
                self.selected_indices.remove(idx)
            else:
                self.selected_indices.add(idx)
            self._last_clicked_idx = idx
        else:
            self.selected_indices = {idx}
            self._last_clicked_idx = idx
        self._update_row_highlights()

    def _on_row_right_click(self, idx: int, event):
        if idx not in self.selected_indices:
            self.selected_indices = {idx}
            self._last_clicked_idx = idx
            self._update_row_highlights()
        self.row_menu.tk_popup(event.x_root, event.y_root)

    def _on_row_double_click(self, idx: int):
        if 0 <= idx < len(self.app.accounts):
            self.app.accounts[idx]["enabled"] = not self.app.accounts[idx].get("enabled", True)
            self.app._save_accounts()
            self.refresh()

    def _toggle_row_check(self, idx: int):
        if 0 <= idx < len(self.app.accounts):
            self.app.accounts[idx]["enabled"] = not self.app.accounts[idx].get("enabled", True)
            self.app._save_accounts()
            self.refresh()

    def _inline_action(self, idx: int):
        if not (0 <= idx < len(self.app.accounts)):
            return
        acc = self.app.accounts[idx]
        self.selected_indices = {idx}
        self._last_clicked_idx = idx
        is_running = bool(acc.get("_pids")) or acc.get("_status") in ("Running ✓", "Launched ✓")
        if is_running:
            self.app._close_highlighted()
        else:
            self.app._launch_highlighted()

    def _update_row_highlights(self):
        for ref in self._row_refs:
            idx = ref["idx"]
            selected = idx in self.selected_indices
            bg = THEME["surface_alt"] if selected else THEME["card"]
            ref["row"].configure(bg=bg)
            for w in ref["bg_widgets"]:
                try:
                    w.configure(bg=bg)
                except tk.TclError:
                    pass

    @staticmethod
    def _status_presentation(acc: dict, mini: bool):
        """Return (dot_color, status_text, status_color, is_running)."""
        st = str(acc.get("_status") or "Idle")
        ptype = acc.get("_presence_type", 0)
        is_running = bool(acc.get("_pids")) or st in ("Running ✓", "Launched ✓")

        if st.startswith("Error"):
            return THEME["red_fg"], ("Error" if mini else st[:22]), THEME["red_fg"], False
        if st in ("Disconnected", "No Map Set"):
            return THEME["amber_fg"], ("Disc" if mini else st), THEME["amber_fg"], False
        if st in ("Launching...", "Relaunching..."):
            return THEME["amber_fg"], ("Wait" if mini else st), THEME["amber_fg"], True

        if is_running:
            if ptype == 2:
                return THEME["green_fg"], ("Run" if mini else "In-Game"), THEME["green_fg"], True
            return THEME["green_fg"], ("Run" if mini else "Running"), THEME["green_fg"], True

        if ptype == 2:
            return THEME["green_fg"], ("Game" if mini else "In-Game · Idle"), THEME["green_fg"], False
        if ptype == 1:
            return THEME["sky"], ("Online" if mini else "Online · Idle"), THEME["sky"], False
        if ptype == 3:
            return THEME["purple_fg"], ("Studio" if mini else "Studio · Idle"), THEME["purple_fg"], False
        return THEME["fg_muted"], "Idle", THEME["fg_muted"], False

    def _update_summary(self):
        accounts = self.app.accounts
        checked_count = sum(1 for a in accounts if a.get("enabled", True))
        running_count = sum(
            1 for a in accounts if bool(a.get("_pids")) or a.get("_status") in ("Running ✓", "Launched ✓")
        )
        self.summary_var.set(f"{checked_count} checked · {running_count} running")

    def _apply_row_data(self, ref: dict, acc: dict, hide_user: bool):
        """Update an existing row's labels/buttons in-place with zero flicker."""
        idx = ref["idx"]
        selected = idx in self.selected_indices
        row_bg = THEME["surface_alt"] if selected else THEME["card"]
        dot_color, status_text, status_fg, is_running = self._status_presentation(acc, self._mini_mode)

        ref["row"].configure(bg=row_bg)
        for w in ref["bg_widgets"]:
            w.configure(bg=row_bg)

        enabled = bool(acc.get("enabled", True))
        ref["chk_lbl"].configure(
            text="☑" if enabled else "☐",
            fg=THEME["sky"] if enabled else THEME["fg_muted"],
        )
        ref["dot_lbl"].configure(fg=dot_color)

        uname = acc.get("username", "Unknown")
        display_name = f"Account #{idx + 1}" if hide_user else uname
        ref["name_lbl"].configure(text=display_name)

        alias_lbl = ref.get("alias_lbl")
        if alias_lbl is not None:
            alias = (acc.get("alias") or "").strip()
            if alias:
                alias_lbl.configure(text=alias[:12])
                if not alias_lbl.winfo_manager():
                    alias_lbl.pack(side="left", padx=(6, 0))
            elif alias_lbl.winfo_manager():
                alias_lbl.pack_forget()

        ref["act_btn"].configure(
            text="✕" if is_running else "▶",
            bg=THEME["red_dark"] if is_running else THEME["surface"],
            fg="#ffffff" if is_running else THEME["fg_dim"],
            activebackground=THEME["red"] if is_running else THEME["green"],
        )

        ref["st_lbl"].configure(
            text=status_text,
            fg=status_fg,
            font=("Segoe UI", 8, "bold" if is_running else "normal"),
        )

        map_lbl = ref.get("map_lbl")
        if map_lbl is not None:
            short_map = format_short_target(acc.get("target", ""), acc.get("job_id", ""))
            map_lbl.configure(
                text=short_map,
                fg=THEME["fg_dim"] if short_map != "(Not Set)" else THEME["fg_muted"],
            )

    def refresh(self):
        """Update rows in-place to eliminate flicker; only rebuild when count or mode changes."""
        accounts = self.app.accounts
        self.selected_indices = {i for i in self.selected_indices if 0 <= i < len(accounts)}
        hide_user = self.app.hide_user_var.get()
        self._update_summary()

        # Fast flicker-free in-place update path
        if accounts and len(accounts) == len(self._row_refs) and self._built_mini_mode == self._mini_mode:
            for ref, acc in zip(self._row_refs, accounts):
                self._apply_row_data(ref, acc, hide_user)
            return

        # Full rebuild only when account count changes or switching Minimal <-> Ultra-Mini
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self._row_refs = []
        self._built_mini_mode = self._mini_mode

        if not accounts:
            tk.Label(
                self.rows_frame,
                text="No accounts yet. Click '+ Add' to add a Roblox account.",
                bg=THEME["card"],
                fg=THEME["fg_muted"],
                font=("Segoe UI", 9),
                pady=28,
            ).pack(fill="x")
            return

        for idx, acc in enumerate(accounts):
            row = tk.Frame(self.rows_frame, bg=THEME["card"], padx=8, pady=5)
            row.pack(fill="x")

            bg_widgets = []

            chk_lbl = tk.Label(
                row,
                text="☐",
                bg=THEME["card"],
                fg=THEME["fg_muted"],
                font=("Segoe UI", 10),
                cursor="hand2",
                width=2,
            )
            chk_lbl.pack(side="left", padx=(0, 4))
            chk_lbl.bind("<Button-1>", lambda _e, i=idx: self._toggle_row_check(i))
            bg_widgets.append(chk_lbl)

            dot_lbl = tk.Label(row, text="●", bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8))
            dot_lbl.pack(side="left", padx=(0, 6))
            bg_widgets.append(dot_lbl)

            name_box = tk.Frame(row, bg=THEME["card"])
            name_box.pack(side="left", fill="x", expand=self._mini_mode)
            bg_widgets.append(name_box)

            name_lbl = tk.Label(
                name_box,
                text="",
                bg=THEME["card"],
                fg=THEME["fg"],
                font=("Segoe UI", 9, "bold"),
                anchor="w",
            )
            name_lbl.pack(side="left")
            bg_widgets.append(name_lbl)

            alias_lbl = None
            if not self._mini_mode:
                alias_lbl = tk.Label(
                    name_box,
                    text="",
                    bg=THEME["surface"],
                    fg=THEME["fg_dim"],
                    font=("Segoe UI", 7),
                    padx=5,
                    pady=1,
                )

            act_btn = tk.Button(
                row,
                text="▶",
                command=lambda i=idx: self._inline_action(i),
                bg=THEME["surface"],
                fg=THEME["fg_dim"],
                activebackground=THEME["green"],
                activeforeground="#ffffff",
                relief="flat",
                borderwidth=0,
                cursor="hand2",
                font=("Segoe UI", 8, "bold"),
                width=3,
                pady=1,
            )
            act_btn.pack(side="right", padx=(6, 0))

            st_lbl = tk.Label(
                row,
                text="Idle",
                bg=THEME["card"],
                fg=THEME["fg_muted"],
                font=("Segoe UI", 8),
                anchor="e",
                width=7 if self._mini_mode else 13,
            )
            st_lbl.pack(side="right", padx=(6, 0))
            bg_widgets.append(st_lbl)

            map_lbl = None
            if not self._mini_mode:
                map_lbl = tk.Label(
                    row,
                    text="(Not Set)",
                    bg=THEME["card"],
                    fg=THEME["fg_muted"],
                    font=("Segoe UI", 8),
                    anchor="w",
                    width=22,
                )
                map_lbl.pack(side="right", padx=(8, 6))
                bg_widgets.append(map_lbl)

            bind_targets = [row, dot_lbl, name_box, name_lbl, st_lbl]
            if map_lbl is not None:
                bind_targets.append(map_lbl)
            if alias_lbl is not None:
                bind_targets.append(alias_lbl)

            for w in bind_targets:
                w.bind("<Button-1>", lambda e, i=idx: self._select_row(i, e))
                w.bind("<Double-1>", lambda _e, i=idx: self._on_row_double_click(i))
                w.bind("<Button-3>", lambda e, i=idx: self._on_row_right_click(i, e))
                w.bind("<MouseWheel>", self._on_mousewheel)

            if idx < len(accounts) - 1:
                tk.Frame(self.rows_frame, bg=THEME["border"], height=1).pack(fill="x", padx=8)

            ref = {
                "idx": idx,
                "row": row,
                "bg_widgets": bg_widgets,
                "chk_lbl": chk_lbl,
                "dot_lbl": dot_lbl,
                "name_lbl": name_lbl,
                "alias_lbl": alias_lbl,
                "act_btn": act_btn,
                "st_lbl": st_lbl,
                "map_lbl": map_lbl,
            }
            self._apply_row_data(ref, acc, hide_user)
            self._row_refs.append(ref)
