"""Regression tests for Round 6 fixes (Claude Round 5 review: HIGH multi-window P5 hang + LOW 1/3/4)."""

import ctypes
import os
import queue
import sys
import threading
import time
import unittest
from unittest import mock

from app.core.macro_model import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    Macro,
    MacroStep,
)
from app.services.macro_engine import MacroEngine
from app.system.bg_input import FakeInput, ForegroundInput, high_res_event_wait
from app.system.hotkeys import GlobalHotkeyManager
from app.system.win_utils import WindowsUtils


def _make_multi_window_u32(
    *,
    initial_fg: int = 500,
    launcher_hwnd: int = 500,
    minimized: set[int] | None = None,
    on_send_input=None,
):
    """Mock user32 simulating Launcher (own PID) + Roblox windows (other PID) with Z-order minimize behavior."""
    state = {
        "fg": initial_fg,
        "minimized": set(minimized or ()),
        "setfg_calls": [],
        "show_calls": [],
        "send_counts": [],
        "cursor_restores": [],
    }
    own_pid = os.getpid()

    class _MockU32:
        def IsWindow(self, h):
            return 1 if int(h) in (launcher_hwnd, 1001, 1002) else 0

        def IsIconic(self, h):
            return 1 if int(h) in state["minimized"] else 0

        def ShowWindow(self, h, cmd):
            h = int(h)
            state["show_calls"].append((h, int(cmd)))
            if cmd == 9:  # SW_RESTORE
                state["minimized"].discard(h)
            elif cmd == 6:  # SW_MINIMIZE
                state["minimized"].add(h)
                # Real Windows hands focus to the next top-level window (Launcher) when minimizing FG window
                if state["fg"] == h:
                    state["fg"] = launcher_hwnd
            return 1

        def GetForegroundWindow(self):
            return state["fg"]

        def GetWindowThreadProcessId(self, h, pid_ptr):
            if pid_ptr is not None:
                pid_ptr._obj.value = own_pid if int(h) == launcher_hwnd else (own_pid + 500)
            return 1

        def GetAncestor(self, h, _flags):
            return h

        def BringWindowToTop(self, _h):
            return 1

        def SetForegroundWindow(self, h):
            h = int(h)
            state["setfg_calls"].append(h)
            state["fg"] = h
            return 1

        def GetCursorPos(self, pt_ptr):
            pt_ptr._obj.x = 120
            pt_ptr._obj.y = 240
            return 1

        def SetCursorPos(self, x, y):
            state["cursor_restores"].append((int(x), int(y)))
            return 1

        def MapVirtualKeyW(self, vk, _t):
            return int(vk)

        def SendInput(self, count, _arr, _sz):
            state["send_counts"].append(int(count))
            if callable(on_send_input):
                on_send_input(int(count), state)
            return int(count)

    return _MockU32(), state


class Round6RegressionFixesTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput P5 regression test")
    def test_p5_multi_window_fg_loops_started_from_launcher_complete_without_hang(self):
        """HIGH (P5): Multi-window FG macro with loop_count=3 started from Launcher finishes all rounds."""
        u32, state = _make_multi_window_u32(initial_fg=500, launcher_hwnd=500)
        eng = MacroEngine(
            input_factory=lambda _m: ForegroundInput(user32=u32, sleep_fn=lambda _s: None),
            wait_fn=lambda ev, _s: ev.is_set(),
        )
        m = Macro(
            name="MultiLoop",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=3,
            steps=[MacroStep("key_tap", {"key": "A", "hold_ms": 10})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1001, 1002])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0), "Multi-window FG macro hung after round 1!")

        events = eng.drain_events()
        progress = [(e["hwnd"], e["loop"]) for e in events if e["event"] == "progress"]
        focus_lost = [e for e in events if e["event"] == "focus_lost"]
        finished = [e for e in events if e["event"] == "finished"]

        self.assertEqual(progress, [(1001, 1), (1002, 1), (1001, 2), (1002, 2), (1001, 3), (1002, 3)])
        self.assertEqual(focus_lost, [])
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["reason"], "completed")
        # Must focus 1001 -> 1002 across all 3 rounds and restore Launcher (500) ONLY ONCE at the end
        self.assertEqual(state["setfg_calls"], [1001, 1002, 1001, 1002, 1001, 1002, 500])
        self.assertEqual(state["cursor_restores"], [(120, 240)])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput launcher pause test")
    def test_p5_multi_window_fg_still_pauses_when_user_clicks_launcher_mid_run(self):
        """User clicking Launcher mid-run still pauses multi-window FG cleanly and resumes when returning to Roblox."""
        round1_done = threading.Event()
        inputs_seen = {"n": 0}

        def _on_send(_count, st):
            inputs_seen["n"] += 1
            # After 4 inputs (key_down+key_up on 1001, then key_down+key_up on 1002), user clicks Launcher!
            if inputs_seen["n"] == 4:
                st["fg"] = 500
                round1_done.set()

        u32, state = _make_multi_window_u32(initial_fg=500, launcher_hwnd=500, on_send_input=_on_send)
        eng = MacroEngine(
            input_factory=lambda _m: ForegroundInput(user32=u32, sleep_fn=lambda _s: None),
            wait_fn=high_res_event_wait,
        )
        m = Macro(
            name="MultiUserPause",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=2,
            steps=[MacroStep("key_tap", {"key": "A", "hold_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1001, 1002])
        self.assertTrue(ok)
        self.assertTrue(round1_done.wait(timeout=1.0))

        # Give round 2 a moment to observe Launcher focus — must NOT steal focus away from Launcher (500)
        time.sleep(0.12)
        self.assertEqual(state["fg"], 500)
        self.assertEqual(state["setfg_calls"], [1001, 1002])
        self.assertTrue(eng.is_running(m.id))

        # User switches back to Roblox (1001) -> round 2 completes cleanly
        state["fg"] = 1001
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        events = eng.drain_events()
        self.assertTrue(any(e["event"] == "focus_lost" and e["reason"] == "launcher_focused" for e in events))
        progress = [(e["hwnd"], e["loop"]) for e in events if e["event"] == "progress"]
        self.assertEqual(progress, [(1001, 1), (1002, 1), (1001, 2), (1002, 2)])
        self.assertEqual(state["setfg_calls"], [1001, 1002, 1001, 1002, 500])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput minimized batch test")
    def test_p5_multi_window_fg_minimized_windows_defer_reminimize_until_batch_exit(self):
        """Minimized Roblox windows in a multi-window FG batch must not re-minimize mid-batch and bounce focus to Launcher."""
        u32, state = _make_multi_window_u32(
            initial_fg=500,
            launcher_hwnd=500,
            minimized={1001, 1002},
        )
        eng = MacroEngine(
            input_factory=lambda _m: ForegroundInput(user32=u32, sleep_fn=lambda _s: None),
            wait_fn=lambda ev, _s: ev.is_set(),
        )
        m = Macro(
            name="MinBatch",
            delivery_mode="foreground",
            loop_mode="count",
            loop_count=2,
            steps=[MacroStep("key_tap", {"key": "A", "hold_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1001, 1002])
        self.assertTrue(ok)
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))

        # Each minimized window restored ONCE at start and re-minimized ONCE at batch exit
        restores = [h for h, cmd in state["show_calls"] if cmd == 9]
        reminimizes = [h for h, cmd in state["show_calls"] if cmd == 6]
        self.assertEqual(restores, [1001, 1002])
        self.assertEqual(reminimizes, [1001, 1002])
        self.assertEqual(state["fg"], 500)
        self.assertEqual(state["setfg_calls"], [1001, 1002, 1001, 1002, 500])

    @unittest.skipUnless(sys.platform == "win32", "Windows-only ForegroundInput atomic surrogate pair test")
    def test_low1_foreground_surrogate_pair_sends_atomically_and_retries_under_pause(self):
        """LOW 1: UTF-16 surrogate pair dispatches in one atomic SendInput(4) call and survives pause/retry."""
        u32, state = _make_multi_window_u32(initial_fg=1001, launcher_hwnd=500)
        fg = ForegroundInput(user32=u32, sleep_fn=lambda _s: None)
        paused = {"flag": True}
        fg.should_pause_fn = lambda: paused["flag"]

        eng = MacroEngine(input_factory=lambda _m: fg, wait_fn=high_res_event_wait)
        m = Macro(
            name="EmojiType",
            delivery_mode="foreground",
            steps=[MacroStep("type_text", {"text": "😀A", "interval_ms": 0})],
        )
        ok, _ = eng.start_macro(m, explicit_hwnds=[1001])
        self.assertTrue(ok)
        time.sleep(0.08)
        # While paused, zero inputs sent (never half a surrogate pair)
        self.assertEqual(state["send_counts"], [])

        paused["flag"] = False
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        # '😀' sent atomically as 4 INPUT structs (hi down/up + lo down/up), 'A' as 2 INPUT structs
        self.assertEqual(state["send_counts"], [4, 2])

    def test_low1_fallback_send_char_retries_low_surrogate_on_pause(self):
        """LOW 1 fallback: Backend without send_surrogate_pair still retries low surrogate on pause."""
        paused = {"flag": False}
        sent = []

        class _SplitCharFake(FakeInput):
            def __init__(self):
                super().__init__(windows={101: (800, 600, False)}, mode="foreground")
                self.last_skip_reason = ""
                self.should_pause_fn = lambda: paused["flag"]

            def send_char(self, hwnd, code_unit):
                if paused["flag"]:
                    self.last_skip_reason = "paused"
                    return False
                self.last_skip_reason = ""
                sent.append(code_unit)
                # Trigger pause immediately after high surrogate to verify low surrogate waits & retries
                if code_unit == 0xD83D:
                    paused["flag"] = True
                    threading.Timer(0.06, lambda: paused.__setitem__("flag", False)).start()
                return True

        fake = _SplitCharFake()
        eng = MacroEngine(input_factory=lambda _m: fake, wait_fn=high_res_event_wait)
        m = Macro(
            name="EmojiFallback",
            delivery_mode="foreground",
            steps=[MacroStep("type_text", {"text": "😀A", "interval_ms": 0})],
        )
        eng.start_macro(m, explicit_hwnds=[101])
        self.assertTrue(eng.wait_for_macro(m.id, timeout=2.0))
        self.assertEqual(sent, [0xD83D, 0xDE00, ord("A")])

    def test_low3_set_relaxed_modifier_ids_never_unregisters_primary_hotkeys(self):
        """LOW 3: Toggling relaxed Emergency Stop aliases leaves all primary hotkeys continuously registered."""

        class _K32:
            def GetCurrentThreadId(self):
                return threading.get_ident()

        class _U32:
            def __init__(self):
                self.q = queue.Queue()
                self.reg = {}
                self.reg_log = []
                self.unreg_log = []

            def RegisterHotKey(self, _h, hk_id, mods, vk):
                self.reg[hk_id] = (mods, vk)
                self.reg_log.append(hk_id)
                return 1

            def UnregisterHotKey(self, _h, hk_id):
                self.reg.pop(hk_id, None)
                self.unreg_log.append(hk_id)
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
        bindings = {
            1: (0, 0x73, lambda: None),
            100: (MOD_NOREPEAT, 0x7A, lambda: None),
            101: (MOD_NOREPEAT, 0x7B, lambda: None),  # Bare F12 Emergency Stop
            200: (MOD_CONTROL | MOD_NOREPEAT, 0x31, lambda: None),
        }
        mgr = GlobalHotkeyManager(wu, bindings, relaxed_modifier_ids=set())
        mgr.start()
        try:
            self.assertEqual(len(mgr._alias_to_primary), 0)
            self.assertEqual(wu.user32.unreg_log, [])

            # Enable relaxed aliases -> ONLY alias IDs registered, ZERO primary IDs unregistered!
            mgr.set_relaxed_modifier_ids({101})
            self.assertEqual(len(mgr._alias_to_primary), 3)
            self.assertFalse(any(i in (1, 100, 101, 200) for i in wu.user32.unreg_log))
            alias_mods = {wu.user32.reg[aid][0] & 0x000F for aid in mgr._alias_to_primary}
            self.assertEqual(alias_mods, {MOD_ALT, MOD_CONTROL, MOD_SHIFT})

            # Disable relaxed aliases -> ONLY alias IDs unregistered, primaries still untouched!
            mgr.set_relaxed_modifier_ids(set())
            self.assertEqual(len(mgr._alias_to_primary), 0)
            self.assertFalse(any(i in (1, 100, 101, 200) for i in wu.user32.unreg_log))
            for primary_id in (1, 100, 101, 200):
                self.assertEqual(wu.user32.reg_log.count(primary_id), 1)
                self.assertIn(primary_id, wu.user32.reg)
        finally:
            mgr.stop()
        self.assertEqual(wu.user32.reg, {})

    def test_low4_disable_multi_roblox_skips_double_close_if_keeper_still_alive(self):
        """LOW 4: If keeper thread does not exit before join timeout, disable_multi_roblox does not double-CloseHandle."""
        w = WindowsUtils()
        w.is_windows = True
        closes = []
        release_keeper = threading.Event()

        class _FakeK32:
            def CloseHandle(self, h):
                closes.append(h)
                return 1

        w.kernel32 = _FakeK32()
        w.event_mutex_handle = 7001
        w.mutex_handle = 7002

        def _slow_keeper():
            release_keeper.wait(timeout=2.0)
            w.kernel32.CloseHandle(7002)
            w.kernel32.CloseHandle(7001)
            w.event_mutex_handle = None
            w.mutex_handle = None

        t = threading.Thread(target=_slow_keeper, daemon=True)
        t.start()
        w._multi_keeper_thread = t
        w._multi_keeper_stop = threading.Event()

        # Force join timeout to expire immediately while keeper is still alive
        with mock.patch.object(t, "join", lambda timeout=None: None):
            w.disable_multi_roblox()

        # Must NOT have closed handles on caller thread while keeper still owns them
        self.assertEqual(closes, [])

        # Once keeper finishes, each handle is closed exactly once
        release_keeper.set()
        t.join(timeout=2.0)
        self.assertEqual(sorted(closes), [7001, 7002])


if __name__ == "__main__":
    unittest.main()
