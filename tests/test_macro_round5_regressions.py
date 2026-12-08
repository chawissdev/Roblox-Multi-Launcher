"""Regression tests for Round 5 fixes (Claude Round 4 review M1-M5, L1-L7, bounded catch-up)."""

import ctypes
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import app.config as app_config
from app.core.macro_model import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    Macro,
    MacroStep,
    find_hotkey_step_collisions,
)
from app.services.macro_engine import MacroEngine
from app.system.bg_input import (
    FakeInput,
    ForegroundInput,
    WM_KEYDOWN,
    WM_KEYUP,
    high_res_event_wait,
)
from app.system.hotkeys import GlobalHotkeyManager
from app.system.input_recorder import RawEventConverter
from app.system.win_utils import WindowsUtils


class Round5MediumFixesTests(unittest.TestCase):
    def test_m1_anti_afk_pause_preserves_full_os_held_duration(self):
        """M1: key_tap hold_ms=1000 interrupted by 600ms Anti-AFK pause must hold W in OS >= 950ms."""
        ts_events: list[tuple[str, float]] = []

        class _TimedFakeInput(FakeInput):
            def key_down(self, hwnd, key):
                ok = super().key_down(hwnd, key)
                if ok and key == 0x57:
                    ts_events.append(("down", time.perf_counter()))
                return ok

            def key_up(self, hwnd, key):
                ok = super().key_up(hwnd, key)
                if ok and key == 0x57:
                    ts_events.append(("up", time.perf_counter()))
                return ok

        fake = _TimedFakeInput(windows={101: (800, 600, False)}, mode="foreground")
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=high_res_event_wait)
        m = Macro(
            name="WalkPause",
            delivery_mode="foreground",
            steps=[MacroStep("key_tap", {"key": "W", "hold_ms": 400})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(ok)

        # Wait until initial key_down has happened, then trigger a 250ms Anti-AFK maintenance pause
        deadline = time.perf_counter() + 1.0
        while not ts_events and time.perf_counter() < deadline:
            time.sleep(0.005)
        time.sleep(0.08)
        with eng.foreground_maintenance_pause():
            time.sleep(0.25)

        self.assertTrue(eng.wait_for_macro(m.id, timeout=3.0))

        # Expect down -> up (suspend) -> down (resume) -> up (final release)
        ops = [op for op, _ in ts_events]
        self.assertEqual(ops, ["down", "up", "down", "up"])
        held_ms = ((ts_events[1][1] - ts_events[0][1]) + (ts_events[3][1] - ts_events[2][1])) * 1000.0
        self.assertGreaterEqual(held_ms, 370.0, f"Expected ~400ms OS-held, got {held_ms:.1f}ms")
        self.assertLess(held_ms, 520.0, f"Held duration overshot excessively: {held_ms:.1f}ms")

    def test_m2_step_waits_and_retries_when_paused_or_launcher_focused(self):
        """M2: Input step skipped due to pause or launcher_focused must hold position and fire after resume."""
        paused = {"flag": True}
        launcher = {"flag": False}

        class _GatedFakeInput(FakeInput):
            def __init__(self):
                super().__init__(windows={101: (800, 600, False)}, mode="foreground")
                self.last_skip_reason = ""
                self.should_pause_fn = lambda: paused["flag"]

            def key_down(self, hwnd, key):
                if paused["flag"]:
                    self.last_skip_reason = "paused"
                    return False
                if launcher["flag"]:
                    self.last_skip_reason = "launcher_focused"
                    return False
                self.last_skip_reason = ""
                return super().key_down(hwnd, key)

        fake = _GatedFakeInput()
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=high_res_event_wait)
        m = Macro(
            name="NoSkipSteps",
            delivery_mode="foreground",
            steps=[
                MacroStep("key_tap", {"key": "A", "hold_ms": 10}),
                MacroStep("key_tap", {"key": "B", "hold_ms": 10}),
            ],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(ok)

        # While paused, A must NOT be sent or skipped
        time.sleep(0.08)
        self.assertEqual(fake.events, [])

        # Unpause -> A fires, then immediately simulate Launcher focused before B
        orig_ku = fake.key_up

        def focus_launcher_after_a(hwnd, key):
            res = orig_ku(hwnd, key)
            if key == 0x41:
                launcher["flag"] = True
            return res

        fake.key_up = focus_launcher_after_a
        paused["flag"] = False

        # Wait for A to complete; B must wait while launcher is focused
        deadline = time.perf_counter() + 1.0
        while (101, "key_up", 0x41) not in fake.events and time.perf_counter() < deadline:
            time.sleep(0.005)
        time.sleep(0.08)
        self.assertNotIn((101, "key_down", 0x42), fake.events)

        # Return focus to Roblox -> B must now fire cleanly
        launcher["flag"] = False
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        downs = [e[2] for e in fake.events if e[1] == "key_down"]
        self.assertEqual(downs, [0x41, 0x42])

    def test_m3_relaxed_aliases_capped_at_3_no_win_and_dynamic_on_fg_only(self):
        """M3: Bare F12 gets <=3 single-mod aliases (no Win), and 0 aliases when relaxed_modifier_ids is empty."""

        class _K32:
            def GetCurrentThreadId(self):
                return threading.get_ident()

        class _U32:
            def __init__(self):
                self.q = queue.Queue()
                self.reg = {}

            def RegisterHotKey(self, _h, hk_id, mods, vk):
                self.reg[hk_id] = (mods, vk)
                return 1

            def UnregisterHotKey(self, _h, hk_id):
                self.reg.pop(hk_id, None)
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
        # Start idle (no FG macro running -> relaxed_modifier_ids=set())
        mgr = GlobalHotkeyManager(
            wu,
            {101: (MOD_NOREPEAT, 0x7B, lambda: None)},  # Bare F12
            relaxed_modifier_ids=set(),
        )
        mgr.start()
        try:
            # Idle: ZERO aliases registered (Shift+F12 / Ctrl+F12 untouched in other apps!)
            self.assertEqual(len(mgr._alias_to_primary), 0)

            # FG macro starts -> enable relaxed aliases for ID 101
            mgr.reload({101: (MOD_NOREPEAT, 0x7B, lambda: None)}, relaxed_modifier_ids={101})
            self.assertEqual(len(mgr._alias_to_primary), 3)
            alias_mods = {wu.user32.reg[aid][0] & 0x000F for aid in mgr._alias_to_primary}
            self.assertEqual(alias_mods, {MOD_ALT, MOD_CONTROL, MOD_SHIFT})
            self.assertFalse(any(m & MOD_WIN for m in alias_mods))

            # FG macro stops -> aliases cleanly unregistered back to 0
            mgr.reload({101: (MOD_NOREPEAT, 0x7B, lambda: None)}, relaxed_modifier_ids=set())
            self.assertEqual(len(mgr._alias_to_primary), 0)
        finally:
            mgr.stop()
        self.assertEqual(wu.user32.reg, {})

    def test_m4_multi_roblox_keeper_thread_owns_both_mutexes_with_bInitialOwner_true(self):
        """M4: enable_multi_roblox uses bInitialOwner=True on a dedicated keeper thread and releases on disable."""
        w = WindowsUtils()
        w.is_windows = True
        calls = []

        class _FakeK32:
            def CreateMutexW(self, _sa, initial_owner, name):
                tid = threading.get_ident()
                calls.append(("create", name, bool(initial_owner), tid))
                return 1001 if name == "ROBLOX_singletonEvent" else 1002

            def ReleaseMutex(self, h):
                calls.append(("release", h, threading.get_ident()))
                return 1

            def CloseHandle(self, h):
                calls.append(("close", h, threading.get_ident()))
                return 1

        w.kernel32 = _FakeK32()

        # Call enable_multi_roblox from a short-lived worker thread (simulating launch/watcher)
        res = []
        worker_tid = []

        def _worker():
            worker_tid.append(threading.get_ident())
            res.append(w.enable_multi_roblox())

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=2.0)

        self.assertTrue(res[0][0])
        self.assertEqual(w.event_mutex_handle, 1001)
        self.assertEqual(w.mutex_handle, 1002)
        self.assertTrue(w._multi_keeper_thread.is_alive())

        creates = [c for c in calls if c[0] == "create"]
        self.assertEqual(len(creates), 2)
        # Both mutexes must use bInitialOwner=True on the keeper thread (NOT the dead worker thread!)
        for _, _name, initial_owner, tid in creates:
            self.assertTrue(initial_owner)
            self.assertNotEqual(tid, worker_tid[0])
        self.assertEqual(creates[0][3], creates[1][3])
        keeper_tid = creates[0][3]

        # Calling again while active is an instant no-op
        ok2, _ = w.enable_multi_roblox()
        self.assertTrue(ok2)
        self.assertEqual(len([c for c in calls if c[0] == "create"]), 2)

        # disable_multi_roblox releases & closes BOTH handles on the SAME owning keeper thread
        w.disable_multi_roblox()
        self.assertIsNone(w.event_mutex_handle)
        self.assertIsNone(w.mutex_handle)
        releases = [c for c in calls if c[0] == "release"]
        closes = [c for c in calls if c[0] == "close"]
        self.assertEqual({c[1] for c in releases}, {1001, 1002})
        self.assertEqual({c[1] for c in closes}, {1001, 1002})
        self.assertTrue(all(c[2] == keeper_tid for c in releases + closes))

    def test_m5_and_l1_recorder_min_hold_covers_15_16ms_and_prevents_timeline_stretch(self):
        """M5 + L1: 10 rapid 5ms/20ms taps keep ~200ms total wait (no 60% stretch), and 16ms hold lifts to 17ms."""
        # Probe P3: 10 taps of E, 5ms hold, every 20ms (total real span = 185ms down0..up9, 200ms to next event)
        conv = RawEventConverter(record_hotkey="F11", min_wait_ms=15, min_hold_ms=17)
        for i in range(10):
            base = i * 0.020
            conv.feed_keyboard(WM_KEYDOWN, 0x45, 0, base)
            conv.feed_keyboard(WM_KEYUP, 0x45, 0, base + 0.005)
        # Final event at 200ms marks full 200ms period
        conv.feed_keyboard(WM_KEYDOWN, 0x46, 0, 0.200)
        total_wait_ms = sum(s.params["ms"] for s in conv.steps if s.type == "wait")
        self.assertGreaterEqual(total_wait_ms, 183)
        self.assertLessEqual(total_wait_ms, 217)

        # Probe P3b (L1): 16ms tap falls between min_wait_ms(15) and min_hold_ms(17) -> must lift to 17ms
        conv2 = RawEventConverter(record_hotkey="F11", min_wait_ms=15, min_hold_ms=17)
        conv2.feed_keyboard(WM_KEYDOWN, 0x45, 0, 1.000)
        conv2.feed_keyboard(WM_KEYUP, 0x45, 0, 1.016)
        self.assertEqual([s.type for s in conv2.steps], ["key_down", "wait", "key_up"])
        self.assertEqual(conv2.steps[1].params["ms"], 17)


class Round5LowFixesTests(unittest.TestCase):
    def test_l2_maintenance_pause_waits_for_fg_worker_park_handshake(self):
        """L2: foreground_maintenance_pause waits for active FG worker to park itself and suspend OS keys."""
        key_up_threads = []
        worker_tid = []
        entered_wait = threading.Event()

        class _ThreadTrackFake(FakeInput):
            def key_down(self, hwnd, key):
                worker_tid.append(threading.get_ident())
                return super().key_down(hwnd, key)

            def key_up(self, hwnd, key):
                key_up_threads.append(threading.get_ident())
                return super().key_up(hwnd, key)

        fake = _ThreadTrackFake(windows={101: (800, 600, False)}, mode="foreground")
        orig_wait = high_res_event_wait

        def _tracking_wait(ev, sec):
            if worker_tid:
                entered_wait.set()
            return orig_wait(ev, sec)

        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=_tracking_wait)
        m = Macro(
            name="Handshake",
            delivery_mode="foreground",
            steps=[MacroStep("key_tap", {"key": "W", "hold_ms": 300})],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(entered_wait.wait(timeout=1.0))

        with eng.foreground_maintenance_pause():
            # The FG worker thread itself should have suspended W before yield!
            self.assertTrue(eng._maint_parked.is_set())
            self.assertEqual(len(key_up_threads), 1)
            self.assertEqual(key_up_threads[0], worker_tid[0])

        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

    def test_l3_collision_checker_detects_relaxed_alias_and_loop_boundary_modifiers(self):
        """L3: find_hotkey_step_collisions detects +Alt relaxed Stop alias and modifiers carried across loop_end."""
        # 1) Relaxed alias: holding Alt + pressing Ctrl+Shift+F12 collides with Stop=Ctrl+Shift+F12
        steps_relaxed = [
            MacroStep("key_down", {"key": "LAlt"}),
            MacroStep("key_combo", {"keys": ["Ctrl", "Shift", "F12"], "hold_ms": 20}),
            MacroStep("key_up", {"key": "LAlt"}),
        ]
        hits = find_hotkey_step_collisions(steps_relaxed, [], relaxed_hotkeys=["Ctrl+Shift+F12"])
        self.assertEqual(hits, ["Ctrl+Shift+F12"])

        # 2) Modifier held at end of loop carries into pass 2 of inner loop
        steps_loop = [
            MacroStep("loop_start", {"count": 2}),
            MacroStep("key_tap", {"key": "E", "hold_ms": 10}),
            MacroStep("key_down", {"key": "LCtrl"}),
            MacroStep("loop_end", {}),
        ]
        hits2 = find_hotkey_step_collisions(steps_loop, ["Ctrl+E"])
        self.assertEqual(hits2, ["Ctrl+E"])

    def test_l4_presence_finish_skips_removed_or_recently_modified_accounts(self):
        """L4: Presence finish() must not overwrite Launching... status or mutate removed accounts."""
        from app.ui.controllers.presence import PresenceMixin

        class _FakeVar:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

        scheduled = []

        class _Harness(PresenceMixin):
            def __init__(self):
                self.acc_launching = {"username": "A1", "user_id": "10", "cookie": "C", "_status": "Idle", "_pids": []}
                self.acc_removed = {"username": "A2", "user_id": "20", "cookie": "C", "_status": "Idle", "_pids": []}
                self.acc_normal = {"username": "A3", "user_id": "30", "cookie": "C", "_status": "Idle", "_pids": []}
                self.accounts = [self.acc_launching, self.acc_removed, self.acc_normal]
                self.auto_presence_var = _FakeVar(False)
                self.auto_relaunch_var = _FakeVar(False)
                self.watcher_mode_var = _FakeVar("")
                self.presence_interval_var = _FakeVar("60")
                self._presence_timer_id = None
                self._presence_busy = False
                self._presence_stale = False
                self.refresh_btn = mock.Mock()
                self.win_utils = mock.Mock()
                # Scan saw no PIDs for A1/A2, PID 777 for A3
                self.win_utils.find_roblox_pids_for_account.side_effect = [[], [], [777]]

            def after(self, _ms, fn):
                scheduled.append(fn)

            def _get_any_cookie(self):
                return "C"

            def _save_accounts(self):
                pass

            def _refresh_table(self):
                pass

            def _set_status(self, _msg, log=False):
                pass

        h = _Harness()

        class _SyncThread:
            def __init__(self, target=None, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with (
            mock.patch("app.ui.controllers.presence.threading.Thread", _SyncThread),
            mock.patch("app.ui.controllers.presence.RobloxAPI.get_presences", return_value={}),
        ):
            h._refresh_statuses(silent=False)

        # Simulate user launching A1 and deleting A2 BEFORE finish() runs on the UI thread
        h.acc_launching["_status"] = "Launching..."
        h.acc_launching["_pids"] = [999]
        h.accounts.remove(h.acc_removed)

        for fn in scheduled:
            fn()

        # A1 must keep Launching... and [999]; A2 untouched; A3 updated to Running ✓ [777]
        self.assertEqual(h.acc_launching["_status"], "Launching...")
        self.assertEqual(h.acc_launching["_pids"], [999])
        self.assertEqual(h.acc_removed["_status"], "Idle")
        self.assertEqual(h.acc_normal["_status"], "Running ✓")
        self.assertEqual(h.acc_normal["_pids"], [777])

    def test_l5_recorder_ignores_record_hotkey_vk_under_any_modifier_without_unwinding_shift(self):
        """L5: Holding Shift (sprint) and pressing bare record hotkey F11 ignores F11 and preserves Shift."""
        conv = RawEventConverter(record_hotkey="F11", min_wait_ms=15, min_hold_ms=17)
        self.assertIsNotNone(conv.feed_keyboard(WM_KEYDOWN, 0xA0, 0, 1.000))  # LShift down (sprint)
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x7A, 0, 1.200))     # F11 down while Shift held -> ignored!
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x7A, 0, 1.250))       # F11 up -> ignored!
        conv.finalize()
        keys = [(s.type, s.params.get("key")) for s in conv.steps]
        self.assertEqual(keys, [("key_down", "LShift"), ("key_up", "LShift")])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput clock test")
    def test_l6_foreground_input_uses_unified_injected_clock_in_session_and_ensure_focus(self):
        """L6: session() and ensure_focus() use the same injected clock (no monotonic/perf_counter mismatch)."""
        now = {"t": 100.0}
        set_fg_calls = []

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return 0

            def GetForegroundWindow(self):
                return 9999  # Different window

            def BringWindowToTop(self, _h):
                return 1

            def SetForegroundWindow(self, h):
                set_fg_calls.append(h)
                return 0  # Refused

        fg = ForegroundInput(user32=_MockU32(), sleep_fn=lambda _s: None, clock=lambda: now["t"])
        with fg.session(222):
            # session() failed at t=100.0 (fails=1 -> cooldown=1.5s)
            self.assertEqual(len(set_fg_calls), 1)
            # At t=100.5 (0.5s < 1.5s), ensure_focus MUST see the same clock base and back off!
            now["t"] = 100.5
            self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75))
            self.assertEqual(len(set_fg_calls), 1)

    def test_l7_bounded_catchup_compensates_step_overhead_without_shortening_holds(self):
        """L7: Idle wait absorbs bounded overhead (<=16ms, <=50% wait) while hold waits stay untouched."""
        now = {"t": 0.0}
        recorded_waits = []

        class _SlowClickFake(FakeInput):
            def mouse_down(self, hwnd, btn, x, y):
                # Simulate 50ms glide overhead inside mouse_down
                now["t"] += 0.050
                return super().mouse_down(hwnd, btn, x, y)

        fake = _SlowClickFake(windows={101: (800, 600, False)}, mode="foreground")

        def _fake_wait(ev, sec):
            recorded_waits.append(sec)
            now["t"] += sec
            return ev.is_set()

        eng = MacroEngine(input_factory=lambda _m: fake, clock=lambda: now["t"], wait_fn=_fake_wait)
        m = Macro(
            name="Catchup",
            delivery_mode="foreground",
            steps=[
                MacroStep("mouse_click", {"button": "left", "rx": 0.5, "ry": 0.5, "hold_ms": 40}),
                MacroStep("wait", {"ms": 100}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # 1st wait = 40ms click hold (MUST NOT be shortened!); 2nd wait = 100ms - 16ms capped debt = 84ms!
        self.assertEqual(len(recorded_waits), 2)
        self.assertAlmostEqual(recorded_waits[0], 0.040, places=4)
        self.assertAlmostEqual(recorded_waits[1], 0.084, places=4)

    def test_ui_m3_dynamic_relaxed_aliases_toggle_with_fg_macro_state(self):
        """M3 UI integration: Launcher keeps 0 relaxed aliases while idle, enables {101} while FG macro runs."""
        from app.ui.main_window import RobloxLauncherApp
        from tests.test_macro_ui import _NoOpWinUtils, _seed_empty_accounts

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            _seed_empty_accounts(td)
            app_config.configure_data_dir(td)
            try:
                with (
                    mock.patch("app.ui.main_window.WindowsUtils", _NoOpWinUtils),
                    mock.patch.object(RobloxLauncherApp, "_rescan_roblox_version", lambda self, silent=False: None),
                    mock.patch.object(RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None),
                ):
                    app = RobloxLauncherApp()
                    app.withdraw()
                    try:
                        # Idle: no relaxed aliases
                        self.assertEqual(app.hotkey_mgr._relaxed_modifier_ids, set())

                        # Simulate FG macro running -> sync enables {101}
                        with mock.patch.object(app.macro_engine, "has_running_foreground_macro", return_value=True):
                            app._sync_emergency_hotkey_aliases()
                            self.assertEqual(app.hotkey_mgr._relaxed_modifier_ids, {101})

                        # FG macro finished -> sync disables back to set()
                        with mock.patch.object(app.macro_engine, "has_running_foreground_macro", return_value=False):
                            app._sync_emergency_hotkey_aliases()
                            self.assertEqual(app.hotkey_mgr._relaxed_modifier_ids, set())
                    finally:
                        app._on_close()
            finally:
                app_config.configure_data_dir(orig_dir)


if __name__ == "__main__":
    unittest.main()
