"""Dark-themed modal text input dialog with EN/TH clipboard shortcuts and right-click menu."""

import tkinter as tk

from app.config import FONTS, THEME
from app.system.win_utils import apply_dark_titlebar
from app.ui.theme import center_dark_dialog, make_btn, make_entry


def ask_choice(parent, title: str, message: str, choices):
    """Dark modal message with one button per choice. `choices` is a list of (key, label); the
    first one is the highlighted default. Returns the clicked key, or None on Escape/close."""
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=THEME["card"])
    dlg.resizable(False, False)
    apply_dark_titlebar(dlg)
    dlg.transient(parent)
    dlg.grab_set()

    result = [None]
    body = tk.Frame(dlg, bg=THEME["card"], padx=16, pady=14)
    body.pack(fill="both", expand=True)
    tk.Label(
        body,
        text=message,
        bg=THEME["card"],
        fg=THEME["fg"],
        font=FONTS["base"],
        justify="left",
        anchor="w",
        wraplength=440,
    ).pack(fill="x", pady=(0, 12))

    def pick(key):
        result[0] = key
        dlg.destroy()

    def on_cancel(_event=None):
        result[0] = None
        dlg.destroy()

    btn_row = tk.Frame(body, bg=THEME["card"])
    btn_row.pack(anchor="e")
    for i, (key, label) in enumerate(choices):
        if i == 0:
            btn = make_btn(btn_row, label, lambda k=key: pick(k), bg=THEME["blue"], bold=True, padx=14, pady=4)
        else:
            btn = make_btn(btn_row, label, lambda k=key: pick(k), bg=THEME["surface_alt"], padx=12, pady=4)
        btn.pack(side="left", padx=(0 if i == 0 else 6, 0))

    dlg.bind("<Escape>", on_cancel)
    dlg.protocol("WM_DELETE_WINDOW", on_cancel)
    center_dark_dialog(dlg, parent)
    dlg.focus_set()
    dlg.wait_window()
    return result[0]


def ask_string(parent, title: str, prompt: str, show: str = "", initialvalue: str = ""):
    """
    Drop-in dark replacement for tkinter.simpledialog.askstring.
    Supports EN/TH Ctrl+A/C/V/X and right-click Copy/Cut/Paste/Select All.
    Returns entered string on OK, or None on Cancel/Escape/close.
    """
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=THEME["card"])
    dlg.resizable(False, False)
    apply_dark_titlebar(dlg)
    dlg.transient(parent)
    dlg.grab_set()

    result = [None]
    var = tk.StringVar(value=initialvalue or "")

    body = tk.Frame(dlg, bg=THEME["card"], padx=16, pady=14)
    body.pack(fill="both", expand=True)

    tk.Label(
        body,
        text=prompt,
        bg=THEME["card"],
        fg=THEME["fg"],
        font=FONTS["base"],
        justify="left",
        anchor="w",
        wraplength=380,
    ).pack(fill="x", pady=(0, 8))

    entry = make_entry(body, var, width=46)
    if show:
        entry.configure(show=show)
    entry.pack(fill="x", ipady=4, pady=(0, 12))

    def on_ok(_event=None):
        result[0] = var.get()
        dlg.destroy()

    def on_cancel(_event=None):
        result[0] = None
        dlg.destroy()

    btn_row = tk.Frame(body, bg=THEME["card"])
    btn_row.pack(anchor="e")
    make_btn(btn_row, "OK", on_ok, bg=THEME["blue"], bold=True, padx=16, pady=4).pack(side="left", padx=(0, 6))
    make_btn(btn_row, "Cancel", on_cancel, bg=THEME["surface_alt"], padx=12, pady=4).pack(side="left")

    dlg.bind("<Return>", on_ok)
    dlg.bind("<Escape>", on_cancel)
    dlg.protocol("WM_DELETE_WINDOW", on_cancel)

    center_dark_dialog(dlg, parent)

    entry.focus_set()
    if initialvalue:
        entry.selection_range(0, "end")
        entry.icursor("end")
    dlg.wait_window()
    return result[0]
