"""macOS input (Phase 5), verified with mocks only: no event is posted and no tap is created.

`_InputQuartz` extends the Phase 4 fake with posting and a fake EventTap that tests drive by hand.
"""

import os
import threading
import types
import unittest
from unittest import mock

from app.core.macro_model import Macro, MacroStep
from app.services.macro_engine import MacroEngine
from app.system.mac import hotkeys as mac_hotkeys
from app.system.mac import input as mac_input
from app.system.mac import input_recorder as mac_rec
from app.system.mac import window_utils as wu
from app.system.mac.input import MacForegroundInput, wheel_lines
from app.system.mac.window_utils import MacUtils
from app.ui.controllers.macros import MacrosMixin
from tests.test_mac_windows import ROBLOX, _FakeAX, _FakeCommands, _FakeQuartz, _win

SHIFT_FLAG = 0x00020000
KVK_W, KVK_SHIFT, KVK_ESC = 0x0D, 0x38, 0x35


class _FakeTap:
    def __init__(self, mask, handler, listen_only=True, name="", ok=True):
        self.mask, self.handler, self.listen_only, self.name, self.ok = mask, handler, listen_only, name, ok
        self._thread = None
        self.stopped = False

    def start(self, timeout=2.0):
        if self.ok:
            self._thread = threading.Thread(target=lambda: None)
            self._thread.is_alive = lambda: not self.stopped
        return self.ok

    def stop(self, timeout=2.0):
        self.stopped = True


class _InputQuartz(_FakeQuartz):
    KEY_EVENTS_MASK = 0x1C00
    MOUSE_EVENTS_MASK = 0xE4000FE

    def __init__(self, *args, listen=True, tap_ok=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.posted = []
        self.listen = listen
        self.tap_ok = tap_ok
        self.listen_prompts = 0
        self.taps = []
        self.cursor = (5, 5)

    def post_key(self, kvk, down, flags=0):
        self.posted.append(("key", kvk, down, flags))
        return True

    def post_unicode(self, units, flags=0):
        self.posted.append(("unicode", list(units), flags))
        return True

    def post_mouse(self, event_type, x, y, button=0, click_state=1, flags=0):
        self.posted.append(("mouse", event_type, x, y, button, flags))
        return True

    def post_scroll(self, lines, flags=0):
        self.posted.append(("scroll", lines, flags))
        return True

    def cursor_location(self):
        return self.cursor

    def warp_cursor(self, x, y):
        self.cursor = (x, y)
        return True

    def listen_allowed(self, prompt=False):
        if prompt:
            self.listen_prompts += 1
        return self.listen

    def EventTap(self, mask, handler, listen_only=True, name=""):  # noqa: N802 - mirrors quartz.EventTap
        tap = _FakeTap(mask, handler, listen_only, name, ok=self.tap_ok)
        self.taps.append(tap)
        return tap


def _mac_utils(quartz):
    cmds = _FakeCommands({501: (1, ROBLOX), 502: (1, ROBLOX)})
    patcher = mock.patch.object(wu, "_run", cmds)
    patcher.start()
    return MacUtils(quartz=quartz), patcher


class MacForegroundInputTests(unittest.TestCase):
    def setUp(self):
        self.q = _InputQuartz(
            windows=[_win(11, 501, x=100, y=50, w=816, h=628), _win(12, 502, onscreen=False)],
            ax=[_FakeAX(501, 11), _FakeAX(502, 12, minimized=True)],
        )
        self.q.front = (900, 77)
        self.utils, patcher = _mac_utils(self.q)
        self.addCleanup(patcher.stop)
        self.inp = MacForegroundInput(win_utils=self.utils, sleep_fn=lambda _s: None, clock=lambda: 100.0)

    def keys(self):
        return [p for p in self.q.posted if p[0] == "key"]

    def test_keys_go_only_to_the_focused_window_and_carry_held_modifiers(self):
        self.assertTrue(self.inp.key_down(11, "Shift"))
        self.assertTrue(self.inp.key_down(11, "W"))
        self.inp.key_up(11, "W")
        self.inp.key_up(11, "Shift")
        self.assertEqual(
            self.keys(),
            [("key", KVK_SHIFT, True, SHIFT_FLAG), ("key", KVK_W, True, SHIFT_FLAG),
             ("key", KVK_W, False, SHIFT_FLAG), ("key", KVK_SHIFT, False, 0)],
        )

    def test_keys_reach_a_full_screen_window_the_window_server_does_not_list_in_front(self):
        # Metal full screen: the front layer-0 window is another app's, but Roblox is the active app.
        self.q.focus_ok = False  # raising would not change what the window server reports
        self.q.is_frontmost = lambda pid: pid == 501
        self.assertTrue(self.inp.key_down(11, "W"))
        self.inp.key_up(11, "W")
        self.assertEqual(self.keys(), [("key", KVK_W, True, 0), ("key", KVK_W, False, 0)])
        self.assertFalse(self.inp.key_down(12, "W"))  # its window is off screen (minimized): not focused

    def test_macro_end_gives_focus_back_to_the_launcher_without_accessibility(self):
        me = os.getpid()
        self.q.windows.append(_win(70, me, title="Roblox Multi-Launcher"))
        self.q.ax.append(_FakeAX(me, 70))
        self.q.front = (70, me)  # the user pressed Run in the launcher
        activated = []
        self.q.activate_process = lambda pid: activated.append(pid) or True
        with self.inp.session(11) as info:
            self.assertTrue(info["focused"])
            self.assertTrue(self.inp.key_down(11, "W"))
            self.inp.key_up(11, "W")
        self.assertEqual(activated, [me])
        self.assertNotIn(("raise", 70), self.q.calls)
        self.assertNotIn(("frontmost", me), self.q.calls)

    def test_nothing_is_typed_when_focus_is_refused(self):
        self.q.focus_ok = False
        self.assertFalse(self.inp.key_down(11, "W"))
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.inp.last_skip_reason, "focus_refused")

    def test_never_steals_focus_back_from_the_launcher(self):
        self.q.front = (900, os.getpid())
        self.assertFalse(self.inp.key_down(11, "W"))
        self.assertEqual(self.inp.last_skip_reason, "launcher_focused")
        self.assertNotIn(("frontmost", 501), self.q.calls)

    def test_key_up_is_always_sent_even_if_the_window_closed(self):
        self.assertTrue(self.inp.key_up(404, "W"))
        self.assertEqual(self.keys(), [("key", KVK_W, False, 0)])

    def test_clicks_map_client_points_below_the_title_bar_and_drag_while_held(self):
        self.inp.approach_step_ms = 0
        self.assertTrue(self.inp.mouse_down(11, "left", 10, 20, glide=False))
        self.inp.mouse_move(11, 30, 40)
        self.inp.mouse_up(11, "left", 30, 40)
        mouse = [p for p in self.q.posted if p[0] == "mouse"]
        top = 50 + wu.TITLE_BAR_HEIGHT
        self.assertEqual(mouse[0][1:4], (mac_input.MOUSE_MOVED, 110, top + 20))
        self.assertEqual(mouse[1][1:5], (1, 110, top + 20, 0))  # left down
        self.assertEqual(mouse[2][1], 6)  # dragged, not moved, while the button is held
        self.assertEqual(mouse[3][1:5], (2, 130, top + 40, 0))  # left up

    def test_text_uses_unicode_events_and_keeps_surrogate_pairs_whole(self):
        self.assertTrue(self.inp.type_text(11, "ก😀", interval_ms=0))
        self.assertEqual(
            [p[1] for p in self.q.posted if p[0] == "unicode"], [[0x0E01], [0xD83D, 0xDE00]]
        )

    def test_wheel_lines(self):
        self.assertEqual([wheel_lines(d) for d in (120, -240, 30, -1, 0)], [1, -2, 1, -1, 0])

    def test_session_restores_minimized_window_focus_and_cursor(self):
        with self.inp.session(12) as info:
            self.assertTrue(info["was_minimized"])
            self.assertIn(("minimized", 12, False), self.q.calls)
        self.assertIn(("minimized", 12, True), self.q.calls)
        self.assertEqual(self.q.cursor, (5, 5))


class MacHotkeyTests(unittest.TestCase):
    def test_modifier_flags_map_to_windows_bits(self):
        self.assertEqual(mac_hotkeys.mods_from_flags(0x00100000 | 0x00020000), 0x8 | 0x4)
        self.assertEqual(mac_hotkeys.mods_from_flags(0x00080000 | 0x00040000), 0x1 | 0x2)

    def test_matching_rules_mirror_windows(self):
        cb = lambda: None  # noqa: E731
        bindings = {1: (0, 0x73, cb), 101: (0x4000 | 0x2 | 0x4, 0x50, cb), 7: (0x2 | 0x4 | 0x1, 0x51, cb)}
        self.assertEqual(mac_hotkeys.match_hotkey(bindings, set(), 0x73, 0), 1)
        self.assertIsNone(mac_hotkeys.match_hotkey(bindings, set(), 0x73, 0x4))
        self.assertIsNone(mac_hotkeys.match_hotkey(bindings, set(), 0x50, 0x1 | 0x2 | 0x4))
        self.assertEqual(mac_hotkeys.match_hotkey(bindings, {101}, 0x50, 0x1 | 0x2 | 0x4), 101)
        self.assertIsNone(mac_hotkeys.match_hotkey(bindings, {101}, 0x50, 0x8 | 0x2 | 0x4))  # never +Command
        self.assertIsNone(mac_hotkeys.match_hotkey(bindings, {101}, 0x50, 0x2 | 0x4, autorepeat=True))

    def test_without_input_monitoring_nothing_registers_and_the_reason_is_given(self):
        q = _InputQuartz(listen=False)
        mgr = mac_hotkeys.MacHotkeyManager(None, {1: (0x73, lambda: None)}, quartz=q)
        self.assertEqual(mgr.start(), [])
        self.assertEqual(mgr.failed_ids, [1])
        self.assertIn("Input Monitoring", mgr.permission_problem)
        mgr.start()
        self.assertEqual(q.listen_prompts, 1)

    def test_a_framework_that_did_not_load_is_reported_not_the_permission(self):
        q = _InputQuartz()

        def broken(prompt=False):
            raise OSError("dlopen CoreGraphics failed")

        q.listen_allowed = broken
        mgr = mac_hotkeys.MacHotkeyManager(None, {1: (0x73, lambda: None)}, quartz=q)
        self.assertEqual(mgr.start(), [])
        self.assertEqual(
            mgr.permission_problem, "Global hotkeys could not start: macOS Quartz could not load: dlopen CoreGraphics failed"
        )
        self.assertEqual(q.taps, [])

    def test_a_tap_that_failed_to_start_reports_its_error(self):
        q = _InputQuartz(tap_ok=False)
        orig = q.EventTap

        def failing_tap(*args, **kwargs):
            tap = orig(*args, **kwargs)
            tap.error = "argument 5: TypeError"
            return tap

        q.EventTap = failing_tap
        mgr = mac_hotkeys.MacHotkeyManager(None, {1: (0x73, lambda: None)}, quartz=q)
        self.assertEqual(mgr.start(), [])
        self.assertIn("could not load: argument 5: TypeError", mgr.permission_problem)
        q.EventTap = orig  # a refused tap without an error still means the permission is missing
        self.assertEqual(mgr.start(), [])
        self.assertEqual(mgr.permission_problem, mac_hotkeys.INPUT_MONITORING_MESSAGE)

    def test_tap_fires_callbacks_and_reports_errors(self):
        fired, errors = [], []
        q = _InputQuartz()

        def boom():
            raise RuntimeError("x")

        mgr = mac_hotkeys.MacHotkeyManager(
            None, {1: (0x73, lambda: fired.append(1)), 2: (0x75, boom)}, on_error=lambda i, e: errors.append(i), quartz=q
        )
        self.assertEqual(mgr.start(), [1, 2])
        tap = q.taps[0]
        self.assertTrue(tap.listen_only)
        self.assertTrue(mgr._thread.is_alive())
        with self.assertLogs("app.system.mac.hotkeys", level="ERROR"):
            tap.handler({"type": 10, "keycode": 0x63, "flags": 0, "autorepeat": False})  # F3: not bound
            tap.handler({"type": 10, "keycode": 0x76, "flags": 0, "autorepeat": False})  # F4 -> id 1
            tap.handler({"type": 10, "keycode": 0x61, "flags": 0, "autorepeat": False})  # F6 -> boom
            tap.handler({"type": 11, "keycode": 0x76, "flags": 0, "autorepeat": False})  # key up: ignored
        self.assertEqual(fired, [1])
        self.assertEqual(errors, [2])
        mgr.reload({3: (0x73, lambda: fired.append(3))})
        self.assertEqual(mgr.registered_ids, [3])
        tap.handler({"type": 10, "keycode": 0x76, "flags": 0, "autorepeat": False})
        self.assertEqual(fired, [1, 3])
        mgr.stop()
        self.assertTrue(tap.stopped)


class MacRecorderTests(unittest.TestCase):
    def test_translate_keys_modifiers_and_injected_events(self):
        tr = mac_rec.translate_event
        self.assertEqual(tr({"type": 10, "keycode": KVK_W, "pid": 1}, own_pid=2)[:4], ("kb", 0x100, 0x57, 0))
        self.assertEqual(tr({"type": 11, "keycode": KVK_W, "pid": 2}, own_pid=2)[:4], ("kb", 0x101, 0x57, 0x10))
        self.assertEqual(tr({"type": 12, "keycode": KVK_SHIFT, "flags": SHIFT_FLAG, "pid": 1}, own_pid=2)[1:3], (0x100, 0xA0))
        self.assertEqual(tr({"type": 12, "keycode": KVK_SHIFT, "flags": 0, "pid": 1}, own_pid=2)[1:3], (0x101, 0xA0))
        self.assertIsNone(tr({"type": 12, "keycode": 0x39, "flags": 0, "pid": 1}, own_pid=2))  # Caps Lock

    def test_translate_mouse(self):
        tr = mac_rec.translate_event
        self.assertEqual(tr({"type": 1, "x": 3, "y": 4, "pid": 1}, own_pid=2)[:6], ("ms", 0x201, 3, 4, 0, 0))
        self.assertEqual(tr({"type": 25, "button": 2, "x": 0, "y": 0, "pid": 1}, own_pid=2)[1], 0x207)
        self.assertIsNone(tr({"type": 25, "button": 3, "x": 0, "y": 0, "pid": 1}, own_pid=2))
        wheel = tr({"type": 22, "scroll": -1, "x": 0, "y": 0, "pid": 1}, own_pid=2)
        self.assertEqual((wheel[1], wheel[4] >> 16), (0x20A, (-120) & 0xFFFF))

    def test_recorder_needs_input_monitoring(self):
        utils, patcher = _mac_utils(_InputQuartz(listen=False))
        self.addCleanup(patcher.stop)
        rec = mac_rec.MacInputRecorder(win_utils=utils)
        self.assertFalse(rec.start(11))
        self.assertIn("Input Monitoring", rec._start_error)

    def test_recorder_reports_a_framework_that_did_not_load(self):
        q = _InputQuartz()

        def broken(prompt=False):
            raise OSError("dlopen CoreGraphics failed")

        q.listen_allowed = broken
        utils, patcher = _mac_utils(q)
        self.addCleanup(patcher.stop)
        rec = mac_rec.MacInputRecorder(win_utils=utils)
        self.assertFalse(rec.start(11))
        self.assertEqual(rec._start_error, "Recording could not start: macOS Quartz could not load: dlopen CoreGraphics failed")
        q.listen_allowed = lambda prompt=False: False  # next attempt: the old error is not kept
        self.assertFalse(rec.start(11))
        self.assertEqual(rec._start_error, mac_rec.RECORD_PERMISSION_MESSAGE)

    def test_recorder_turns_tap_events_into_macro_steps(self):
        q = _InputQuartz(windows=[_win(11, 501)], ax=[_FakeAX(501, 11)])
        q.front = (11, 501)
        utils, patcher = _mac_utils(q)
        self.addCleanup(patcher.stop)
        rec = mac_rec.MacInputRecorder(win_utils=utils)
        self.assertTrue(rec.start(11, record_hotkey="F11"))
        handler = q.taps[0].handler
        handler({"type": 10, "keycode": KVK_W, "pid": 1})
        handler({"type": 11, "keycode": KVK_W, "pid": 1})
        steps = rec.stop()
        keys = [(s.type, s.params.get("key")) for s in steps if s.type.startswith("key")]
        self.assertIn(("key_down", "W"), keys)
        self.assertIn(("key_up", "W"), keys)


class MacPickPointTests(unittest.TestCase):
    def setUp(self):
        self.q = _InputQuartz(windows=[_win(11, 501, x=100, y=50, w=816, h=628)])
        self.utils, patcher = _mac_utils(self.q)
        self.addCleanup(patcher.stop)

    def _run_pick(self, events, **kwargs):
        result = {}

        def fake_tap(mask, handler, listen_only=True, name=""):
            tap = _FakeTap(mask, handler, listen_only, name)
            original_start = tap.start

            def start(timeout=2.0):
                ok = original_start()
                result["swallowed"] = [handler(e) for e in events]
                result["listen_only"] = listen_only
                return ok

            tap.start = start
            return tap

        self.q.EventTap = fake_tap
        result["value"] = mac_rec.pick_point_once(win_utils=self.utils, timeout_sec=0.5, **kwargs)
        return result

    def test_click_on_an_allowed_window_is_picked_and_swallowed(self):
        top = 50 + wu.TITLE_BAR_HEIGHT
        r = self._run_pick([{"type": 1, "x": 110, "y": top + 20, "pid": 1}, {"type": 2, "x": 110, "y": top + 20}],
                           allowed_hwnds={11})
        self.assertEqual((r["value"]["hwnd"], r["value"]["x"], r["value"]["y"]), (11, 10, 20))
        self.assertEqual(r["swallowed"], [True, True])
        self.assertFalse(r["listen_only"])

    def test_esc_cancels_and_other_windows_are_ignored(self):
        r = self._run_pick([{"type": 1, "x": 5, "y": 5, "pid": 1}, {"type": 10, "keycode": KVK_ESC},
                            {"type": 11, "keycode": KVK_ESC}], allowed_hwnds={11})
        self.assertIsNone(r["value"])
        self.assertEqual(r["swallowed"], [False, True, True])


class MacEngineAndControllerTests(unittest.TestCase):
    def test_background_macros_run_in_foreground_on_mac_only(self):
        modes = []

        def factory(mode):
            modes.append(mode)
            return mock.MagicMock()

        q = _InputQuartz(windows=[_win(11, 501)], ax=[_FakeAX(501, 11)])
        utils, patcher = _mac_utils(q)
        self.addCleanup(patcher.stop)
        macro = Macro(name="m", delivery_mode="background", steps=[MacroStep("wait", {"ms": 1, "jitter_ms": 0})])
        engine = MacroEngine(utils, input_factory=factory)
        ok, _msg = engine.start_macro(macro)
        self.assertTrue(ok)
        engine.stop_macro(macro.id) if hasattr(engine, "stop_macro") else None
        self.assertEqual(macro.delivery_mode, "background")  # the saved macro is not changed
        self.assertNotIn("background", modes)

    def test_active_roblox_scope_uses_the_frontmost_window_on_mac(self):
        q = _InputQuartz(windows=[_win(11, 501), _win(12, 502)], ax=[])
        q.front = (12, 502)
        utils, patcher = _mac_utils(q)
        self.addCleanup(patcher.stop)
        engine = MacroEngine(utils)
        macro = Macro(name="m", target_scope="active_roblox", steps=[])
        self.assertEqual(engine.resolve_target_hwnds(macro), [12])
        q.front = (900, 77)
        self.assertEqual(engine.resolve_target_hwnds(macro), [])

    def test_start_macro_refuses_with_the_permission_reason(self):
        fake = types.SimpleNamespace(
            _window_permission_problem=lambda: "macOS needs Accessibility permission",
            macro_engine=mock.MagicMock(),
        )
        ok, msg = MacrosMixin._start_macro(fake, Macro(name="m", steps=[]))
        self.assertFalse(ok)
        self.assertIn("Accessibility", msg)
        fake.macro_engine.start_macro.assert_not_called()


if __name__ == "__main__":
    unittest.main()
