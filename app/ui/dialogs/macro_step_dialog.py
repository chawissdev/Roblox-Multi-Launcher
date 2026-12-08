"""Dark-themed modal dialogs for adding/editing MacroStep items and capturing Hotkeys."""

from __future__ import annotations

import sys
import threading
import tkinter as tk
from tkinter import ttk

from app.config import THEME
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
from app.ui.theme import make_btn, make_entry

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
    if (state & 0x20000) or (sys.platform != "win32" and (state & 0x0008)):
        mods |= MOD_ALT
    try:
        _, vk = parse_hotkey(key_name)
        return format_hotkey(mods, vk)
    except ValueError:
        return None


def _center_dialog(dlg: tk.Toplevel, parent) -> None:
    dlg.update_idletasks()
    dw = dlg.winfo_reqwidth()
    dh = dlg.winfo_reqheight()
    try:
        if parent is not None and parent.winfo_viewable() and parent.winfo_width() > 1:
            px = parent.winfo_rootx() + (parent.winfo_width() - dw) // 2
            py = parent.winfo_rooty() + (parent.winfo_height() - dh) // 2
        else:
            px = (dlg.winfo_screenwidth() - dw) // 2
            py = (dlg.winfo_screenheight() - dh) // 2
        dlg.geometry(f"+{max(0, px)}+{max(0, py)}")
    except tk.TclError:
        pass
    # Re-apply dark titlebar after geometry realization and first map so Windows repaints frame (C2)
    apply_dark_titlebar(dlg)
    dlg.bind("<Map>", lambda _e: apply_dark_titlebar(dlg), add="+")


def ask_macro_step(
    parent,
    initial_step: MacroStep | None = None,
    on_pick_point=None,
    has_target_window=None,
) -> MacroStep | None:
    """Open a dark modal dialog to create or edit a MacroStep. Returns MacroStep or None."""
    dlg = tk.Toplevel(parent)
    dlg.title("Edit Macro Step" if initial_step else "Add Macro Step")
    dlg.configure(bg=THEME["card"])
    dlg.resizable(False, False)
    apply_dark_titlebar(dlg)
    dlg.transient(parent)
    dlg.grab_set()

    result: list[MacroStep | None] = [None]
    p0 = initial_step.params if initial_step else {}

    type_var = tk.StringVar(value=initial_step.type if initial_step else "key_tap")
    key_var = tk.StringVar(value=str(p0.get("key", "Space")))
    keys_var = tk.StringVar(value="+".join(p0.get("keys", ["Ctrl", "C"])))
    hold_var = tk.StringVar(value=str(p0.get("hold_ms", 40)))
    text_var = tk.StringVar(value=str(p0.get("text", "")))
    interval_var = tk.StringVar(value=str(p0.get("interval_ms", 20)))
    button_var = tk.StringVar(value=str(p0.get("button", "left")))
    clicks_var = tk.StringVar(value=str(p0.get("clicks", 1)))
    x_var = tk.StringVar(value=str(p0.get("x", 400)))
    y_var = tk.StringVar(value=str(p0.get("y", 300)))
    rx_var = tk.StringVar(value=str(p0.get("rx", 0.5)))
    ry_var = tk.StringVar(value=str(p0.get("ry", 0.5)))
    delta_var = tk.StringVar(value=str(p0.get("delta", 120)))
    wait_ms_var = tk.StringVar(value=str(p0.get("ms", 500)))
    jitter_var = tk.StringVar(value=str(p0.get("jitter_ms", 0)))
    loop_count_var = tk.StringVar(value=str(p0.get("count", 3)))
    err_var = tk.StringVar(value="")

    capturing_key: dict = {"active": False, "btn": None, "default_text": "Capture"}

    body = tk.Frame(dlg, bg=THEME["card"], padx=14, pady=12)
    body.pack(fill="both", expand=True)

    # Row 0: Action type selector
    r_type = tk.Frame(body, bg=THEME["card"])
    r_type.pack(fill="x", pady=(0, 8))
    tk.Label(r_type, text="Action:", width=11, anchor="w", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 9)).pack(side="left")
    type_cb = ttk.Combobox(
        r_type,
        textvariable=type_var,
        values=list(VALID_STEP_TYPES),
        state="readonly",
        width=22,
        style="Minimal.TCombobox",
    )
    type_cb.pack(side="left", fill="x", expand=True)

    # Dynamic parameter area
    fields_frame = tk.Frame(body, bg=THEME["card"])
    fields_frame.pack(fill="x", pady=(0, 6))

    def _add_row(label: str):
        row = tk.Frame(fields_frame, bg=THEME["card"])
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, width=11, anchor="w", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left")
        return row

    def _finish_key_capture(captured_key: str | None = None):
        was_active = capturing_key["active"]
        btn = capturing_key["btn"]
        default_text = capturing_key["default_text"]
        capturing_key["active"] = False
        capturing_key["btn"] = None
        dlg.unbind("<KeyPress>")
        if btn is not None:
            try:
                if btn.winfo_exists():
                    btn.configure(text=default_text, bg=THEME["surface_alt"])
            except tk.TclError:
                pass
        if was_active:
            err_var.set("")
            if captured_key:
                if type_var.get() == "key_combo":
                    cur = [x.strip() for x in keys_var.get().split("+") if x.strip()]
                    cur.append(captured_key)
                    keys_var.set("+".join(cur))
                else:
                    key_var.set(captured_key)

    def _start_key_capture(btn):
        if capturing_key["active"]:
            _finish_key_capture(None)
        capturing_key["active"] = True
        capturing_key["btn"] = btn
        capturing_key["default_text"] = btn.cget("text")
        btn.configure(text="Press key...", bg=THEME["blue"])
        err_var.set("Press any key on your keyboard to capture it (including Esc and Shift/Ctrl/Alt).")

        def _on_key(ev):
            if not capturing_key["active"]:
                return
            k = tk_event_to_key_name(ev, allow_modifiers=True)
            _finish_key_capture(k)
            return "break"

        dlg.bind("<KeyPress>", _on_key)

    def _do_pick_point(btn):
        if not callable(on_pick_point):
            err_var.set("Pick Point is unavailable in this environment.")
            return
        if callable(has_target_window) and not has_target_window():
            err_var.set("No visible Roblox window found to pick a point.")
            return
        btn.configure(state="disabled", text="Click Roblox...")
        err_var.set("Click inside a Roblox window (Esc cancels).")
        try:
            dlg.grab_release()
        except tk.TclError:
            pass
        dlg.withdraw()

        def worker():
            picked = None
            try:
                picked = on_pick_point()
            except Exception:
                picked = None

            def finish():
                try:
                    # Apply picked coordinates first before touching button state so values are never lost
                    if picked:
                        x_var.set(str(picked["x"]))
                        y_var.set(str(picked["y"]))
                        rx_var.set(f"{picked['rx']:.4f}")
                        ry_var.set(f"{picked['ry']:.4f}")
                        err_var.set(
                            f"Picked ({picked['x']}, {picked['y']}) [{picked['rx']:.2f}, {picked['ry']:.2f}]"
                        )
                    else:
                        err_var.set("Pick cancelled or timed out.")
                    if dlg.winfo_exists():
                        dlg.deiconify()
                        dlg.lift()
                        dlg.grab_set()
                    if btn.winfo_exists():
                        btn.configure(state="normal", text="🎯 Pick Point")
                except tk.TclError:
                    pass

            try:
                parent.after(0, finish)
            except tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True, name="MacroDialogPick").start()

    def _rebuild_fields(_event=None):
        _finish_key_capture(None)
        err_var.set("")
        for child in fields_frame.winfo_children():
            child.destroy()

        t = type_var.get()
        if t in ("key_tap", "key_down", "key_up"):
            r = _add_row("Key:")
            make_entry(r, key_var, width=16).pack(side="left", ipady=2, padx=(0, 6))
            cap_btn = make_btn(r, "Capture", lambda: None, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8)
            cap_btn.configure(command=lambda b=cap_btn: _start_key_capture(b))
            cap_btn.pack(side="left")
            if t == "key_tap":
                r2 = _add_row("Hold (ms):")
                make_entry(r2, hold_var, width=10).pack(side="left", ipady=2)

        elif t == "key_combo":
            r = _add_row("Keys (+):")
            make_entry(r, keys_var, width=18).pack(side="left", ipady=2, padx=(0, 6))
            cap_btn = make_btn(r, "Add Key", lambda: None, bg=THEME["surface_alt"], padx=8, pady=2, font_size=8)
            cap_btn.configure(command=lambda b=cap_btn: _start_key_capture(b))
            cap_btn.pack(side="left")
            r2 = _add_row("Hold (ms):")
            make_entry(r2, hold_var, width=10).pack(side="left", ipady=2)

        elif t == "type_text":
            r = _add_row("Text:")
            make_entry(r, text_var, width=28).pack(side="left", fill="x", expand=True, ipady=2)
            r2 = _add_row("Interval (ms):")
            make_entry(r2, interval_var, width=10).pack(side="left", ipady=2)

        elif t in ("mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_wheel"):
            if t in ("mouse_click", "mouse_down", "mouse_up"):
                r = _add_row("Button:")
                ttk.Combobox(
                    r,
                    textvariable=button_var,
                    values=list(VALID_MOUSE_BUTTONS),
                    state="readonly",
                    width=10,
                    style="Minimal.TCombobox",
                ).pack(side="left")
            if t == "mouse_click":
                r_c = _add_row("Clicks / Hold:")
                make_entry(r_c, clicks_var, width=6).pack(side="left", ipady=2, padx=(0, 6))
                tk.Label(r_c, text="Hold ms:", bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
                make_entry(r_c, hold_var, width=7).pack(side="left", ipady=2)
            if t == "mouse_wheel":
                r_w = _add_row("Wheel Delta:")
                make_entry(r_w, delta_var, width=10).pack(side="left", ipady=2)
                tk.Label(r_w, text="(+120 up / -120 down)", bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 8)).pack(side="left", padx=(6, 0))

            r_px = _add_row("Pixel (x, y):")
            make_entry(r_px, x_var, width=8).pack(side="left", ipady=2, padx=(0, 4))
            make_entry(r_px, y_var, width=8).pack(side="left", ipady=2, padx=(0, 6))
            if callable(on_pick_point):
                pick_btn = make_btn(r_px, "🎯 Pick Point", lambda: None, bg=THEME["teal"], padx=7, pady=2, font_size=8)
                pick_btn.configure(command=lambda b=pick_btn: _do_pick_point(b))
                pick_btn.pack(side="left")

            r_rel = _add_row("Rel (0..1):")
            make_entry(r_rel, rx_var, width=8).pack(side="left", ipady=2, padx=(0, 4))
            make_entry(r_rel, ry_var, width=8).pack(side="left", ipady=2)

        elif t == "wait":
            r = _add_row("Delay (ms):")
            make_entry(r, wait_ms_var, width=10).pack(side="left", ipady=2)
            r2 = _add_row("Jitter (±ms):")
            make_entry(r2, jitter_var, width=10).pack(side="left", ipady=2)

        elif t == "loop_start":
            r = _add_row("Repeat count:")
            make_entry(r, loop_count_var, width=10).pack(side="left", ipady=2)

        else:  # loop_end
            tk.Label(
                fields_frame,
                text="Marks the end of the nearest open loop_start block.",
                bg=THEME["card"],
                fg=THEME["fg_muted"],
                font=("Segoe UI", 8),
            ).pack(anchor="w", pady=4)

        dlg.update_idletasks()

    type_cb.bind("<<ComboboxSelected>>", _rebuild_fields)
    _rebuild_fields()

    err_lbl = tk.Label(
        body,
        textvariable=err_var,
        bg=THEME["card"],
        fg=THEME["amber_fg"],
        font=("Segoe UI", 8),
        anchor="w",
        wraplength=330,
        justify="left",
    )
    err_lbl.pack(fill="x", pady=(2, 8))

    def _build_step() -> MacroStep:
        t = type_var.get()
        if t == "key_tap":
            return MacroStep(t, {"key": key_var.get().strip(), "hold_ms": int(hold_var.get().strip())})
        if t in ("key_down", "key_up"):
            return MacroStep(t, {"key": key_var.get().strip()})
        if t == "key_combo":
            ks = [k.strip() for k in keys_var.get().split("+") if k.strip()]
            return MacroStep(t, {"keys": ks, "hold_ms": int(hold_var.get().strip())})
        if t == "type_text":
            return MacroStep(t, {"text": text_var.get(), "interval_ms": int(interval_var.get().strip())})
        if t in ("mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_wheel"):
            params = {
                "x": int(x_var.get().strip()),
                "y": int(y_var.get().strip()),
                "rx": float(rx_var.get().strip()),
                "ry": float(ry_var.get().strip()),
            }
            if t in ("mouse_click", "mouse_down", "mouse_up"):
                params["button"] = button_var.get().strip()
            if t == "mouse_click":
                params["clicks"] = int(clicks_var.get().strip())
                params["hold_ms"] = int(hold_var.get().strip())
            if t == "mouse_wheel":
                params["delta"] = int(delta_var.get().strip())
            return MacroStep(t, params)
        if t == "wait":
            return MacroStep(
                t,
                {"ms": int(wait_ms_var.get().strip()), "jitter_ms": int(jitter_var.get().strip())},
            )
        if t == "loop_start":
            return MacroStep(t, {"count": int(loop_count_var.get().strip())})
        return MacroStep("loop_end", {})

    def on_ok(_event=None):
        if capturing_key["active"]:
            return
        try:
            step = _build_step()
        except ValueError as exc:
            err_var.set(str(exc))
            return
        result[0] = step
        dlg.destroy()

    def on_cancel(_event=None):
        if capturing_key["active"]:
            if _event is not None and (getattr(_event, "keysym", "") or "").lower() == "escape":
                _finish_key_capture("Esc")
                return "break"
            _finish_key_capture(None)
            return
        result[0] = None
        dlg.destroy()

    btn_row = tk.Frame(body, bg=THEME["card"])
    btn_row.pack(anchor="e")
    make_btn(btn_row, "Save Step", on_ok, bg=THEME["blue"], bold=True, padx=14, pady=4).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "Cancel", on_cancel, bg=THEME["surface_alt"], padx=12, pady=4).pack(side="left")

    dlg.bind("<Escape>", on_cancel)
    dlg.protocol("WM_DELETE_WINDOW", on_cancel)
    _center_dialog(dlg, parent)
    dlg.wait_window()
    return result[0]


def ask_hotkey(
    parent,
    title: str = "Set Hotkey",
    initial_hotkey: str = "",
    reserved_hotkeys: set[str] | None = None,
) -> str | None:
    """Capture a hotkey combination (e.g. 'Ctrl+Shift+1').

    Returns canonical hotkey string on OK, '' on Clear, or None on Cancel.
    """
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=THEME["card"])
    dlg.resizable(False, False)
    apply_dark_titlebar(dlg)
    dlg.transient(parent)
    dlg.grab_set()

    reserved = {h.lower() for h in (reserved_hotkeys or set()) if h}
    result: list[str | None] = [None]
    hk_var = tk.StringVar(value=initial_hotkey or "(None)")
    warn_var = tk.StringVar(value="Press any key combination on your keyboard…")
    selected = {"value": initial_hotkey or ""}

    body = tk.Frame(dlg, bg=THEME["card"], padx=16, pady=14)
    body.pack(fill="both", expand=True)

    tk.Label(
        body,
        text="Press the desired hotkey combination:",
        bg=THEME["card"],
        fg=THEME["fg_dim"],
        font=("Segoe UI", 9),
    ).pack(anchor="w", pady=(0, 8))

    display = tk.Label(
        body,
        textvariable=hk_var,
        bg=THEME["surface"],
        fg=THEME["sky"],
        font=("Segoe UI", 12, "bold"),
        padx=14,
        pady=8,
        width=22,
        highlightthickness=1,
        highlightbackground=THEME["blue"],
    )
    display.pack(fill="x", pady=(0, 8))

    tk.Label(
        body,
        textvariable=warn_var,
        bg=THEME["card"],
        fg=THEME["amber_fg"],
        font=("Segoe UI", 8),
        wraplength=300,
        justify="left",
    ).pack(anchor="w", pady=(0, 10))

    def on_key(ev):
        hk = tk_event_to_hotkey(ev)
        if not hk:
            return "break"
        selected["value"] = hk
        hk_var.set(hk)
        safe, reason = is_safe_global_hotkey(hk)
        if not safe:
            warn_var.set(f"Blocked: {reason}")
        elif hk.lower() in reserved:
            warn_var.set(f"Warning: {hk} conflicts with an existing launcher/macro hotkey.")
        else:
            warn_var.set("Hotkey captured. Click Save to apply.")
        return "break"

    def on_save():
        val = selected["value"]
        if val:
            safe, reason = is_safe_global_hotkey(val)
            if not safe:
                warn_var.set(f"Cannot save: {reason}")
                return
            if val.lower() in reserved:
                warn_var.set(f"Cannot save: {val} is already in use. Choose another key.")
                return
        result[0] = val
        dlg.destroy()

    def on_clear():
        result[0] = ""
        dlg.destroy()

    def on_cancel():
        result[0] = None
        dlg.destroy()

    btn_row = tk.Frame(body, bg=THEME["card"])
    btn_row.pack(anchor="e")
    make_btn(btn_row, "Save", on_save, bg=THEME["blue"], bold=True, padx=14, pady=4).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "Clear", on_clear, bg=THEME["surface_alt"], padx=10, pady=4).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "Cancel", on_cancel, bg=THEME["surface"], padx=10, pady=4).pack(side="left")

    dlg.bind("<KeyPress>", on_key)
    dlg.protocol("WM_DELETE_WINDOW", on_cancel)
    _center_dialog(dlg, parent)
    dlg.focus_force()
    dlg.wait_window()
    return result[0]
