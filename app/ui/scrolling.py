"""Mouse-wheel scrolling for canvas-based scroll areas, wherever the pointer is inside them.

Binding <MouseWheel> on a Canvas only fires when the pointer is over the bare canvas, not over
the labels/checkboxes drawn on it. Instead, one application-wide handler looks up the widget
under the pointer, walks up to the registered canvas that contains it, and scrolls that.
"""

import sys
import tkinter as tk
from tkinter import ttk

# Widgets that scroll themselves (or change value) on the wheel: never hijack those.
SELF_SCROLLING_CLASSES = frozenset({"Text", "Treeview", "Listbox", "TCombobox", "Spinbox", "TSpinbox"})

_REGISTRY = {}  # canvas -> content frame inside it
_INSTALLED = set()  # Tk interpreters that already have the global handler


def wheel_steps(delta: int, platform: str | None = None) -> int:
    """Convert a Windows wheel delta (120 per notch) to scroll units; small touchpad deltas still move.

    macOS Tk 8.6 reports the wheel in lines (about +-1 per notch, more for a fast trackpad swipe), so
    there the delta is the step count; Tk 8.7+/9 uses multiples of 120 on every OS, handled as on Windows.
    """
    if delta == 0:
        return 0
    if (platform or sys.platform) == "darwin" and abs(delta) < 120:
        return -int(delta)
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


def update_clamped_scrollregion(canvas, content):
    """
    Keep `canvas` scrollregion at least as tall as the visible viewport and snap to the
    top whenever `content` fits without overflowing. Prevents Tkinter's Canvas from
    scrolling into negative Y and avoids redundant redraws during window resize.
    """
    try:
        cw = max(1, canvas.winfo_width())
        ch = max(1, canvas.winfo_height())
        rw = max(cw, content.winfo_reqwidth())
        rh = content.winfo_reqheight()
        region = (0, 0, rw, max(ch, rh))
        if getattr(canvas, "_last_scrollregion", None) != region:
            canvas._last_scrollregion = region
            canvas.configure(scrollregion=region)
        if rh <= ch:
            yv = canvas.yview() if hasattr(canvas, "yview") else None
            if not yv or yv[0] != 0.0:
                canvas.yview_moveto(0.0)
    except tk.TclError:
        pass


def schedule_clamped_scrollregion(canvas, content):
    """Coalesce rapid <Configure> bursts (e.g. window resize) into a single idle update."""
    if getattr(canvas, "_scroll_update_pending", False):
        return
    canvas._scroll_update_pending = True

    def _run():
        canvas._scroll_update_pending = False
        update_clamped_scrollregion(canvas, content)

    try:
        canvas.after_idle(_run)
    except tk.TclError:
        canvas._scroll_update_pending = False


def make_clamped_yview(canvas, content):
    """Return a scrollbar command that never scrolls when `content` fits inside `canvas`."""
    def _yview(*args):
        try:
            if content.winfo_reqheight() <= canvas.winfo_height():
                yv = canvas.yview() if hasattr(canvas, "yview") else None
                if not yv or yv[0] != 0.0:
                    canvas.yview_moveto(0.0)
                return
            canvas.yview(*args)
        except tk.TclError:
            pass

    return _yview


def register_wheel_scroll(canvas, content, scrollbar=None):
    """Make the mouse wheel scroll `canvas` cleanly from anywhere over it (including its scrollbar)."""
    _REGISTRY[canvas] = content
    if scrollbar is not None:
        scrollbar.configure(command=make_clamped_yview(canvas, content))
        # Intercept wheel events on the scrollbar itself so Tk's built-in TScrollbar
        # binding never scrolls a non-overflowing canvas into negative Y.
        def _on_sb_wheel(event):
            try:
                if content.winfo_reqheight() > canvas.winfo_height():
                    canvas.yview_scroll(wheel_steps(event.delta), "units")
                elif canvas.yview()[0] != 0.0:
                    canvas.yview_moveto(0.0)
            except tk.TclError:
                pass
            return "break"

        scrollbar.bind("<MouseWheel>", _on_sb_wheel)
    if canvas.tk not in _INSTALLED:
        canvas.bind_all("<MouseWheel>", _on_wheel, add="+")
        _INSTALLED.add(canvas.tk)
    canvas.bind("<Destroy>", lambda e: _REGISTRY.pop(canvas, None) if e.widget is canvas else None, add="+")


def make_scroll_area(parent, bg: str):
    """Vertical scroll area filling `parent`; returns (canvas, inner_frame) to pack content into."""
    canvas = tk.Canvas(parent, bg=bg, highlightthickness=0, borderwidth=0, width=1)
    scroll = ttk.Scrollbar(parent, orient="vertical", style="Minimal.Vertical.TScrollbar")
    inner = tk.Frame(canvas, bg=bg)
    win = canvas.create_window((0, 0), window=inner, anchor="nw")
    canvas.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    inner.bind("<Configure>", lambda _e: schedule_clamped_scrollregion(canvas, inner))

    last_w = [0]

    def _on_canvas_cfg(e):
        if e.width != last_w[0]:
            last_w[0] = e.width
            canvas.itemconfigure(win, width=e.width)
        schedule_clamped_scrollregion(canvas, inner)

    canvas.bind("<Configure>", _on_canvas_cfg)
    register_wheel_scroll(canvas, inner, scrollbar=scroll)
    return canvas, inner


def guard_combo_wheel(cb, canvas, body):
    """Make the mouse wheel over a combobox scroll the tab instead of changing the combobox's value."""

    def _on_cb_wheel(event):
        try:
            if body.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(wheel_steps(event.delta), "units")
        except tk.TclError:
            pass
        return "break"

    cb.bind("<MouseWheel>", _on_cb_wheel)
