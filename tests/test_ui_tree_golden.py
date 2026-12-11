"""Characterization ("golden") test for the UI structure, written before splitting the long UI
builders (docs/code-quality-audit.md, Q1). It boots the app with synthetic accounts and records
the whole widget tree — class, static options (text, colours, fonts, sizes…), pack/grid/place
options and pack order — for the main window with all five tabs, and for the account dialog.
Unlike screenshots, this doesn't depend on screen DPI or the session.

Regenerate on purpose only:  python -m tests.test_ui_tree_golden --regenerate
"""

import json
import pathlib
import re
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from tests import test_ui_ux_regressions as ui_tests

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "ui_tree.json"

OPTIONS = (
    "text", "width", "height", "bg", "fg", "font", "relief", "borderwidth", "state", "anchor", "justify",
    "wraplength", "cursor", "orient", "show", "padx", "pady", "style", "values", "image", "compound",
    "highlightthickness", "activebackground", "activeforeground", "selectmode", "columns", "textvariable",
)  # fmt: skip

ACCOUNTS = [
    {"username": f"Demo00{i}", "user_id": str(100000 + i), "cookie": f"FAKE-COOKIE-{i}", "target": "1818",
     "job_id": "", "checked": i % 2 == 0, "notes": ""}
    for i in range(1, 4)
]  # fmt: skip


def widget_tree(w) -> dict:
    cfg = {}
    for key in OPTIONS:
        try:
            value = str(w.cget(key))
        except (tk.TclError, ValueError):
            continue
        # Tk numbers images, variables and named fonts per process (pyimage3, PY_VAR13, font2), so
        # the numbers depend on what ran before: keep what they mean, not their names.
        if key == "image" and value:
            value = "<image>"
        elif key == "textvariable" and value:
            value = "<var>"
        elif re.fullmatch(r"PY_VAR\d+", value):
            value = "<var>"
        elif key == "font" and re.fullmatch(r"font\d+", value):
            value = "font(" + " ".join(str(x) for x in w.tk.splitlist(w.tk.call("font", "configure", value))) + ")"
        cfg[key] = value
    mgr = w.winfo_manager()
    info = {}
    if mgr in ("pack", "grid", "place"):
        try:
            info = getattr(w, f"{mgr}_info")()
        except tk.TclError:
            pass
    kids = w.winfo_children()
    node = {"class": w.winfo_class(), "cfg": cfg, "mgr": mgr, "layout": {k: str(v) for k, v in info.items() if k != "in"}}
    try:
        slaves = w.pack_slaves()
    except tk.TclError:
        slaves = []
    if slaves:
        node["pack_order"] = [kids.index(s) for s in slaves if s in kids]
    node["children"] = [widget_tree(c) for c in kids]
    return node


def record_all() -> dict:
    from app.ui.dialogs.account_dialog import AccountDialog

    orig = app_config.DATA_DIR
    helper = ui_tests.UiUxRegressionTests("test_shade_hex_clamps_and_handles_non_hex")
    out = {}
    with tempfile.TemporaryDirectory() as td:
        app, patches = helper._boot_app(td, accounts=[dict(a) for a in ACCOUNTS])
        try:
            for _ in range(5):
                app.update()
            out["main_window"] = widget_tree(app)
            for name, initial in (("account_dialog_add", None), ("account_dialog_edit", dict(ACCOUNTS[0]))):

                def grab(name=name):
                    dlg = next((w for w in app.winfo_children() if isinstance(w, AccountDialog)), None)
                    if dlg is None:
                        app.after(20, grab)
                        return
                    dlg.update_idletasks()
                    out[name] = widget_tree(dlg)
                    dlg.destroy()

                # The dialog's constructor waits until it is closed, so record and close it from a callback.
                with mock.patch("app.ui.dialogs.account_dialog.RobloxAPI.get_authenticated_user", return_value=None), mock.patch(
                    "app.ui.dialogs.account_dialog.messagebox"
                ):
                    app.after(30, grab)
                    AccountDialog(app, "Edit Roblox Account" if initial else "Add Roblox Account", initial=initial)
        finally:
            helper._teardown_app(app, patches, orig)
    return json.loads(json.dumps(out, ensure_ascii=False))


def first_difference(a, b, path="root"):
    """Readable location of the first difference between two trees (None if equal)."""
    if type(a) is not type(b):
        return f"{path}: {a!r} != {b!r}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}.{k}: only in {'golden' if k in b else 'current'}"
            d = first_difference(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: {len(a)} items now, {len(b)} in golden"
        for i, (x, y) in enumerate(zip(a, b)):
            label = f"{path}[{i}]" + (f"<{x.get('class')} {x.get('cfg', {}).get('text', '')!r}>" if isinstance(x, dict) else "")
            d = first_difference(x, y, label)
            if d:
                return d
        return None
    return None if a == b else f"{path}: {a!r} now, {b!r} in golden"


class UiTreeGoldenTests(unittest.TestCase):
    def test_widget_trees_match_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        current = record_all()
        self.assertEqual(set(current), set(golden))
        for name in sorted(golden):
            with self.subTest(tree=name):
                diff = first_difference(current[name], golden[name], name)
                self.assertIsNone(diff, diff)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(record_all(), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
