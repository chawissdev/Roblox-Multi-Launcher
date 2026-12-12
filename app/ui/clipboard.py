"""Universal EN/TH clipboard shortcuts and right-click context menu for Tkinter inputs."""

import tkinter as tk

from app.config import THEME
from app.ui.keys import bind_right_click, shortcut_key, shortcut_sequence


def _attach_universal_clipboard_shortcuts(widget, read_only: bool = False):
    """
    Make Ctrl+C / Ctrl+V / Ctrl+X / Ctrl+A (Cmd on macOS) work even when the
    user's keyboard layout is switched to Thai (or any non-Latin layout),
    because Tkinter keysyms change with keyboard layout while virtual keycodes
    (Windows 67=C, 86=V, 88=X, 65=A; see app.ui.keys) stay constant.
    """
    def on_ctrl_key(event):
        key = shortcut_key(event)
        if key == "c":  # Ctrl+C
            widget.event_generate("<<Copy>>")
            return "break"
        if key == "a":  # Ctrl+A
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
                widget.mark_set("insert", "1.0")
                widget.see("insert")
            elif isinstance(widget, tk.Entry):
                widget.selection_range(0, "end")
                widget.icursor("end")
            return "break"
        if not read_only:
            if key == "v":  # Ctrl+V
                widget.event_generate("<<Paste>>")
                return "break"
            if key == "x":  # Ctrl+X
                widget.event_generate("<<Cut>>")
                return "break"
        return None

    widget.bind(shortcut_sequence(), on_ctrl_key)


def install_global_entry_shortcuts(root: tk.Misc):
    """Enable EN/TH Ctrl+A/C/V/X (Cmd on macOS) on every tk.Entry across the app (including built-in dialogs)."""
    def on_entry_ctrl(event):
        w = event.widget
        if not isinstance(w, tk.Entry):
            return None
        key = shortcut_key(event)
        if key == "c":  # Ctrl+C
            w.event_generate("<<Copy>>")
            return "break"
        if key == "a":  # Ctrl+A
            w.selection_range(0, "end")
            w.icursor("end")
            return "break"
        state = str(w.cget("state"))
        if state not in ("readonly", "disabled"):
            if key == "v":  # Ctrl+V
                w.event_generate("<<Paste>>")
                return "break"
            if key == "x":  # Ctrl+X
                w.event_generate("<<Cut>>")
                return "break"
        return None

    root.bind_class("Entry", shortcut_sequence(), on_entry_ctrl)


def _attach_entry_context_menu(entry: tk.Entry, read_only: bool = False):
    """Add right-click Copy / Paste / Cut / Select All menu to a tk.Entry."""
    _attach_universal_clipboard_shortcuts(entry, read_only=read_only)
    menu = tk.Menu(
        entry,
        tearoff=0,
        bg=THEME["surface"],
        fg=THEME["fg"],
        activebackground=THEME["blue"],
        activeforeground=THEME["white"],
    )

    def _is_hidden() -> bool:
        """A password/cookie field (show="*"): its real text must never reach the clipboard."""
        try:
            return bool(entry.cget("show"))
        except tk.TclError:
            return True

    def copy_text():
        if _is_hidden():
            return
        try:
            if entry.selection_present():
                text = entry.selection_get()
            else:
                text = entry.get()
            entry.clipboard_clear()
            entry.clipboard_append(text)
        except tk.TclError:
            pass

    def select_all():
        entry.focus_set()
        entry.selection_range(0, "end")
        entry.icursor("end")

    def _is_editable() -> bool:
        try:
            return str(entry.cget("state")) not in ("readonly", "disabled")
        except tk.TclError:
            return False

    menu.add_command(label="Copy", command=copy_text)
    copy_idx = menu.index("end")
    cut_idx = None
    paste_idx = None
    if not read_only:
        menu.add_command(
            label="Cut",
            command=lambda: entry.event_generate("<<Cut>>") if _is_editable() and not _is_hidden() else None,
        )
        cut_idx = menu.index("end")
        menu.add_command(label="Paste", command=lambda: entry.event_generate("<<Paste>>") if _is_editable() else None)
        paste_idx = menu.index("end")
    menu.add_separator()
    menu.add_command(label="Select All", command=select_all)

    def show_menu(event):
        editable = _is_editable()
        hidden = _is_hidden()
        menu.entryconfigure(copy_idx, state="disabled" if hidden else "normal")
        if cut_idx is not None:
            menu.entryconfigure(cut_idx, state="normal" if editable and not hidden else "disabled")
        if paste_idx is not None:
            menu.entryconfigure(paste_idx, state="normal" if editable else "disabled")
        entry.focus_set()
        menu.tk_popup(event.x_root, event.y_root)

    bind_right_click(entry, show_menu)

