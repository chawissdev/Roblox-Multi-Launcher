"""Window visibility helper used to pause background polling while nobody is looking."""

import tkinter as tk


def is_hidden(window) -> bool:
    """True if a Tk window is minimized, withdrawn, not mapped, or already destroyed."""
    try:
        return window.state() in ("iconic", "withdrawn") or not window.winfo_viewable()
    except tk.TclError:
        return True
