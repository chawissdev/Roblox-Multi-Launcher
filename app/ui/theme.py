"""Minimal dark theme, ttk styles, and compact UI widget factories."""

import re
import tkinter as tk
from tkinter import ttk
import urllib.parse

from app.config import THEME
from app.ui.clipboard import (
    _attach_entry_context_menu,
    _attach_universal_clipboard_shortcuts,
    install_global_entry_shortcuts,
)


def setup_minimal_styles(root: tk.Tk):
    """Configure crisp, minimal dark-mode ttk styles."""
    install_global_entry_shortcuts(root)
    style = ttk.Style(root)
    style.theme_use("clam")

    # Dark minimal Treeview (used in Server Browser)
    style.configure(
        "Minimal.Treeview",
        background=THEME["card"],
        foreground=THEME["fg"],
        fieldbackground=THEME["card"],
        rowheight=26,
        borderwidth=0,
        relief="flat",
        font=("Segoe UI", 9),
    )
    style.configure(
        "Minimal.Treeview.Heading",
        background=THEME["surface"],
        foreground=THEME["fg_dim"],
        relief="flat",
        borderwidth=0,
        padding=(6, 4),
        font=("Segoe UI", 8, "bold"),
    )
    style.map(
        "Minimal.Treeview.Heading",
        background=[("active", THEME["surface_alt"])],
        foreground=[("active", THEME["fg"])],
    )
    style.map(
        "Minimal.Treeview",
        background=[("selected", THEME["blue"])],
        foreground=[("selected", "#ffffff")],
    )

    # Dark minimal Combobox
    style.configure(
        "Minimal.TCombobox",
        fieldbackground=THEME["surface"],
        background=THEME["surface_alt"],
        foreground=THEME["fg"],
        arrowcolor=THEME["fg_dim"],
        bordercolor=THEME["border"],
        lightcolor=THEME["border"],
        darkcolor=THEME["border"],
        selectbackground=THEME["blue"],
        selectforeground="#ffffff",
        padding=3,
    )
    style.map(
        "Minimal.TCombobox",
        fieldbackground=[("readonly", THEME["surface"])],
        foreground=[("readonly", THEME["fg"])],
    )

    # Slim Dark Scrollbar
    style.configure(
        "Minimal.Vertical.TScrollbar",
        background=THEME["surface_alt"],
        troughcolor=THEME["card"],
        bordercolor=THEME["card"],
        arrowcolor=THEME["fg_dim"],
        relief="flat",
        width=10,
    )
    style.map("Minimal.Vertical.TScrollbar", background=[("active", THEME["fg_muted"])])

    root.option_add("*TCombobox*Listbox.background", THEME["surface"])
    root.option_add("*TCombobox*Listbox.foreground", THEME["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", THEME["blue"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")


def make_btn(
    parent,
    text: str,
    cmd,
    bg: str = None,
    fg: str = "#ffffff",
    bold: bool = False,
    padx: int = 9,
    pady: int = 3,
    width: int = None,
    font_size: int = 9,
) -> tk.Button:
    bg_color = bg or THEME["surface"]
    font = ("Segoe UI", font_size, "bold") if bold else ("Segoe UI", font_size)
    kwargs = {}
    if width is not None:
        kwargs["width"] = width
    return tk.Button(
        parent,
        text=text,
        command=cmd,
        bg=bg_color,
        fg=fg,
        activebackground=THEME["surface_alt"],
        activeforeground="#ffffff",
        disabledforeground=THEME["fg_muted"],
        relief="flat",
        borderwidth=0,
        cursor="hand2",
        font=font,
        padx=padx,
        pady=pady,
        **kwargs,
    )


def make_section(parent, title: str):
    """Create a slim flat section container with a subtle 1px border (no heavy padding)."""
    outer = tk.Frame(
        parent,
        bg=THEME["card"],
        highlightthickness=1,
        highlightbackground=THEME["border"],
        padx=10,
        pady=8,
    )
    outer.pack(fill="x", pady=(0, 7))
    if title:
        tk.Label(
            outer,
            text=title,
            bg=THEME["card"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 5))
    return outer


def make_entry(parent, var: tk.StringVar, width: int = 16, justify: str = "left") -> tk.Entry:
    ent = tk.Entry(
        parent,
        textvariable=var,
        width=width,
        justify=justify,
        bg=THEME["surface"],
        fg=THEME["fg"],
        insertbackground=THEME["fg"],
        relief="flat",
        highlightthickness=1,
        highlightbackground=THEME["border"],
        highlightcolor=THEME["blue"],
        font=("Segoe UI", 9),
    )
    _attach_entry_context_menu(ent, read_only=False)
    return ent


def make_check(parent, text: str, var: tk.BooleanVar, cmd=None, bg: str = None, font_size: int = 9) -> tk.Checkbutton:
    bg_color = bg or THEME["card"]
    return tk.Checkbutton(
        parent,
        text=text,
        variable=var,
        command=cmd,
        bg=bg_color,
        fg=THEME["fg"],
        activebackground=bg_color,
        activeforeground=THEME["fg"],
        selectcolor=THEME["surface"],
        font=("Segoe UI", font_size),
        cursor="hand2",
        highlightthickness=0,
    )


def make_text_readonly_copyable(text_widget: tk.Text, on_copy=None, on_clear=None):
    """Make a tk.Text read-only while supporting full mouse drag selection and EN/TH Ctrl+C/Ctrl+A."""
    _attach_universal_clipboard_shortcuts(text_widget, read_only=True)

    def on_key(event):
        if event.state & 0x4:
            if event.keycode in (67, 65):
                return None
            return "break"
        if event.keysym in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return None
        return "break"

    text_widget.bind("<KeyPress>", on_key)

    menu = tk.Menu(
        text_widget,
        tearoff=0,
        bg=THEME["surface"],
        fg=THEME["fg"],
        activebackground=THEME["blue"],
        activeforeground="#ffffff",
    )

    def copy_sel():
        try:
            text = text_widget.get("sel.first", "sel.last")
        except tk.TclError:
            text = text_widget.get("1.0", "end-1c")
        if on_copy:
            on_copy(text)

    def copy_all():
        if on_copy:
            on_copy(text_widget.get("1.0", "end-1c"))

    def select_all():
        text_widget.focus_set()
        text_widget.tag_add("sel", "1.0", "end-1c")

    menu.add_command(label="Copy Selection", command=copy_sel)
    menu.add_command(label="Copy All", command=copy_all)
    menu.add_separator()
    menu.add_command(label="Select All", command=select_all)
    if on_clear:
        menu.add_separator()
        menu.add_command(label="Clear Log", command=on_clear)

    def show_menu(event):
        text_widget.focus_set()
        menu.tk_popup(event.x_root, event.y_root)

    text_widget.bind("<Button-3>", show_menu)


def format_short_target(target: str, job_id: str = "") -> str:
    """Format a raw Roblox map URL / share link into a compact human-readable label for minimal UI."""
    raw = (target or "").strip()
    if not raw:
        return "(Not Set)"

    # Standard game URL: https://www.roblox.com/games/107573139811370/Anime-Vanguards...
    m_game = re.search(r"roblox\.com/games/(\d+)(?:/([^/?#]+))?", raw, re.IGNORECASE)
    if m_game:
        place_id = m_game.group(1)
        slug = m_game.group(2) or ""
        if slug:
            nice = urllib.parse.unquote(slug).replace("-", " ").replace("_", " ").strip()
            label = nice[:22] + ("…" if len(nice) > 22 else "")
        else:
            label = f"#{place_id}"
        if "privateServerLinkCode=" in raw or "linkCode=" in raw:
            label = f"VIP · {label}"
    elif "roblox.com/share" in raw.lower():
        m_code = re.search(r"code=([a-zA-Z0-9]+)", raw)
        code = m_code.group(1)[:6] if m_code else "link"
        label = f"Share · {code}…"
    elif raw.isdigit():
        label = f"Place #{raw}"
    else:
        label = raw[:22] + ("…" if len(raw) > 22 else "")

    if job_id:
        label += f" [{job_id[:6]}]"
    return label


def attach_tooltip(widget, text_or_fn):
    """Attach a lightweight dark hover tooltip to any Tkinter widget."""
    state = {"win": None, "after_id": None}

    def hide(_event=None):
        if state["after_id"]:
            try:
                widget.after_cancel(state["after_id"])
            except Exception:
                pass
            state["after_id"] = None
        if state["win"]:
            try:
                state["win"].destroy()
            except Exception:
                pass
            state["win"] = None

    def show():
        hide()
        txt = text_or_fn() if callable(text_or_fn) else str(text_or_fn)
        if not txt:
            return
        try:
            tw = tk.Toplevel(widget)
            tw.overrideredirect(True)
            tw.attributes("-topmost", True)
            tw.configure(bg=THEME["border"])
            lbl = tk.Label(
                tw,
                text=txt,
                bg=THEME["status_bg"],
                fg=THEME["fg"],
                font=("Segoe UI", 8),
                padx=7,
                pady=3,
            )
            lbl.pack(padx=1, pady=1)
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            tw.geometry(f"+{x}+{y}")
            state["win"] = tw
        except tk.TclError:
            pass

    def on_enter(_event):
        hide()
        state["after_id"] = widget.after(350, show)

    widget.bind("<Enter>", on_enter, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")
