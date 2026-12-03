"""Dark-themed modal text input dialog with EN/TH clipboard shortcuts and right-click menu."""

import tkinter as tk

from app.config import THEME
from app.system.win_utils import apply_dark_titlebar
from app.ui.theme import make_btn, make_entry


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
        font=("Segoe UI", 9),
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

    # Center over parent (or screen if parent is not mapped yet at startup)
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
    apply_dark_titlebar(dlg)
    dlg.bind("<Map>", lambda _e: apply_dark_titlebar(dlg), add="+")

    entry.focus_set()
    if initialvalue:
        entry.selection_range(0, "end")
        entry.icursor("end")
    dlg.wait_window()
    return result[0]
