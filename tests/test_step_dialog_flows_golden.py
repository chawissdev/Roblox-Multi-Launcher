"""Golden test of the macro step dialog's interactive flows, written before turning it into a class
(code-quality Phase 4). test_step_dialog_golden covers each step type's fields and what Save returns;
this one covers what happens in between:
- key capture: a key, Esc, Enter, modifiers, "Add Key" on a combo, switching type mid-capture;
- Pick Point: a picked point, cancelled, no Roblox window, a picker that raises;
- closing the window (or Cancel) while capturing.

After every action it records the visible widgets (labels, buttons, entry values), the error line,
the window state, and finally what the dialog returned.

Regenerate on purpose only:  python -m tests.test_step_dialog_flows_golden --regenerate
"""

import json
import pathlib
import sys
import time
import tkinter as tk
import unittest
from unittest import mock

from app.core.macro_model import MacroStep
from app.ui.dialogs.macro_step_dialog import ask_macro_step
from tests import test_step_dialog_golden as step_golden

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "step_dialog_flows.json"

PICKED = {"x": 120, "y": 340, "rx": 0.123456, "ry": 0.987654}
KEY = {
    "a": {"keysym": "a", "keycode": 65, "state": 0},
    "Escape": {"keysym": "Escape", "keycode": 27, "state": 0},
    "Return": {"keysym": "Return", "keycode": 13, "state": 0},
    "Control_L": {"keysym": "Control_L", "keycode": 17, "state": 0x4},
    "s": {"keysym": "s", "keycode": 83, "state": 0},
    "F5": {"keysym": "F5", "keycode": 116, "state": 0},
}

# name -> (initial step or None, picker kind, actions)
#   ("click", text)  invoke the visible button with that text
#   ("key", name)    press a key on the dialog (KeyPress, and Return/Escape through their bindings)
#   ("select", type) choose a step type in the Action combobox
#   ("close",)       the window's close button
#   ("wait_pick",)   wait until Pick Point has finished
FLOWS = {
    "capture_letter": (("key_tap", {"key": "E", "hold_ms": 55}), None, [("click", "Capture"), ("key", "a"), ("click", "Save Step")]),
    "capture_escape": (("key_down", {"key": "W"}), None, [("click", "Capture"), ("key", "Escape"), ("click", "Save Step")]),
    "capture_enter": (("key_up", {"key": "W"}), None, [("click", "Capture"), ("key", "Return"), ("click", "Save Step")]),
    "capture_modifier": (None, None, [("click", "Capture"), ("key", "Control_L"), ("click", "Save Step")]),
    "capture_twice": (None, None, [("click", "Capture"), ("click", "Press key..."), ("key", "F5"), ("click", "Save Step")]),
    "combo_add_keys": (("key_combo", {"keys": ["Ctrl"], "hold_ms": 30}), None,
                       [("click", "Add Key"), ("key", "Control_L"), ("click", "Add Key"), ("key", "s"), ("click", "Save Step")]),
    "capture_then_switch_type": (None, None, [("click", "Capture"), ("select", "wait"), ("key", "a"), ("click", "Save Step")]),
    "capture_then_cancel": (None, None, [("click", "Capture"), ("click", "Cancel"), ("click", "Cancel")]),
    "capture_then_close": (None, None, [("click", "Capture"), ("close",), ("close",)]),
    "escape_closes": (None, None, [("key", "Escape")]),
    "return_saves": (("wait", {"ms": 750, "jitter_ms": 25}), None, [("key", "Return")]),
    "pick_ok": (("mouse_click", {"button": "left", "clicks": 1, "x": 1, "y": 2, "rx": 0.1, "ry": 0.2, "hold_ms": 0}), "ok",
                [("click", "+ Pick Point"), ("wait_pick",), ("click", "Save Step")]),
    "pick_cancelled": (("mouse_move", {"x": 1, "y": 2, "rx": 0.1, "ry": 0.2}), "none",
                       [("click", "+ Pick Point"), ("wait_pick",), ("click", "Save Step")]),
    "pick_raises": (("mouse_wheel", {"x": 1, "y": 2, "rx": 0.1, "ry": 0.2, "delta": 120}), "raise",
                    [("click", "+ Pick Point"), ("wait_pick",), ("click", "Cancel")]),
    "pick_no_window": (("mouse_down", {"button": "right", "x": 1, "y": 2, "rx": 0.1, "ry": 0.2}), "no_window",
                       [("click", "+ Pick Point"), ("click", "Cancel")]),
}


def _picker(kind):
    if kind is None:
        return {}
    if kind == "no_window":
        return {"on_pick_point": lambda: PICKED, "has_target_window": lambda: False}

    def pick():
        if kind == "raise":
            raise RuntimeError("picker failed")
        return dict(PICKED) if kind == "ok" else None

    return {"on_pick_point": pick, "has_target_window": lambda: True}


class _InlineThread:
    """Runs the Pick Point worker at once: its `parent.after` needs a running mainloop when called
    from another thread, and the test drives Tk with update() instead."""

    def __init__(self, target, daemon=None, name=None):
        self._target = target

    def start(self):
        self._target()


def _state(top) -> dict:
    if not top.winfo_exists():
        return {"open": False}
    return {"open": True, "viewable": bool(top.winfo_viewable()), "widgets": step_golden._dump(top)}


def record(name: str, root) -> dict:
    initial, picker, actions = FLOWS[name]
    seen = {"steps": []}

    def drive():
        top = next((w for w in root.winfo_children() if isinstance(w, tk.Toplevel)), None)
        if top is None:
            root.after(20, drive)
            return
        top.update()
        seen["start"] = _state(top)
        for action in actions:
            if not top.winfo_exists():
                seen["steps"].append([list(action), "dialog already closed"])
                continue
            kind = action[0]
            if kind == "click":
                found = step_golden._find(top, "Button", action[1])
                if not found:
                    seen["steps"].append([list(action), "no such button", _state(top)])
                    continue
                found[0].invoke()
            elif kind == "key":
                ev = KEY[action[1]]
                # Key events go to the window with keyboard focus (when other tests ran first, it isn't this one).
                top.focus_force()
                top.update()
                if action[1] in ("Return", "Escape"):
                    top.event_generate(f"<{action[1]}>", keysym=ev["keysym"], keycode=ev["keycode"])
                else:
                    top.event_generate("<KeyPress>", **ev)
            elif kind == "select":
                cb = step_golden._find(top, "TCombobox")[0]
                cb.set(action[1])
                cb.event_generate("<<ComboboxSelected>>")
            elif kind == "close":
                top.tk.call(top.protocol("WM_DELETE_WINDOW"))
            elif kind == "wait_pick":
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and top.winfo_exists() and not top.winfo_viewable():
                    root.update()
                    time.sleep(0.01)
            if top.winfo_exists():
                top.update()
            seen["steps"].append([list(action), _state(top)])
        if top.winfo_exists():
            seen["left_open"] = True
            top.destroy()

    root.after(30, drive)
    with mock.patch("app.ui.dialogs.macro_step_dialog.threading.Thread", _InlineThread):
        step = ask_macro_step(root, initial_step=MacroStep(*initial) if initial else None, **_picker(picker))
    seen["result"] = step.to_dict() if step is not None else None
    return seen


def record_all(root) -> dict:
    return json.loads(json.dumps({name: record(name, root) for name in FLOWS}, ensure_ascii=False))


class StepDialogFlowsGoldenTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.root = step_golden._make_root()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def test_flows_match_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(sorted(golden), sorted(FLOWS))
        current = record_all(self.root)
        for name in FLOWS:
            with self.subTest(flow=name):
                self.assertEqual(current[name], golden[name])


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        root = step_golden._make_root()
        try:
            GOLDEN.write_text(json.dumps(record_all(root), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        finally:
            root.destroy()
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
