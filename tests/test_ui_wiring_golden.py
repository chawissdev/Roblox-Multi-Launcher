"""Golden test for how the UI is wired, written before splitting the long UI builders (code-quality Phase 4).

`test_ui_tree_golden` pins what every widget looks like and where it sits. This test pins what the
widgets are connected to, which a split can break without changing the look:
- per widget: event bindings and bind tags, `command`-style options, the variables it uses (shared
  variables keep the same `<vN>` label), menu entries, Treeview columns and tags, Text tags;
- per variable: its value and its traces;
- per window: title, `wm protocol` handlers, resizable, min size, grab;
- which widgets and variables each window or view object keeps as attributes (`self.foo_btn`).

Callbacks are recorded by name (`_on_click`, `<lambda>`); Tk's per-process numbers are dropped.

Windows covered: the main window (all five tabs), the account dialog (add and edit), the resource
monitor, the macro step dialog (every scenario of test_step_dialog_golden), and the hotkey dialog,
including what it shows for a few key presses and what it returns.

Regenerate on purpose only:  python -m tests.test_ui_wiring_golden --regenerate
"""

import json
import pathlib
import re
import sys
import tempfile
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

import app.config as app_config
from tests import test_step_dialog_golden as step_golden
from tests import test_ui_ux_regressions as ui_tests
from tests.test_ui_tree_golden import ACCOUNTS, first_difference, widget_tree

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "ui_wiring.json"

COMMAND_OPTIONS = (
    "command", "xscrollcommand", "yscrollcommand", "validatecommand", "invalidcommand", "postcommand",
    "validate", "textvariable", "variable", "listvariable", "onvalue", "offvalue", "value", "takefocus",
    "exportselection", "selectcolor", "indicatoron", "tearoff",
)  # fmt: skip
MENU_ENTRY_OPTIONS = ("label", "command", "accelerator", "variable", "value", "onvalue", "offvalue", "state", "underline", "foreground", "background")


class _Normaliser:
    """Replaces per-process Tk names with stable labels, numbered in the order they are first seen."""

    def __init__(self, top):
        self.top = str(top)
        self.vars: dict[str, str] = {}
        self.images: dict[str, str] = {}
        self.checks: dict[str, str] = {}

    def _check_name(self, m) -> str:
        # Python 3.13 names checkbuttons "!checkbutton-<process-wide counter>".
        return self.checks.setdefault(m.group(0), f"!checkbutton~{len(self.checks) + 1}")

    def var(self, name: str) -> str:
        return self.vars.setdefault(name, f"<v{len(self.vars) + 1}>")

    def __call__(self, value) -> str:
        s = str(value)
        s = re.sub(r"PY_VAR\d+", lambda m: self.var(m.group(0)), s)
        s = re.sub(r"pyimage\d+", lambda m: self.images.setdefault(m.group(0), f"<img{len(self.images) + 1}>"), s)
        # tkinter names callbacks "<id><function name>"; keep the name.
        s = re.sub(r"\b\d{6,}(?=[A-Za-z_<])", "", s)
        s = re.sub(r"!checkbutton-\d+", self._check_name, s)
        if self.top != ".":
            s = s.replace(self.top, "<top>")
        return s

    def path(self, w) -> str:
        p = str(w)
        if p == self.top:
            return "<top>"
        p = p[len(self.top):] if self.top != "." and p.startswith(self.top) else p
        return re.sub(r"!checkbutton-\d+", self._check_name, p)


def _safe(fn, default=None):
    try:
        return fn()
    except (tk.TclError, ValueError, AttributeError):
        return default


def _widget_wiring(w, norm: _Normaliser) -> dict:
    out: dict = {}
    seqs = sorted(w.bind())
    if seqs:
        out["bind"] = {s: norm(w.bind(s)) for s in seqs}
    tags = [norm(t) if t != str(w) else "<self>" for t in w.bindtags()]
    default_tags = ["<self>", w.winfo_class(), norm(str(w.winfo_toplevel())), "all"]
    if tags != default_tags:
        out["bindtags"] = tags
    opts = {}
    for key in COMMAND_OPTIONS:
        value = _safe(lambda key=key: w.cget(key))
        if value is not None and str(value) != "":
            opts[key] = norm(value)
    if opts:
        out["opts"] = opts
    cls = w.winfo_class()
    if cls == "Menu":
        end = _safe(lambda: w.index("end"))
        entries = []
        for i in range(0 if end is None else end + 1):
            entry = {"type": w.type(i)}
            for key in MENU_ENTRY_OPTIONS:
                value = _safe(lambda key=key: w.entrycget(i, key))
                if value is not None and str(value) != "":
                    entry[key] = norm(value)
            entries.append(entry)
        out["menu"] = entries
    elif cls == "Treeview":
        cols = ["#0", *w.tk.splitlist(w.cget("columns"))]
        out["columns"] = {
            c: {
                "heading": {k: norm(v) for k, v in sorted(w.heading(c).items()) if k != "image"},
                "column": {k: norm(v) for k, v in sorted(w.column(c).items())},
            }
            for c in cols
        }
        tag_names = sorted(_safe(lambda: w.tk.splitlist(w.tk.call(w._w, "tag", "names")), []))
        out["tags"] = {
            t: {
                "cfg": {k: norm(v) for k, v in sorted(w.tag_configure(t).items()) if str(v) != ""},
                "bind": {s: norm(w.tag_bind(t, s)) for s in sorted(w.tk.splitlist(w.tk.call(w._w, "tag", "bind", t)))},
            }
            for t in tag_names
        }
    elif cls == "Text":
        out["tags"] = {
            t: {k: norm(v[-1]) for k, v in sorted(w.tag_configure(t).items()) if str(v[-1]) != ""}
            for t in w.tag_names()
        }
    elif cls == "Canvas":
        out["items"] = [[w.type(i), norm(_safe(lambda i=i: w.itemcget(i, "window"), ""))] for i in w.find_all()]
    if isinstance(w, ttk.Widget):
        state = _safe(lambda: [str(s) for s in w.state()], [])
        if state:
            out["ttk_state"] = sorted(state)
    return out


def wiring(top) -> dict:
    """Bindings, commands, variables and window settings of `top` and every widget inside it."""
    norm = _Normaliser(top)
    widgets = {}

    def walk(w):
        info = _widget_wiring(w, norm)
        if info:
            widgets[norm.path(w)] = info
        for ch in w.winfo_children():
            walk(ch)

    walk(top)
    window = {
        "title": _safe(lambda: top.title()),
        "protocols": {p: norm(top.protocol(p)) for p in sorted(top.protocol())},
        "resizable": list(_safe(lambda: top.resizable(), ())),
        "minsize": list(_safe(lambda: top.minsize(), ())),
        "grab": norm.path(top.grab_current()) if top.grab_current() is not None else None,
    }
    return {"window": window, "widgets": widgets, "_norm": norm}


def _describe(value, norm: _Normaliser, depth: int = 0):
    if isinstance(value, tk.Misc):
        return "W:" + norm.path(value)
    if isinstance(value, tk.Variable):
        return f"V:{norm.var(str(value))}"
    if depth < 2 and isinstance(value, (list, tuple)):
        items = [_describe(v, norm, depth + 1) for v in value]
        return items if any(i is not None for i in items) else None
    if depth < 2 and isinstance(value, dict):
        items = {str(k): _describe(v, norm, depth + 1) for k, v in value.items()}
        return {k: v for k, v in items.items() if v is not None} or None
    return None


def attribute_map(obj, norm: _Normaliser) -> dict:
    """Which widgets and variables `obj` keeps as attributes."""
    out = {}
    for key in sorted(vars(obj)):
        if key.startswith("_tk") or key in ("master", "tk", "children", "widgetName"):
            continue
        d = _describe(vars(obj)[key], norm)
        if d is not None:
            out[key] = d
    return out


def _flatten(value) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten(v) for v in value)
    return str(value)


def variable_report(top, norm: _Normaliser) -> dict:
    """Value and traces of every variable seen so far."""
    out = {}
    for name, label in sorted(list(norm.vars.items()), key=lambda kv: int(kv[1][2:-1])):
        traces = _safe(lambda name=name: top.tk.splitlist(top.tk.call("trace", "info", "variable", name)), [])
        out[label] = {
            "value": norm(_safe(lambda name=name: top.tk.globalgetvar(name), "<unset>")),
            "traces": sorted(norm(_flatten(t)) for t in traces),
        }
    return out


def record_window(top, *objects) -> dict:
    """Wiring of `top`, the attributes of `top` and `objects`, then the variables they use."""
    rec = wiring(top)
    norm = rec.pop("_norm")
    rec["attributes"] = {type(o).__name__: attribute_map(o, norm) for o in (top, *objects)}
    rec["variables"] = variable_report(top, norm)
    return rec


def _grab_toplevel(root, cls, then):
    def poll():
        top = next((w for w in root.winfo_children() if isinstance(w, cls) and w.winfo_exists()), None)
        if top is None:
            root.after(20, poll)
            return
        top.update()
        then(top)

    root.after(30, poll)


def _record_step_dialogs(root) -> dict:
    from app.core.macro_model import MacroStep
    from app.ui.dialogs.macro_step_dialog import ask_macro_step

    out = {}
    for name, sc in step_golden.SCENARIOS.items():

        def grab(top, name=name, sc=sc):
            if "select" in sc:
                cb = step_golden._find(top, "TCombobox")[0]
                cb.set(sc["select"])
                cb.event_generate("<<ComboboxSelected>>")
                top.update()
            out[name] = {"tree": widget_tree(top), "wiring": record_window(top)}
            step_golden._find(top, "Button", "Cancel")[0].invoke()

        kwargs = {}
        if sc.get("picker"):
            kwargs["on_pick_point"] = lambda *a, **k: None
            kwargs["has_target_window"] = (lambda: True) if sc.get("has_target") else (lambda: False)
        initial = MacroStep(*sc["initial"]) if "initial" in sc else None
        _grab_toplevel(root, tk.Toplevel, grab)
        ask_macro_step(root, initial_step=initial, **kwargs)
    return out


KEYS = {
    "plain F5": {"keysym": "F5", "keycode": 116, "state": 0},
    "Ctrl+Shift+1": {"keysym": "exclam", "keycode": 49, "state": 0x5},
    "reserved Ctrl+F4": {"keysym": "F4", "keycode": 115, "state": 0x4},
    "bare letter": {"keysym": "a", "keycode": 65, "state": 0},
    "modifier only": {"keysym": "Control_L", "keycode": 17, "state": 0x4},
}
# (scenario, initial hotkey, keys pressed, button clicked at the end)
HOTKEY_SCENARIOS = (
    ("save", "Ctrl+F1", ["bare letter", "modifier only", "reserved Ctrl+F4", "plain F5", "Ctrl+Shift+1"], "Save"),
    ("save_initial", "Ctrl+F1", [], "Save"),
    ("save_blocked", "", ["bare letter"], "Save"),
    ("save_reserved", "", ["reserved Ctrl+F4"], "Save"),
    ("clear", "F2", ["plain F5"], "Clear"),
    ("cancel", "F2", ["plain F5"], "Cancel"),
)


def _record_hotkey_dialog(root) -> dict:
    from app.ui.dialogs.macro_step_dialog import ask_hotkey

    out = {}
    for label, initial, keys, finish in HOTKEY_SCENARIOS:
        seen = {}

        def grab(top, seen=seen, keys=keys, finish=finish, first=not out):
            if first:
                seen["tree"] = widget_tree(top)
                seen["wiring"] = record_window(top)
            presses = []
            for name in keys:
                top.event_generate("<KeyPress>", **KEYS[name])
                top.update()
                labels = step_golden._find(top, "Label")
                presses.append([name, [[w.cget("text"), str(w.cget("fg"))] for w in labels]])
            seen["presses"] = presses
            step_golden._find(top, "Button", finish)[0].invoke()
            if top.winfo_exists():
                labels = step_golden._find(top, "Label")
                seen["after_finish"] = [[w.cget("text"), str(w.cget("fg"))] for w in labels]
                step_golden._find(top, "Button", "Cancel")[0].invoke()

        _grab_toplevel(root, tk.Toplevel, grab)
        seen["result"] = ask_hotkey(root, title="Set Hotkey", initial_hotkey=initial, reserved_hotkeys={"Ctrl+F4", "F9"})
        out[label] = seen
    return out


def record_all() -> dict:
    from app.ui.dialogs.account_dialog import AccountDialog
    from app.ui.dialogs.monitor_window import MonitorWindow

    orig = app_config.DATA_DIR
    helper = ui_tests.UiUxRegressionTests("test_shade_hex_clamps_and_handles_non_hex")
    out = {}
    with tempfile.TemporaryDirectory() as td:
        app, patches = helper._boot_app(td, accounts=[dict(a) for a in ACCOUNTS])
        try:
            for _ in range(5):
                app.update()
            views = [getattr(app, n) for n in ("accounts_view", "watcher_view", "macros_view", "servers_view", "settings_view")]
            out["main_window"] = record_window(app, *views)

            for name, initial in (("account_dialog_add", None), ("account_dialog_edit", dict(ACCOUNTS[0]))):

                def grab(dlg, name=name):
                    out[name] = record_window(dlg)
                    dlg.destroy()

                with mock.patch("app.ui.dialogs.account_dialog.RobloxAPI.get_authenticated_user", return_value=None), mock.patch(
                    "app.ui.dialogs.account_dialog.messagebox"
                ):
                    _grab_toplevel(app, AccountDialog, grab)
                    AccountDialog(app, "Edit Roblox Account" if initial else "Add Roblox Account", initial=initial)

            fake_monitor = mock.MagicMock()
            fake_monitor.return_value.get_system_cpu_percent.return_value = 0.0
            with mock.patch("app.ui.dialogs.monitor_window.SystemMonitor", fake_monitor), mock.patch.object(
                MonitorWindow, "_trigger_temp_query", lambda self, force_retry=False: None
            ), mock.patch.object(MonitorWindow, "_poll_once", lambda self: None):
                mon = MonitorWindow(app)
                mon.update_idletasks()
                out["monitor_window"] = {"tree": widget_tree(mon), "wiring": record_window(mon)}
                mon.destroy()
        finally:
            helper._teardown_app(app, patches, orig)

    root = step_golden._make_root()
    try:
        out["step_dialog"] = _record_step_dialogs(root)
        out["hotkey_dialog"] = _record_hotkey_dialog(root)
    finally:
        root.destroy()
    return json.loads(json.dumps(out, ensure_ascii=False))


class UiWiringGoldenTests(unittest.TestCase):
    def test_wiring_matches_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        current = record_all()
        self.assertEqual(set(current), set(golden))
        for name in sorted(golden):
            with self.subTest(window=name):
                diff = first_difference(current[name], golden[name], name)
                self.assertIsNone(diff, diff)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(record_all(), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
