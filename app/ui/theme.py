"""Minimal dark theme, ttk styles, and compact UI widget factories."""

import re
import sys
import tkinter as tk
from tkinter import ttk
import urllib.parse

from app.config import FONTS, THEME, ui_font
from app.system.win_utils import apply_dark_titlebar
from app.ui.clipboard import (
    _attach_entry_context_menu,
    _attach_universal_clipboard_shortcuts,
    install_global_entry_shortcuts,
)
from app.ui.keys import SHORTCUT_STATE, bind_right_click, shortcut_key


def _shade_hex(color: str, delta: int) -> str | None:
    """Shift a #RRGGBB hex color lighter (+delta) or darker (-delta); returns None for non-hex."""
    if not isinstance(color, str) or len(color) != 7 or not color.startswith("#"):
        return None
    try:
        r = max(0, min(255, int(color[1:3], 16) + delta))
        g = max(0, min(255, int(color[3:5], 16) + delta))
        b = max(0, min(255, int(color[5:7], 16) + delta))
        return f"#{r:02x}{g:02x}{b:02x}"
    except ValueError:
        return None


def setup_minimal_styles(root: tk.Tk):
    """Configure crisp, minimal dark-mode ttk styles."""
    install_global_entry_shortcuts(root)
    style = ttk.Style(root)
    style.theme_use("clam")
    _style_treeview(style)
    _style_combobox(style)
    _style_scrollbar(style)

    root.option_add("*TCombobox*Listbox.background", THEME["surface"])
    root.option_add("*TCombobox*Listbox.foreground", THEME["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", THEME["blue"])
    root.option_add("*TCombobox*Listbox.selectForeground", THEME["white"])


def _style_treeview(style: ttk.Style):
    # Dark minimal Treeview (borderless clam layout so no bright white outline appears)
    try:
        style.layout("Minimal.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    except tk.TclError:
        pass
    style.configure(
        "Minimal.Treeview",
        background=THEME["card"],
        foreground=THEME["fg"],
        fieldbackground=THEME["card"],
        bordercolor=THEME["card"],
        lightcolor=THEME["card"],
        darkcolor=THEME["card"],
        rowheight=26,
        borderwidth=0,
        relief="flat",
        font=FONTS["base"],
    )
    style.configure(
        "Minimal.Treeview.Heading",
        background=THEME["surface"],
        foreground=THEME["fg_dim"],
        bordercolor=THEME["surface"],
        lightcolor=THEME["surface"],
        darkcolor=THEME["surface"],
        relief="flat",
        borderwidth=0,
        padding=(6, 4),
        font=FONTS["sm_bold"],
    )
    style.map(
        "Minimal.Treeview.Heading",
        background=[("active", THEME["surface_alt"])],
        foreground=[("active", THEME["fg"])],
    )
    style.map(
        "Minimal.Treeview",
        background=[("selected", THEME["blue"])],
        foreground=[("selected", THEME["white"])],
    )


def _style_combobox(style: ttk.Style):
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
        selectforeground=THEME["white"],
        padding=3,
    )
    style.map(
        "Minimal.TCombobox",
        fieldbackground=[("disabled", THEME["card"]), ("readonly", THEME["surface"])],
        foreground=[("disabled", THEME["fg_muted"]), ("readonly", THEME["fg"])],
        background=[("disabled", THEME["card"]), ("active", THEME["surface_alt"])],
        arrowcolor=[("disabled", THEME["border"]), ("active", THEME["fg"])],
    )


def _style_scrollbar(style: ttk.Style):
    # Slim Flat Dark Scrollbar (no harsh white clam borders or clunky arrow boxes)
    try:
        style.layout(
            "Minimal.Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [
                            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
                        ],
                    },
                )
            ],
        )
    except tk.TclError:
        pass
    style.configure(
        "Minimal.Vertical.TScrollbar",
        background=THEME["surface_alt"],
        troughcolor=THEME["card"],
        bordercolor=THEME["card"],
        lightcolor=THEME["surface_alt"],
        darkcolor=THEME["surface_alt"],
        arrowcolor=THEME["fg_dim"],
        gripcount=0,
        relief="flat",
        borderwidth=0,
        width=9,
    )
    style.map(
        "Minimal.Vertical.TScrollbar",
        background=[("active", THEME["fg_muted"]), ("pressed", THEME["fg_dim"])],
        lightcolor=[("active", THEME["fg_muted"]), ("pressed", THEME["fg_dim"])],
        darkcolor=[("active", THEME["fg_muted"]), ("pressed", THEME["fg_dim"])],
    )


class FlatButton(tk.Label):
    """macOS stand-in for tk.Button: the native Aqua button ignores `bg`/`activebackground`; a Label does not.

    Takes the same options as the tk.Button calls in this app, `command` included, and has `invoke()`.
    - **Pressed look:** while pressed it uses `activebackground`/`activeforeground`, like tk.Button.
    - **Click:** fires on release over the button; pressing then leaving cancels it.
    - **Keyboard:** Space or Return fires it when it has keyboard focus.
    - **Disabled:** shows `disabledforeground` and ignores clicks.
    Its bindings live on its own bindtag, so `unbind("<Enter>")` on the widget cannot remove them.
    """

    _TAG = "FlatButton"

    def __init__(self, master=None, cnf=None, **kw):
        kw = dict(cnf or {}, **kw)
        self._command = kw.pop("command", None)
        self._pressed = False
        super().__init__(master, **kw)
        tags = list(self.bindtags())
        self.bindtags((tags[0], self._TAG, *tags[1:]))
        if not self.bind_class(self._TAG):
            self.bind_class(self._TAG, "<ButtonPress-1>", lambda e: e.widget._press(True))
            self.bind_class(self._TAG, "<ButtonRelease-1>", lambda e: e.widget._release(e))
            self.bind_class(self._TAG, "<Enter>", lambda e: e.widget._hover_pressed(True))
            self.bind_class(self._TAG, "<Leave>", lambda e: e.widget._hover_pressed(False))
            self.bind_class(self._TAG, "<KeyPress-space>", lambda e: e.widget.invoke())
            self.bind_class(self._TAG, "<Return>", lambda e: e.widget.invoke())

    def _enabled(self) -> bool:
        return str(super().cget("state")) != "disabled"

    def _press(self, down: bool) -> None:
        self._pressed = down and self._enabled()
        if self._pressed:
            super().configure(state="active")

    def _hover_pressed(self, inside: bool) -> None:
        """Pointer left/re-entered while the button is held: drop/restore the pressed look."""
        if self._pressed and self._enabled():
            super().configure(state="active" if inside else "normal")

    def _release(self, event) -> None:
        was_pressed, self._pressed = self._pressed, False
        if str(super().cget("state")) == "active":
            super().configure(state="normal")
        mapped = self.winfo_ismapped()
        width = self.winfo_width() if mapped else self.winfo_reqwidth()
        height = self.winfo_height() if mapped else self.winfo_reqheight()
        inside = 0 <= event.x < width and 0 <= event.y < height
        if was_pressed and inside:
            self.invoke()

    def invoke(self):
        """Run `command` like tk.Button.invoke(): nothing when disabled."""
        if self._enabled() and callable(self._command):
            return self._command()
        return None

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, str):  # query form: configure("command")
            if cnf == "command":
                return ("command", "command", "Command", "", self._command)
            return super().configure(cnf)
        if cnf is None and not kw:
            return super().configure()
        kw = dict(cnf or {}, **kw)
        if "command" in kw:
            self._command = kw.pop("command")
        return super().configure(**kw) if kw else None

    config = configure

    def cget(self, key):
        if key == "command":
            return self._command
        return super().cget(key)

    __getitem__ = cget

    def __setitem__(self, key, value):
        self.configure({key: value})


# macOS draws tk.Button natively and ignores its colors, so buttons there are FlatButtons.
USE_FLAT_BUTTONS = sys.platform == "darwin"


def ButtonWidget(*args, **kwargs):  # noqa: N802 - stands in for the tk.Button class
    """tk.Button on Windows (unchanged), FlatButton on macOS."""
    return (FlatButton if USE_FLAT_BUTTONS else tk.Button)(*args, **kwargs)


def make_btn(
    parent,
    text: str,
    cmd,
    bg: str = None,
    fg: str = THEME["white"],
    bold: bool = False,
    padx: int = 9,
    pady: int = 3,
    width: int = None,
    font_size: int = 9,
) -> tk.Button:
    bg_color = bg or THEME["surface"]
    active_bg = _shade_hex(bg_color, 24) or THEME["surface_alt"]
    font = ui_font(font_size, "bold") if bold else ui_font(font_size)
    kwargs = {}
    if width is not None:
        kwargs["width"] = width
    btn = ButtonWidget(
        parent,
        text=text,
        command=cmd,
        bg=bg_color,
        fg=fg,
        activebackground=active_bg,
        activeforeground=fg if fg != THEME["fg_muted"] else THEME["white"],
        disabledforeground=THEME["fg_muted"],
        relief="flat",
        borderwidth=0,
        cursor="hand2",
        font=font,
        padx=padx,
        pady=pady,
        **kwargs,
    )

    hover_state = {"restore": None, "shown": None}

    def on_enter(_event):
        try:
            if str(btn.cget("state")) == "disabled":
                return
            cur = str(btn.cget("bg"))
            if hover_state["shown"] and cur.lower() == hover_state["shown"].lower():
                return
            hov = _shade_hex(cur, 16)
            act = _shade_hex(cur, 28)
            if hov:
                hover_state["restore"] = cur
                hover_state["shown"] = hov
                btn.configure(bg=hov, activebackground=act or hov)
        except tk.TclError:
            pass

    def on_leave(_event):
        try:
            if hover_state["shown"] and hover_state["restore"]:
                cur = str(btn.cget("bg"))
                # Only revert if external state code didn't change the button's bg while hovered
                if cur.lower() == hover_state["shown"].lower():
                    rest = hover_state["restore"]
                    btn.configure(bg=rest, activebackground=_shade_hex(rest, 24) or THEME["surface_alt"])
        except tk.TclError:
            pass
        finally:
            hover_state["restore"] = None
            hover_state["shown"] = None

    btn._hover_state = hover_state
    btn.bind("<Enter>", on_enter, add="+")
    btn.bind("<Leave>", on_leave, add="+")
    return btn


def set_btn_colors(btn: tk.Button, bg: str, fg: str | None = None, **extra) -> None:
    """Update a make_btn button's colors along with matching active hues so presses never flash stale colors."""
    active_bg = _shade_hex(bg, 24) or THEME["surface_alt"]
    cfg = {"bg": bg, "activebackground": active_bg}
    if fg is not None:
        cfg["fg"] = fg
        cfg["activeforeground"] = fg if fg != THEME["fg_muted"] else THEME["white"]
    cfg.update(extra)
    hover_state = getattr(btn, "_hover_state", None)
    if isinstance(hover_state, dict):
        hover_state["restore"] = None
        hover_state["shown"] = None
    btn.configure(**cfg)


def set_busy(btn: tk.Button, busy: bool, busy_text: str = "Loading…") -> None:
    """Show a disabled 'working' label on a button while background work runs, then restore it.

    Safe to call repeatedly and after the button is destroyed. The original text, fill and
    disabled-text color are remembered on the first busy=True call and restored on busy=False.

    Two looks, both readable (the default muted disabled text is near-invisible on blue):
    - working (busy_text differs from the label, e.g. "Fetching…"): darker fill + light label;
    - merely unavailable (label unchanged, e.g. Save while Verify runs): neutral grey button.
    A fill changed by other code while busy is kept rather than overwritten on restore.
    """
    try:
        if busy:
            if not isinstance(getattr(btn, "_busy_state", None), dict):
                bg = str(btn.cget("bg"))
                text = btn.cget("text")
                if busy_text != text:
                    busy_bg, busy_fg = _shade_hex(bg, -28) or bg, THEME["slate_light"]
                else:
                    busy_bg, busy_fg = THEME["surface_alt"], THEME["fg_dim"]
                btn._busy_state = {
                    "text": text,
                    "disabledforeground": str(btn.cget("disabledforeground")),
                    "bg": bg,
                    "busy_bg": busy_bg,
                }
                btn.configure(bg=busy_bg, disabledforeground=busy_fg)
            btn.configure(state="disabled", text=busy_text)
        else:
            st = getattr(btn, "_busy_state", None)
            if isinstance(st, dict):
                del btn._busy_state
                cfg = {"text": st["text"], "disabledforeground": st["disabledforeground"]}
                if str(btn.cget("bg")).lower() == st["busy_bg"].lower():
                    cfg["bg"] = st["bg"]
                btn.configure(**cfg)
            btn.configure(state="normal")
    except tk.TclError:
        pass


_NUMBER_RE = {False: re.compile(r"[0-9]*"), True: re.compile(r"[0-9]*\.?[0-9]*")}


def is_valid_number_text(text: str, max_len: int = 4, allow_decimal: bool = False) -> bool:
    """True if `text` is an acceptable in-progress value for a small numeric field.

    Empty is allowed (the user is clearing the field); only ASCII digits count, because
    str.isdigit() also accepts Thai digits like '๕' that the settings parsers do not expect.
    """
    if text == "":
        return True
    return len(text) <= max_len and _NUMBER_RE[allow_decimal].fullmatch(text) is not None


def restrict_number_entry(entry: tk.Entry, max_len: int = 4, allow_decimal: bool = False) -> None:
    """Reject keystrokes that would make `entry` anything but a short number (validated as you type).

    Values set through the entry's textvariable are not validated, so saved settings still load.
    """
    vcmd = (entry.register(lambda proposed: is_valid_number_text(proposed, max_len, allow_decimal)), "%P")
    entry.configure(validate="key", validatecommand=vcmd)


def fit_dialog_height(dlg: tk.Toplevel) -> None:
    """Keep a width-resizable dialog's height equal to its content after the content changes.

    Before the user widens the dialog, Tk's natural sizing is restored (geometry ""), so the
    dialog shrinks/grows with its content as before. Once widened, the user's width is kept and
    only the height is refitted. The minimum size is always the content's natural size.
    """
    try:
        dlg.update_idletasks()
        req_w, req_h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        dlg.minsize(req_w, req_h)
        if not dlg.winfo_ismapped():
            return
        cur_w = dlg.winfo_width()
        if cur_w > req_w + 1:
            dlg.geometry(f"{cur_w}x{req_h}")
        else:
            dlg.geometry("")
    except tk.TclError:
        pass


def elide_text(font, text: str, avail_px: int) -> str:
    """Shorten `text` with a trailing '…' so it fits `avail_px` pixels in `font` (tkinter.font.Font)."""
    if avail_px <= 12 or not text or font.measure(text) <= avail_px:
        return text
    lo, hi, best = 1, len(text), "…"
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid].rstrip() + "…"
        if font.measure(cand) <= avail_px:
            best, lo = cand, mid + 1
        else:
            hi = mid - 1
    return best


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
            font=FONTS["sm_bold"],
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
        disabledbackground=THEME["card"],
        disabledforeground=THEME["fg_muted"],
        readonlybackground=THEME["card"],
        insertbackground=THEME["fg"],
        relief="flat",
        highlightthickness=1,
        highlightbackground=THEME["border"],
        highlightcolor=THEME["blue"],
        font=FONTS["base"],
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
        font=ui_font(font_size),
        cursor="hand2",
        highlightthickness=0,
    )


def make_text_readonly_copyable(text_widget: tk.Text, on_copy=None, on_clear=None):
    """Make a tk.Text read-only while supporting full mouse drag selection and EN/TH Ctrl+C/Ctrl+A."""
    _attach_universal_clipboard_shortcuts(text_widget, read_only=True)

    def on_key(event):
        if event.state & SHORTCUT_STATE:  # Ctrl (Cmd on macOS)
            if shortcut_key(event) in ("c", "a"):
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
        activeforeground=THEME["white"],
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

    bind_right_click(text_widget, show_menu)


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


def center_dark_dialog(dlg: tk.Toplevel, parent) -> None:
    """Center a modal Toplevel over `parent` (clamped on screen) and enforce Windows dark titlebar."""
    dlg.update_idletasks()
    dw = dlg.winfo_reqwidth()
    dh = dlg.winfo_reqheight()
    try:
        sw = dlg.winfo_screenwidth()
        sh = dlg.winfo_screenheight()
        if parent is not None and parent.winfo_viewable() and parent.winfo_width() > 1:
            px = parent.winfo_rootx() + (parent.winfo_width() - dw) // 2
            py = parent.winfo_rooty() + (parent.winfo_height() - dh) // 2
        else:
            px = (sw - dw) // 2
            py = (sh - dh) // 2
        px = max(8, min(px, max(8, sw - dw - 8)))
        py = max(8, min(py, max(8, sh - dh - 40)))
        dlg.geometry(f"+{px}+{py}")
    except tk.TclError:
        pass
    apply_dark_titlebar(dlg)
    dlg.bind("<Map>", lambda _e: apply_dark_titlebar(dlg), add="+")


def disable_unavailable(widget, reason: str):
    """Grey out a control this OS cannot support, with `reason` as its only tooltip ("" changes nothing)."""
    if not reason:
        return
    widget.configure(state="disabled", cursor="")
    widget.unbind("<Enter>")  # drop the normal tooltip and hover effect so only the reason shows
    attach_tooltip(widget, reason)


def hide_unavailable(widget, reason: str) -> bool:
    """Remove a packed or gridded control this OS cannot support ("" changes nothing). True if hidden."""
    if not reason:
        return False
    if widget.winfo_manager() == "grid":
        widget.grid_remove()
    else:
        widget.pack_forget()
    return True


def attach_tooltip(widget, text_or_fn, delay_ms: int = 350):
    """Attach a lightweight dark hover tooltip clamped to screen bounds."""
    state = {"win": None, "after_id": None}

    def hide(_event=None):
        if state["after_id"]:
            try:
                widget.after_cancel(state["after_id"])
            except Exception:  # timer already fired, or Tk is gone
                pass
            state["after_id"] = None
        if state["win"]:
            try:
                state["win"].destroy()
            except Exception:  # tooltip already destroyed
                pass
            state["win"] = None

    def show():
        hide()
        try:
            if not widget.winfo_exists():
                return
        except tk.TclError:
            return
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
                font=FONTS["sm"],
                padx=7,
                pady=4,
                wraplength=360,
                justify="left",
            )
            lbl.pack(padx=1, pady=1)
            tw.update_idletasks()
            tw_w = tw.winfo_reqwidth()
            tw_h = tw.winfo_reqheight()
            sw = widget.winfo_screenwidth()
            sh = widget.winfo_screenheight()
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            if x + tw_w + 6 > sw:
                x = max(4, sw - tw_w - 6)
            if y + tw_h + 6 > sh:
                y = max(4, widget.winfo_rooty() - tw_h - 4)
            tw.geometry(f"+{max(4, x)}+{max(4, y)}")
            state["win"] = tw
        except tk.TclError:
            pass

    def on_enter(_event):
        hide()
        state["after_id"] = widget.after(delay_ms, show)

    widget.bind("<Enter>", on_enter, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")
    widget.bind("<Destroy>", hide, add="+")
