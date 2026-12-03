"""Unit tests for MacroEngine (multi-window, stuck-key guard, stop speed, loops, debug log)."""

import os
import random
import tempfile
import threading
import time
import unittest

from app.core.macro_model import Macro, MacroStep
from app.services.macro_engine import MacroEngine
from app.system.bg_input import FakeInput


class MacroEngineTests(unittest.TestCase):
    def test_multi_window_execution_and_nested_loops(self):
        fake = FakeInput(windows={101: (800, 600, False), 102: (320, 240, False)})
        sleeps = []
        eng = MacroEngine(
            input_factory=lambda _mode: fake,
            wait_fn=lambda ev, sec: (sleeps.append(sec) or ev.is_set()),
        )
        m = Macro(
            name="Dual",
            speed=2.0,
            steps=[
                MacroStep("loop_start", {"count": 2}),
                MacroStep("key_tap", {"key": "E", "hold_ms": 40}),
                MacroStep("loop_start", {"count": 0}),
                MacroStep("key_tap", {"key": "Q", "hold_ms": 10}),
                MacroStep("loop_end", {}),
                MacroStep("loop_end", {}),
                MacroStep("mouse_click", {"button": "left", "rx": 0.5, "ry": 0.5, "hold_ms": 20}),
            ],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[101, 102])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Q was inside count=0 loop -> never pressed
        e_downs_101 = [e for e in fake.events if e == (101, "key_down", 0x45)]
        e_downs_102 = [e for e in fake.events if e == (102, "key_down", 0x45)]
        q_downs = [e for e in fake.events if e[1] == "key_down" and e[2] == 0x51]
        self.assertEqual(len(e_downs_101), 2)
        self.assertEqual(len(e_downs_102), 2)
        self.assertEqual(len(q_downs), 0)

        # Relative clicks scaled per window size
        self.assertIn((101, "mouse_down", "left", 400, 300), fake.events)
        self.assertIn((102, "mouse_down", "left", 160, 120), fake.events)

        # Speed 2.0 halved 40ms hold -> 0.02s
        self.assertTrue(all(abs(s - 0.02) < 1e-6 or abs(s - 0.01) < 1e-6 for s in sleeps))
        events = eng.drain_events()
        self.assertTrue(any(e["event"] == "finished" for e in events))

    def test_wait_jitter_larger_than_delay_never_negative(self):
        fake = FakeInput(windows={101: (800, 600, False)})
        recorded_waits = []
        eng = MacroEngine(
            input_factory=lambda _mode: fake,
            wait_fn=lambda ev, sec: (recorded_waits.append(sec) or ev.is_set()),
            rng=random.Random(1),
        )
        m = Macro(
            name="Jitter",
            steps=[MacroStep("wait", {"ms": 10, "jitter_ms": 500}) for _ in range(20)],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        eng.wait_for_macro(m.id, timeout=2.0)
        self.assertTrue(all(s >= 0.0 for s in recorded_waits))

    def test_stop_during_long_wait_wakes_immediately_and_releases_held_keys(self):
        fake = FakeInput(windows={101: (800, 600, False)})
        eng = MacroEngine(input_factory=lambda _mode: fake)
        m = Macro(
            name="HoldAndWait",
            steps=[
                MacroStep("key_down", {"key": "W"}),
                MacroStep("mouse_down", {"button": "left", "rx": 0.5, "ry": 0.5}),
                MacroStep("wait", {"ms": 10000}),
                MacroStep("key_up", {"key": "W"}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        # Wait briefly until key_down and mouse_down are dispatched
        deadline = time.monotonic() + 1.0
        while len(fake.events) < 2 and time.monotonic() < deadline:
            time.sleep(0.005)

        t0 = time.monotonic()
        eng.stop_all(wait_timeout=1.0)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertLess(elapsed_ms, 200.0)

        # Stuck-Key Guard must have released W and left mouse button exactly once
        w_ups = [e for e in fake.events if e == (101, "key_up", 0x57)]
        m_ups = [e for e in fake.events if e[:3] == (101, "mouse_up", "left")]
        self.assertEqual(len(w_ups), 1)
        self.assertEqual(len(m_ups), 1)

    def test_exception_mid_macro_still_releases_held_keys(self):
        # First call (key_down W) succeeds; second call (key_down Space) raises!
        fake = FakeInput(windows={101: (800, 600, False)}, fail_on_call=2)
        eng = MacroEngine(
            input_factory=lambda _mode: fake,
            wait_fn=lambda ev, _sec: ev.is_set(),
        )
        m = Macro(
            name="CrashMidRun",
            steps=[
                MacroStep("key_down", {"key": "W"}),
                MacroStep("key_down", {"key": "Space"}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        eng.wait_for_macro(m.id, timeout=2.0)

        self.assertIn((101, "key_down", 0x57), fake.events)
        self.assertIn((101, "key_up", 0x57), fake.events)
        events = eng.drain_events()
        self.assertTrue(any(e["event"] == "error" for e in events))

    def test_zero_delay_infinite_loop_enforces_minimum_delay(self):
        fake = FakeInput(windows={101: (800, 600, False)})
        waits = []
        stop_after = 3

        def fake_wait(ev, sec):
            waits.append(sec)
            if len(waits) >= stop_after:
                ev.set()
                return True
            return ev.is_set()

        eng = MacroEngine(
            input_factory=lambda _mode: fake,
            wait_fn=fake_wait,
            min_infinite_loop_ms=15,
        )
        m = Macro(
            name="ZeroDelayInf",
            loop_mode="infinite",
            loop_delay_ms=0,
            steps=[MacroStep("key_down", {"key": "A"}), MacroStep("key_up", {"key": "A"})],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        eng.wait_for_macro(m.id, timeout=2.0)
        self.assertGreaterEqual(len(waits), stop_after)
        self.assertTrue(all(abs(w - 0.015) < 1e-6 for w in waits))

    def test_window_closes_mid_run_other_window_continues(self):
        fake = FakeInput(windows={201: (800, 600, False), 202: (800, 600, False)})
        orig_key_down = fake.key_down
        closed_once = threading.Event()

        def closing_key_down(hwnd, key):
            res = orig_key_down(hwnd, key)
            if hwnd == 201 and not closed_once.is_set():
                closed_once.set()
                fake.close_window(201)
            return res

        fake.key_down = closing_key_down
        eng = MacroEngine(
            input_factory=lambda _mode: fake,
            wait_fn=lambda ev, _sec: ev.is_set(),
        )
        m = Macro(
            name="CloseMid",
            steps=[
                MacroStep("key_tap", {"key": "A", "hold_ms": 0}),
                MacroStep("key_tap", {"key": "B", "hold_ms": 0}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[201, 202])
        eng.wait_for_macro(m.id, timeout=2.0)

        # 201 closed after A -> never got B; 202 got both A and B
        self.assertNotIn((201, "key_down", 0x42), fake.events)
        self.assertIn((202, "key_down", 0x41), fake.events)
        self.assertIn((202, "key_down", 0x42), fake.events)

    def test_loop_count_zero_completes_immediately(self):
        fake = FakeInput(windows={101: (800, 600, False)})
        eng = MacroEngine(input_factory=lambda _mode: fake)
        m = Macro(name="Zero", loop_mode="count", loop_count=0, steps=[MacroStep("key_tap", {"key": "A"})])
        ok, _ = eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(ok)
        self.assertEqual(fake.events, [])

    def test_debug_log_writes_steps_to_file(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = os.path.join(td, "macro_debug.log")
            fake = FakeInput(windows={101: (800, 600, False)})
            eng = MacroEngine(
                input_factory=lambda _mode: fake,
                wait_fn=lambda ev, _sec: ev.is_set(),
                debug_log_path=log_path,
                debug_enabled=True,
            )
            m = Macro(name="Dbg", steps=[MacroStep("key_tap", {"key": "E", "hold_ms": 0})])
            eng.start_macro(m, explicit_hwnds=[101])
            eng.wait_for_macro(m.id, timeout=2.0)
            eng.close()

            self.assertTrue(os.path.exists(log_path))
            with open(log_path, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("type=key_tap", content)


if __name__ == "__main__":
    unittest.main()
