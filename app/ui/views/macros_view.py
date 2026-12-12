"""Minimal Dark Macros tab view: Record & Replay, Step Editor, Delivery Mode, Hotkeys & Schedule."""

import tkinter as tk
from tkinter import ttk

from app.config import FONTS, THEME
from app.platform import feature_unavailable
from app.ui.scrolling import guard_combo_wheel, make_scroll_area
from app.ui.theme import attach_tooltip, make_btn, make_check, make_entry, make_section, set_btn_colors

DELIVERY_LABELS = {
    "foreground": "Foreground (Recommended)",
    "background": "Background (Experimental)",
}
DELIVERY_FROM_LABEL = {v: k for k, v in DELIVERY_LABELS.items()}

SCOPE_LABELS = {
    "all": "All Roblox Windows",
    "checked": "Checked Accounts",
    "accounts": "Selected Accounts",
    "active_roblox": "Active Roblox",
}
SCOPE_FROM_LABEL = {v: k for k, v in SCOPE_LABELS.items()}

COORD_LABELS = {
    "relative": "Relative %",
    "pixel": "Pixel",
}
COORD_FROM_LABEL = {v: k for k, v in COORD_LABELS.items()}

LOOP_LABELS = {
    "once": "Once",
    "count": "Count",
    "infinite": "Infinite",
}
LOOP_FROM_LABEL = {v: k for k, v in LOOP_LABELS.items()}

SCHED_LABELS = {
    "interval": "Interval (sec)",
    "daily": "Daily (HH:MM)",
}
SCHED_FROM_LABEL = {v: k for k, v in SCHED_LABELS.items()}


class MacrosView(tk.Frame):
    """Scrollable Macros tab with profile selector, execution settings, and Step Editor."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=THEME["bg"])
        self.app = app
        self._build_ui()

    def _build_ui(self):
        canvas, body = make_scroll_area(self, THEME["bg"])
        self._scroll_canvas = canvas
        self._scroll_body = body
        self._build_profiles_section(body)
        self._build_execution_section(body)
        self._build_step_editor(body)

    def _guard_combo_wheel(self, cb: ttk.Combobox):
        """Prevent wheel-scrolling over a combobox from mutating macro settings (M1)."""
        guard_combo_wheel(cb, self._scroll_canvas, self._scroll_body)

    def _build_profiles_section(self, body):
        """Section 1: macro selector, run/record buttons and the status line."""
        # Section 1: Macro selector & main controls
        top_sec = make_section(body, "MACRO PROFILES & CONTROLS")
        top_sec.pack_configure(pady=(0, 5))
        self._build_macro_selector_row(top_sec)
        self._build_macro_action_row(top_sec)

        self.macro_status_lbl = tk.Label(
            top_sec,
            textvariable=self.app.macro_status_var,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=FONTS["sm"],
            anchor="w",
            width=1,
        )
        self.macro_status_lbl.pack(fill="x")
        attach_tooltip(self.macro_status_lbl, lambda: self.app.macro_status_var.get())

    def _build_macro_selector_row(self, top_sec):
        """Macro picker plus New / Duplicate / Rename / Delete / Import / Export."""
        sel_row = tk.Frame(top_sec, bg=THEME["card"])
        sel_row.pack(fill="x", pady=(0, 5))

        tk.Label(sel_row, text="Macro:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.macro_cb = ttk.Combobox(
            sel_row,
            textvariable=self.app.macro_select_var,
            values=[],
            state="readonly",
            width=20,
            style="Minimal.TCombobox",
        )
        self.macro_cb.pack(side="left", padx=(4, 6), fill="x", expand=True)
        self.macro_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_selected())
        self._guard_combo_wheel(self.macro_cb)

        new_btn = make_btn(sel_row, "+ New", self.app._macro_new, bg=THEME["blue"], bold=True, padx=7, pady=2, font_size=8)
        new_btn.pack(side="left", padx=(0, 3))
        attach_tooltip(new_btn, "Create a new empty macro")

        self.dup_btn = make_btn(sel_row, "⧉", self.app._macro_duplicate, padx=6, pady=2, font_size=8)
        self.dup_btn.pack(side="left", padx=(0, 3))
        attach_tooltip(self.dup_btn, "Duplicate selected macro")

        self.rename_btn = make_btn(sel_row, "Rename", self.app._macro_rename, padx=6, pady=2, font_size=8)
        self.rename_btn.pack(side="left", padx=(0, 3))
        attach_tooltip(self.rename_btn, "Rename selected macro")

        self.del_btn = make_btn(sel_row, "✕", self.app._macro_delete, bg=THEME["red_dark"], padx=6, pady=2, font_size=8)
        self.del_btn.pack(side="left", padx=(0, 5))
        attach_tooltip(self.del_btn, "Delete selected macro")

        imp_btn = make_btn(sel_row, "Import", self.app._macro_import, padx=6, pady=2, font_size=8)
        imp_btn.pack(side="left", padx=(0, 3))
        attach_tooltip(imp_btn, "Import macro from a JSON file")

        self.export_btn = make_btn(sel_row, "Export", self.app._macro_export, padx=6, pady=2, font_size=8)
        self.export_btn.pack(side="left")
        attach_tooltip(self.export_btn, "Export selected macro to a JSON file")

    def _build_macro_action_row(self, top_sec):
        """Run / Stop / Record / Stop All / Test Input."""
        act_row = tk.Frame(top_sec, bg=THEME["card"])
        act_row.pack(fill="x", pady=(0, 3))

        self.run_btn = make_btn(
            act_row, "▶ Run", self.app._macro_run_selected, bg=THEME["green"], bold=True, padx=10, pady=2, font_size=8
        )
        self.run_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.run_btn, "Play / Stop selected macro (Ctrl+Shift+P)")

        self.stop_btn = make_btn(
            act_row, "■ Stop", self.app._macro_stop_selected, bg=THEME["surface"], fg=THEME["fg_muted"], bold=True, padx=9, pady=2, font_size=8
        )
        self.stop_btn.pack(side="left", padx=(0, 4))
        # Fire on ButtonPress-1 so Stop never drops a click if Roblox/focus changes mid-click
        self.stop_btn.bind("<ButtonPress-1>", lambda _e: (self.app._macro_stop_selected(), "break")[1])
        attach_tooltip(self.stop_btn, "Stop selected macro (Ctrl+Shift+P)")

        self.rec_btn = make_btn(
            act_row, "● Record (F11)", self.app._toggle_macro_record, bg=THEME["purple"], bold=True, padx=9, pady=2, font_size=8
        )
        self.rec_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.rec_btn, "Record live keystrokes & clicks inside a Roblox window")

        self.stop_all_btn = make_btn(
            act_row, "■ Stop All", self.app._macro_emergency_stop, bg=THEME["surface"], fg=THEME["fg_muted"], bold=True, padx=9, pady=2, font_size=8
        )
        self.stop_all_btn.pack(side="left", padx=(0, 4))
        self.stop_all_btn.bind("<ButtonPress-1>", lambda _e: (self.app._macro_emergency_stop(), "break")[1])
        attach_tooltip(self.stop_all_btn, "Stop all running macros and release held keys (Ctrl+Shift+P)")

        self.test_btn = make_btn(
            act_row, "⚡ Test Input", self.app._macro_test_input, bg=THEME["teal"], bold=True, padx=8, pady=2, font_size=8
        )
        self.test_btn.pack(side="right")
        attach_tooltip(
            self.test_btn,
            "Run the selected step once (or a safe 2x Esc probe) on the target Roblox window using the current mode.",
        )

    def _build_execution_section(self, body):
        """Section 2: delivery mode, target, loop, hotkey and schedule."""
        # Section 2: Delivery Mode, Target, Loop, Hotkey & Schedule
        cfg_sec = make_section(body, "EXECUTION, HOTKEY & SCHEDULE")
        cfg_sec.pack_configure(pady=(0, 5))
        r1 = self._build_mode_row(cfg_sec)
        self._build_coords_and_note(cfg_sec, r1)
        self._build_target_accounts_row(cfg_sec)
        self._build_loop_row(cfg_sec)
        self._build_hotkey_schedule_row(cfg_sec)
        self._build_recorder_options_row(cfg_sec)

    def _build_mode_row(self, cfg_sec):
        """Row 1: delivery mode and target (the Coords box is placed by `_place_coord_box`)."""
        r1 = tk.Frame(cfg_sec, bg=THEME["card"])
        r1.pack(fill="x", pady=(0, 3))

        tk.Label(r1, text="Mode:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        no_background = feature_unavailable(self.app.win_utils, "background_input")  # "" on Windows
        mode_cb = ttk.Combobox(
            r1,
            textvariable=self.app.macro_mode_var,
            values=[DELIVERY_LABELS["foreground"]] if no_background else list(DELIVERY_LABELS.values()),
            state="readonly",
            width=27,
            style="Minimal.TCombobox",
        )
        mode_cb.pack(side="left", padx=(4, 6))
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        self._guard_combo_wheel(mode_cb)
        fg_tip = "Foreground focuses each target Roblox window (round-robin on multi-window) and restores focus/cursor.\n"
        attach_tooltip(
            mode_cb,
            fg_tip + no_background
            if no_background
            else fg_tip
            + "Background (Experimental) only works for chat/simple keys; movement, camera, and 3D clicks usually require Foreground.",
        )

        tk.Label(r1, text="Target:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        scope_cb = ttk.Combobox(
            r1,
            textvariable=self.app.macro_scope_var,
            values=list(SCOPE_LABELS.values()),
            state="readonly",
            width=18,
            style="Minimal.TCombobox",
        )
        scope_cb.pack(side="left", padx=(4, 6))
        scope_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        self._guard_combo_wheel(scope_cb)
        return r1

    def _build_coords_and_note(self, cfg_sec, r1):
        # Coords sits at the end of row 1 when there is room, else wraps onto its own line
        # (at the minimum window width Mode + Target + Coords do not fit on one line).
        self._coord_box = tk.Frame(cfg_sec, bg=THEME["card"])
        self._coord_row1 = r1
        self._coord_wrapped = None
        tk.Label(self._coord_box, text="Coords:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        coord_cb = ttk.Combobox(
            self._coord_box,
            textvariable=self.app.macro_coord_var,
            values=list(COORD_LABELS.values()),
            state="readonly",
            width=9,
            style="Minimal.TCombobox",
        )
        coord_cb.pack(side="left", padx=(4, 0))
        self.coord_cb = coord_cb
        self._place_coord_box(wrapped=False)
        cfg_sec.bind("<Configure>", lambda e: self._place_coord_box(avail=e.width - 22), add="+")
        coord_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        self._guard_combo_wheel(coord_cb)
        attach_tooltip(
            coord_cb,
            "Relative % scales clicks across windows best when aspect ratio matches recording (use Grid).\n"
            "Mouse camera rotation (shift-lock/first-person) cannot be replayed; use camera keys (, . PgUp/PgDn).",
        )

        self._mode_note_lbl = tk.Label(
            cfg_sec,
            text="Foreground focuses Roblox (round-robin on multi-window); Background supports basic keys only.",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["xs"],
            anchor="w",
            justify="left",
            wraplength=540,
        )
        self._mode_note_lbl.pack(fill="x", pady=(0, 4))
        cfg_sec.bind(
            "<Configure>",
            lambda e: self._mode_note_lbl.configure(wraplength=max(240, e.width - 24)),
            add="+",
        )

    def _build_target_accounts_row(self, cfg_sec):
        # Optional target accounts row (shown when scope == Selected Accounts)
        self.acc_row = tk.Frame(cfg_sec, bg=THEME["card"])
        tk.Label(
            self.acc_row,
            text="Accounts (comma-separated):",
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=FONTS["sm"],
        ).pack(side="left")
        acc_ent = make_entry(self.acc_row, self.app.macro_accounts_var, width=32)
        acc_ent.pack(side="left", padx=(6, 0), fill="x", expand=True, ipady=1)
        acc_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())
        acc_ent.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

    def _build_loop_row(self, cfg_sec):
        # Row 2: Loop, Delay, Jitter, Speed
        r2 = tk.Frame(cfg_sec, bg=THEME["card"])
        r2.pack(fill="x", pady=(0, 4))
        self._r2 = r2

        tk.Label(r2, text="Loop:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        loop_cb = ttk.Combobox(
            r2,
            textvariable=self.app.macro_loop_mode_var,
            values=list(LOOP_LABELS.values()),
            state="readonly",
            width=8,
            style="Minimal.TCombobox",
        )
        loop_cb.pack(side="left", padx=(4, 6))
        loop_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        self._guard_combo_wheel(loop_cb)
        attach_tooltip(
            loop_cb,
            "Any held keys/buttons are released at the end of each outer loop.\n"
            "Use loop_start / loop_end steps inside a macro to keep a key held across repeats.",
        )

        tk.Label(r2, text="Count:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.loop_count_ent = make_entry(r2, self.app.macro_loop_count_var, width=5, justify="center")
        self.loop_count_ent.pack(side="left", padx=(3, 8), ipady=1)
        self.loop_count_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Delay ms:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.loop_delay_ent = make_entry(r2, self.app.macro_loop_delay_var, width=6, justify="center")
        self.loop_delay_ent.pack(side="left", padx=(3, 8), ipady=1)
        self.loop_delay_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Jitter:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.loop_jitter_ent = make_entry(r2, self.app.macro_loop_jitter_var, width=5, justify="center")
        self.loop_jitter_ent.pack(side="left", padx=(3, 8), ipady=1)
        self.loop_jitter_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Speed:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        self.speed_ent = make_entry(r2, self.app.macro_speed_var, width=4, justify="center")
        self.speed_ent.pack(side="left", padx=(3, 0), ipady=1)
        self.speed_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        for ent in (self.loop_count_ent, self.loop_delay_ent, self.loop_jitter_ent, self.speed_ent):
            ent.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

    def _build_hotkey_schedule_row(self, cfg_sec):
        # Row 3: Per-macro hotkey & schedule
        r3 = tk.Frame(cfg_sec, bg=THEME["card"])
        r3.pack(fill="x", pady=(0, 4))

        tk.Label(r3, text="Hotkey:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        tk.Label(
            r3,
            textvariable=self.app.macro_hotkey_var,
            bg=THEME["surface"],
            fg=THEME["sky"],
            font=FONTS["sm_bold"],
            padx=7,
            pady=2,
            width=12,
        ).pack(side="left", padx=(4, 4))
        self.set_hk_btn = make_btn(r3, "Set", self.app._macro_set_hotkey, padx=6, pady=1, font_size=8)
        self.set_hk_btn.pack(side="left", padx=(0, 10))
        attach_tooltip(self.set_hk_btn, "Assign a dedicated start/stop hotkey for this macro")

        make_check(r3, "Schedule:", self.app.macro_sched_enabled_var, cmd=self.app._on_macro_config_changed, font_size=8).pack(side="left")
        self.sched_cb = ttk.Combobox(
            r3,
            textvariable=self.app.macro_sched_mode_var,
            values=list(SCHED_LABELS.values()),
            state="readonly",
            width=14,
            style="Minimal.TCombobox",
        )
        self.sched_cb.pack(side="left", padx=(4, 4))
        self.sched_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        self._guard_combo_wheel(self.sched_cb)

        self.sched_val_ent = make_entry(r3, self.app.macro_sched_value_var, width=7, justify="center")
        self.sched_val_ent.pack(side="left", padx=(0, 6), ipady=1)
        self.sched_val_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())
        self.sched_val_ent.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(
            r3,
            textvariable=self.app.macro_next_run_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
        ).pack(side="left")

    def _build_recorder_options_row(self, cfg_sec):
        # Row 4: Global recorder/debug options
        r4 = tk.Frame(cfg_sec, bg=THEME["card"])
        r4.pack(fill="x")
        make_check(
            r4,
            "Record mouse move",
            self.app.macro_rec_move_var,
            cmd=self.app._on_macro_global_setting_changed,
            font_size=8,
        ).pack(side="left", padx=(0, 12))
        make_check(
            r4,
            "Debug log (macro_debug.log)",
            self.app.macro_debug_log_var,
            cmd=self.app._on_macro_global_setting_changed,
            font_size=8,
        ).pack(side="left", padx=(0, 12))
        tk.Label(
            r4,
            textvariable=self.app.macro_global_hk_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["xs"],
        ).pack(side="right")

    def _build_step_editor(self, body):
        """Section 3: step toolbar and the step list."""
        # Section 3: Step Editor
        step_sec = make_section(body, "STEP EDITOR")
        self._build_step_toolbar(step_sec)
        self._build_step_tree(step_sec)

    def _build_step_toolbar(self, step_sec):
        tb = tk.Frame(step_sec, bg=THEME["card"])
        tb.pack(fill="x", pady=(0, 4))
        make_btn(tb, "+ Add", self.app._macro_step_add, bg=THEME["blue"], bold=True, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(tb, "Edit", self.app._macro_step_edit, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(tb, "Copy", self.app._macro_step_duplicate, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        up_btn = make_btn(tb, "▲", lambda: self.app._macro_step_move(-1), padx=6, pady=2, font_size=8)
        up_btn.pack(side="left", padx=(0, 2))
        attach_tooltip(up_btn, "Move selected step up")
        dn_btn = make_btn(tb, "▼", lambda: self.app._macro_step_move(1), padx=6, pady=2, font_size=8)
        dn_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(dn_btn, "Move selected step down")
        make_btn(tb, "✕ Del", self.app._macro_step_delete, bg=THEME["red_dark"], padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 6))
        self.pick_click_btn = make_btn(
            tb, "+ Pick Click", self.app._macro_pick_click_step, bg=THEME["teal"], padx=7, pady=2, font_size=8
        )
        self.pick_click_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.pick_click_btn, "Click inside a Roblox window to capture coordinates as a mouse_click step")
        make_btn(tb, "Clear", self.app._macro_steps_clear, padx=7, pady=2, font_size=8).pack(side="right")

    def _build_step_tree(self, step_sec):
        tree_box = tk.Frame(step_sec, bg=THEME["card"], highlightthickness=1, highlightbackground=THEME["border"])
        tree_box.pack(fill="both", expand=True)

        cols = ("num", "action", "details")
        self.step_tree = ttk.Treeview(
            tree_box,
            columns=cols,
            show="headings",
            selectmode="browse",
            height=6,
            style="Minimal.Treeview",
        )
        self.step_tree.heading("num", text="#", anchor="center")
        self.step_tree.heading("action", text="Action", anchor="w")
        self.step_tree.heading("details", text="Details", anchor="w")

        self.step_tree.column("num", width=36, minwidth=32, stretch=False, anchor="center")
        self.step_tree.column("action", width=115, minwidth=95, stretch=False, anchor="w")
        self.step_tree.column("details", width=340, minwidth=180, stretch=True, anchor="w")

        sb = ttk.Scrollbar(tree_box, orient="vertical", command=self.step_tree.yview, style="Minimal.Vertical.TScrollbar")
        self.step_tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.step_tree.pack(side="left", fill="both", expand=True)

        self._step_empty_lbl = tk.Label(
            self.step_tree,
            text="No steps yet · Click '● Record' or '+ Add' to build this macro",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
        )

        self.step_tree.bind("<Double-1>", lambda _e: self.app._macro_step_edit())
        self.step_tree.bind("<Delete>", lambda _e: self.app._macro_step_delete())

    def sync_control_states(self, *, has_macro: bool, loop_mode: str, sched_enabled: bool):
        """Visually enable/disable dependent controls so irrelevant fields stay clearly dimmed."""
        profile_state = "normal" if has_macro else "disabled"
        for btn in (self.dup_btn, self.rename_btn, self.del_btn, self.export_btn, self.set_hk_btn):
            btn.configure(state=profile_state)

        self.loop_count_ent.configure(state="normal" if (has_macro and loop_mode == "count") else "disabled")
        loop_repeat_state = "normal" if (has_macro and loop_mode != "once") else "disabled"
        self.loop_delay_ent.configure(state=loop_repeat_state)
        self.loop_jitter_ent.configure(state=loop_repeat_state)
        self.speed_ent.configure(state="normal" if has_macro else "disabled")

        self.sched_cb.configure(state="readonly" if (has_macro and sched_enabled) else "disabled")
        self.sched_val_ent.configure(state="normal" if (has_macro and sched_enabled) else "disabled")

    def _place_coord_box(self, wrapped: bool | None = None, avail: int | None = None):
        """Put Coords at the end of the Mode/Target row, or on its own line when that row lacks room.

        The decision uses the row's width *without* Coords plus Coords' own width, so it does
        not depend on where Coords currently sits and never flip-flops on resize.
        """
        box, r1 = self._coord_box, self._coord_row1
        try:
            if wrapped is None:
                if avail is None or avail <= 1:
                    return
                box_w = box.winfo_reqwidth()
                base_w = r1.winfo_reqwidth() - (box_w if self._coord_wrapped is False else 0)
                wrapped = base_w + box_w > avail
            if wrapped == self._coord_wrapped:
                return
            self._coord_wrapped = wrapped
            box.pack_forget()
            if wrapped:
                box.pack(anchor="w", pady=(0, 3), after=r1)
            else:
                box.pack(in_=r1, side="left")
        except tk.TclError:
            pass

    def update_execution_states(
        self,
        *,
        selected_running: bool,
        any_running: bool,
        recording: bool,
        rec_hotkey: str = "F11",
    ):
        """Reflect active playback / recording state clearly on Run, Stop, Record, and Stop All."""
        if selected_running:
            set_btn_colors(self.run_btn, THEME["green_dark"], THEME["green_soft"], text="● Running")
            set_btn_colors(self.stop_btn, THEME["red"], THEME["white"])
        else:
            set_btn_colors(self.run_btn, THEME["green"], THEME["white"], text="▶ Run")
            set_btn_colors(self.stop_btn, THEME["surface"], THEME["fg_muted"])

        if any_running or recording:
            set_btn_colors(self.stop_all_btn, THEME["red"], THEME["white"])
        else:
            set_btn_colors(self.stop_all_btn, THEME["surface"], THEME["fg_muted"])

        if recording:
            rec_lbl = f"■ Stop Rec ({rec_hotkey})" if rec_hotkey and rec_hotkey != "None" else "■ Stop Rec"
            set_btn_colors(self.rec_btn, THEME["red"], THEME["white"], text=rec_lbl)
        else:
            rec_lbl = f"● Record ({rec_hotkey})" if rec_hotkey and rec_hotkey != "None" else "● Record"
            set_btn_colors(self.rec_btn, THEME["purple"], THEME["white"], text=rec_lbl)

    def set_status_tone(self, fg_color: str):
        if hasattr(self, "macro_status_lbl"):
            self.macro_status_lbl.configure(fg=fg_color)

    def set_accounts_row_visible(self, visible: bool):
        if visible:
            if not self.acc_row.winfo_ismapped():
                self.acc_row.pack(fill="x", pady=(0, 4), before=self._r2)
        else:
            if self.acc_row.winfo_ismapped():
                self.acc_row.pack_forget()

    def get_selected_step_index(self) -> int | None:
        sel = self.step_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def refresh_steps(self, steps, select_index: int | None = None):
        self.step_tree.delete(*self.step_tree.get_children())
        for idx, step in enumerate(steps):
            self.step_tree.insert("", "end", iid=str(idx), values=(idx + 1, step.type, step.summary()))
        if steps:
            self._step_empty_lbl.place_forget()
        else:
            self._step_empty_lbl.place(relx=0.5, rely=0.60, anchor="center")
        if select_index is not None and 0 <= select_index < len(steps):
            iid = str(select_index)
            self.step_tree.selection_set(iid)
            self.step_tree.see(iid)
