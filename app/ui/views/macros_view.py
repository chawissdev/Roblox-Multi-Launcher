"""Minimal Dark Macros tab view: Record & Replay, Step Editor, Delivery Mode, Hotkeys & Schedule."""

import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.ui.scrolling import make_scroll_area, wheel_steps
from app.ui.theme import attach_tooltip, make_btn, make_check, make_entry, make_section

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

        def _guard_combo_wheel(cb: ttk.Combobox):
            """Prevent wheel-scrolling over a combobox from mutating macro settings (M1)."""
            def _on_cb_wheel(event):
                try:
                    if body.winfo_reqheight() > canvas.winfo_height():
                        canvas.yview_scroll(wheel_steps(event.delta), "units")
                except tk.TclError:
                    pass
                return "break"

            cb.bind("<MouseWheel>", _on_cb_wheel)

        # Section 1: Macro selector & main controls
        top_sec = make_section(body, "MACRO PROFILES & CONTROLS")

        sel_row = tk.Frame(top_sec, bg=THEME["card"])
        sel_row.pack(fill="x", pady=(0, 6))

        tk.Label(sel_row, text="Macro:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        self.macro_cb = ttk.Combobox(
            sel_row,
            textvariable=self.app.macro_select_var,
            values=[],
            state="readonly",
            width=22,
            style="Minimal.TCombobox",
        )
        self.macro_cb.pack(side="left", padx=(4, 6), fill="x", expand=True)
        self.macro_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_selected())
        _guard_combo_wheel(self.macro_cb)

        make_btn(sel_row, "+ New", self.app._macro_new, bg=THEME["blue"], bold=True, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(sel_row, "⧉", self.app._macro_duplicate, padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(sel_row, "✎", self.app._macro_rename, padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(sel_row, "✕", self.app._macro_delete, bg=THEME["red_dark"], padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 5))
        make_btn(sel_row, "Import", self.app._macro_import, padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(sel_row, "Export", self.app._macro_export, padx=6, pady=2, font_size=8).pack(side="left")

        act_row = tk.Frame(top_sec, bg=THEME["card"])
        act_row.pack(fill="x", pady=(0, 4))

        self.run_btn = make_btn(
            act_row, "▶ Run", self.app._macro_run_selected, bg=THEME["green"], bold=True, padx=10, pady=3, font_size=8
        )
        self.run_btn.pack(side="left", padx=(0, 4))
        attach_tooltip(self.run_btn, "Play / Stop selected macro (Ctrl+Shift+P)")

        self.stop_btn = make_btn(
            act_row, "■ Stop", self.app._macro_stop_selected, bg=THEME["surface_alt"], bold=True, padx=9, pady=3, font_size=8
        )
        self.stop_btn.pack(side="left", padx=(0, 4))
        # Fire on ButtonPress-1 so Stop never drops a click if Roblox/focus changes mid-click
        self.stop_btn.bind("<ButtonPress-1>", lambda _e: (self.app._macro_stop_selected(), "break")[1])
        attach_tooltip(self.stop_btn, "Stop selected macro (Ctrl+Shift+P)")

        self.rec_btn = make_btn(
            act_row, "● Record (F11)", self.app._toggle_macro_record, bg=THEME["purple"], bold=True, padx=9, pady=3, font_size=8
        )
        self.rec_btn.pack(side="left", padx=(0, 4))

        self.stop_all_btn = make_btn(
            act_row, "■ Stop All", self.app._macro_emergency_stop, bg=THEME["red_dark"], bold=True, padx=9, pady=3, font_size=8
        )
        self.stop_all_btn.pack(side="left", padx=(0, 4))
        self.stop_all_btn.bind("<ButtonPress-1>", lambda _e: (self.app._macro_emergency_stop(), "break")[1])
        attach_tooltip(self.stop_all_btn, "Stop all running macros and release held keys (Ctrl+Shift+P)")

        self.test_btn = make_btn(
            act_row, "⚡ Test Input", self.app._macro_test_input, bg=THEME["teal"], bold=True, padx=8, pady=3, font_size=8
        )
        self.test_btn.pack(side="right")
        attach_tooltip(
            self.test_btn,
            "Run the selected step once (or a safe 2x Esc probe) on the target Roblox window using the current mode.",
        )

        tk.Label(
            top_sec,
            textvariable=self.app.macro_status_var,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x")

        # Section 2: Delivery Mode, Target, Loop, Hotkey & Schedule
        cfg_sec = make_section(body, "EXECUTION, HOTKEY & SCHEDULE")

        r1 = tk.Frame(cfg_sec, bg=THEME["card"])
        r1.pack(fill="x", pady=(0, 4))

        tk.Label(r1, text="Mode:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        mode_cb = ttk.Combobox(
            r1,
            textvariable=self.app.macro_mode_var,
            values=list(DELIVERY_LABELS.values()),
            state="readonly",
            width=27,
            style="Minimal.TCombobox",
        )
        mode_cb.pack(side="left", padx=(4, 8))
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        _guard_combo_wheel(mode_cb)
        attach_tooltip(
            mode_cb,
            "Foreground focuses each target Roblox window (round-robin on multi-window) and restores focus/cursor.\n"
            "Background (Experimental) only works for chat/simple keys; movement, camera, and 3D clicks usually require Foreground.",
        )

        tk.Label(r1, text="Target:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        scope_cb = ttk.Combobox(
            r1,
            textvariable=self.app.macro_scope_var,
            values=list(SCOPE_LABELS.values()),
            state="readonly",
            width=19,
            style="Minimal.TCombobox",
        )
        scope_cb.pack(side="left", padx=(4, 8))
        scope_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        _guard_combo_wheel(scope_cb)

        tk.Label(r1, text="Coords:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        coord_cb = ttk.Combobox(
            r1,
            textvariable=self.app.macro_coord_var,
            values=list(COORD_LABELS.values()),
            state="readonly",
            width=10,
            style="Minimal.TCombobox",
        )
        coord_cb.pack(side="left", padx=(4, 0))
        coord_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        _guard_combo_wheel(coord_cb)
        attach_tooltip(
            coord_cb,
            "Relative % scales clicks across windows best when aspect ratio matches recording (use Grid).\n"
            "Mouse camera rotation (shift-lock/first-person) cannot be replayed; use camera keys (, . PgUp/PgDn).",
        )

        tk.Label(
            cfg_sec,
            text="Note: Foreground focuses Roblox (round-robin across multiple windows). Background only works for basic chat/keys; mouse camera rotation is not recorded.",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=("Segoe UI", 7),
            anchor="w",
        ).pack(fill="x", pady=(0, 5))

        # Optional target accounts row (shown when scope == Selected Accounts)
        self.acc_row = tk.Frame(cfg_sec, bg=THEME["card"])
        tk.Label(
            self.acc_row,
            text="Accounts (comma-separated):",
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8),
        ).pack(side="left")
        acc_ent = make_entry(self.acc_row, self.app.macro_accounts_var, width=32)
        acc_ent.pack(side="left", padx=(6, 0), fill="x", expand=True, ipady=1)
        acc_ent.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())
        acc_ent.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

        # Row 2: Loop, Delay, Jitter, Speed
        r2 = tk.Frame(cfg_sec, bg=THEME["card"])
        r2.pack(fill="x", pady=(0, 5))
        self._r2 = r2

        tk.Label(r2, text="Loop:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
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
        _guard_combo_wheel(loop_cb)
        attach_tooltip(
            loop_cb,
            "Any held keys/buttons are released at the end of each outer loop.\n"
            "Use loop_start / loop_end steps inside a macro to keep a key held across repeats.",
        )

        tk.Label(r2, text="Count:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_cnt = make_entry(r2, self.app.macro_loop_count_var, width=5, justify="center")
        e_cnt.pack(side="left", padx=(3, 8), ipady=1)
        e_cnt.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Delay ms:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_del = make_entry(r2, self.app.macro_loop_delay_var, width=6, justify="center")
        e_del.pack(side="left", padx=(3, 8), ipady=1)
        e_del.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Jitter:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_jit = make_entry(r2, self.app.macro_loop_jitter_var, width=5, justify="center")
        e_jit.pack(side="left", padx=(3, 8), ipady=1)
        e_jit.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(r2, text="Speed:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        e_spd = make_entry(r2, self.app.macro_speed_var, width=4, justify="center")
        e_spd.pack(side="left", padx=(3, 0), ipady=1)
        e_spd.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())

        for ent in (e_cnt, e_del, e_jit, e_spd):
            ent.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

        # Row 3: Per-macro hotkey & schedule
        r3 = tk.Frame(cfg_sec, bg=THEME["card"])
        r3.pack(fill="x", pady=(0, 5))

        tk.Label(r3, text="Hotkey:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        tk.Label(
            r3,
            textvariable=self.app.macro_hotkey_var,
            bg=THEME["surface"],
            fg=THEME["sky"],
            font=("Segoe UI", 8, "bold"),
            padx=7,
            pady=2,
            width=12,
        ).pack(side="left", padx=(4, 4))
        make_btn(r3, "Set", self.app._macro_set_hotkey, padx=6, pady=1, font_size=8).pack(side="left", padx=(0, 10))

        make_check(r3, "Schedule:", self.app.macro_sched_enabled_var, cmd=self.app._on_macro_config_changed, font_size=8).pack(side="left")
        sched_cb = ttk.Combobox(
            r3,
            textvariable=self.app.macro_sched_mode_var,
            values=list(SCHED_LABELS.values()),
            state="readonly",
            width=14,
            style="Minimal.TCombobox",
        )
        sched_cb.pack(side="left", padx=(4, 4))
        sched_cb.bind("<<ComboboxSelected>>", lambda _e: self.app._on_macro_config_changed())
        _guard_combo_wheel(sched_cb)

        e_sched = make_entry(r3, self.app.macro_sched_value_var, width=7, justify="center")
        e_sched.pack(side="left", padx=(0, 6), ipady=1)
        e_sched.bind("<FocusOut>", lambda _e: self.app._on_macro_config_changed())
        e_sched.bind("<Return>", lambda _e: self.app._on_macro_config_changed())

        tk.Label(
            r3,
            textvariable=self.app.macro_next_run_var,
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=("Segoe UI", 8),
        ).pack(side="left")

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
            font=("Segoe UI", 7),
        ).pack(side="right")

        # Section 3: Step Editor
        step_sec = make_section(body, "STEP EDITOR")

        tb = tk.Frame(step_sec, bg=THEME["card"])
        tb.pack(fill="x", pady=(0, 5))
        make_btn(tb, "+ Add", self.app._macro_step_add, bg=THEME["blue"], bold=True, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(tb, "✎ Edit", self.app._macro_step_edit, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(tb, "⧉ Copy", self.app._macro_step_duplicate, padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 3))
        make_btn(tb, "▲", lambda: self.app._macro_step_move(-1), padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 2))
        make_btn(tb, "▼", lambda: self.app._macro_step_move(1), padx=6, pady=2, font_size=8).pack(side="left", padx=(0, 4))
        make_btn(tb, "✕ Del", self.app._macro_step_delete, bg=THEME["red_dark"], padx=7, pady=2, font_size=8).pack(side="left", padx=(0, 6))
        self.pick_click_btn = make_btn(
            tb, "🎯 Pick Click", self.app._macro_pick_click_step, bg=THEME["teal"], padx=7, pady=2, font_size=8
        )
        self.pick_click_btn.pack(side="left", padx=(0, 4))
        make_btn(tb, "Clear", self.app._macro_steps_clear, padx=7, pady=2, font_size=8).pack(side="right")

        tree_box = tk.Frame(step_sec, bg=THEME["card"], highlightthickness=1, highlightbackground=THEME["border"])
        tree_box.pack(fill="both", expand=True)

        cols = ("num", "action", "details")
        self.step_tree = ttk.Treeview(
            tree_box,
            columns=cols,
            show="headings",
            selectmode="browse",
            height=7,
            style="Minimal.Treeview",
        )
        self.step_tree.heading("num", text="#")
        self.step_tree.heading("action", text="Action")
        self.step_tree.heading("details", text="Details")

        self.step_tree.column("num", width=36, minwidth=32, stretch=False, anchor="center")
        self.step_tree.column("action", width=115, minwidth=95, stretch=False, anchor="w")
        self.step_tree.column("details", width=380, minwidth=200, stretch=True, anchor="w")

        sb = ttk.Scrollbar(tree_box, orient="vertical", command=self.step_tree.yview, style="Minimal.Vertical.TScrollbar")
        self.step_tree.configure(yscrollcommand=sb.set)
        self.step_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        self.step_tree.bind("<Double-1>", lambda _e: self.app._macro_step_edit())
        self.step_tree.bind("<Delete>", lambda _e: self.app._macro_step_delete())

    def set_accounts_row_visible(self, visible: bool):
        if visible:
            if not self.acc_row.winfo_ismapped():
                self.acc_row.pack(fill="x", pady=(0, 5), before=self._r2)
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
        if select_index is not None and 0 <= select_index < len(steps):
            iid = str(select_index)
            self.step_tree.selection_set(iid)
            self.step_tree.see(iid)
