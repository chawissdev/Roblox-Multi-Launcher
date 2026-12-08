"""Regression tests for Round 3 deep audit bug fixes (macro engine, input, recorder, UI, watcher, tools)."""

import contextlib
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import app.config as app_config
from app.core.macro_model import Macro, MacroSchedule, MacroStep
from app.services.macro_engine import MacroEngine
from app.system.bg_input import (
    BackgroundInput,
    FakeInput,
    ForegroundInput,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
)
from app.system.input_recorder import RawEventConverter
from app.ui.dialogs.macro_step_dialog import tk_event_to_hotkey, tk_event_to_key_name


class Round3EngineAndInputFixesTests(unittest.TestCase):
    def test_foreground_releases_global_key_and_button_even_after_window_closes(self):
        fake = FakeInput(windows={101: (800, 600, False)}, mode="foreground")
        orig_mouse_down = fake.mouse_down

        def close_on_mouse_down(hwnd, btn, x, y):
            ok = orig_mouse_down(hwnd, btn, x, y)
            # Simulate Roblox crashing immediately after mouse_down while W + left button are held
            fake.close_window(hwnd)
            return ok

        fake.mouse_down = close_on_mouse_down
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=lambda ev, _s: ev.is_set())
        m = Macro(
            name="CrashWhileHeld",
            delivery_mode="foreground",
            steps=[
                MacroStep("key_down", {"key": "W"}),
                MacroStep("mouse_down", {"button": "left", "rx": 0.5, "ry": 0.5}),
                MacroStep("wait", {"ms": 1000}),
            ],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Foreground SendInput mutates global OS input state -> must release even though hwnd closed
        self.assertIn((101, "key_up", 0x57), fake.events)
        self.assertIn((101, "mouse_up", "left", 400, 300), fake.events)
        events = eng.drain_events()
        finished = [e for e in events if e["event"] == "finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["reason"], "window_closed")

    def test_stuck_keys_released_inside_session_before_exit_and_between_loops(self):
        trace = []
        fake = FakeInput(windows={101: (800, 600, False)}, mode="foreground")

        @contextlib.contextmanager
        def traced_session(hwnd):
            trace.append(("session_enter", hwnd))
            try:
                yield {"hwnd": hwnd, "mode": "foreground", "minimized": False}
            finally:
                trace.append(("session_exit", hwnd))

        orig_key_down = fake.key_down
        orig_key_up = fake.key_up
        fake.session = traced_session
        fake.key_down = lambda h, k: (trace.append(("key_down", h, k)) or orig_key_down(h, k))
        fake.key_up = lambda h, k: (trace.append(("key_up", h, k)) or orig_key_up(h, k))

        eng = MacroEngine(
            input_factory=lambda _m: fake,
            wait_fn=lambda ev, sec: (trace.append(("sleep", sec)) or ev.is_set()),
        )
        # Macro intentionally leaves W down at end of iteration with 2 loops + 500ms loop delay
        m = Macro(
            name="UnclosedHold",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=2,
            loop_delay_ms=500,
            steps=[MacroStep("key_down", {"key": "W"})],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Expected order: session_enter -> key_down -> key_up -> sleep(0.5) -> key_down -> key_up -> session_exit
        self.assertEqual(
            trace,
            [
                ("session_enter", 101),
                ("key_down", 101, 0x57),
                ("key_up", 101, 0x57),
                ("sleep", 0.5),
                ("key_down", 101, 0x57),
                ("key_up", 101, 0x57),
                ("session_exit", 101),
            ],
        )

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput guard test")
    def test_foreground_skips_sendinput_when_focus_cannot_be_acquired(self):
        sent_inputs = []

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return 0

            def GetForegroundWindow(self):
                return 9999  # Different window (e.g. browser), never yields focus

            def BringWindowToTop(self, _h):
                return 1

            def SetForegroundWindow(self, _h):
                return 0  # Focus refused

            def MapVirtualKeyW(self, _vk, _t):
                return 0x11

            def SendInput(self, count, _arr, _sz):
                sent_inputs.append(count)
                return count

        fg = ForegroundInput(user32=_MockU32(), sleep_fn=lambda _s: None)
        self.assertFalse(fg.key_down(222, "W"))
        self.assertFalse(fg.send_char(222, ord("A")))
        self.assertFalse(fg.mouse_move(222, 100, 100))
        self.assertFalse(fg.mouse_down(222, "left", 100, 100))
        self.assertFalse(fg.mouse_wheel(222, 120, 100, 100))
        self.assertEqual(sent_inputs, [])

        # key_up and mouse_up MUST still dispatch SendInput to clear global OS state
        self.assertTrue(fg.key_up(222, "W"))
        self.assertTrue(fg.mouse_up(222, "left", 100, 100))
        self.assertEqual(len(sent_inputs), 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput batch_session test")
    def test_foreground_batch_session_restores_prev_fg_and_cursor_once_per_round(self):
        calls = []
        state = {"fg": 100}

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return 0

            def GetForegroundWindow(self):
                return state["fg"]

            def BringWindowToTop(self, h):
                calls.append(("BringWindowToTop", h))
                return 1

            def SetForegroundWindow(self, h):
                calls.append(("SetForegroundWindow", h))
                state["fg"] = h
                return 1

            def GetCursorPos(self, pt_ptr):
                pt_ptr._obj.x = 50
                pt_ptr._obj.y = 60
                return 1

            def SetCursorPos(self, x, y):
                calls.append(("SetCursorPos", x, y))
                return 1

        fg = ForegroundInput(user32=_MockU32(), sleep_fn=lambda _s: None)
        with fg.batch_session():
            with fg.session(201):
                pass
            with fg.session(202):
                pass

        fg_switches = [h for op, h in ((c[0], c[1]) for c in calls if c[0] == "SetForegroundWindow")]
        cursor_restores = [c for c in calls if c[0] == "SetCursorPos"]
        # Must switch 201 -> 202 -> 100 (NO bounce back to 100 between 201 and 202)
        self.assertEqual(fg_switches, [201, 202, 100])
        self.assertEqual(cursor_restores, [("SetCursorPos", 50, 60)])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only absolute virtual coord test")
    def test_client_to_abs_virtual_pixel_center_no_off_by_one(self):
        class _MockU32:
            def ClientToScreen(self, _h, pt_ptr):
                return 1

            def GetSystemMetrics(self, idx):
                # 1920x1080 single display at (0, 0)
                return {76: 0, 77: 0, 78: 1920, 79: 1080}[idx]

        fg = ForegroundInput(user32=_MockU32())
        for px in (0, 1, 2, 100, 959, 960, 1918, 1919):
            nx, ny = fg._client_to_abs_virtual(1, px, 1)
            # Windows converts normalized dx back via floor(dx * width / 65536)
            mapped_x = (nx * 1920) // 65536
            mapped_y = (ny * 1080) // 65536
            self.assertEqual(mapped_x, px, f"pixel {px} mapped to {mapped_x} via nx={nx}")
            self.assertEqual(mapped_y, 1)

    def test_type_text_no_sleep_between_utf16_surrogate_pair(self):
        sleeps = []
        posted = []
        bg = BackgroundInput(
            post=lambda h, m, wp, lp: (posted.append(wp) or True),
            is_window_fn=lambda _h: True,
        )
        # '😀' is 2 UTF-16 code units (surrogate pair), followed by 'A' -> only 1 sleep between 😀 and A
        bg.type_text(42, "😀A", interval_ms=20, wait_fn=lambda s: (sleeps.append(s) or False))
        self.assertEqual(posted, [0xD83D, 0xDE00, ord("A")])
        self.assertEqual(len(sleeps), 1)

    def test_mouse_click_inside_inner_loop_marks_slept_no_extra_yield(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="background")
        waits = []
        eng = MacroEngine(
            input_factory=lambda _m: fake,
            wait_fn=lambda ev, sec: (waits.append(sec) or ev.is_set()),
            min_infinite_loop_ms=10,
        )
        m = Macro(
            name="ClickLoop",
            delivery_mode="background",
            steps=[
                MacroStep("loop_start", {"count": 3}),
                MacroStep("mouse_click", {"button": "left", "rx": 0.5, "ry": 0.5, "hold_ms": 40}),
                MacroStep("loop_end", {}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[1])
        eng.wait_for_macro(m.id, timeout=2.0)
        # Exactly 3 holds of 40ms, zero spurious 10ms loop yields
        self.assertEqual(len(waits), 3)
        self.assertTrue(all(abs(w - 0.04) < 1e-6 for w in waits))

    def test_key_combo_deduplicates_duplicate_keys(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="background")
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=lambda ev, _s: ev.is_set())
        m = Macro(
            name="DupCombo",
            steps=[MacroStep("key_combo", {"keys": ["Shift", "Shift", "A"], "hold_ms": 0})],
        )
        eng.start_macro(m, explicit_hwnds=[1])
        eng.wait_for_macro(m.id, timeout=2.0)
        downs = [e for e in fake.events if e[1] == "key_down"]
        ups = [e for e in fake.events if e[1] == "key_up"]
        self.assertEqual(downs, [(1, "key_down", 0x10), (1, "key_down", 0x41)])
        self.assertEqual(ups, [(1, "key_up", 0x41), (1, "key_up", 0x10)])

    def test_engine_snapshots_macro_against_concurrent_step_edits(self):
        fake = FakeInput(windows={1: (800, 600, False)}, mode="background")
        entered = threading.Event()
        release = threading.Event()

        def blocking_wait(ev, _sec):
            entered.set()
            release.wait(timeout=2.0)
            return ev.is_set()

        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=blocking_wait)
        m = Macro(
            name="LiveEdit",
            steps=[
                MacroStep("loop_start", {"count": 2}),
                MacroStep("key_tap", {"key": "A", "hold_ms": 10}),
                MacroStep("loop_end", {}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[1])
        self.assertTrue(entered.wait(timeout=1.0))
        # Mutate the caller's Macro object mid-run (e.g. user cleared steps in UI)
        m.steps.clear()
        release.set()
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        events = eng.drain_events()
        self.assertFalse(any(e["event"] == "error" for e in events))
        self.assertEqual(len([e for e in fake.events if e == (1, "key_down", 0x41)]), 2)

    def test_resolve_target_hwnds_falls_back_to_live_pid_lookup_when_cached_pids_stale(self):
        class _WU:
            is_windows = True
            user32 = None

            def _enum_roblox_windows(self):
                return [(5001, 888), (5002, 999)]

            def find_roblox_pids_for_account(self, tracked_pids=None, tracker_id="", user_id=""):
                return [999] if user_id == "42" else []

        eng = MacroEngine(win_utils=_WU())
        accounts = [
            {"username": "Alt1", "user_id": "42", "enabled": True, "_pids": []},  # empty cached _pids
            {"username": "Alt2", "user_id": "43", "enabled": False, "_pids": [888]},
        ]
        m = Macro(name="CheckedOnly", target_scope="checked")
        self.assertEqual(eng.resolve_target_hwnds(m, accounts=accounts), [5002])


class Round3RecorderFixesTests(unittest.TestCase):
    def test_recorder_ignores_overlapping_window_clicks_clamps_drag_out_and_finalizes(self):
        on_target = {"val": True}
        conv = RawEventConverter(
            record_hotkey="F11",
            target_hwnd=999,
            screen_to_client_fn=lambda _h, sx, sy: (sx, sy, 800, 600),
            is_point_on_target_fn=lambda _h, _sx, _sy: on_target["val"],
        )
        # Orphan pre-recording key_up and mouse_up must be ignored
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x57, 0, 0.5))
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONUP, 100, 100, 0, 0, 0.6))

        # Click on overlapping Launcher "Stop Rec" button sitting over Roblox rect -> ignored
        on_target["val"] = False
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONDOWN, 200, 200, 0, 0, 1.0))

        # Valid press inside Roblox, drag outside client bounds, release outside -> clamped mouse_up recorded!
        on_target["val"] = True
        self.assertIsNotNone(conv.feed_mouse(WM_LBUTTONDOWN, 100, 100, 0, 0, 2.0))
        on_target["val"] = False
        up_step = conv.feed_mouse(WM_LBUTTONUP, 950, -20, 0, 0, 2.2)
        self.assertIsNotNone(up_step)
        self.assertEqual(up_step.type, "mouse_up")
        self.assertEqual((up_step.params["x"], up_step.params["y"]), (799, 0))

        # Hold W and stop recording without releasing -> finalize() synthesizes key_up(W)
        self.assertIsNotNone(conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 3.0))
        added = conv.finalize()
        self.assertEqual([(s.type, s.params["key"]) for s in added], [("key_up", "W")])
        self.assertEqual(conv.steps[-1].type, "key_up")

    def test_recorder_unwinds_modifier_downs_on_ignored_hotkey_and_preserves_timestamps(self):
        conv = RawEventConverter(
            record_hotkey="F11",
            ignored_hotkeys=("Ctrl+Shift+F12",),
            min_wait_ms=15,
        )
        conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 1.0)
        conv.feed_keyboard(WM_KEYUP, 0x57, 0, 1.2)
        # User presses Ctrl+Shift+F12 to trigger Emergency Stop
        conv.feed_keyboard(WM_KEYDOWN, 0xA2, 0, 2.0)  # LCtrl
        conv.feed_keyboard(WM_KEYDOWN, 0xA0, 0, 2.05)  # LShift
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x7B, 0, 2.1))  # F12
        # Releases of F12, LShift, LCtrl must all be suppressed too
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x7B, 0, 2.15))
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0xA0, 0, 2.16))
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0xA2, 0, 2.17))

        # Only W down, wait 200ms, W up should remain (no leaked LCtrl / LShift)
        self.assertEqual([s.type for s in conv.steps], ["key_down", "wait", "key_up"])
        # Subsequent key at t=3.2 should measure 2000ms from W key_up (1.2), not from unwound LCtrl (2.0)
        conv.feed_keyboard(WM_KEYDOWN, 0x20, 0, 3.2)
        self.assertEqual(conv.steps[-2].type, "wait")
        self.assertEqual(conv.steps[-2].params["ms"], 2000)

    def test_recorder_lshift_and_rshift_modifier_tracking(self):
        conv = RawEventConverter(
            record_hotkey="F11",
            ignored_hotkeys=("Shift+F1",),
            min_wait_ms=15,
        )
        conv.feed_keyboard(WM_KEYDOWN, 0xA0, 0, 1.0)  # LShift down
        conv.feed_keyboard(WM_KEYDOWN, 0xA1, 0, 1.02)  # RShift down
        conv.feed_keyboard(WM_KEYUP, 0xA0, 0, 1.04)  # LShift up (RShift still held!)
        # Shift+F1 must still be recognized as ignored hotkey
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x70, 0, 1.06))


class Round3DialogAndControllerFixesTests(unittest.TestCase):
    def test_tk_event_to_key_name_allow_modifiers_flag(self):
        ev_shift = types.SimpleNamespace(keysym="Shift_L", keycode=0xA0, state=0x0001)
        self.assertIsNone(tk_event_to_key_name(ev_shift))
        self.assertEqual(tk_event_to_key_name(ev_shift, allow_modifiers=True), "LShift")
        self.assertIsNone(tk_event_to_hotkey(ev_shift))

    def test_periodic_anti_afk_skipped_while_foreground_macro_running(self):
        from app.ui.controllers.tools import WindowToolsMixin

        class _FakeVar:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

            def set(self, v):
                self._v = v

        class _Harness(WindowToolsMixin):
            def __init__(self):
                self.auto_trim_10m_var = _FakeVar(False)
                self.anti_afk_10m_var = _FakeVar(True)
                self.periodic_status_var = _FakeVar("")
                self._periodic_timer_id = None
                self._periodic_next_ts = None
                self.win_utils = mock.Mock()
                self.macro_engine = mock.Mock()
                self.macro_engine.has_running_foreground_macro.return_value = True
                self.logs = []

            def after(self, _ms, _fn):
                return "t1"

            def after_cancel(self, _tid):
                pass

            def _append_log(self, msg):
                self.logs.append(msg)

            def _set_status(self, msg, log=False):
                self.logs.append(msg)

        h = _Harness()
        orig_thread = threading.Thread

        class _SyncThread:
            def __init__(self, target=None, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with mock.patch("app.ui.controllers.tools.threading.Thread", _SyncThread):
            h._run_periodic_tasks(manual=False)

        h.win_utils.anti_afk_roblox.assert_not_called()
        self.assertTrue(any("Skipped Anti-AFK" in line for line in h.logs))

    def test_watcher_disabling_mid_relaunch_stops_remaining_queue(self):
        from tests.test_watcher import _FakeWatcherApp, _run_sync

        acc1 = {"username": "A1", "user_id": "1", "target": "123", "cookie": "C", "enabled": True, "_last_launch_ts": 0}
        acc2 = {"username": "A2", "user_id": "2", "target": "123", "cookie": "C", "enabled": True, "_last_launch_ts": 0}
        win_utils = mock.Mock()
        win_utils.find_roblox_pids_for_account.return_value = []
        app = _FakeWatcherApp([acc1, acc2], win_utils, mode="Process Only")
        app._set_status = mock.Mock()
        app._on_setting_changed = mock.Mock()

        launched = []

        def fake_launch(_app, acc, **_kw):
            launched.append(acc["username"])
            # User turns Watcher OFF after first account relaunches
            app.auto_relaunch_var.set(False)
            app._toggle_auto_relaunch(save=False)
            return True, 0.1, "ok"

        with (
            mock.patch("app.ui.controllers.watcher.launch_single_account", side_effect=fake_launch),
            mock.patch("app.ui.controllers.watcher.prepare_launch_environment"),
            mock.patch("app.ui.controllers.watcher.time.sleep"),
        ):
            _run_sync(app, manual=False)

        self.assertEqual(launched, ["A1"])

    def test_controller_dirty_flush_invalid_schedule_pick_point_and_stopped_status(self):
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
                        m = Macro(
                            name="FlushTest",
                            delivery_mode="foreground",
                            loop_mode="count",
                            loop_count=1,
                            steps=[MacroStep("key_down", {"key": "W"})],
                        )
                        app.macros.append(m)
                        app._selected_macro_id = m.id
                        app._save_macros_to_disk()
                        app._sync_macro_ui()

                        # 1) Uncommitted Entry edit (loop_count=4) is flushed when _macro_run_selected runs
                        app.macro_loop_count_var.set("4")
                        started = []
                        app.macro_engine.start_macro = lambda macro, **_kw: (started.append(macro) or (True, "ok"))
                        app._macro_run_selected()
                        self.assertEqual(len(started), 1)
                        self.assertEqual(started[0].loop_count, 4)

                        # 2) Invalid interval input on same mode is rejected instead of silently ignored
                        app.macro_sched_value_var.set("not_a_number")
                        self.assertFalse(app._on_macro_config_changed())
                        self.assertIn("Invalid setting", app.macro_status_var.get())

                        # 3) _pick_roblox_point returns None when no Roblox windows exist (never accepts random windows)
                        with mock.patch("app.ui.controllers.macros.pick_point_once") as pick_mock:
                            self.assertIsNone(app._pick_roblox_point())
                            pick_mock.assert_not_called()

                        # 4) _macro_test_input on bare key_down appends a brief hold wait so Roblox sees it
                        started.clear()
                        app.macros_view.step_tree.selection_set("0")
                        app._macro_test_input()
                        self.assertEqual(len(started), 1)
                        self.assertEqual([s.type for s in started[0].steps], ["key_down", "wait"])

                        # 5) "finished" with reason="stopped" must NOT overwrite "Stopped" status message
                        app.macro_status_var.set("Stopped 'FlushTest'.")
                        app.macro_engine.status_queue.put(
                            {"event": "finished", "macro_id": m.id, "name": "FlushTest", "reason": "stopped"}
                        )
                        app._poll_macro_events()
                        self.assertEqual(app.macro_status_var.get(), "Stopped 'FlushTest'.")
                    finally:
                        app._on_close()
            finally:
                app_config.configure_data_dir(orig_dir)


if __name__ == "__main__":
    unittest.main()
