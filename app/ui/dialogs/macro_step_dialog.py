"""Dark-themed modal dialogs for adding/editing MacroStep items and capturing Hotkeys."""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from tkinter import ttk

from app.config import FONTS, THEME
from app.core.macro_model import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MacroStep,
    VALID_MOUSE_BUTTONS,
    VALID_STEP_TYPES,
    format_hotkey,
    is_safe_global_hotkey,
    name_from_vk,
    parse_hotkey,
)
from app.system.win_utils import apply_dark_titlebar
from app.ui.theme import center_dark_dialog, fit_dialog_height, make_btn, make_entry, set_btn_colors

# Map Tk keysyms to canonical key names accepted by vk_from_name
_TK_KEYSYM_MAP = {
    "return": "Enter",
    "escape": "Esc",
    "space": "Space",
    "backspace": "Backspace",
    "tab": "Tab",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "prior": "PageUp",
    "next": "PageDown",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "caps_lock": "CapsLock",
    "num_lock": "NumLock",
    "scroll_lock": "ScrollLock",
    "pause": "Pause",
    "print": "PrintScreen",
    "minus": "-",
    "equal": "=",
    "plus": "=",
    "bracketleft": "[",
    "bracketright": "]",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "grave": "`",
}

_MODIFIER_KEYSYM_TO_NAME = {
    "shift_l": "LShift",
    "shift_r": "RShift",
    "control_l": "LCtrl",
    "control_r": "RCtrl",
    "alt_l": "LAlt",
    "alt_r": "RAlt",
    "win_l": "LWin",
    "win_r": "RWin",
    "super_l": "LWin",
    "super_r": "RWin",
}

_MODIFIER_KEYSYMS = frozenset(_MODIFIER_KEYSYM_TO_NAME.keys())


def tk_event_to_key_name(event, *, allow_modifiers: bool = False) -> str | None:
    """Convert a Tk KeyPress event into a canonical Macro key name (or None if modifier/unknown)."""
    ks = (getattr(event, "keysym", "") or "").strip()
    low = ks.lower()
    if low in _MODIFIER_KEYSYMS:
        return _MODIFIER_KEYSYM_TO_NAME[low] if allow_modifiers else None
    if low in _TK_KEYSYM_MAP:
        return _TK_KEYSYM_MAP[low]
    # On Windows, event.keycode is the Win32 VK code! Prefer it for Thai/non-EN keyboard layouts.
    kc = int(getattr(event, "keycode", 0) or 0)
    if sys.platform == "darwin":  # Aqua Tk packs the Mac virtual keycode: translate it to the Win32 VK
        from app.system.mac.keycodes import vk_from_tk_keycode

        kc = vk_from_tk_keycode(kc) or 0
    mod_vks = (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)
    if 1 <= kc <= 0xFE and (allow_modifiers or kc not in mod_vks):
        try:
            return name_from_vk(kc)
        except ValueError:
            pass
    if len(ks) == 1 and ks.isalnum():
        return ks.upper()
    if low.startswith("f") and low[1:].isdigit():
        n = int(low[1:])
        if 1 <= n <= 24:
            return f"F{n}"
    return None


def tk_event_to_hotkey(event) -> str | None:
    """Convert a Tk KeyPress event with Shift/Ctrl/Alt modifiers into a canonical hotkey string."""
    key_name = tk_event_to_key_name(event)
    if not key_name:
        return None
    state = int(getattr(event, "state", 0) or 0)
    mods = 0
    if state & 0x0004:  # Control
        mods |= MOD_CONTROL
    if state & 0x0001:  # Shift
        mods |= MOD_SHIFT
    # On Windows Tk, 0x20000 is Alt and 0x0008 is NumLock (N4); only check 0x0008 on non-Windows.
    # On macOS (Aqua) 0x0008 is Command and Option is Mod2 (0x0010).
    alt_mask = 0x0010 if sys.platform == "darwin" else 0x0008
    if (state & 0x20000) or (sys.platform != "win32" and (state & alt_mask)):
        mods |= MOD_ALT
    try:
        _, vk = parse_hotkey(key_name)
        return format_hotkey(mods, vk)
    except ValueError:
        return None


def _center_dialog(dlg: tk.Toplevel, parent) -> None:
    center_dark_dialog(dlg, parent)


def ask_macro_step(
    parent,
    initial_step: MacroStep | None = None,
    on_pick_point=None,
    has_target_window=None,
) -> MacroStep | None:
    """Open a dark modal dialog to create or edit a MacroStep. Returns MacroStep or None."""
    return _MacroStepDialog(parent, initial_step, on_pick_point, has_target_window).run()


_MOUSE_STEP_TYPES = ("mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_wheel")
_BUTTON_STEP_TYPES = ("mouse_click", "mouse_down", "mouse_up")


class _MacroStepDialog:
    """One Add / Edit Macro Step dialog: the Action selector, the fields of the chosen step type,
    key capture, Pick Point, and Save / Cancel. Used through `ask_macro_step`."""

    def __init__(self, parent, initial_step, on_pick_point, has_target_window):
        self.parent = parent
        self.on_pick_point = on_pick_point
        self.has_target_window = has_target_window
        self.dlg = tk.Toplevel(parent)
        self.dlg.title("Edit Macro Step" if initial_step else "Add Macro Step")
        self.dlg.configure(bg=THEME["card"])
        self.dlg.resizable(True, False)  # can be widened (e.g. long type_text); height follows the action's fields
        apply_dark_titlebar(self.dlg)
        self.dlg.transient(parent)
        self.dlg.grab_set()

        self.result: MacroStep | None = None
        self._create_vars(initial_step)
        self.capturing_key: dict = {"active": False, "btn": None, "default_text": "Capture"}

        body = tk.Frame(self.dlg, bg=THEME["card"], padx=14, pady=12)
        body.pack(fill="both", expand=True)
        type_cb = self._build_type_row(body)

        # Dynamic parameter area
        self.fields_frame = tk.Frame(body, bg=THEME["card"])
        self.fields_frame.pack(fill="x", pady=(0, 6))
        type_cb.bind("<<ComboboxSelected>>", self._rebuild_fields)
        self._rebuild_fields()

        self._build_error_and_buttons(body)
        self.dlg.bind("<Return>", self.on_ok)
        self.dlg.bind("<Escape>", self.on_cancel)
        self.dlg.protocol("WM_DELETE_WINDOW", self.on_cancel)
        _center_dialog(self.dlg, parent)
        fit_dialog_height(self.dlg)

    def run(self) -> MacroStep | None:
        self.dlg.wait_window()
        return self.result

    def _create_vars(self, initial_step):
        p0 = initial_step.params if initial_step else {}
        self.type_var = tk.StringVar(value=initial_step.type if initial_step else "key_tap")
        self.key_var = tk.StringVar(value=str(p0.get("key", "Space")))
        self.keys_var = tk.StringVar(value="+".join(p0.get("keys", ["Ctrl", "C"])))
        self.hold_var = tk.StringVar(value=str(p0.get("hold_ms", 40)))
        self.text_var = tk.StringVar(value=str(p0.get("text", "")))
        self.interval_var = tk.StringVar(value=str(p0.get("interval_ms", 20)))
        self.button_var = tk.StringVar(value=str(p0.get("button", "left")))
        self.clicks_var = tk.StringVar(value=str(p0.get("clicks", 1)))
        self.x_var = tk.StringVar(value=str(p0.get("x", 400)))
        self.y_var = tk.StringVar(value=str(p0.get("y", 300)))
        self.rx_var = tk.StringVar(value=str(p0.get("rx", 0.5)))
        self.ry_var = tk.StringVar(value=str(p0.get("ry", 0.5)))
        self.delta_var = tk.StringVar(value=str(p0.get("delta", 120)))
        self.wait_ms_var = tk.StringVar(value=str(p0.get("ms", 500)))
        self.jitter_var = tk.StringVar(value=str(p0.get("jitter_ms", 0)))
        self.loop_count_var = tk.StringVar(value=str(p0.get("count", 3)))
        self.err_var = tk.StringVar(value="")

    def _build_type_row(self, body):
        """Row 0: Action type selector."""
        r_type = tk.Frame(body, bg=THEME["card"])
        r_type.pack(fill="x", pady=(0, 8))
        tk.Label(r_type, text="Action:", width=11, anchor="w", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        type_cb = ttk.Combobox(
            r_type,
            textvariable=self.type_var,
            values=list(VALID_STEP_TYPES),
            state="readonly",
            width=22,
            style="Minimal.TCombobox",
        )
        type_cb.pack(side="left", fill="x", expand=True)
        return type_cb

    def _build_error_and_buttons(self, body):
        err_lbl = tk.Label(
            body,
            textvariable=self.err_var,
            bg=THEME["card"],
            fg=THEME["amber_fg"],
            font=FONTS["sm"],
            anchor="w",
            wraplength=330,
            justify="left",
        )
        err_lbl.pack(fill="x", pady=(2, 8))

        btn_row = tk.Frame(body, bg=THEME["card"])
        btn_row.pack(anchor="e")
        make_btn(btn_row, "Save Step", self.on_ok, bg=THEME["blue"], bold=True, padx=14, pady=4).pack(side="left", padx=(0, 6))
        make_btn(btn_row, "Cancel", self.on_cancel, bg=THEME["surface_alt"], padx=12, pady=4).pack(side="left")

    def _add_row(self, label: str):
        row = tk.Frame(self.fields_frame, bg=THEME["card"])
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, width=11, anchor="w", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left")
        return row

    # --- Key capture ---

    def _finish_key_capture(self, captured_key: str | None = None):
        was_active = self.capturing_key["active"]
        btn = self.capturing_key["btn"]
        default_text = self.capturing_key["default_text"]
        self.capturing_key["active"] = False
        self.capturing_key["btn"] = None
        self.dlg.unbind("<KeyPress>")
        if btn is not None:
            try:
                if btn.winfo_exists():
                    set_btn_colors(btn, THEME["surface_alt"], text=default_text)
            except tk.TclError:
                pass
        if was_active:
            self.err_var.set("")
            if captured_key:
                if self.type_var.get() == "key_combo":
                    cur = [x.strip() for x in self.keys_var.get().split("+") if x.strip()]
                    cur.append(captured_key)
                    self.keys_var.set("+".join(cur))
                else:
                    self.key_var.set(captured_key)

    def _start_key_capture(self, btn):
        if self.capturing_key["active"]:
            self._finish_key_capture(None)
        self.capturing_key["active"] = True
        self.capturing_key["btn"] = btn
        self.capturing_key["default_text"] = btn.cget("text")
        set_btn_colors(btn, THEME["blue"], text="Press key...")
        self.err_var.set("Press any key on your keyboard to capture it (including Enter, Esc, and Shift/Ctrl/Alt).")

        def _on_key(ev):
            if not self.capturing_key["active"]:
                return
            k = tk_event_to_key_name(ev, allow_modifiers=True)
            self._finish_key_capture(k)
            return "break"

        self.dlg.bind("<KeyPress>", _on_key)

    # --- Pick Point ---

    def _do_pick_point(self, btn):
        if not callable(self.on_pick_point):
            self.err_var.set("Pick Point is unavailable in this environment.")
            return
        if callable(self.has_target_window) and not self.has_target_window():
            self.err_var.set("No visible Roblox window found to pick a point.")
            return
        btn.configure(state="disabled", text="Click Roblox...")
        self.err_var.set("Click inside a Roblox window (Esc cancels).")
        try:
            self.dlg.grab_release()
        except tk.TclError:
            pass
        self.dlg.withdraw()

        def worker():
            picked = None
            try:
                picked = self.on_pick_point()
            except Exception:
                picked = None

            def finish():
                try:
                    # Apply picked coordinates first before touching button state so values are never lost
                    if picked:
                        self.x_var.set(str(picked["x"]))
                        self.y_var.set(str(picked["y"]))
                        self.rx_var.set(f"{picked['rx']:.4f}")
                        self.ry_var.set(f"{picked['ry']:.4f}")
                        self.err_var.set(
                            f"Picked ({picked['x']}, {picked['y']}) [{picked['rx']:.2f}, {picked['ry']:.2f}]"
                        )
                    else:
                        self.err_var.set("Pick cancelled or timed out.")
                    if self.dlg.winfo_exists():
                        self.dlg.deiconify()
                        self.dlg.lift()
                        self.dlg.grab_set()
                    if btn.winfo_exists():
                        btn.configure(state="normal", text="+ Pick Point")
                except tk.TclError:
                    pass

            try:
                self.parent.after(0, finish)
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True, name="MacroDialogPick").start()

    # --- Fields of each step type ---

    def _rebuild_fields(self, _event=None):
        self._finish_key_capture(None)
        self.err_var.set("")
        for child in self.fields_frame.winfo_children():
            child.destroy()

        t = self.type_var.get()
        if t in ("key_tap", "key_down", "key_up"):
            self._key_fields(t)
        elif t == "key_combo":
            self._key_combo_fields()
        elif t == "type_text":
            self._type_text_fields()
        elif t in _MOUSE_STEP_TYPES:
            self._mouse_fields(t)
        elif t == "wait":
            self._wait_fields()
        elif t == "loop_start":
            self._loop_start_fields()
        else:  # loop_end
            self._loop_end_fields()

        fit_dialog_height(self.dlg)

    def _key_fields(self, t: str):
        r = self._add_row("Key:")
        make_entry(r, self.key_var, width=16).pack(side="left", ipady=2, padx=(0, 6))
        cap_btn = make_btn(r, "Capture", lambda: None, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8)
        cap_btn.configure(command=lambda b=cap_btn: self._start_key_capture(b))
        cap_btn.pack(side="left")
        if t == "key_tap":
            r2 = self._add_row("Hold (ms):")
            make_entry(r2, self.hold_var, width=10).pack(side="left", ipady=2)

    def _key_combo_fields(self):
        r = self._add_row("Keys (+):")
        make_entry(r, self.keys_var, width=18).pack(side="left", ipady=2, padx=(0, 6))
        cap_btn = make_btn(r, "Add Key", lambda: None, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8)
        cap_btn.configure(command=lambda b=cap_btn: self._start_key_capture(b))
        cap_btn.pack(side="left")
        r2 = self._add_row("Hold (ms):")
        make_entry(r2, self.hold_var, width=10).pack(side="left", ipady=2)

    def _type_text_fields(self):
        r = self._add_row("Text:")
        make_entry(r, self.text_var, width=28).pack(side="left", fill="x", expand=True, ipady=2)
        r2 = self._add_row("Interval (ms):")
        make_entry(r2, self.interval_var, width=10).pack(side="left", ipady=2)

    def _mouse_fields(self, t: str):
        if t in _BUTTON_STEP_TYPES:
            r = self._add_row("Button:")
            ttk.Combobox(
                r,
                textvariable=self.button_var,
                values=list(VALID_MOUSE_BUTTONS),
                state="readonly",
                width=10,
                style="Minimal.TCombobox",
            ).pack(side="left")
        if t == "mouse_click":
            r_c = self._add_row("Clicks / Hold:")
            make_entry(r_c, self.clicks_var, width=6).pack(side="left", ipady=2, padx=(0, 6))
            tk.Label(r_c, text="Hold ms:", bg=THEME["card"], fg=THEME["fg_dim"], font=FONTS["sm"]).pack(side="left", padx=(0, 4))
            make_entry(r_c, self.hold_var, width=7).pack(side="left", ipady=2)
        if t == "mouse_wheel":
            r_w = self._add_row("Wheel Delta:")
            make_entry(r_w, self.delta_var, width=10).pack(side="left", ipady=2)
            tk.Label(r_w, text="(+120 up / -120 down)", bg=THEME["card"], fg=THEME["fg_muted"], font=FONTS["sm"]).pack(side="left", padx=(6, 0))

        r_px = self._add_row("Pixel (x, y):")
        make_entry(r_px, self.x_var, width=8).pack(side="left", ipady=2, padx=(0, 4))
        make_entry(r_px, self.y_var, width=8).pack(side="left", ipady=2, padx=(0, 6))
        if callable(self.on_pick_point):
            pick_btn = make_btn(r_px, "+ Pick Point", lambda: None, bg=THEME["teal"], padx=7, pady=2, font_size=8)
            pick_btn.configure(command=lambda b=pick_btn: self._do_pick_point(b))
            pick_btn.pack(side="left")

        r_rel = self._add_row("Rel (0..1):")
        make_entry(r_rel, self.rx_var, width=8).pack(side="left", ipady=2, padx=(0, 4))
        make_entry(r_rel, self.ry_var, width=8).pack(side="left", ipady=2)

    def _wait_fields(self):
        r = self._add_row("Delay (ms):")
        make_entry(r, self.wait_ms_var, width=10).pack(side="left", ipady=2)
        r2 = self._add_row("Jitter (±ms):")
        make_entry(r2, self.jitter_var, width=10).pack(side="left", ipady=2)

    def _loop_start_fields(self):
        r = self._add_row("Repeat count:")
        make_entry(r, self.loop_count_var, width=10).pack(side="left", ipady=2)

    def _loop_end_fields(self):
        tk.Label(
            self.fields_frame,
            text="Marks the end of the nearest open loop_start block.",
            bg=THEME["card"],
            fg=THEME["fg_muted"],
            font=FONTS["sm"],
        ).pack(anchor="w", pady=4)

    # --- Save / Cancel ---

    def _build_step(self) -> MacroStep:
        t = self.type_var.get()
        if t == "key_tap":
            return MacroStep(t, {"key": self.key_var.get().strip(), "hold_ms": int(self.hold_var.get().strip())})
        if t in ("key_down", "key_up"):
            return MacroStep(t, {"key": self.key_var.get().strip()})
        if t == "key_combo":
            ks = [k.strip() for k in self.keys_var.get().split("+") if k.strip()]
            return MacroStep(t, {"keys": ks, "hold_ms": int(self.hold_var.get().strip())})
        if t == "type_text":
            return MacroStep(t, {"text": self.text_var.get(), "interval_ms": int(self.interval_var.get().strip())})
        if t in _MOUSE_STEP_TYPES:
            params = {
                "x": int(self.x_var.get().strip()),
                "y": int(self.y_var.get().strip()),
                "rx": float(self.rx_var.get().strip()),
                "ry": float(self.ry_var.get().strip()),
            }
            if t in _BUTTON_STEP_TYPES:
                params["button"] = self.button_var.get().strip()
            if t == "mouse_click":
                params["clicks"] = int(self.clicks_var.get().strip())
                params["hold_ms"] = int(self.hold_var.get().strip())
            if t == "mouse_wheel":
                params["delta"] = int(self.delta_var.get().strip())
            return MacroStep(t, params)
        if t == "wait":
            return MacroStep(
                t,
                {"ms": int(self.wait_ms_var.get().strip()), "jitter_ms": int(self.jitter_var.get().strip())},
            )
        if t == "loop_start":
            return MacroStep(t, {"count": int(self.loop_count_var.get().strip())})
        return MacroStep("loop_end", {})

    def on_ok(self, _event=None):
        if self.capturing_key["active"]:
            if _event is not None and (getattr(_event, "keysym", "") or "").lower() in ("return", "kp_enter"):
                self._finish_key_capture("Enter")
                return "break"
            return
        try:
            step = self._build_step()
        except ValueError as exc:
            self.err_var.set(str(exc))
            return
        self.result = step
        self.dlg.destroy()

    def on_cancel(self, _event=None):
        if self.capturing_key["active"]:
            if _event is not None and (getattr(_event, "keysym", "") or "").lower() == "escape":
                self._finish_key_capture("Esc")
                return "break"
            self._finish_key_capture(None)
            return
        self.result = None
        self.dlg.destroy()


def ask_hotkey(
    parent,
    title: str = "Set Hotkey",
    initial_hotkey: str = "",
    reserved_hotkeys: set[str] | None = None,
) -> str | None:
    """Capture a hotkey combination (e.g. 'Ctrl+Shift+1').

    Returns canonical hotkey string on OK, '' on Clear, or None on Cancel.
    """
    return _HotkeyDialog(parent, title, initial_hotkey, reserved_hotkeys).run()


class _HotkeyDialog:
    """The Set Hotkey dialog: shows the pressed combination and whether it can be used."""

    def __init__(self, parent, title, initial_hotkey, reserved_hotkeys):
        self.dlg = tk.Toplevel(parent)
        self.dlg.title(title)
        self.dlg.configure(bg=THEME["card"])
        self.dlg.resizable(False, False)
        apply_dark_titlebar(self.dlg)
        self.dlg.transient(parent)
        self.dlg.grab_set()

        self.reserved = {h.lower() for h in (reserved_hotkeys or set()) if h}
        self.result: str | None = None
        self.hk_var = tk.StringVar(value=initial_hotkey or "(None)")
        self.warn_var = tk.StringVar(value="Press any key combination on your keyboard…")
        self.selected = {"value": initial_hotkey or ""}

        self._build_body()
        self.dlg.bind("<KeyPress>", self.on_key)
        self.dlg.protocol("WM_DELETE_WINDOW", self.on_cancel)
        _center_dialog(self.dlg, parent)
        self.dlg.focus_force()

    def run(self) -> str | None:
        self.dlg.wait_window()
        return self.result

    def _build_body(self):
        body = tk.Frame(self.dlg, bg=THEME["card"], padx=16, pady=14)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text="Press the desired hotkey combination:",
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=FONTS["base"],
        ).pack(anchor="w", pady=(0, 8))

        display = tk.Label(
            body,
            textvariable=self.hk_var,
            bg=THEME["surface"],
            fg=THEME["sky"],
            font=FONTS["lg_bold"],
            padx=14,
            pady=8,
            width=22,
            highlightthickness=1,
            highlightbackground=THEME["blue"],
        )
        display.pack(fill="x", pady=(0, 8))

        self.warn_lbl = tk.Label(
            body,
            textvariable=self.warn_var,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=FONTS["sm"],
            wraplength=300,
            justify="left",
        )
        self.warn_lbl.pack(anchor="w", pady=(0, 10))

        btn_row = tk.Frame(body, bg=THEME["card"])
        btn_row.pack(anchor="e")
        make_btn(btn_row, "Save", self.on_save, bg=THEME["blue"], bold=True, padx=14, pady=4).pack(side="left", padx=(0, 6))
        make_btn(btn_row, "Clear", self.on_clear, bg=THEME["surface_alt"], padx=10, pady=4).pack(side="left", padx=(0, 6))
        make_btn(btn_row, "Cancel", self.on_cancel, bg=THEME["surface"], padx=10, pady=4).pack(side="left")

    def on_key(self, ev):
        hk = tk_event_to_hotkey(ev)
        if not hk:
            return "break"
        self.selected["value"] = hk
        self.hk_var.set(hk)
        safe, reason = is_safe_global_hotkey(hk)
        if not safe:
            self.warn_lbl.configure(fg=THEME["red_fg"])
            self.warn_var.set(f"Blocked: {reason}")
        elif hk.lower() in self.reserved:
            self.warn_lbl.configure(fg=THEME["amber_fg"])
            self.warn_var.set(f"Warning: {hk} conflicts with an existing launcher/macro hotkey.")
        else:
            self.warn_lbl.configure(fg=THEME["green_fg"])
            self.warn_var.set("Hotkey captured. Click Save to apply.")
        return "break"

    def on_save(self):
        val = self.selected["value"]
        if val:
            safe, reason = is_safe_global_hotkey(val)
            if not safe:
                self.warn_lbl.configure(fg=THEME["red_fg"])
                self.warn_var.set(f"Cannot save: {reason}")
                return
            if val.lower() in self.reserved:
                self.warn_lbl.configure(fg=THEME["amber_fg"])
                self.warn_var.set(f"Cannot save: {val} is already in use. Choose another key.")
                return
        self.result = val
        self.dlg.destroy()

    def on_clear(self):
        self.result = ""
        self.dlg.destroy()

    def on_cancel(self):
        self.result = None
        self.dlg.destroy()
