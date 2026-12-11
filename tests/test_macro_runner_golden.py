"""Characterization ("golden") tests for the macro runner, written before refactoring it
(docs/code-quality-audit.md, Q2). Each scenario runs a macro on FakeInput with a fake clock and
compares exactly what was sent — input events, requested waits, engine events — with
tests/golden/macro_runner.json, recorded from the code as it was before the refactor.

If a change is *meant* to alter macro output, regenerate on purpose and review the diff:
    python -m tests.test_macro_runner_golden --regenerate
"""

import json
import pathlib
import random
import sys
import threading
import unittest

from app.core.macro_model import Macro, MacroStep
from app.services.macro_engine import MacroEngine
from app.system.bg_input import FakeInput

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "macro_runner.json"
W1, W2 = 101, 102


def S(t, **p):
    return MacroStep(t, p)


# name -> (macro kwargs, hwnds)
SCENARIOS = {
    "key_tap": (dict(steps=[S("key_tap", key="E", hold_ms=40)]), [W1]),
    "key_down_wait_up": (dict(steps=[S("key_down", key="W"), S("wait", ms=250), S("key_up", key="W")]), [W1]),
    "key_down_left_held": (dict(steps=[S("key_down", key="SHIFT"), S("key_tap", key="A", hold_ms=10)]), [W1]),
    "key_combo": (dict(steps=[S("key_combo", keys=["CTRL", "SHIFT", "S"], hold_ms=30)]), [W1]),
    "type_text": (dict(steps=[S("type_text", text="Hi! ก", interval_ms=20)]), [W1]),
    "type_text_zero_interval": (dict(steps=[S("type_text", text="abc", interval_ms=0)]), [W1]),
    "mouse_click_relative": (dict(steps=[S("mouse_click", button="left", clicks=2, rx=0.25, ry=0.75, hold_ms=15)]), [W1]),
    "mouse_click_pixel": (
        dict(coord_mode="pixel", steps=[S("mouse_click", button="right", clicks=1, x=30, y=40, hold_ms=0)]),
        [W1],
    ),
    "mouse_drag": (
        dict(
            steps=[
                S("mouse_down", button="left", rx=0.1, ry=0.1),
                S("mouse_move", rx=0.5, ry=0.5),
                S("wait", ms=30),
                S("mouse_up", button="left", rx=0.9, ry=0.9),
            ]
        ),
        [W1],
    ),
    "mouse_wheel": (dict(steps=[S("mouse_wheel", delta=120, rx=0.5, ry=0.5), S("mouse_wheel", delta=-240)]), [W1]),
    "wait_with_jitter": (dict(steps=[S("wait", ms=100, jitter_ms=40) for _ in range(5)]), [W1]),
    "nested_loops": (
        dict(
            steps=[
                S("loop_start", count=2),
                S("key_tap", key="E", hold_ms=5),
                S("loop_start", count=3),
                S("key_tap", key="Q", hold_ms=5),
                S("loop_end"),
                S("loop_start", count=0),
                S("key_tap", key="Z", hold_ms=5),
                S("loop_end"),
                S("loop_end"),
            ]
        ),
        [W1],
    ),
    "macro_loop_count_with_delay": (
        dict(loop_mode="count", loop_count=3, loop_delay_ms=200, loop_jitter_ms=50, steps=[S("key_tap", key="F", hold_ms=10)]),
        [W1],
    ),
    "speed_2x": (dict(speed=2.0, steps=[S("key_tap", key="E", hold_ms=40), S("wait", ms=100)]), [W1]),
    "speed_half": (dict(speed=0.5, steps=[S("key_tap", key="E", hold_ms=40), S("wait", ms=100)]), [W1]),
    "two_windows": (
        dict(steps=[S("key_tap", key="E", hold_ms=10), S("mouse_click", button="left", rx=0.5, ry=0.5, hold_ms=5)]),
        [W1, W2],
    ),
}
DELIVERY_MODES = ("foreground", "background")


def _jsonable(value):
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, float):
        return round(value, 6)
    return value


def record(name: str, delivery_mode: str) -> dict:
    """Run one scenario deterministically and return everything it produced."""
    kwargs, hwnds = SCENARIOS[name]
    fake = FakeInput(windows={W1: (800, 600, False), W2: (320, 240, False)}, mode=delivery_mode)
    now = [1000.0]
    lock = threading.Lock()
    waits = []

    def wait_fn(ev, sec):
        with lock:
            waits.append(round(float(sec), 6))
            now[0] += max(0.0, float(sec))
        return ev.is_set()

    eng = MacroEngine(input_factory=lambda _m: fake, clock=lambda: now[0], wait_fn=wait_fn, rng=random.Random(7))
    macro = Macro(name=name, id="golden", delivery_mode=delivery_mode, **kwargs)
    ok, msg = eng.start_macro(macro, explicit_hwnds=list(hwnds))
    finished = bool(ok) and eng.wait_for_macro(macro.id, timeout=10.0)
    events = [
        {k: _jsonable(v) for k, v in sorted(e.items()) if k not in ("ts", "macro_id")} for e in eng.drain_events()
    ]
    per_window = {str(h): [_jsonable(e[1:]) for e in fake.events if e[0] == h] for h in hwnds}
    sessions = {str(h): [s[0] for s in fake.sessions if s[1] == h] for h in hwnds}
    out = {"started": bool(ok), "finished": finished, "inputs": per_window, "sessions": sessions}
    if len(hwnds) == 1:
        # With one window there is one runner thread, so waits and engine events are in a fixed
        # order. With several windows (background: one thread each) only per-window order is fixed.
        out["waits"] = waits
        out["events"] = events
    else:
        out["event_names"] = sorted(e["event"] for e in events)
    if not ok:
        out["start_message"] = msg
    return out


def record_all() -> dict:
    return {f"{name}/{mode}": record(name, mode) for name in SCENARIOS for mode in DELIVERY_MODES}


class MacroRunnerGoldenTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_golden_covers_every_scenario(self):
        expected = {f"{n}/{m}" for n in SCENARIOS for m in DELIVERY_MODES}
        self.assertEqual(set(self.golden), expected)

    def test_every_step_type_is_exercised(self):
        from app.core.macro_model import VALID_STEP_TYPES

        used = {s.type for kwargs, _ in SCENARIOS.values() for s in kwargs["steps"]}
        self.assertEqual(used, set(VALID_STEP_TYPES))

    def test_output_matches_golden(self):
        for key, expected in sorted(self.golden.items()):
            name, mode = key.split("/")
            with self.subTest(scenario=key):
                self.assertEqual(record(name, mode), expected)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(record_all(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
