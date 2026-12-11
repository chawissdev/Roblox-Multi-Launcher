"""Golden test of the macro step runner under trouble: skipped inputs, focus loss, maintenance pauses.

`test_macro_runner_golden` runs every step type on a backend that never fails. This one runs
seeded random macros on a backend that randomly skips inputs (with a skip reason), reports focus
lost or regained, and turns the Anti-AFK maintenance pause on and off. That drives the runner's
pause-and-retry, held-input suspend/resume and schedule-keeping paths, which plain unit tests
don't pin down. Everything the runner does is recorded: inputs (including the glide flag), skips,
focus queries, waits and engine events.

Recorded with the runner as it was before it was split up (code-quality Phase 3); old and new
gave identical results on 300 cases.

Regenerate (only after an intended behaviour change):  python -m tests.test_macro_runner_chaos_golden --regenerate
"""

import json
import pathlib
import random
import sys
import unittest

from app.core.macro_model import Macro
from app.services.macro_engine import MacroEngine
from app.system.bg_input import FakeInput, ForegroundInput
from tests.test_macro_runner_golden import S

GOLDEN = pathlib.Path(__file__).with_name("golden") / "macro_runner_chaos.json"
CASES = 80
W = 4242


class ChaosInput(FakeInput):
    """FakeInput that randomly skips inputs and loses focus, from a fixed seed."""

    def __init__(self, seed: int, log: list, with_pair: bool, mode: str):
        super().__init__(windows={W: (800, 600, False)}, mode=mode)
        self.r = random.Random(seed)
        self.log = log
        self.last_skip_reason = ""
        self.should_pause_fn = None
        self.on_focus_skip = None
        if with_pair:
            self.send_surrogate_pair = self._pair

    def _maybe_skip(self, what):
        if self.r.random() < 0.15:
            self.last_skip_reason = self.r.choice(["paused", "launcher_focused", "other"])
            self.log.append(["skip", what, self.last_skip_reason])
            return True
        self.last_skip_reason = ""
        return False

    def is_focused(self, hwnd):
        v = self.r.random() > 0.3
        self.log.append(["is_focused", v])
        return v

    def ensure_focus(self, hwnd, clock=None):
        v = self.r.random() > 0.5
        self.log.append(["ensure_focus", v])
        return v

    def key_down(self, hwnd, key):
        return False if self._maybe_skip("key_down") else super().key_down(hwnd, key)

    def send_char(self, hwnd, code_unit):
        return False if self._maybe_skip("char") else super().send_char(hwnd, code_unit)

    def _pair(self, hwnd, hi, lo):
        if self._maybe_skip("pair"):
            return False
        self.events.append((hwnd, "pair", hi, lo))
        return True

    def mouse_move(self, hwnd, x, y):
        return False if self._maybe_skip("move") else super().mouse_move(hwnd, x, y)

    def mouse_down(self, hwnd, button, x, y, glide=None, stop_event=None):
        if self._maybe_skip("down"):
            return False
        self.events.append((hwnd, "mouse_down", button, int(x), int(y), glide))
        return True

    def mouse_wheel(self, hwnd, delta, x, y):
        return False if self._maybe_skip("wheel") else super().mouse_wheel(hwnd, delta, x, y)


class ChaosForegroundInput(ChaosInput, ForegroundInput):
    """Passes `isinstance(backend, ForegroundInput)` (glide path); every method used comes from ChaosInput/FakeInput."""


def random_steps(r: random.Random, depth: int = 0) -> list:
    steps = []
    for _ in range(r.randint(1, 6)):
        if r.random() < 0.12 and depth < 2:
            inner = random_steps(r, depth + 1)
            steps += [S("loop_start", count=r.choice([0, 1, 2, 3]))] + inner + [S("loop_end")]
            continue
        t = r.choice(
            ["wait", "key_down", "key_up", "key_tap", "key_combo", "type_text",
             "mouse_move", "mouse_down", "mouse_up", "mouse_click", "mouse_wheel"]
        )
        if t == "wait":
            steps.append(S(t, ms=r.choice([0, 5, 30, 120]), jitter_ms=r.choice([0, 10])))
        elif t in ("key_down", "key_up"):
            steps.append(S(t, key=r.choice(["W", "A", "SHIFT"])))
        elif t == "key_tap":
            steps.append(S(t, key=r.choice(["E", "SPACE"]), hold_ms=r.choice([0, 20, 150])))
        elif t == "key_combo":
            steps.append(S(t, keys=r.choice([["CTRL", "C"], ["SHIFT", "SHIFT", "A"]]), hold_ms=r.choice([0, 40])))
        elif t == "type_text":
            steps.append(S(t, text=r.choice(["hi", "a\U0001F600b", "\U0001F600\U0001F600", "x"]), interval_ms=r.choice([0, 15])))
        elif t == "mouse_wheel":
            steps.append(S(t, rx=r.random(), ry=r.random(), delta=r.choice([120, -240])))
        elif t == "mouse_click":
            steps.append(
                S(t, rx=r.random(), ry=r.random(), button=r.choice(["left", "right"]),
                  clicks=r.choice([1, 2, 3]), hold_ms=r.choice([0, 30]))
            )
        elif t in ("mouse_down", "mouse_up"):
            steps.append(S(t, rx=r.random(), ry=r.random(), button=r.choice(["left", "right"])))
        else:
            steps.append(S(t, rx=r.random(), ry=r.random()))
    return steps


def record(case: int) -> dict:
    r = random.Random(case)
    mode = r.choice(["foreground", "foreground", "background"])
    fg_class = r.random() < 0.5
    with_pair = r.random() < 0.5
    steps = random_steps(r)
    log: list = []
    fake = (ChaosForegroundInput if fg_class else ChaosInput)(case * 31 + 7, log, with_pair, mode)
    now = [1000.0]
    waits: list = []
    pause_rng = random.Random(case * 17 + 3)
    holder: dict = {}

    def wait_fn(ev, sec):
        # One runner thread (one window), so this order is fixed.
        waits.append(round(float(sec), 6))
        now[0] += max(0.0, float(sec))
        eng = holder["eng"]
        if mode == "foreground":
            if eng._maint_pause.is_set():
                if pause_rng.random() < 0.3:
                    eng._maint_pause.clear()
            elif pause_rng.random() < 0.05:
                eng._maint_pause.set()
        return ev.is_set()

    eng = MacroEngine(input_factory=lambda _m: fake, clock=lambda: now[0], wait_fn=wait_fn, rng=random.Random(case))
    holder["eng"] = eng
    macro = Macro(
        name="chaos", id="chaos", delivery_mode=mode, steps=steps,
        loop_mode=r.choice(["once", "count"]), loop_count=r.choice([1, 2]), speed=r.choice([1.0, 2.0, 0.5]),
    )
    ok, msg = eng.start_macro(macro, explicit_hwnds=[W])
    finished = bool(ok) and eng.wait_for_macro(macro.id, timeout=20.0)
    events = [{k: v for k, v in sorted(e.items()) if k not in ("ts", "macro_id")} for e in eng.drain_events()]
    out = {
        "mode": mode, "foreground_class": fg_class, "surrogate_pair_fn": with_pair,
        "started": bool(ok), "finished": finished,
        "inputs": [list(e[1:]) for e in fake.events], "log": log, "waits": waits,
        "sessions": [s[0] for s in fake.sessions], "events": events,
    }
    # Round-trip through JSON so the comparison sees exactly what the golden file stores.
    return json.loads(json.dumps(out, default=str))


def record_all() -> dict:
    return {str(c): record(c) for c in range(CASES)}


def write_golden(data: dict) -> None:
    lines = ",\n".join(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}" for k, v in data.items())
    GOLDEN.write_text("{\n" + lines + "\n}\n", encoding="utf-8")


class MacroRunnerChaosGoldenTests(unittest.TestCase):
    def test_chaos_cases_match_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(sorted(golden, key=int), [str(c) for c in range(CASES)])
        for case in range(CASES):
            got = record(case)
            want = golden[str(case)]
            self.assertTrue(got["finished"], f"case {case} did not finish")
            for key in want:
                self.assertEqual(got[key], want[key], f"case {case}: '{key}' differs")

    def test_cases_reach_the_trouble_paths(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        logs = [e for c in golden.values() for e in c["log"]]
        self.assertGreater(sum(1 for e in logs if e[0] == "skip" and e[2] in ("paused", "launcher_focused")), 50)
        self.assertGreater(sum(1 for e in logs if e[0] == "is_focused" and e[1] is False), 50)
        self.assertTrue(any(c["foreground_class"] and c["mode"] == "foreground" for c in golden.values()))
        self.assertTrue(any(i[0] == "pair" for c in golden.values() for i in c["inputs"]))


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        write_golden(record_all())
        print("wrote", GOLDEN)
    else:
        unittest.main()
