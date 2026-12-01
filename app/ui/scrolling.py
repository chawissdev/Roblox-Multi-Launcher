"""Mouse-wheel scrolling for canvas-based scroll areas, wherever the pointer is inside them.

Binding <MouseWheel> on a Canvas only fires when the pointer is over the bare canvas, not over
the labels/checkboxes drawn on it. Instead, one application-wide handler looks up the widget
under the pointer, walks up to the registered canvas that contains it, and scrolls that.
"""

import tkinter as tk
from tkinter import ttk

# Widgets that scroll themselves (or change value) on the wheel: never hijack those.
SELF_SCROLLING_CLASSES = frozenset({"Text", "Treeview", "Listbox", "TCombobox", "Spinbox", "TSpinbox"})

_REGISTRY = {}  # canvas -> content frame inside it
_INSTALLED = set()  # Tk interpreters that already have the global handler


def wheel_steps(delta: int) -> int:
    """Convert a Windows wheel delta (120 per notch) to scroll units; small touchpad deltas still move."""
    if delta == 0:
        return 0
    steps = int(-delta / 120)
    if steps == 0:
        steps = -1 if delta > 0 else 1
    return steps


def find_scroll_target(widget, registry):
    """Return the registered canvas containing `widget`, or None (outside, or over a self-scrolling widget)."""
    while widget is not None:
        if widget in registry:
            return widget
        try:
            if widget.winfo_class() in SELF_SCROLLING_CLASSES:
                return None
        except (tk.TclError, AttributeError):
            return None
        widget = getattr(widget, "master", None)
    return None


def _on_wheel(event):
    if not isinstance(event.widget, tk.Misc):
        return  # Tk-internal widget (e.g. combobox popdown) reported by path name
    try:
        under = event.widget.winfo_containing(event.x_root, event.y_root)
    except (tk.TclError, KeyError):
        return  # pointer over a destroyed or Tk-internal widget
    canvas = find_scroll_target(under, _REGISTRY)
    if canvas is None:
        return
    content = _REGISTRY[canvas]
    try:
        if content.winfo_reqheight() > canvas.winfo_height():
            canvas.yview_scroll(wheel_steps(event.delta), "units")
    except tk.TclError:
        pass


def register_wheel_scroll(canvas, content):
    """Make the mouse wheel scroll `canvas` whenever the pointer is anywhere over it."""
    _REGISTRY[canvas] = content
    if canvas.tk not in _INSTALLED:
        canvas.bind_all("<MouseWheel>", _on_wheel, add="+")
        _INSTALLED.add(canvas.tk)
    canvas.bind("<Destroy>", lambda e: _REGISTRY.pop(canvas, None) if e.widget is canvas else None, add="+")


def make_scroll_area(parent, bg: str):
    """Vertical scroll area filling `parent`; returns (canvas, inner_frame) to pack content into."""
    canvas = tk.Canvas(parent, bg=bg, highlightthickness=0, borderwidth=0)
    scroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview, style="Minimal.Vertical.TScrollbar")
    inner = tk.Frame(canvas, bg=bg)
    win = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)
    canvas.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
    register_wheel_scroll(canvas, inner)
    return canvas, inner
