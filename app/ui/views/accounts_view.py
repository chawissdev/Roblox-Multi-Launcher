"""Compact Minimal & Ultra-Mini Accounts view with inline row actions and context menu."""

import tkinter as tk
from tkinter import font as tkfont, ttk

from app.config import FONT_FAMILY, FONTS, THEME, font_size, ui_font
from app.ui.keys import SHORTCUT_LABEL, bind_right_click, shortcut_sequence
from app.ui.scrolling import register_wheel_scroll, schedule_clamped_scrollregion
from app.ui.theme import ButtonWidget, attach_tooltip, format_short_target, make_btn
from app.ui.views.accounts_selection import AccountsSelectionMixin

# Each row is about 10 native windows and its first layout costs ~13 ms, so with many accounts
# laying out every row before the window appears took seconds. Build enough rows to fill a tall
# window right away, then the rest a few at a time in the background.
ROWS_FIRST_PASS = 20
ROWS_PER_PASS = 2  # ~25 ms per pass; 4 rows made the UI stall up to ~100 ms while filling
ROWS_PASS_DELAY_MS = 1


class AccountsView(AccountsSelectionMixin, tk.Frame):
    """Displays the compact account toolbar and minimal account rows."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self.selected_indices = set()
        self._last_clicked_idx = None
        self._mini_mode = False
        self._built_mini_mode = None
        self._last_canvas_w = 0
        self._row_refs = []
        self._more_rows_id = None  # pending background row build (after id)
        self._name_font = tkfont.Font(root=self, family=FONT_FAMILY, size=font_size(9), weight="bold")

        self._build_ui()

    def _build_ui(self):
        self._build_toolbar()
        self._build_list_card()
        self._build_row_menu()

    def _build_toolbar(self):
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
        attach_tooltip(self.add_btn, "Sign in via browser to add or refresh a Roblox account")

        map_btn = make_btn(self.toolbar, "+ Map", self.app._bulk_set_map, bg=THEME["teal"], bold=True, padx=9, pady=2)
        map_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(map_btn, "Set Map / Place ID / Private Server link for highlighted account(s)")

        close_all_btn = make_btn(self.toolbar, "✕ Close All", self.app._close_all_roblox, bg=THEME["red"], bold=True, padx=9, pady=2)
        close_all_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(close_all_btn, "Close all running Roblox client windows (does not delete accounts)")

        self.tools_btn = make_btn(self.toolbar, "⋯", self._show_more_menu, padx=7, pady=2)
        self.tools_btn.pack(side="left")
        attach_tooltip(self.tools_btn, "More account & window actions")
        self._build_more_menu()

        self.summary_var = tk.StringVar(value="0 accounts")
        tk.Label(
            self.toolbar,
            textvariable=self.summary_var,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=FONTS["sm"],
        ).pack(side="right")

    def _build_more_menu(self):
        """The toolbar's "⋯" menu."""
        self.more_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground=THEME["white"],
        )
        self.more_menu.add_command(label="➕ Add Account (Manual Cookie)...", command=self.app._add_account_manual)
        self.more_menu.add_command(label="✎ Edit Selected", command=self.app._edit_selected)
        self.more_menu.add_command(label="🗑 Remove Selected", command=self.app._remove_selected)
        self.more_menu.add_command(label="☑ Toggle Check on Selected", command=self.app._toggle_selected_check)
        self.more_menu.add_command(label="☑ Toggle Check All", command=self.app._toggle_all_checks)
        self.more_menu.add_separator()
        self.more_menu.add_command(label="⊡ Tiny 320×240 (F6)", command=self.app._arrange_tiny_windows)
        self.more_menu.add_command(label="⊞ Arrange Grid 800×600 (F7)", command=self.app._arrange_windows)
        self.more_menu.add_command(label="□ Restore All (F10)", command=self.app._restore_all)
        self.more_menu.add_separator()
        self.more_menu.add_checkbutton(
            label="Hide Usernames (Streamer Mode)",
            variable=self.app.hide_user_var,
            command=self.app._toggle_hide_usernames,
        )

    def _build_list_card(self):
        # Account List Container (bordered dark card with sticky column header + scrollable rows)
        list_card = tk.Frame(
            self,
            bg=THEME["card"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        list_card.pack(fill="both", expand=True)
        self._build_column_header(list_card)
        self._build_rows_area(list_card)

    def _build_column_header(self, list_card):
        # Sticky column header bar (hidden in Ultra-Mini mode)
        self.col_header_wrap = tk.Frame(list_card, bg=THEME["surface"])
        self.col_header_wrap.pack(fill="x")
        self.col_header = tk.Frame(self.col_header_wrap, bg=THEME["surface"], padx=8, pady=4)
        self.col_header.pack(side="left", fill="x", expand=True)
        # Spacer matching slim vertical scrollbar width so header columns line up with rows
        tk.Frame(self.col_header_wrap, bg=THEME["surface"], width=9).pack(side="right", fill="y")
        self._configure_columns(self.col_header, mini=False)

        hdr_chk = tk.Label(
            self.col_header,
            text="✓",
            bg=THEME["surface"],
            fg=THEME["fg_muted"],
            font=FONTS["xs_bold"],
            cursor="hand2",
            anchor="center",
        )
        hdr_chk.grid(row=0, column=0, sticky="ew")
        hdr_chk.bind("<Button-1>", lambda _e: self.app._toggle_all_checks())
        attach_tooltip(hdr_chk, "Toggle check on all accounts")

        tk.Label(self.col_header, text="", bg=THEME["surface"]).grid(row=0, column=1, sticky="ew")
        tk.Label(
            self.col_header, text="ACCOUNT", bg=THEME["surface"], fg=THEME["fg_muted"], font=FONTS["xs_bold"], anchor="w"
        ).grid(row=0, column=2, sticky="ew", padx=(0, 6))
        tk.Label(
            self.col_header, text="MAP", bg=THEME["surface"], fg=THEME["fg_muted"], font=FONTS["xs_bold"], anchor="w"
        ).grid(row=0, column=3, sticky="ew", padx=(0, 6))
        tk.Label(
            self.col_header, text="STATUS", bg=THEME["surface"], fg=THEME["fg_muted"], font=FONTS["xs_bold"], anchor="e"
        ).grid(row=0, column=4, sticky="ew", padx=(0, 6))
        tk.Frame(self.col_header, bg=THEME["surface"], width=32, height=1).grid(row=0, column=5, sticky="e")

        self.col_header_sep = tk.Frame(list_card, bg=THEME["border"], height=1)
        self.col_header_sep.pack(fill="x")

    def _build_rows_area(self, list_card):
        """Scrollable canvas that holds one row per account, plus its keyboard bindings."""
        body_wrap = tk.Frame(list_card, bg=THEME["card"])
        body_wrap.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(
            body_wrap,
            bg=THEME["card"],
            highlightthickness=0,
            borderwidth=0,
            width=1,
        )
        self.scrollbar = ttk.Scrollbar(
            body_wrap,
            orient="vertical",
            command=self.canvas.yview,
            style="Minimal.Vertical.TScrollbar",
        )
        self.rows_frame = tk.Frame(self.canvas, bg=THEME["card"])
        self._canvas_win = self.canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")

        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        # Pack scrollbar first so narrow Ultra-Mini widths never push it off-screen
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.rows_frame.bind("<Configure>", self._on_rows_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        register_wheel_scroll(self.canvas, self.rows_frame, scrollbar=self.scrollbar)
        self.canvas.bind(shortcut_sequence(), self._on_ctrl_key)
        self.canvas.bind("<Up>", lambda _e: self._move_selection(-1))
        self.canvas.bind("<Down>", lambda _e: self._move_selection(1))
        self.canvas.bind("<space>", self._on_space_key)

    def _build_row_menu(self):
        # Right-click context menu for account rows
        self.row_menu = tk.Menu(
            self,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["fg"],
            activebackground=THEME["blue"],
            activeforeground=THEME["white"],
        )
        self.row_menu.add_command(label="▶ Launch Selected", command=self.app._launch_highlighted)
        self.row_menu.add_command(label="✕ Close Selected", command=self.app._close_highlighted)
        self.row_menu.add_command(label="✎ Edit Selected", command=self.app._edit_selected)
        self.row_menu.add_command(label="🗑 Remove Selected", command=self.app._remove_selected)
        self.row_menu.add_command(label="☑ Toggle Check", command=self.app._toggle_selected_check)
        self.row_menu.add_command(label="🗺 + Map (Set Map)...", command=self.app._bulk_set_map)
        self.row_menu.add_separator()
        self.row_menu.add_command(label="🌐 Browse Servers for Map", command=self.app._open_highlighted_in_server_browser)
        self.row_menu.add_command(label="👤 Follow User with Selected...", command=self.app._quick_follow_dialog)
        self.row_menu.add_separator()
        self.row_menu.add_command(label="Copy Username", command=lambda: self.app._copy_tree_field("username"))
        self.row_menu.add_command(label="Copy Alias", command=lambda: self.app._copy_tree_field("alias"))
        self.row_menu.add_command(label="Copy Map / Server Link", command=lambda: self.app._copy_tree_field("target"))
        self.row_menu.add_command(label="Copy Presence", command=lambda: self.app._copy_tree_field("presence"))
        self.row_menu.add_command(label="Copy Client Status", command=lambda: self.app._copy_tree_field("status"))
        self.row_menu.add_command(label=f"Copy Full Row(s) ({SHORTCUT_LABEL}+C)", command=self.app._copy_selected_rows)

    @staticmethod
    def _configure_columns(frame, mini: bool):
        """Shared grid column sizing so header and every account row stay pixel-aligned."""
        if mini:
            frame.columnconfigure(0, minsize=24, weight=0)
            frame.columnconfigure(1, minsize=14, weight=0)
            frame.columnconfigure(2, minsize=100, weight=1)
            frame.columnconfigure(3, minsize=56, weight=0)
            frame.columnconfigure(4, minsize=30, weight=0)
        else:
            frame.columnconfigure(0, minsize=24, weight=0)
            frame.columnconfigure(1, minsize=16, weight=0)
            frame.columnconfigure(2, minsize=175, weight=5, uniform="acct_flex")
            frame.columnconfigure(3, minsize=136, weight=4, uniform="acct_flex")
            frame.columnconfigure(4, minsize=114, weight=0)
            frame.columnconfigure(5, minsize=32, weight=0)

    def _on_rows_configure(self, _event=None):
        schedule_clamped_scrollregion(self.canvas, self.rows_frame)

    def _on_canvas_configure(self, event):
        if event.width != self._last_canvas_w:
            self._last_canvas_w = event.width
            self.canvas.itemconfigure(self._canvas_win, width=event.width)
        schedule_clamped_scrollregion(self.canvas, self.rows_frame)

    def _show_more_menu(self):
        x = self.tools_btn.winfo_rootx()
        y = self.tools_btn.winfo_rooty() + self.tools_btn.winfo_height() + 2
        self.more_menu.tk_popup(x, y)

    def set_mini_mode(self, mini: bool):
        self._mini_mode = bool(mini)
        if self._mini_mode:
            self.toolbar.pack_forget()
            self.col_header_wrap.pack_forget()
            self.col_header_sep.pack_forget()
        else:
            if not self.toolbar.winfo_manager():
                self.toolbar.pack(fill="x", pady=(0, 6), before=self.col_header_wrap.master)
            if not self.col_header_wrap.winfo_manager():
                self.col_header_wrap.pack(fill="x", before=self.canvas.master)
                self.col_header_sep.pack(fill="x", before=self.canvas.master)
        self.refresh()

    @staticmethod
    def _cfg(ref: dict, widget, **opts):
        """configure() only if these options differ from what was last applied to this widget.

        Every configure on a shown widget makes Tk redo layout and redraw, so refreshing many
        unchanged rows (every presence refresh, every launch step) used to cost ~0.7 ms per row.
        All option writes to row widgets go through here, so the record stays accurate.
        """
        key = (str(widget), tuple(sorted(opts)))
        applied = ref["applied"]
        if applied.get(key) != opts:
            widget.configure(**opts)
            applied[key] = opts

    @staticmethod
    def _status_presentation(acc: dict, mini: bool):
        """Return (dot_color, status_text, status_color, is_running)."""
        st = str(acc.get("_status") or "Idle")
        ptype = acc.get("_presence_type", 0)
        is_running = bool(acc.get("_pids")) or st in ("Running ✓", "Launched ✓")

        if st.startswith("Error"):
            short_err = st if len(st) <= 17 else (st[:16].rstrip() + "…")
            return THEME["red_fg"], ("Error" if mini else short_err), THEME["red_fg"], False
        if st.startswith("Signed out"):
            return THEME["red_fg"], ("Out" if mini else st), THEME["red_fg"], False
        if st in ("Disconnected", "No Map Set"):
            return THEME["amber_fg"], ("Disc" if mini else st), THEME["amber_fg"], False
        if st.startswith(("Waiting:", "Retry in")):
            return THEME["amber_fg"], ("Wait" if mini else st), THEME["amber_fg"], False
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
        sel_count = len(self.get_selected_indices())
        summary = f"{checked_count} checked · {running_count} running"
        if sel_count >= 1:
            summary += f" · {sel_count} selected"
        self.summary_var.set(summary)

    def _fit_name_text(self, ref: dict, width: int | None = None):
        full = ref.get("full_name", "")
        lbl = ref["name_lbl"]
        try:
            avail = width if width is not None else lbl.winfo_width()
            if avail <= 12 or not full:
                shown = full
            elif self._name_font.measure(full) <= avail - 4:
                shown = full
            else:
                lo, hi = 1, len(full)
                best = "…"
                while lo <= hi:
                    mid = (lo + hi) // 2
                    cand = full[:mid].rstrip() + "…"
                    if self._name_font.measure(cand) <= avail - 4:
                        best = cand
                        lo = mid + 1
                    else:
                        hi = mid - 1
                shown = best
            if lbl.cget("text") != shown:
                lbl.configure(text=shown)
        except tk.TclError:
            pass

    def _apply_row_data(self, ref: dict, acc: dict, hide_user: bool):
        """Update an existing row's labels/buttons in-place with zero flicker."""
        idx = ref["idx"]
        selected = idx in self.selected_indices
        row_bg = THEME["surface_alt"] if selected else THEME["card"]
        dot_color, status_text, status_fg, is_running = self._status_presentation(acc, self._mini_mode)

        cfg = self._cfg
        cfg(ref, ref["row"], bg=row_bg)
        for w in ref["bg_widgets"]:
            cfg(ref, w, bg=row_bg)

        enabled = bool(acc.get("enabled", True))
        cfg(
            ref,
            ref["chk_lbl"],
            text="☑" if enabled else "☐",
            fg=THEME["sky"] if enabled else THEME["fg_muted"],
        )
        cfg(ref, ref["dot_lbl"], fg=dot_color)

        uname = acc.get("username", "Unknown")
        display_name = f"Account #{idx + 1}" if hide_user else uname
        ref["full_name"] = display_name

        alias_lbl = ref.get("alias_lbl")
        if alias_lbl is not None:
            alias = (acc.get("alias") or "").strip()
            if alias:
                short_alias = alias if len(alias) <= 11 else (alias[:10].rstrip() + "…")
                cfg(ref, alias_lbl, text=short_alias)
                if not alias_lbl.winfo_manager():
                    alias_lbl.pack(side="right", padx=(6, 0), before=ref["name_lbl"])
            elif alias_lbl.winfo_manager():
                alias_lbl.pack_forget()

        self._fit_name_text(ref)

        cfg(
            ref,
            ref["act_btn"],
            text="✕" if is_running else "▶",
            bg=THEME["red_dark"] if is_running else THEME["surface"],
            fg=THEME["white"] if is_running else THEME["fg_dim"],
            activebackground=THEME["red"] if is_running else THEME["green"],
        )

        cfg(
            ref,
            ref["st_lbl"],
            text=status_text,
            fg=status_fg,
            font=ui_font(8, "bold" if is_running else "normal"),
        )

        map_lbl = ref.get("map_lbl")
        if map_lbl is not None:
            short_map = format_short_target(acc.get("target", ""), acc.get("job_id", ""))
            cfg(
                ref,
                map_lbl,
                text=short_map,
                fg=THEME["fg_dim"] if short_map != "(Not Set)" else THEME["fg_muted"],
            )

    def refresh(self):
        """Update rows in place without flicker.

        Rows are positional (row i always shows accounts[i]), so adding or removing accounts only
        adds or removes rows at the end; the rest are updated in place. Everything is rebuilt only
        when switching Minimal <-> Ultra-Mini. On Windows every Tk widget is a native window, so
        creating, laying out and destroying them is the slow part (about 11 ms per row).
        """
        accounts = self.app.accounts
        self.selected_indices = {i for i in self.selected_indices if 0 <= i < len(accounts)}
        hide_user = self.app.hide_user_var.get()
        self._update_summary()

        if self._built_mini_mode != self._mini_mode or (accounts and not self._row_refs):
            # First build, Minimal <-> Ultra-Mini switch, or leaving the empty-list message
            for child in self.rows_frame.winfo_children():
                child.destroy()
            self._row_refs = []
            self._built_mini_mode = self._mini_mode

        while len(self._row_refs) > len(accounts):
            ref = self._row_refs.pop()
            for w in (ref["sep"], ref["row"]):
                if w is not None:
                    w.destroy()

        for ref, acc in zip(self._row_refs, accounts):
            self._apply_row_data(ref, acc, hide_user)

        if not accounts:
            if not self.rows_frame.winfo_children():
                tk.Label(
                    self.rows_frame,
                    text="No accounts yet. Click '+ Add' to add a Roblox account.",
                    bg=THEME["card"],
                    fg=THEME["fg_muted"],
                    font=FONTS["base"],
                    pady=28,
                ).pack(fill="x")
            return

        # Small growth (one new account) happens at once; a large list is filled in over the next
        # few hundred ms by _build_more_rows, so the UI stays responsive meanwhile.
        target = min(len(accounts), max(ROWS_FIRST_PASS, len(self._row_refs) + ROWS_PER_PASS))
        for idx in range(len(self._row_refs), target):
            self._build_row(idx, accounts[idx], hide_user)

        if len(self._row_refs) < len(accounts) and self._more_rows_id is None:
            self._more_rows_id = self.after(ROWS_PASS_DELAY_MS, self._build_more_rows)

    def _build_row(self, idx: int, acc: dict, hide_user: bool):
        """Create row `idx` (showing `acc`) with its cells, tooltips and bindings, and keep its ref."""
        sep = None
        if idx > 0:  # each row owns the separator above it, so rows can be removed from the end
            sep = tk.Frame(self.rows_frame, bg=THEME["border"], height=1)
            sep.pack(fill="x", padx=8)
        row = tk.Frame(self.rows_frame, bg=THEME["card"], padx=8, pady=5)
        row.pack(fill="x")
        self._configure_columns(row, mini=self._mini_mode)

        bg_widgets = []

        chk_lbl = tk.Label(
            row,
            text="☐",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["md"],
            cursor="hand2",
            anchor="center",
        )
        chk_lbl.grid(row=0, column=0, sticky="ew")
        chk_lbl.bind("<Button-1>", lambda _e, i=idx: self._toggle_row_check(i))
        bg_widgets.append(chk_lbl)

        dot_lbl = tk.Label(row, text="●", bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"], anchor="center")
        dot_lbl.grid(row=0, column=1, sticky="ew")
        bg_widgets.append(dot_lbl)

        name_box, name_lbl, alias_lbl = self._build_name_cell(row, idx, bg_widgets)
        map_lbl = self._build_map_cell(row, idx, bg_widgets)
        st_lbl = self._build_status_cell(row, idx, bg_widgets)
        act_btn = self._build_action_button(row, idx)

        bind_targets = [row, dot_lbl, name_box, name_lbl, st_lbl]
        if map_lbl is not None:
            bind_targets.append(map_lbl)
        if alias_lbl is not None:
            bind_targets.append(alias_lbl)

        for w in bind_targets:
            w.bind("<Button-1>", lambda e, i=idx: self._select_row(i, e))
            w.bind("<Double-1>", lambda _e, i=idx: self._toggle_row_check(i))
            bind_right_click(w, lambda e, i=idx: self._on_row_right_click(i, e))

        ref = {
            "idx": idx,
            "row": row,
            "sep": sep,
            "applied": {},
            "bg_widgets": bg_widgets,
            "chk_lbl": chk_lbl,
            "dot_lbl": dot_lbl,
            "name_lbl": name_lbl,
            "alias_lbl": alias_lbl,
            "act_btn": act_btn,
            "st_lbl": st_lbl,
            "map_lbl": map_lbl,
            "full_name": "",
            "last_name_w": 0,
        }

        def _on_name_cfg(e, r=ref):
            if e.width != r["last_name_w"]:
                r["last_name_w"] = e.width
                self._fit_name_text(r, width=e.width)

        name_lbl.bind("<Configure>", _on_name_cfg, add="+")
        self._apply_row_data(ref, acc, hide_user)
        self._row_refs.append(ref)

    def _build_name_cell(self, row, idx: int, bg_widgets: list):
        """Username (and alias badge outside Ultra-Mini) with their tooltip."""
        # Fixed-height cell frames with pack_propagate(False) prevent long text or bold/normal
        # font weight changes from shifting adjacent columns out of alignment.
        name_box = tk.Frame(row, bg=THEME["card"], width=1, height=22)
        name_box.pack_propagate(False)
        name_box.grid(row=0, column=2, sticky="ew", padx=(0, 6))
        bg_widgets.append(name_box)

        name_lbl = tk.Label(
            name_box,
            text="",
            bg=THEME["card"],
            fg=THEME["fg"],
            font=self._name_font,
            anchor="w",
            width=1,
        )
        name_lbl.pack(side="left", fill="x", expand=True)
        bg_widgets.append(name_lbl)

        alias_lbl = None
        if not self._mini_mode:
            alias_lbl = tk.Label(
                name_box,
                text="",
                bg=THEME["surface"],
                fg=THEME["fg_dim"],
                font=FONTS["xs"],
                padx=5,
                pady=1,
            )

        def _name_tip(i=idx):
            if not (0 <= i < len(self.app.accounts)):
                return ""
            a = self.app.accounts[i]
            u = f"Account #{i + 1}" if self.app.hide_user_var.get() else a.get("username", "Unknown")
            parts = [u]
            al = (a.get("alias") or "").strip()
            if al:
                parts.append(f"Alias: {al}")
            pids = a.get("_pids") or []
            if pids:
                parts.append(f"PID: {', '.join(str(p) for p in pids)}")
            return "\n".join(parts)

        attach_tooltip(name_lbl, _name_tip, delay_ms=700)
        if alias_lbl is not None:
            attach_tooltip(alias_lbl, _name_tip, delay_ms=700)
        return name_box, name_lbl, alias_lbl

    def _build_map_cell(self, row, idx: int, bg_widgets: list):
        """Map column (not shown in Ultra-Mini, which returns None)."""
        map_lbl = None
        if not self._mini_mode:
            map_lbl = tk.Label(
                row,
                text="(Not Set)",
                bg=THEME["card"],
                fg=THEME["fg_muted"],
                font=FONTS["sm"],
                anchor="w",
                width=1,
            )
            map_lbl.grid(row=0, column=3, sticky="ew", padx=(0, 6))
            bg_widgets.append(map_lbl)

            def _map_tip(i=idx):
                if not (0 <= i < len(self.app.accounts)):
                    return ""
                a = self.app.accounts[i]
                t = (a.get("target") or "").strip()
                jid = (a.get("job_id") or "").strip()
                if not t and not jid:
                    return "No map set (right-click or use '+ Map' to assign)"
                lines = [f"Map: {t or '(Not Set)'}"]
                if jid:
                    lines.append(f"Job ID: {jid}")
                return "\n".join(lines)

            attach_tooltip(map_lbl, _map_tip, delay_ms=700)
        return map_lbl

    def _build_status_cell(self, row, idx: int, bg_widgets: list):
        st_col = 3 if self._mini_mode else 4
        st_lbl = tk.Label(
            row,
            text="Idle",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
            anchor="e",
            width=1,
        )
        st_lbl.grid(row=0, column=st_col, sticky="ew", padx=(0, 6))
        bg_widgets.append(st_lbl)

        def _st_tip(i=idx):
            if not (0 <= i < len(self.app.accounts)):
                return ""
            a = self.app.accounts[i]
            st_full = str(a.get("_status") or "Idle")
            pres = str(a.get("_presence_text") or "").strip()
            if pres and pres != "—":
                return f"Client: {st_full}\nPresence: {pres}"
            return f"Client: {st_full}"

        attach_tooltip(st_lbl, _st_tip, delay_ms=700)
        return st_lbl

    def _build_action_button(self, row, idx: int):
        """Inline Launch / Close button."""
        act_col = 4 if self._mini_mode else 5
        act_btn = ButtonWidget(
            row,
            text="▶",
            command=lambda i=idx: self._inline_action(i),
            bg=THEME["surface"],
            fg=THEME["fg_dim"],
            activebackground=THEME["green"],
            activeforeground=THEME["white"],
            relief="flat",
            borderwidth=0,
            cursor="hand2",
            font=FONTS["sm_bold"],
            width=3,
            pady=1,
        )
        act_btn.grid(row=0, column=act_col, sticky="e")

        def _act_tip(i=idx):
            if not (0 <= i < len(self.app.accounts)):
                return ""
            a = self.app.accounts[i]
            running = bool(a.get("_pids")) or a.get("_status") in ("Running ✓", "Launched ✓")
            return "Close this Roblox client" if running else "Launch this account"

        attach_tooltip(act_btn, _act_tip, delay_ms=700)
        return act_btn


    def _build_more_rows(self):
        """One background pass: refresh builds up to ROWS_PER_PASS more rows and re-arms itself
        until every account has a row. Existing rows are untouched (their values are cached)."""
        if self._more_rows_id is not None:
            try:
                self.after_cancel(self._more_rows_id)
            except tk.TclError:
                pass
        self._more_rows_id = None
        self.refresh()

    def destroy(self):
        if self._more_rows_id is not None:
            try:
                self.after_cancel(self._more_rows_id)
            except tk.TclError:
                pass
            self._more_rows_id = None
        super().destroy()
