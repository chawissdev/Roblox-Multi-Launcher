"""Compact Follow User and Public Server Browser tab view."""

import tkinter as tk
from tkinter import ttk

from app.config import FONTS, THEME
from app.ui.keys import bind_right_click
from app.ui.theme import attach_tooltip, make_btn, make_check, make_entry, make_section


class ServersView(tk.Frame):
    """Compact Follow User + Public Server Browser & Auto-Shuffle view."""

    DEFAULT_EMPTY_HINT = "Enter a Place ID (or click 'From Acc') and click ↻ Fetch"

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self._build_ui()

    def _selected_accounts_suffix(self) -> str:
        sel = self.app.accounts_view.get_selected_indices()
        if not sel:
            return "(none highlighted — select in Accounts tab)"
        hide = self.app.hide_user_var.get()
        names = [
            (f"Account #{i + 1}" if hide else str(self.app.accounts[i].get("username") or "Unknown"))
            for i in sel
            if 0 <= i < len(self.app.accounts)
        ]
        if len(names) <= 3:
            preview = ", ".join(names)
        else:
            preview = ", ".join(names[:3]) + f", +{len(names) - 3} more"
        return f"({len(names)} highlighted: {preview})"

    def _on_place_return(self, _event=None):
        if str(self.fetch_srv_btn.cget("state")) == "disabled":
            return "break"
        self.app._fetch_public_servers()
        return "break"

    def _build_ui(self):
        self._build_follow_section()
        self._build_servers_section()

    def _build_follow_section(self):
        # Section 1: Follow User
        f_sec = make_section(self, "FOLLOW USER")

        f_row = tk.Frame(f_sec, bg=THEME["card"])
        f_row.pack(fill="x")

        tk.Label(f_row, text="User:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        follow_ent = make_entry(f_row, self.app.follow_user_var, width=20)
        follow_ent.pack(side="left", padx=(4, 6), ipady=1)
        follow_ent.bind("<Return>", lambda _e: self.app._check_follow_target())

        check_btn = make_btn(f_row, "Check", self.app._check_follow_target, padx=8, pady=2, font_size=8)
        check_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(check_btn, "Check whether this Roblox user is online or in-game (Enter)")

        sel_btn = make_btn(
            f_row,
            "▶ Selected",
            lambda: self.app._launch_follow_user(use_checked=False),
            bg=THEME["blue"],
            bold=True,
            padx=8,
            pady=2,
            font_size=8,
        )
        sel_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(
            sel_btn,
            lambda: f"Join this user's server with highlighted account(s)\n{self._selected_accounts_suffix()}",
        )

        chk_btn = make_btn(
            f_row,
            "▶ Checked",
            lambda: self.app._launch_follow_user(use_checked=True),
            bg=THEME["green_dark"],
            bold=True,
            padx=8,
            pady=2,
            font_size=8,
        )
        chk_btn.pack(side="left")
        attach_tooltip(
            chk_btn,
            lambda: (
                "Join this user's server with all checked (☑) accounts "
                f"({sum(1 for a in self.app.accounts if a.get('enabled', True))} checked)"
            ),
        )

        tk.Label(
            f_sec,
            textvariable=self.app.follow_info_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

    def _build_servers_section(self):
        # Section 2: Public Server Browser (expands to fill remaining space)
        srv_card = tk.Frame(
            self,
            bg=THEME["card"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
            padx=10,
            pady=8,
        )
        srv_card.pack(fill="both", expand=True)

        hdr = tk.Frame(srv_card, bg=THEME["card"])
        hdr.pack(fill="x", pady=(0, 5))
        tk.Label(hdr, text="PUBLIC SERVERS & SHUFFLE", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm_bold"]).pack(side="left")
        tk.Label(hdr, textvariable=self.app.server_count_var, bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]).pack(side="right")
        self._build_server_search_row(srv_card)
        self._build_server_footer(srv_card)
        self._build_server_tree(srv_card)

    def _build_server_search_row(self, srv_card):
        """Place ID, From Acc, sort order and Fetch."""
        s_row = tk.Frame(srv_card, bg=THEME["card"])
        s_row.pack(fill="x", pady=(0, 5))
        tk.Label(s_row, text="Place:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        place_ent = make_entry(s_row, self.app.server_place_var, width=18)
        place_ent.pack(side="left", padx=(4, 4), ipady=1)
        place_ent.bind("<Return>", self._on_place_return)

        from_acc_btn = make_btn(s_row, "From Acc", self.app._fill_place_from_highlighted, padx=7, pady=2, font_size=8)
        from_acc_btn.pack(side="left", padx=(0, 5))
        attach_tooltip(
            from_acc_btn,
            lambda: f"Fill Place ID from the highlighted account\n{self._selected_accounts_suffix()}",
        )

        sort_cb = ttk.Combobox(
            s_row,
            textvariable=self.app.server_sort_var,
            values=["Smallest First", "Largest First"],
            state="readonly",
            width=13,
            style="Minimal.TCombobox",
        )
        sort_cb.pack(side="left", padx=(0, 5))
        sort_cb.bind("<MouseWheel>", lambda _e: "break")

        self.fetch_srv_btn = make_btn(
            s_row, "↻ Fetch", self.app._fetch_public_servers, bg=THEME["blue"], bold=True, padx=9, pady=2, font_size=8
        )
        self.fetch_srv_btn.pack(side="left")
        attach_tooltip(self.fetch_srv_btn, "Fetch live public servers for this Place ID (Enter)")

    def _build_server_footer(self, srv_card):
        # Pack bottom footer controls BEFORE the expanding Treeview so buttons & toggles never clip off-screen
        shuf_row = tk.Frame(srv_card, bg=THEME["card"])
        shuf_row.pack(fill="x", side="bottom", pady=(3, 0))
        make_check(
            shuf_row, "Auto-Shuffle Public Server (blank Job ID)", self.app.shuffle_server_var, cmd=self.app._on_setting_changed, font_size=8
        ).pack(side="left", padx=(0, 12))
        make_check(
            shuf_row, "Prefer Smallest", self.app.prefer_smallest_var, cmd=self.app._on_setting_changed, font_size=8
        ).pack(side="left")

        act_row = tk.Frame(srv_card, bg=THEME["card"])
        act_row.pack(fill="x", side="bottom", pady=(5, 0))
        join_small_btn = make_btn(
            act_row, "⚡ Join Smallest", self.app._join_smallest_server, bg=THEME["teal"], bold=True, padx=8, pady=2, font_size=8
        )
        join_small_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(
            join_small_btn,
            lambda: f"Find the smallest non-full public server and launch highlighted accounts into it\n{self._selected_accounts_suffix()}",
        )

        apply_job_btn = make_btn(act_row, "Apply Job", self.app._apply_server_job_to_selected, padx=8, pady=2, font_size=8)
        apply_job_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(
            apply_job_btn,
            lambda: f"Save the selected server's Job ID onto highlighted accounts\n{self._selected_accounts_suffix()}",
        )

        launch_here_btn = make_btn(
            act_row, "▶ Launch Here", self.app._launch_selected_to_server, bg=THEME["green_dark"], bold=True, padx=8, pady=2, font_size=8
        )
        launch_here_btn.pack(side="left")
        attach_tooltip(
            launch_here_btn,
            lambda: f"Launch highlighted accounts directly into the selected server\n{self._selected_accounts_suffix()}",
        )

    def _build_server_tree(self, srv_card):
        # Server Treeview (fills remaining middle space cleanly)
        st_frame = tk.Frame(srv_card, bg=THEME["card"], highlightthickness=1, highlightbackground=THEME["border"])
        st_frame.pack(fill="both", expand=True)

        s_cols = ("job_id", "players", "ping", "fps")
        self.server_tree = ttk.Treeview(
            st_frame, columns=s_cols, show="headings", selectmode="browse", height=5, style="Minimal.Treeview"
        )
        self.server_tree.heading("job_id", text="Server Job ID", anchor="w")
        self.server_tree.heading("players", text="Players", anchor="center")
        self.server_tree.heading("ping", text="Ping", anchor="center")
        self.server_tree.heading("fps", text="FPS", anchor="center")

        self.server_tree.column("job_id", width=260, minwidth=140, anchor="w")
        self.server_tree.column("players", width=75, minwidth=55, stretch=False, anchor="center")
        self.server_tree.column("ping", width=65, minwidth=50, stretch=False, anchor="center")
        self.server_tree.column("fps", width=65, minwidth=50, stretch=False, anchor="center")

        s_scroll = ttk.Scrollbar(st_frame, orient="vertical", command=self.server_tree.yview, style="Minimal.Vertical.TScrollbar")
        self.server_tree.configure(yscrollcommand=s_scroll.set)
        s_scroll.pack(side="right", fill="y")
        self.server_tree.pack(side="left", fill="both", expand=True)

        self._empty_lbl = tk.Label(
            self.server_tree,
            text=self.DEFAULT_EMPTY_HINT,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
        )
        self.update_empty_hint()

        self.server_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground=THEME["white"],
        )
        self.server_menu.add_command(label="Copy Job ID", command=self.app._copy_selected_server_job)
        self.server_menu.add_command(label="Apply Job ID to Selected Accounts", command=self.app._apply_server_job_to_selected)
        self.server_menu.add_command(label="▶ Launch Selected Accounts Here", command=self.app._launch_selected_to_server)
        bind_right_click(self.server_tree, self.app._on_server_tree_right_click)

    def update_empty_hint(self, text: str | None = None):
        if text is not None:
            self._empty_lbl.configure(text=text)
        if self.server_tree.get_children():
            self._empty_lbl.place_forget()
        else:
            self._empty_lbl.place(relx=0.5, rely=0.58, anchor="center")
