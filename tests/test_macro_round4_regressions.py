"""Regression tests for Round 4 fixes (Claude review H1-H5, M1-M7, L1-L4, L8-L10, Design #1)."""

import contextlib
import os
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
    is_safe_global_hotkey,
)
from app.services.macro_engine import MacroEngine
from app.system.bg_input import (
    FakeInput,
    ForegroundInput,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    _map_vk_with_layout,
    high_res_event_wait,
)
from app.system.hotkeys import GlobalHotkeyManager
from app.system.input_recorder import RawEventConverter
from app.system.win_utils import WindowsUtils


class Round4HighFixesTests(unittest.TestCase):
    def test_h1_high_res_event_wait_accurate_and_interruptible(self):
        ev = threading.Event()
        t0 = time.perf_counter()
        stopped = high_res_event_wait(ev, 0.018)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertFalse(stopped)
        # On Windows Event.wait(0.018) overshoots to ~31ms; hybrid wait stays tightly around ~18-24ms
        self.assertGreaterEqual(elapsed_ms, 16.0)
        self.assertLess(elapsed_ms, 26.0)

        # Immediate wakeup when stop_event is signaled during a long coarse wait
        ev2 = threading.Event()
        threading.Timer(0.02, ev2.set).start()
        t1 = time.perf_counter()
        stopped2 = high_res_event_wait(ev2, 5.0)
        wake_ms = (time.perf_counter() - t1) * 1000.0
        self.assertTrue(stopped2)
        self.assertLess(wake_ms, 150.0)

    def test_h2_held_keys_and_buttons_suspended_on_focus_loss_and_resumed_on_refocus(self):
        focused = {"val": True}
        events = []

        class _FocusFakeInput(FakeInput):
            def is_focused(self, _hwnd):
                return focused["val"]

            def ensure_focus(self, _hwnd, clock=None):
                return focused["val"]

            def key_down(self, hwnd, key):
                ok = super().key_down(hwnd, key)
                events.append(("key_down", key))
                return ok

            def key_up(self, hwnd, key):
                ok = super().key_up(hwnd, key)
                events.append(("key_up", key))
                return ok

            def mouse_down(self, hwnd, btn, x, y):
                ok = super().mouse_down(hwnd, btn, x, y)
                events.append(("mouse_down", btn))
                return ok

            def mouse_up(self, hwnd, btn, x, y):
                ok = super().mouse_up(hwnd, btn, x, y)
                events.append(("mouse_up", btn))
                return ok

        fake = _FocusFakeInput(windows={101: (800, 600, False)}, mode="foreground")
        now = {"t": 0.0}
        tick = {"n": 0}

        def fake_wait(ev, sec):
            tick["n"] += 1
            now["t"] += sec
            # Chunk 1: focus lost -> should suspend OS W + right button
            if tick["n"] == 1:
                focused["val"] = False
            # Chunk 3: focus returns -> should re-press W + right button
            elif tick["n"] == 3:
                focused["val"] = True
            return ev.is_set()

        eng = MacroEngine(
            input_factory=lambda _m: fake,
            clock=lambda: now["t"],
            wait_fn=fake_wait,
        )
        m = Macro(
            name="HoldRefocus",
            delivery_mode="foreground",
            steps=[
                MacroStep("key_down", {"key": "W"}),
                MacroStep("mouse_down", {"button": "right", "rx": 0.5, "ry": 0.5}),
                MacroStep("wait", {"ms": 1000}),
                MacroStep("key_up", {"key": "W"}),
                MacroStep("mouse_up", {"button": "right", "rx": 0.5, "ry": 0.5}),
            ],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Expect: initial down -> suspend up on focus loss -> resume down on refocus -> final up
        w_ops = [op for op, k in events if k == 0x57]
        rmb_ops = [op for op, b in events if b == "right"]
        self.assertEqual(w_ops, ["key_down", "key_up", "key_down", "key_up"])
        self.assertEqual(rmb_ops, ["mouse_down", "mouse_up", "mouse_down", "mouse_up"])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput focus policy test")
    def test_h3_never_steals_focus_from_launcher_and_backs_off_with_callback(self):
        state = {"fg": 777, "fg_pid": os.getpid(), "now": 10.0, "allow": False}
        set_fg_calls = []
        skips = []

        class _MockU32:
            def IsWindow(self, _h):
                return 1

            def IsIconic(self, _h):
                return 0

            def GetForegroundWindow(self):
                return state["fg"]

            def GetWindowThreadProcessId(self, _h, pid_ptr):
                if pid_ptr is not None:
                    pid_ptr._obj.value = state["fg_pid"]
                return 1

            def BringWindowToTop(self, _h):
                return 1

            def SetForegroundWindow(self, h):
                set_fg_calls.append(h)
                if state["allow"]:
                    state["fg"] = h
                return 1 if state["allow"] else 0

        fg = ForegroundInput(
            user32=_MockU32(),
            sleep_fn=lambda _s: None,
            on_focus_skip=lambda h, reason: skips.append((h, reason)),
        )
        clk = lambda: state["now"]

        # 1) Launcher owns foreground -> MUST NOT call SetForegroundWindow, emits launcher_focused
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(set_fg_calls, [])
        self.assertEqual(skips, [(222, "launcher_focused")])

        # 2) External app owns foreground and refuses focus -> tries once, then backs off exponentially
        state["fg_pid"] = os.getpid() + 12345
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(len(set_fg_calls), 1)
        self.assertEqual(skips[-1], (222, "focus_refused"))

        # After 1 fail, cooldown doubled to 1.5s: 0.8s later must still skip
        state["now"] = 10.8
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(len(set_fg_calls), 1)

        # At 11.6 (1.6s >= 1.5s), retries once more -> 2nd fail doubles cooldown to 3.0s
        state["now"] = 11.6
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(len(set_fg_calls), 2)

        state["now"] = 13.5  # 1.9s < 3.0s -> still backed off
        self.assertFalse(fg.ensure_focus(222, min_retry_sec=0.75, clock=clk))
        self.assertEqual(len(set_fg_calls), 2)

    def test_h4_safe_global_hotkey_validation_and_step_collision_detection(self):
        for unsafe in ("W", "E", "Space", "Esc", "1", "Enter", "Left", "Shift+W", "Shift+Space"):
            ok, reason = is_safe_global_hotkey(unsafe)
            self.assertFalse(ok, f"{unsafe} should be rejected as unsafe hotkey")
            self.assertTrue(bool(reason))

        for safe in ("F1", "F12", "Shift+F1", "Numpad0", "Pause", "ScrollLock", "Insert", "Ctrl+W", "Alt+E", "Ctrl+Shift+F12"):
            ok, _ = is_safe_global_hotkey(safe)
            self.assertTrue(ok, f"{safe} should be accepted")

        steps = [
            MacroStep("key_tap", {"key": "F11", "hold_ms": 20}),
            MacroStep("key_down", {"key": "LCtrl"}),
            MacroStep("key_down", {"key": "E"}),
            MacroStep("key_up", {"key": "E"}),
            MacroStep("key_up", {"key": "LCtrl"}),
            MacroStep("key_combo", {"keys": ["Ctrl", "Shift", "F12"], "hold_ms": 20}),
        ]
        hits = find_hotkey_step_collisions(steps, ["F11", "Ctrl+E", "Ctrl+Shift+F12", "Alt+1"])
        self.assertEqual(set(hits), {"F11", "Ctrl+E", "Ctrl+Shift+F12"})

    def test_h5_emergency_stop_relaxed_modifiers_fire_when_extra_mod_held(self):
        class _K32:
            def GetCurrentThreadId(self):
                return threading.get_ident()

        class _U32:
            def __init__(self):
                self.q = queue.Queue()
                self.reg = {}
                self.unreg = []

            def RegisterHotKey(self, _h, hk_id, mods, vk):
                self.reg[hk_id] = (mods, vk)
                return 1

            def UnregisterHotKey(self, _h, hk_id):
                self.unreg.append(hk_id)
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
        triggered = threading.Event()
        mgr = GlobalHotkeyManager(
            wu,
            {
                101: (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, 0x7B, triggered.set),
                # Colliding binding for +Win must NOT be overwritten by alias
                200: (MOD_CONTROL | MOD_SHIFT | MOD_WIN | MOD_NOREPEAT, 0x7B, lambda: None),
            },
            relaxed_modifier_ids={101},
        )
        reg = mgr.start()
        try:
            self.assertEqual(sorted(reg), [101, 200])
            # Alias for Ctrl+Shift+Alt+F12 and Ctrl+Shift+Alt+Win+F12 must be registered internally
            alias_combos = {
                aid: (wu.user32.reg[aid][0] & 0x000F, wu.user32.reg[aid][1])
                for aid in mgr._alias_to_primary
            }
            alt_alias_id = next(
                aid for aid, combo in alias_combos.items()
                if combo == (MOD_CONTROL | MOD_SHIFT | MOD_ALT, 0x7B)
            )
            # Trigger the +Alt alias (simulating macro holding Alt while user hits Ctrl+Shift+F12)
            wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, alt_alias_id, 0)
            self.assertTrue(triggered.wait(timeout=1.5))
        finally:
            mgr.stop()
        # Both primaries AND aliases must be unregistered cleanly
        self.assertEqual(wu.user32.reg, {})


class Round4MediumAndLowFixesTests(unittest.TestCase):
    def test_m1_recorder_accumulates_sub_threshold_time_and_enforces_min_hold(self):
        conv = RawEventConverter(record_hotkey="F11", min_wait_ms=15, min_hold_ms=17)
        # Press 4 distinct keys 10ms apart: sub-15ms time must accumulate instead of vanishing
        conv.feed_keyboard(WM_KEYDOWN, 0x41, 0, 1.000)  # A down (anchor=1.000)
        conv.feed_keyboard(WM_KEYDOWN, 0x42, 0, 1.010)  # B down (delta=10ms -> carry over)
        conv.feed_keyboard(WM_KEYDOWN, 0x43, 0, 1.020)  # C down (delta=20ms -> wait 20ms, anchor=1.020)
        conv.feed_keyboard(WM_KEYDOWN, 0x44, 0, 1.030)  # D down (delta=10ms -> carry over)
        conv.feed_keyboard(WM_KEYDOWN, 0x45, 0, 1.040)  # E down (delta=20ms -> wait 20ms, anchor=1.040)
        waits = [s.params["ms"] for s in conv.steps if s.type == "wait"]
        self.assertEqual(sum(waits), 40)

        # Ultra-fast 5ms tap of 'F' must get minimum 17ms (~1 frame) hold before key_up
        conv2 = RawEventConverter(record_hotkey="F11", min_wait_ms=15, min_hold_ms=17)
        conv2.feed_keyboard(WM_KEYDOWN, 0x46, 0, 2.000)
        conv2.feed_keyboard(WM_KEYUP, 0x46, 0, 2.005)
        self.assertEqual([s.type for s in conv2.steps], ["key_down", "wait", "key_up"])
        self.assertEqual(conv2.steps[1].params["ms"], 17)

    def test_m2_anti_afk_verifies_focus_and_services_only_non_target_windows(self):
        w = WindowsUtils()
        w.is_windows = True
        sent = []
        fg_state = {"hwnd": 9999}
        w.user32 = type(
            "FakeU32",
            (),
            {
                "GetForegroundWindow": staticmethod(lambda: fg_state["hwnd"]),
                "IsIconic": staticmethod(lambda _h: False),
                "ShowWindow": staticmethod(lambda _h, _c: True),
                "IsWindow": staticmethod(lambda h: h in (101, 102, 9999)),
            },
        )()
        w._enum_roblox_windows = lambda: [(101, 5001), (102, 5002)]
        # Focus succeeds ONLY for 102, refused for 101
        w._focus_window = lambda h: fg_state.__setitem__("hwnd", h) if h in (102, 9999) else None
        w._send_esc_input = lambda: sent.append(fg_state["hwnd"])

        with mock.patch("app.system.win_utils.time.sleep", lambda _s: None):
            # When 101 refuses focus and 102 accepts, ONLY 102 receives Esc
            self.assertEqual(w.anti_afk_roblox("fast"), 1)
            self.assertEqual(sent, [102, 102])

            # With skip_hwnds={102}, 102 is skipped and 101 refuses focus -> 0 sent
            sent.clear()
            self.assertEqual(w.anti_afk_roblox("fast", skip_hwnds={102}), 0)
            self.assertEqual(sent, [])

    def test_m2_periodic_anti_afk_targets_non_macro_windows_under_pause(self):
        from app.ui.controllers.tools import WindowToolsMixin

        class _FakeVar:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

            def set(self, v):
                self._v = v

        pause_events = []

        class _FakeEngine:
            def active_foreground_hwnds(self):
                return {101}

            def has_running_foreground_macro(self):
                return True

            @contextlib.contextmanager
            def foreground_maintenance_pause(self):
                pause_events.append("enter")
                try:
                    yield
                finally:
                    pause_events.append("exit")

        class _Harness(WindowToolsMixin):
            def __init__(self):
                self.auto_trim_10m_var = _FakeVar(False)
                self.anti_afk_10m_var = _FakeVar(True)
                self.periodic_status_var = _FakeVar("")
                self._periodic_timer_id = None
                self._periodic_next_ts = None
                self.win_utils = mock.Mock()
                self.win_utils._enum_roblox_windows.return_value = [(101, 1), (102, 2)]
                self.win_utils.anti_afk_roblox.return_value = 1
                self.macro_engine = _FakeEngine()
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

        class _SyncThread:
            def __init__(self, target=None, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with mock.patch("app.ui.controllers.tools.threading.Thread", _SyncThread):
            h._run_periodic_tasks(manual=False)

        self.assertEqual(pause_events, ["enter", "exit"])
        h.win_utils.anti_afk_roblox.assert_called_once_with(skip_hwnds={101})

    def test_m3_watcher_does_not_call_enable_multi_roblox_on_ui_thread(self):
        from tests.test_watcher import _FakeWatcherApp, _run_sync

        acc = {"username": "A1", "user_id": "1", "target": "123", "cookie": "C", "enabled": True, "_pids": [55]}
        win_utils = mock.Mock()
        win_utils.event_mutex_handle = None
        win_utils.find_roblox_pids_for_account.return_value = [55]
        app = _FakeWatcherApp([acc], win_utils, mode="Process Only")
        app.multi_var.set(True)
        _run_sync(app, manual=False)
        # No relaunch needed -> enable_multi_roblox must NEVER run synchronously on the UI thread
        win_utils.enable_multi_roblox.assert_not_called()

    def test_m5_foreground_mouse_down_skips_glide_when_another_button_is_held(self):
        glide_flags = []
        fg = ForegroundInput(sleep_fn=lambda _s: None)
        fg.is_window = lambda _h: True
        fg.get_client_size = lambda _h: (800, 600)
        fg.session = lambda _h: contextlib.nullcontext({"focused": True})

        def fake_mouse_down(hwnd, btn, x, y, *, glide=True, stop_event=None):
            glide_flags.append((btn, glide))
            return True

        fg.mouse_down = fake_mouse_down
        fg.mouse_up = lambda _h, _b, _x, _y: True

        eng = MacroEngine(input_factory=lambda _m: fg, wait_fn=lambda ev, _s: ev.is_set())
        m = Macro(
            name="RmbThenLmb",
            delivery_mode="foreground",
            steps=[
                MacroStep("mouse_down", {"button": "right", "rx": 0.5, "ry": 0.5}),
                MacroStep("mouse_down", {"button": "left", "rx": 0.5, "ry": 0.5}),
                MacroStep("mouse_up", {"button": "left", "rx": 0.5, "ry": 0.5}),
                MacroStep("mouse_up", {"button": "right", "rx": 0.5, "ry": 0.5}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        # First button glides; second button while right is held MUST NOT glide
        self.assertEqual(glide_flags, [("right", True), ("left", False)])

    def test_l1_group_mode_emits_window_closed_only_once_per_window(self):
        fake = FakeInput(windows={201: (800, 600, False), 202: (800, 600, False)}, mode="foreground")
        orig_kd = fake.key_down

        def close_201_mid_step(hwnd, key):
            ok = orig_kd(hwnd, key)
            if hwnd == 201:
                fake.close_window(201)
            return ok

        fake.key_down = close_201_mid_step
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=lambda ev, _s: ev.is_set())
        m = Macro(
            name="GroupCloseOnce",
            delivery_mode="foreground",
            steps=[
                MacroStep("key_tap", {"key": "A", "hold_ms": 0}),
                MacroStep("key_tap", {"key": "B", "hold_ms": 0}),
            ],
        )
        eng.start_macro(m, explicit_hwnds=[201, 202])
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        closed_evs = [e for e in eng.drain_events() if e["event"] == "window_closed"]
        self.assertEqual([e["hwnd"] for e in closed_evs], [201])

    def test_l8_presence_worker_defers_account_mutations_to_main_thread(self):
        from app.ui.controllers.presence import PresenceMixin

        class _FakeVar:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

        scheduled = []

        class _Harness(PresenceMixin):
            def __init__(self):
                self.accounts = [{"username": "U1", "user_id": "10", "cookie": "C", "_status": "Old", "_pids": []}]
                self.auto_presence_var = _FakeVar(False)
                self.auto_relaunch_var = _FakeVar(False)
                self.watcher_mode_var = _FakeVar("")
                self.presence_interval_var = _FakeVar("60")
                self._presence_timer_id = None
                self._presence_busy = False
                self._presence_stale = False
                self.refresh_btn = mock.Mock()
                self.win_utils = mock.Mock()
                self.win_utils.find_roblox_pids_for_account.return_value = [888]
                self.refreshed = 0

            def after(self, _ms, fn):
                scheduled.append(fn)

            def _get_any_cookie(self):
                return "C"

            def _save_accounts(self):
                pass

            def _refresh_table(self):
                self.refreshed += 1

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

        # Before Tk executes scheduled finish(), acc dict MUST NOT have been mutated by worker!
        self.assertEqual(h.accounts[0]["_status"], "Old")
        self.assertEqual(h.accounts[0]["_pids"], [])
        for fn in scheduled:
            fn()
        self.assertEqual(h.accounts[0]["_status"], "Running ✓")
        self.assertEqual(h.accounts[0]["_pids"], [888])

    def test_l9_engine_close_sets_skip_fg_restore_on_active_backends(self):
        fake = FakeInput(windows={101: (800, 600, False)}, mode="foreground")
        fake.skip_fg_restore = False
        started = threading.Event()

        def waiting(ev, sec):
            started.set()
            return ev.wait(timeout=sec)

        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=waiting)
        m = Macro(name="WaitClose", delivery_mode="foreground", steps=[MacroStep("wait", {"ms": 5000})])
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(started.wait(timeout=1.0))
        eng.close()
        self.assertTrue(fake.skip_fg_restore)

    def test_design1_map_vk_uses_target_thread_keyboard_layout_when_available(self):
        calls = []

        class _MockU32:
            def GetWindowThreadProcessId(self, hwnd, _pid):
                calls.append(("tid", hwnd))
                return 4242

            def GetKeyboardLayout(self, tid):
                calls.append(("hkl", tid))
                return 0x04090409

            def MapVirtualKeyExW(self, vk, map_type, hkl):
                calls.append(("map_ex", vk, map_type, hkl))
                return 0x27

            def MapVirtualKeyW(self, _vk, _mt):
                raise AssertionError("Should not fall back when MapVirtualKeyExW succeeds")

        self.assertEqual(_map_vk_with_layout(_MockU32(), 555, 0xBA), 0x27)
        self.assertEqual(calls, [("tid", 555), ("hkl", 4242), ("map_ex", 0xBA, 0, 0x04090409)])

    def test_ui_round4_speed_precision_hotkey_flush_unsafe_hk_skip_stop_press_and_pick_guard(self):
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
                        # L2: 1.25 speed preserved (not truncated to 1.2)
                        m = Macro(
                            name="Precision",
                            delivery_mode="foreground",
                            speed=1.25,
                            hotkey="W",  # Unsafe bare hotkey (legacy JSON)
                            steps=[MacroStep("key_tap", {"key": "A", "hold_ms": 20})],
                        )
                        app.macros.append(m)
                        app._selected_macro_id = m.id
                        app._save_macros_to_disk()
                        app._sync_macro_ui()
                        self.assertEqual(app.macro_speed_var.get(), "1.25")
                        app.macro_loop_count_var.set("3")
                        self.assertTrue(app._on_macro_config_changed())
                        self.assertEqual(app._get_selected_macro().speed, 1.25)

                        # H4: Unsafe bare hotkey 'W' is skipped by _build_all_hotkey_bindings
                        bindings, _ = app._build_all_hotkey_bindings(include_launcher=True)
                        self.assertNotIn(200, bindings)

                        # M7: _toggle_macro_by_id flushes dirty Entry config before starting selected macro
                        app.macro_loop_count_var.set("7")
                        started = []
                        app.macro_engine.start_macro = lambda macro, **_kw: (started.append(macro) or (True, "ok"))
                        app._toggle_macro_by_id(m.id)
                        self.assertEqual(len(started), 1)
                        self.assertEqual(started[0].loop_count, 7)

                        # H3: Stop / Stop All buttons bind <ButtonPress-1> for reliable immediate stop
                        self.assertTrue(bool(app.macros_view.stop_btn.bind("<ButtonPress-1>")))
                        self.assertTrue(bool(app.macros_view.stop_all_btn.bind("<ButtonPress-1>")))

                        # H3/M6: focus_lost event surfaces status feedback
                        app.macro_engine.status_queue.put(
                            {"event": "focus_lost", "macro_id": m.id, "hwnd": 123, "reason": "launcher_focused"}
                        )
                        app._poll_macro_events()
                        self.assertIn("Launcher focused", app.macro_status_var.get())

                        # L3: _macro_pick_click_step ignores re-entrant calls while pick is in progress
                        app._pick_in_progress = True
                        with mock.patch.object(app.win_utils, "get_roblox_window_info") as gw:
                            app._macro_pick_click_step()
                            gw.assert_not_called()
                        app._pick_in_progress = False
                    finally:
                        app._on_close()
            finally:
                app_config.configure_data_dir(orig_dir)


if __name__ == "__main__":
    unittest.main()
