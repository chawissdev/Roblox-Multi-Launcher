"""Compact Follow User and Public Server Browser tab view."""

import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.ui.theme import make_btn, make_check, make_entry, make_section


class ServersView(tk.Frame):
    """Compact Follow User + Public Server Browser & Auto-Shuffle view."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self._build_ui()

    def _build_ui(self):
        # Section 1: Follow User
        f_sec = make_section(self, "FOLLOW USER")

        f_row = tk.Frame(f_sec, bg=THEME["card"])
        f_row.pack(fill="x")

        tk.Label(f_row, text="User:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        make_entry(f_row, self.app.follow_user_var, width=18).pack(side="left", padx=(4, 6), ipady=1)
        make_btn(f_row, "Check", self.app._check_follow_target, padx=8, pady=2, font_size=8).pack(side="left", padx=(0, 4))
        make_btn(
            f_row,
            "▶ Selected",
            lambda: self.app._launch_follow_user(use_checked=False),
            bg=THEME["blue"],
            bold=True,
            padx=8,
            pady=2,
            font_size=8,
        ).pack(side="left", padx=(0, 4))
        make_btn(
            f_row,
            "▶ Checked",
            lambda: self.app._launch_follow_user(use_checked=True),
            bg=THEME["green_dark"],
            bold=True,
            padx=8,
            pady=2,
            font_size=8,
        ).pack(side="left")

        tk.Label(
            f_sec,
            textvariable=self.app.follow_info_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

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
        tk.Label(hdr, text="PUBLIC SERVERS & SHUFFLE", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8, "bold")).pack(side="left")
        tk.Label(hdr, textvariable=self.app.server_count_var, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)).pack(side="right")

        s_row = tk.Frame(srv_card, bg=THEME["card"])
        s_row.pack(fill="x", pady=(0, 5))
        tk.Label(s_row, text="Place:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        make_entry(s_row, self.app.server_place_var, width=14).pack(side="left", padx=(4, 4), ipady=1)
        make_btn(s_row, "From Acc", self.app._fill_place_from_highlighted, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 5))

        sort_cb = ttk.Combobox(
            s_row,
            textvariable=self.app.server_sort_var,
            values=["Smallest First", "Largest First"],
            state="readonly",
            width=13,
            style="Minimal.TCombobox",
        )
        sort_cb.pack(side="left", padx=(0, 5))

        self.fetch_srv_btn = make_btn(
            s_row, "↻ Fetch", self.app._fetch_public_servers, bg=THEME["blue"], bold=True, padx=9, pady=2, font_size=8
        )
        self.fetch_srv_btn.pack(side="left")

        # Server Treeview
        st_frame = tk.Frame(srv_card, bg=THEME["card"], highlightthickness=1, highlightbackground=THEME["border"])
        st_frame.pack(fill="both", expand=True, pady=(0, 5))

        s_cols = ("job_id", "players", "ping", "fps")
        self.server_tree = ttk.Treeview(st_frame, columns=s_cols, show="headings", selectmode="browse", style="Minimal.Treeview")
        self.server_tree.heading("job_id", text="Server Job ID")
        self.server_tree.heading("players", text="Players")
        self.server_tree.heading("ping", text="Ping")
        self.server_tree.heading("fps", text="FPS")

        self.server_tree.column("job_id", width=260, anchor="w")
        self.server_tree.column("players", width=75, anchor="center")
        self.server_tree.column("ping", width=65, anchor="center")
        self.server_tree.column("fps", width=65, anchor="center")

        s_scroll = ttk.Scrollbar(st_frame, orient="vertical", command=self.server_tree.yview, style="Minimal.Vertical.TScrollbar")
        self.server_tree.configure(yscrollcommand=s_scroll.set)
        self.server_tree.pack(side="left", fill="both", expand=True)
        s_scroll.pack(side="right", fill="y")

        self.server_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground="#ffffff",
        )
        self.server_menu.add_command(label="Copy Job ID", command=self.app._copy_selected_server_job)
        self.server_menu.add_command(label="Apply Job ID to Selected Accounts", command=self.app._apply_server_job_to_selected)
        self.server_menu.add_command(label="▶ Launch Selected Accounts Here", command=self.app._launch_selected_to_server)
        self.server_tree.bind("<Button-3>", self.app._on_server_tree_right_click)

        # Compact actions + shuffle toggles
        act_row = tk.Frame(srv_card, bg=THEME["card"])
        act_row.pack(fill="x", pady=(0, 3))
        make_btn(act_row, "⚡ Join Smallest", self.app._join_smallest_server, bg=THEME["teal"], bold=True, padx=8, pady=2, font_size=8).pack(
            side="left", padx=(0, 4)
        )
        make_btn(act_row, "📌 Apply Job", self.app._apply_server_job_to_selected, padx=8, pady=2, font_size=8).pack(
            side="left", padx=(0, 4)
        )
        make_btn(act_row, "▶ Launch Here", self.app._launch_selected_to_server, bg=THEME["green_dark"], bold=True, padx=8, pady=2, font_size=8).pack(
            side="left"
        )

        shuf_row = tk.Frame(srv_card, bg=THEME["card"])
        shuf_row.pack(fill="x")
        make_check(
            shuf_row, "Auto-Shuffle Public Server (blank Job ID)", self.app.shuffle_server_var, cmd=self.app._on_setting_changed, font_size=8
        ).pack(side="left", padx=(0, 12))
        make_check(
            shuf_row, "Prefer Smallest", self.app.prefer_smallest_var, cmd=self.app._on_setting_changed, font_size=8
        ).pack(side="left")
