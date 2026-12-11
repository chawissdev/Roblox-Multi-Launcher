"""Characterization ("golden") tests for the macro step dialog (ask_macro_step), written before
splitting it up (docs/code-quality-audit.md, Q1). For every step type, editing and adding, it
records the visible widgets in order (labels, buttons, entry values, combobox values) and the
step returned by "Save Step", and compares them with tests/golden/step_dialog.json.

Regenerate on purpose only:  python -m tests.test_step_dialog_golden --regenerate
"""

import json
import pathlib
import sys
import tkinter as tk
import unittest

from app.core.macro_model import VALID_STEP_TYPES, MacroStep
from app.ui.dialogs.macro_step_dialog import ask_macro_step

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "step_dialog.json"

EDIT_STEPS = {
    "key_tap": {"key": "E", "hold_ms": 55},
    "key_down": {"key": "W"},
    "key_up": {"key": "W"},
    "key_combo": {"keys": ["Ctrl", "Shift", "S"], "hold_ms": 30},
    "type_text": {"text": "Hello ก", "interval_ms": 15},
    "mouse_click": {"button": "right", "clicks": 2, "x": 12, "y": 34, "rx": 0.25, "ry": 0.75, "hold_ms": 20},
    "mouse_down": {"button": "middle", "x": 5, "y": 6, "rx": 0.1, "ry": 0.2},
    "mouse_up": {"button": "left", "x": 7, "y": 8, "rx": 0.3, "ry": 0.4},
    "mouse_move": {"x": 9, "y": 10, "rx": 0.6, "ry": 0.7},
    "mouse_wheel": {"x": 11, "y": 12, "rx": 0.5, "ry": 0.5, "delta": -240},
    "wait": {"ms": 750, "jitter_ms": 25},
    "loop_start": {"count": 4},
    "loop_end": {},
}


def _scenarios():
    out = {}
    for t in VALID_STEP_TYPES:
        out[f"edit/{t}"] = dict(initial=(t, EDIT_STEPS[t]))
        out[f"add/{t}"] = dict(select=t)
    out["edit/mouse_click_with_picker_target"] = dict(
        initial=("mouse_click", EDIT_STEPS["mouse_click"]), picker=True, has_target=True
    )
    out["edit/mouse_click_with_picker_no_target"] = dict(
        initial=("mouse_click", EDIT_STEPS["mouse_click"]), picker=True, has_target=False
    )
    out["edit/key_tap_invalid_hold"] = dict(initial=("key_tap", EDIT_STEPS["key_tap"]), set_entry=(1, "abc"))
    return out


SCENARIOS = _scenarios()


def _visible(widget, top) -> bool:
    w = widget
    while w is not top:
        if not w.winfo_manager():
            return False
        w = w.nametowidget(w.winfo_parent())
    return True


def _dump(top) -> list:
    out = []

    def walk(w):
        for ch in w.winfo_children():
            if not _visible(ch, top):
                continue
            cls = ch.winfo_class()
            if cls in ("Label", "Button", "Checkbutton", "Radiobutton"):
                out.append([cls, ch.cget("text")])
            elif cls == "Entry":
                out.append([cls, ch.get()])
            elif cls == "TCombobox":
                out.append([cls, ch.get(), list(ch.tk.splitlist(ch.cget("values")))])
            walk(ch)

    walk(top)
    return out


def _find(top, cls, text=None):
    found = []

    def walk(w):
        for ch in w.winfo_children():
            if ch.winfo_class() == cls and _visible(ch, top) and (text is None or ch.cget("text") == text):
                found.append(ch)
            walk(ch)

    walk(top)
    return found


def record(name: str, root) -> dict:
    sc = SCENARIOS[name]
    seen = {}

    def drive():
        top = next((w for w in root.winfo_children() if isinstance(w, tk.Toplevel)), None)
        if top is None:
            root.after(20, drive)
            return
        top.update()
        if "select" in sc:
            cb = _find(top, "TCombobox")[0]
            cb.set(sc["select"])
            cb.event_generate("<<ComboboxSelected>>")
            top.update()
        seen["title"] = top.title()
        seen["widgets"] = _dump(top)
        if "set_entry" in sc:
            idx, value = sc["set_entry"]
            entry = _find(top, "Entry")[idx]
            entry.delete(0, "end")
            entry.insert(0, value)
        _find(top, "Button", "Save Step")[0].invoke()
        if top.winfo_exists():
            top.update()
            seen["after_save_widgets"] = _dump(top)
            _find(top, "Button", "Cancel")[0].invoke()

    kwargs = {}
    if sc.get("picker"):
        kwargs["on_pick_point"] = lambda *a, **k: None
        kwargs["has_target_window"] = (lambda: True) if sc.get("has_target") else (lambda: False)
    initial = MacroStep(*sc["initial"]) if "initial" in sc else None
    root.after(30, drive)
    step = ask_macro_step(root, initial_step=initial, **kwargs)
    seen["result"] = step.to_dict() if step is not None else None
    return seen


def record_all(root) -> dict:
    return {name: record(name, root) for name in SCENARIOS}


def _make_root():
    root = tk.Tk()
    root.geometry("300x200+6000+50")
    return root


class StepDialogGoldenTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        cls.root = _make_root()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def test_golden_covers_every_scenario(self):
        self.assertEqual(set(self.golden), set(SCENARIOS))

    def test_dialog_matches_golden(self):
        for name, expected in sorted(self.golden.items()):
            with self.subTest(scenario=name):
                self.assertEqual(json.loads(json.dumps(record(name, self.root), ensure_ascii=False)), expected)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        r = _make_root()
        try:
            data = record_all(r)
        finally:
            r.destroy()
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
