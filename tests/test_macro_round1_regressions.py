"""Regression tests for every Round 1 QA finding (H1-H4, M1-M7, L1-L7)."""

import ctypes
import datetime
import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

from app.core.macro_model import (
    MAX_DELAY_MS,
    MAX_LOOP_COUNT,
    Macro,
    MacroSchedule,
    MacroStep,
)
from app.core.macro_scheduler import MacroScheduler
from app.core.macro_storage import CorruptMacroFileError, MacroStorage
from app.services.macro_engine import MacroEngine, create_macro_debug_logger
from app.system.bg_input import (
    BackgroundInput,
    FakeInput,
    ForegroundInput,
    WM_KEYDOWN,
    WM_KEYUP,
    per_monitor_dpi_v2,
    resolve_client_point,
)
from app.system.hotkeys import GlobalHotkeyManager
from app.system.input_recorder import RawEventConverter
from app.system.win_utils import WindowsUtils


class Round1HighFixesTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows-only ctypes struct check")
    def test_h1_real_windows_utils_client_to_screen_and_abs_virtual_no_arg_error(self):
        wu = WindowsUtils()
        hwnd = ctypes.windll.user32.GetDesktopWindow()
        # Must not raise ctypes.ArgumentError (H1)
        fg = ForegroundInput(win_utils=wu)
        pos = fg._client_to_abs_virtual(hwnd, 0, 0)
        self.assertIsNotNone(pos)
        self.assertTrue(0 <= pos[0] <= 65535 and 0 <= pos[1] <= 65535)

        bg = BackgroundInput(win_utils=wu)
        pt = bg.client_to_screen(hwnd, 0, 0)
        self.assertEqual(len(pt), 2)

    def test_h2_per_monitor_dpi_v2_propagates_body_exception(self):
        class _Boom(RuntimeError):
            pass

        with self.assertRaises(_Boom):
            with per_monitor_dpi_v2():
                raise _Boom("inner failure must not become RuntimeError generator throw")

    def test_h3_default_delivery_mode_is_foreground(self):
        self.assertEqual(Macro(name="Default").delivery_mode, "foreground")
        self.assertEqual(Macro.from_dict({"name": "FromDict"}).delivery_mode, "foreground")

    def test_h4_foreground_multi_window_round_robin_no_starvation(self):
        fake = FakeInput(windows={1: (800, 600, False), 2: (800, 600, False)}, mode="foreground")
        turns_seen = []

        def fake_wait(ev, _sec):
            if len(fake.events) >= 12:
                ev.set()
                return True
            return ev.is_set()

        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=fake_wait, min_infinite_loop_ms=5)
        m = Macro(
            name="InfFG",
            delivery_mode="foreground",
            loop_mode="infinite",
            steps=[MacroStep("key_tap", {"key": "A", "hold_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1, 2])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Both windows must receive interleaved turns (never {1: N, 2: 0})
        downs_1 = [e for e in fake.events if e == (1, "key_down", 0x41)]
        downs_2 = [e for e in fake.events if e == (2, "key_down", 0x41)]
        self.assertGreaterEqual(len(downs_1), 2)
        self.assertGreaterEqual(len(downs_2), 2)
        self.assertLessEqual(abs(len(downs_1) - len(downs_2)), 1)
        # Verify alternating session enter order 1, 2, 1, 2...
        enters = [h for kind, h in fake.sessions if kind == "enter"]
        self.assertEqual(enters[:4], [1, 2, 1, 2])


class Round1MediumFixesTests(unittest.TestCase):
    def test_m1_invalid_macro_backs_up_and_blocks_subsequent_save_wipe(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            raw = {
                "version": 1,
                "macros": [
                    {"name": "Good", "steps": [{"type": "wait", "ms": 50}]},
                    {"name": "Bad", "steps": [{"type": "unknown_step_xyz"}]},
                ],
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f)

            st = MacroStorage(path)
            with self.assertRaises(CorruptMacroFileError) as ctx:
                st.load()
            self.assertTrue(ctx.exception.backup_path and os.path.exists(ctx.exception.backup_path))

            # Subsequent save([]) must be refused so user's file is never wiped
            with self.assertRaises(CorruptMacroFileError):
                st.save([])
            with open(path, "r", encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["macros"]), 2)

    def test_m2_second_foreground_macro_refused_immediately(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="foreground")
        eng = MacroEngine(input_factory=lambda _m: fake)
        m1 = Macro(
            name="FG1",
            delivery_mode="foreground",
            loop_mode="infinite",
            steps=[MacroStep("wait", {"ms": 5000})],
        )
        m2 = Macro(
            name="FG2",
            delivery_mode="foreground",
            steps=[MacroStep("key_tap", {"key": "A"})],
        )
        ok1, _ = eng.start_macro(m1, explicit_hwnds=[1])
        self.assertTrue(ok1)
        try:
            ok2, msg2 = eng.start_macro(m2, explicit_hwnds=[1])
            self.assertFalse(ok2)
            self.assertIn("FG1", msg2)
        finally:
            eng.stop_all(wait_timeout=1.0)

    def test_m3_recorder_collapses_key_auto_repeat(self):
        conv = RawEventConverter(record_hotkey="F11", min_wait_ms=15)
        conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 1.00)
        # Simulate 30 OS auto-repeat WM_KEYDOWN events while W is held
        for i in range(1, 31):
            self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 1.00 + i * 0.03))
        conv.feed_keyboard(WM_KEYUP, 0x57, 0, 2.00)
        self.assertEqual([s.type for s in conv.steps], ["key_down", "wait", "key_up"])
        self.assertEqual(conv.steps[1].params["ms"], 1000)

    def test_m4_daily_schedule_edited_same_day_fires_at_new_time(self):
        sched = MacroScheduler(
            tz_local_fn=lambda ts: datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        )
        m = Macro(
            name="Daily",
            schedule=MacroSchedule(enabled=True, mode="daily", daily_time="09:00"),
        )
        t_morning = datetime.datetime(2026, 12, 3, 9, 0, 10, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual([x.id for x in sched.due([m], t_morning)], [m.id])

        # User edits daily_time to 21:00 on the same day -> must fire at 21:00 today
        m.schedule = MacroSchedule(enabled=True, mode="daily", daily_time="21:00")
        t_evening = datetime.datetime(2026, 12, 3, 21, 0, 10, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual([x.id for x in sched.due([m], t_evening)], [m.id])
        # Second tick at 21:00 still does not double-fire
        self.assertEqual(sched.due([m], t_evening + 20), [])

    def test_m5_pixel_coords_clamped_to_client_rect(self):
        self.assertEqual(resolve_client_point(400, 300, x=900, y=700, coord_mode="pixel"), (399, 299))
        self.assertEqual(resolve_client_point(400, 300, x=-50, y=-10, coord_mode="pixel"), (0, 0))

    def test_m6_recorder_filters_launcher_hotkeys_and_unfocused_keys(self):
        focused = {"val": True}
        conv = RawEventConverter(
            record_hotkey="F11",
            target_hwnd=555,
            is_target_foreground_fn=lambda _h: focused["val"],
        )
        # F9 (Minimize All) and Ctrl+Shift+F12 (Emergency Stop) must not be recorded
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x78, 0, 1.0))  # F9
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x78, 0, 1.05))

        # Keys while another app has focus are ignored
        focused["val"] = False
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x41, 0, 2.0))
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x41, 0, 2.1))

        # Keys while target is focused are recorded; if focus leaves mid-hold, key_up still closes cleanly
        focused["val"] = True
        self.assertIsNotNone(conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 3.0))
        focused["val"] = False
        self.assertIsNotNone(conv.feed_keyboard(WM_KEYUP, 0x57, 0, 3.2))
        self.assertEqual([s.type for s in conv.steps], ["key_down", "wait", "key_up"])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only session cursor test")
    def test_m7_foreground_session_restores_cursor_on_exit(self):
        calls = []

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return 0

            def GetForegroundWindow(self):
                return 111

            def SetForegroundWindow(self, h):
                calls.append(("SetForegroundWindow", h))
                return 1

            def BringWindowToTop(self, h):
                calls.append(("BringWindowToTop", h))
                return 1

            def GetCursorPos(self, pt_ptr):
                pt_ptr._obj.x = 321
                pt_ptr._obj.y = 654
                return 1

            def SetCursorPos(self, x, y):
                calls.append(("SetCursorPos", x, y))
                return 1

        fg = ForegroundInput(user32=_MockU32())
        with fg.session(222):
            pass
        self.assertIn(("SetCursorPos", 321, 654), calls)
        self.assertIn(("SetForegroundWindow", 111), calls)


class Round1LowFixesTests(unittest.TestCase):
    def test_l1_hotkey_reload_and_stop_from_callback_do_not_stall_or_raise(self):
        import queue as _q

        class _K32:
            def GetCurrentThreadId(self):
                return threading.get_ident()

        class _U32:
            def __init__(self):
                self.q = _q.Queue()
                self.reg = {}

            def RegisterHotKey(self, _h, i, m, vk):
                self.reg[i] = (m, vk)
                return 1

            def UnregisterHotKey(self, _h, i):
                self.reg.pop(i, None)
                return 1

            def GetMessageW(self, ptr, _h, _mn, _mx):
                mid, wp, lp = self.q.get(timeout=2.0)
                ptr._obj.message = mid
                ptr._obj.wParam = wp
                ptr._obj.lParam = lp
                return 0 if mid == GlobalHotkeyManager.WM_QUIT else 1

            def PostThreadMessageW(self, _t, mid, wp, lp):
                self.q.put((mid, wp, lp))
                return 1

        class _WU:
            is_windows = True
            user32 = _U32()
            kernel32 = _K32()

        wu = _WU()
        reloaded_result = {}
        done = threading.Event()
        mgr_holder = {}

        def cb():
            mgr = mgr_holder["mgr"]
            reloaded_result["res"] = mgr.reload({9: (0, 0x71, lambda: None)})
            mgr.stop()  # Must not raise RuntimeError("cannot join current thread")
            done.set()

        mgr = GlobalHotkeyManager(wu, {1: (0, 0x70, cb)})
        mgr_holder["mgr"] = mgr
        mgr.start()
        wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, 1, 0)
        self.assertTrue(done.wait(timeout=1.0))
        self.assertEqual(reloaded_result["res"], ([9], []))
        # Thread exits cleanly after WM_QUIT
        mgr.stop()

    def test_l2_upper_bounds_rejected(self):
        with self.assertRaises(ValueError):
            MacroStep("wait", {"ms": MAX_DELAY_MS + 1})
        with self.assertRaises(ValueError):
            MacroStep("loop_start", {"count": MAX_LOOP_COUNT + 1})
        with self.assertRaises(ValueError):
            Macro(name="HugeLoop", loop_mode="count", loop_count=MAX_LOOP_COUNT + 1)

    def test_l3_duplicate_macro_ids_deduplicated_on_load(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "version": 1,
                        "macros": [
                            {"id": "dup1", "name": "First", "steps": []},
                            {"id": "dup1", "name": "Second", "steps": []},
                        ],
                    },
                    f,
                )
            st = MacroStorage(path)
            macros, _ = st.load()
            self.assertEqual(len(macros), 2)
            self.assertNotEqual(macros[0].id, macros[1].id)

    def test_l4_zero_delay_inner_loop_yields_between_iterations(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="background")
        waits = []
        eng = MacroEngine(
            input_factory=lambda _m: fake,
            wait_fn=lambda ev, sec: (waits.append(sec) or ev.is_set()),
            min_infinite_loop_ms=10,
        )
        m = Macro(
            name="TightInner",
            delivery_mode="background",
            steps=[
                MacroStep("loop_start", {"count": 4}),
                MacroStep("key_down", {"key": "A"}),
                MacroStep("key_up", {"key": "A"}),
                MacroStep("loop_end", {}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[1])
        eng.wait_for_macro(m.id, timeout=2.0)
        # 3 inter-iteration yields for a 4-iteration zero-delay inner loop
        self.assertEqual(len(waits), 3)
        self.assertTrue(all(abs(w - 0.01) < 1e-6 for w in waits))

    def test_l6_debug_logger_reuses_fixed_name_without_leaking(self):
        before = len(logging.Logger.manager.loggerDict)
        for _ in range(10):
            create_macro_debug_logger(None, False)
        after = len(logging.Logger.manager.loggerDict)
        self.assertLessEqual(after - before, 1)

    def test_l7_active_roblox_returns_empty_when_other_window_is_foreground(self):
        class _U32:
            def GetForegroundWindow(self):
                return 9999  # Browser, not Roblox

        class _WU:
            is_windows = True
            user32 = _U32()

            def _enum_roblox_windows(self):
                return [(1111, 500)]

        eng = MacroEngine(win_utils=_WU())
        m = Macro(name="ActiveOnly", target_scope="active_roblox")
        self.assertEqual(eng.resolve_target_hwnds(m), [])


if __name__ == "__main__":
    unittest.main()
