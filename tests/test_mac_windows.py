"""macOS processes and windows (Phase 4), verified with mocks only: no Mac, Quartz or Roblox is used.

`ps`, `lsof` and `os.kill` are faked; the Quartz layer is replaced by `_FakeQuartz`. Synthetic data only.
"""

import contextlib
import os
import signal
import tempfile
import time
import types
import unittest
from unittest import mock

import app.platform as platform_seam
from app.system.mac import window_utils as wu
from app.system.mac.window_utils import MacUtils
from app.system.win_utils import WindowsUtils
from app.ui.controllers.tools import WindowToolsMixin

ROBLOX = "/Applications/Roblox.app/Contents/MacOS/RobloxPlayer"


class _FakeAX:
    def __init__(self, pid, wid, frame=(0, 0, 800, 628), minimized=False):
        self.pid = pid
        self.wid = wid
        self.frame = frame
        self.minimized = minimized


class _FakeQuartz:
    """Records every call; `front` is the (window id, pid) the fake window server reports in front."""

    def __init__(self, windows=(), ax=(), trusted=True, focus_ok=True):
        self.windows = list(windows)
        self.ax = list(ax)
        self.trusted = trusted
        self.focus_ok = focus_ok
        self.front = (999, 1)
        self.calls = []
        self.keys = []
        self.prompts = 0

    def window_list(self, onscreen_only=False):
        wins = [w for w in self.windows if w["onscreen"]] if onscreen_only else list(self.windows)
        if onscreen_only:
            front = [w for w in wins if w["id"] == self.front[0]]
            wins = front + [w for w in wins if w["id"] != self.front[0]]
            if not front:
                wins.insert(0, _win(self.front[0], self.front[1], onscreen=True))
        return wins

    def is_trusted(self):
        return self.trusted

    def request_trust(self):
        self.prompts += 1
        return self.trusted

    @contextlib.contextmanager
    def app_windows(self, pid):
        yield [w for w in self.ax if w.pid == pid] if self.trusted else []

    def get_frame(self, win):
        return win.frame

    def set_frame(self, win, x, y, w, h):
        self.calls.append(("frame", win.wid, x, y, w, h))
        return True

    def is_minimized(self, win):
        return win.minimized

    def set_minimized(self, win, flag):
        self.calls.append(("minimized", win.wid, flag))
        win.minimized = flag
        return True

    def window_id(self, win):
        return win.wid

    def raise_window(self, win):
        self.calls.append(("raise", win.wid))
        if self.focus_ok:
            self.front = (win.wid, win.pid)
        return True

    def set_frontmost(self, pid):
        self.calls.append(("frontmost", pid))
        return True

    def post_key(self, kvk, down, flags=0):
        self.keys.append((kvk, down))
        return True

    def cursor_location(self):
        return (2000, 300)

    def display_bounds_at(self, x, y):
        return (1440, 0, 1920, 1080) if x >= 1440 else (0, 0, 1440, 900)


def _win(wid, pid, layer=0, x=100, y=100, w=816, h=628, title="Roblox", onscreen=True):
    return {
        "id": wid, "pid": pid, "layer": layer, "owner": "Roblox", "title": title,
        "onscreen": onscreen, "x": x, "y": y, "w": w, "h": h,
    }


class _FakeCommands:
    """Answers the ps / lsof command lines MacUtils runs."""

    def __init__(self, table, cmdlines=None, lsof="", exe_now=None):
        self.table = table  # {pid: (ppid, exe)}
        self.cmdlines = cmdlines or {}
        self.lsof = lsof
        self.exe_now = exe_now or {}
        self.calls = []

    def __call__(self, args, timeout=10.0):
        self.calls.append(list(args))
        if args == [wu.PS, "-axww", "-o", "pid=", "-o", "ppid=", "-o", "comm="]:
            return "".join(f"{pid:>6} {ppid:>6} {exe}\n" for pid, (ppid, exe) in self.table.items())
        if args[:4] == [wu.PS, "-ww", "-o", "comm="] and args[4] == "-p":
            pid = int(args[-1])
            return self.exe_now.get(pid, self.table.get(pid, (0, ""))[1]) + "\n"
        if args[:4] == [wu.PS, "-ww", "-o", "args="] and args[4] == "-p":
            return self.cmdlines.get(int(args[-1]), "") + "\n"
        if args[0] == wu.LSOF:
            return self.lsof
        raise AssertionError(f"unexpected command {args}")


class MacProcessTests(unittest.TestCase):
    def setUp(self):
        self.cmds = _FakeCommands(
            {
                1: (0, "/sbin/launchd"),
                501: (1, ROBLOX),
                502: (501, ROBLOX),
                600: (1, "/Applications/Safari.app/Contents/MacOS/Safari"),
                700: (1, "/tmp/evil/NotRobloxPlayer"),
            },
            cmdlines={501: f"{ROBLOX} --browserTrackerId 123456789012"},
        )
        for target, attr, repl in ((wu, "_run", self.cmds), (wu.time, "sleep", lambda _s: None)):
            patcher = mock.patch.object(target, attr, repl)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.utils = MacUtils(quartz=_FakeQuartz())

    def test_backend_never_loads_win32_and_reports_its_os(self):
        self.assertFalse(self.utils.is_windows)
        self.assertTrue(self.utils.is_mac)
        self.assertFalse(hasattr(self.utils, "user32"))

    def test_process_map_matches_the_roblox_executable_by_name(self):
        self.assertEqual(self.utils._enum_roblox_process_map(), {501: 1, 502: 501})
        self.assertEqual(sorted(self.utils._enum_roblox_pids()), [501, 502])
        self.assertTrue(wu.is_roblox_executable("/Applications/Roblox.app/Contents/MacOS/Roblox"))
        self.assertTrue(wu.is_roblox_executable("/Applications/Roblox.app/Contents/MacOS/RobloxPlayer (Roblox)"))
        self.assertTrue(wu.is_roblox_executable("(RobloxPlayer)"))
        self.assertFalse(wu.is_roblox_executable("/tmp/evil/NotRobloxPlayer (Roblox)"))
        self.assertFalse(wu.is_roblox_executable("/Applications/RobloxStudio.app/Contents/MacOS/RobloxStudio"))
        self.assertFalse(wu.is_roblox_executable("/tmp/Roblox"))

    def test_commands_use_full_paths_and_bsd_safe_separate_o_flags(self):
        self.utils._enum_roblox_pids()
        self.utils.get_process_cmdline(501)
        self.utils._executable_of(501)
        self.assertTrue(all(c[0].startswith("/") for c in self.cmds.calls))  # POSIX absolute paths
        self.assertEqual(wu.PS, "/bin/ps")
        self.assertEqual(wu.LSOF, "/usr/sbin/lsof")
        # BSD/macOS `ps` treats everything after `=` in `-o pid=,ppid=` as `pid`'s header: never join `=` with commas.
        for call in self.cmds.calls:
            for i, tok in enumerate(call[:-1]):
                if tok == "-o":
                    self.assertNotIn(",", call[i + 1], f"comma inside -o spec breaks BSD ps: {call}")

    def test_terminate_rechecks_each_pid_right_before_the_signal(self):
        self.cmds.exe_now = {502: "/Applications/Safari.app/Contents/MacOS/Safari"}  # PID reused

        def fake_kill(pid, sig):
            if sig == signal.SIGTERM:
                self.cmds.exe_now[pid] = ""  # exits cleanly on SIGTERM

        with mock.patch.object(wu.os, "kill", side_effect=fake_kill) as kill:
            closed = self.utils.terminate_roblox_pids([501, 502, 600, 4242])
        self.assertEqual(closed, [501])
        kill.assert_called_once_with(501, signal.SIGTERM)
        rechecks = [c for c in self.cmds.calls if c[:4] == [wu.PS, "-ww", "-o", "comm="]]
        self.assertEqual(rechecks[:2], [[wu.PS, "-ww", "-o", "comm=", "-p", "501"], [wu.PS, "-ww", "-o", "comm=", "-p", "502"]])

    def test_terminate_escalates_to_sigkill_only_if_still_roblox(self):
        clock = [10.0]
        with mock.patch.object(wu.time, "time", side_effect=lambda: (clock.__setitem__(0, clock[0] + 0.3) or clock[0])), \
                mock.patch.object(wu.os, "kill") as kill:
            closed = self.utils.terminate_roblox_pids([501])
        self.assertEqual(closed, [501])
        self.assertEqual(kill.call_args_list, [mock.call(501, signal.SIGTERM), mock.call(501, wu.SIGKILL)])

        # If the PID exits and gets reused during the grace window, SIGKILL must NOT touch the new process.
        clock = [10.0]

        def reuse_after_term(pid, sig):
            if sig == signal.SIGTERM:
                self.cmds.exe_now[pid] = "/Applications/Safari.app/Contents/MacOS/Safari"

        with mock.patch.object(wu.time, "time", side_effect=lambda: (clock.__setitem__(0, clock[0] + 0.3) or clock[0])), \
                mock.patch.object(wu.os, "kill", side_effect=reuse_after_term) as kill:
            self.utils.terminate_roblox_pids([502])
        kill.assert_called_once_with(502, signal.SIGTERM)

    def test_recheck_is_fresh_even_inside_a_scan_cycle(self):
        with self.utils.scan_cache(), mock.patch.object(wu.os, "kill") as kill:
            self.utils._enum_roblox_pids()  # cached table still lists 501 as Roblox
            self.cmds.exe_now = {501: ""}  # ...but it has exited since
            self.assertEqual(self.utils.terminate_roblox_pids([501]), [])
        kill.assert_not_called()

    def test_kill_errors_are_not_reported_as_closed(self):
        with mock.patch.object(wu.os, "kill", side_effect=PermissionError):
            self.assertEqual(self.utils.terminate_roblox_pids([501]), [])

    def test_close_all_and_graceful_close(self):
        def fake_kill(pid, _sig):
            self.cmds.exe_now[pid] = ""

        with mock.patch.object(wu.os, "kill", side_effect=fake_kill):
            self.assertEqual(self.utils.close_all_roblox(), 2)
            self.cmds.exe_now.clear()
            self.assertEqual(self.utils.close_roblox_pids_graceful([502]), [502])
        self.assertEqual(self.utils.cleanup_idle_tray_roblox(), [])

    def test_mac_unowned_pids_claims_only_unowned_clients(self):
        from app.ui.controllers.launch import LaunchMixin

        fake_app = types.SimpleNamespace(win_utils=self.utils)
        # 502 is owned by another account; independent 501 is unowned and claimed for the launched row
        self.assertEqual(LaunchMixin._mac_unowned_pids(fake_app, [([502], "", "")]), [501])
        # 501 is owned by another account, and 502 is 501's child process, so neither is unowned
        self.assertEqual(LaunchMixin._mac_unowned_pids(fake_app, [([501], "", "")]), [])


class MacLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs = os.path.join(self.tmp.name, "Logs", "Roblox")
        os.makedirs(self.logs)
        self.log_a = os.path.join(self.logs, "0.1_20261211T100000Z_Player_A_last.log")
        self.log_b = os.path.join(self.logs, "0.1_20261211T100500Z_Player_B_last.log")
        with open(self.log_a, "w", encoding="utf-8") as f:
            f.write("! Joining game 1 rbxuid=111111\nSending disconnect with reason: Kicked\n")
        with open(self.log_b, "w", encoding="utf-8") as f:
            f.write("! Joining game 2 rbxuid=222222\n")
        outside = os.path.join(self.tmp.name, "elsewhere.log")
        lsof = f"p501\nfcwd\nn/\nf12\nn{self.log_a}\np502\nf9\nn{self.log_b}\nf10\nn{outside}\nf11\nn{self.logs}/notes.txt\n"
        cmds = _FakeCommands({501: (1, ROBLOX), 502: (1, ROBLOX)}, lsof=lsof)
        for target, value in ((wu, "_run"), (wu.mac_paths, "roblox_logs_dir")):
            p = mock.patch.object(target, value, cmds if value == "_run" else (lambda home=None: self.logs))
            p.start()
            self.addCleanup(p.stop)
        self.utils = MacUtils(quartz=_FakeQuartz())

    def test_parse_lsof_keeps_only_logs_inside_the_roblox_logs_folder(self):
        out = f"p7\nn{self.log_a}\nn/etc/passwd\nn{self.logs}/../x.log\np8\nn{self.log_b}\n"
        self.assertEqual(wu.parse_lsof_logs(out, self.logs), {7: [self.log_a], 8: [self.log_b]})

    def test_open_log_files_per_pid(self):
        self.assertEqual(self.utils.get_process_open_log_files(501), [self.log_a])
        self.assertEqual(self.utils.get_process_open_log_files(502), [self.log_b])
        self.assertEqual(self.utils.get_process_open_log_files(0), [])

    def test_disconnect_detection_reads_the_open_log(self):
        disc, reason = self.utils.check_process_log_disconnected(501)
        self.assertTrue(disc)
        self.assertIn("Kicked", reason)
        self.assertEqual(self.utils.check_process_log_disconnected(502), (False, ""))

    def test_account_matching_reuses_the_three_layer_search(self):
        self.assertEqual(self.utils.find_roblox_pids_for_account(user_id="222222"), [502])
        self.assertEqual(self.utils.find_roblox_pids_for_account(tracked_pids=[501]), [501])
        self.assertEqual(self.utils.find_roblox_pids_for_account(user_id="333333"), [])


class MacWindowTests(unittest.TestCase):
    def setUp(self):
        cmds = _FakeCommands({501: (1, ROBLOX), 502: (1, ROBLOX)})
        p = mock.patch.object(wu, "_run", cmds)
        p.start()
        self.addCleanup(p.stop)
        sleep = mock.patch.object(wu.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.q = _FakeQuartz(
            windows=[
                _win(11, 501),
                _win(12, 502, onscreen=False),
                _win(13, 502, layer=25),  # menu-bar extra, not a game window
                _win(14, 501, w=20, h=20),  # helper window
                _win(15, 600),  # another app
                _win(16, 501, x=1440, y=0, w=1920, h=1080),  # full screen on the right display
            ],
            ax=[_FakeAX(501, 11), _FakeAX(502, 12, minimized=True)],
        )
        self.utils = MacUtils(quartz=self.q)

    def test_window_list_keeps_roblox_game_windows_only(self):
        self.assertEqual(self.utils._enum_roblox_windows(), [(11, 501), (12, 502), (16, 501)])

    def test_window_info_subtracts_the_title_bar_except_full_screen(self):
        info = {i["hwnd"]: i for i in self.utils.get_roblox_window_info()}
        self.assertEqual((info[11]["width"], info[11]["height"]), (816, 600))
        self.assertEqual((info[16]["width"], info[16]["height"]), (1920, 1080))
        self.assertFalse(info[11]["is_minimized"])
        self.assertTrue(info[12]["is_minimized"])
        self.assertEqual(self.utils.get_client_size(11), (816, 600))
        self.assertEqual(self.utils.get_client_size(404), (0, 0))
        self.assertEqual(self.utils.get_window_title(11), "Roblox")

    def test_minimize_and_restore_use_accessibility(self):
        self.assertEqual(self.utils.minimize_all_roblox(), 2)
        self.assertEqual(self.utils.restore_all_roblox(), 2)
        self.assertIn(("minimized", 11, True), self.q.calls)
        self.assertIn(("minimized", 12, False), self.q.calls)

    def test_without_permission_window_actions_do_nothing_and_explain(self):
        self.q.trusted = False
        self.assertEqual(self.utils.minimize_all_roblox(), 0)
        self.assertEqual(self.utils.arrange_roblox_windows(), 0)
        self.assertEqual(self.utils.anti_afk_roblox(), 0)
        self.assertEqual(self.q.calls, [])
        self.assertIn("Accessibility", self.utils.window_control_problem())
        self.utils.request_window_control()
        self.utils.request_window_control()
        self.assertEqual(self.q.prompts, 1)  # macOS's own prompt is asked for once per session
        self.q.trusted = True
        self.assertEqual(self.utils.window_control_problem(), "")

    def test_arrange_tiles_on_the_display_under_the_mouse_below_the_menu_bar(self):
        self.assertEqual(self.utils.arrange_roblox_windows(800, 600), 2)
        frames = [c for c in self.q.calls if c[0] == "frame"]
        expected = wu.grid_positions(2, (1440, wu.MENU_BAR_HEIGHT, 1440 + 1920, 1080), 800, 600)
        self.assertEqual([c[2:] for c in frames], expected)
        self.assertIn(("minimized", 12, False), self.q.calls)  # un-minimized before moving

    def test_grid_matches_the_windows_maths(self):
        self.assertEqual(
            wu.grid_positions(4, (0, 0, 1920, 1080), 800, 600),
            [(0, 0, 800, 600), (1120, 0, 800, 600), (0, 480, 800, 600), (1120, 480, 800, 600)],
        )
        self.assertEqual(wu.grid_positions(3, (0, 0, 1000, 800), 320, 240)[2], (652, 0, 320, 240))

    def test_anti_afk_sends_esc_only_to_a_focused_roblox_window(self):
        self.q.front = (900, 77)  # the user's own app is in front
        self.assertEqual(self.utils.anti_afk_roblox(mode="fast"), 2)
        esc = (wu.ESCAPE_KVK, True), (wu.ESCAPE_KVK, False)
        self.assertEqual(self.q.keys, list(esc) * 4)  # 2 windows x 2 presses
        self.assertEqual(self.q.calls[-1], ("frontmost", 77))  # focus handed back
        self.assertIn(("minimized", 12, True), self.q.calls)  # re-minimized afterwards

    def test_anti_afk_never_types_when_focus_is_refused(self):
        self.q.focus_ok = False
        self.assertEqual(self.utils.anti_afk_roblox(), 0)
        self.assertEqual(self.q.keys, [])

    def test_anti_afk_skips_macro_windows_and_reports_busy(self):
        self.assertEqual(self.utils.anti_afk_roblox(mode="fast", skip_hwnds={11}), 1)
        self.assertNotIn(("raise", 11), self.q.calls)
        with self.utils._maint_lock:
            self.assertEqual(self.utils.anti_afk_roblox(), -1)

    def test_launcher_window_is_refocused_without_accessibility(self):
        # A macro ending restores the window that was in front: usually the launcher. AX calls on our own
        # Tk windows from that worker thread closed the app on a real Mac, so only the process is activated.
        me = os.getpid()
        self.q.windows.append(_win(70, me, title="Roblox Multi-Launcher"))
        self.q.ax.append(_FakeAX(me, 70))
        activated = []
        self.q.activate_process = lambda pid: activated.append(pid) or True
        self.q.calls.clear()
        self.utils.focus_window(70)
        self.assertEqual(activated, [me])
        self.assertEqual(self.q.calls, [])  # no AXFrontmost / AXMain / AXRaise on ourselves
        self.assertFalse(self.utils.set_window_minimized(70, True))
        self.assertEqual(self.q.calls, [])
        del self.q.activate_process  # a quartz without it: do nothing rather than AX on ourselves
        self.utils.focus_window(70)
        self.assertEqual(self.q.calls, [])
        self.assertTrue(self.utils.focus_window(11))  # Roblox windows still go through Accessibility
        self.assertIn(("raise", 11), self.q.calls)

    def test_anti_afk_hands_focus_back_to_the_launcher_without_accessibility(self):
        me = os.getpid()
        self.q.front = (70, me)  # "Run now" clicked in the launcher
        self.q.windows.append(_win(70, me, title="Roblox Multi-Launcher"))
        activated = []
        self.q.activate_process = lambda pid: activated.append(pid) or True
        self.assertEqual(self.utils.anti_afk_roblox(mode="fast"), 2)
        self.assertEqual(activated, [me])
        self.assertNotIn(("frontmost", me), self.q.calls)

    def test_focus_window_raises_the_matching_ax_window(self):
        self.assertTrue(self.utils.focus_window(11))
        self.assertIn(("frontmost", 501), self.q.calls)
        self.assertEqual(self.utils.foreground_window(), (11, 501))
        self.assertFalse(self.utils.focus_window(404))

    def test_foreground_window_skips_tiny_and_titlebar_helper_layers(self):
        # A 28 pt AppKit titlebar/toolbar helper window at layer 0 in front of the game canvas must not mask wid 11.
        self.q.windows.insert(0, _win(99, 501, w=816, h=28, onscreen=True))
        self.q.front = (11, 501)
        self.assertEqual(self.utils.foreground_window(), (11, 501))

    def test_anti_afk_handles_other_space_window_and_holds_esc(self):
        # Roblox on a Fullscreen / inactive Space: CGWindowList sees it, AXWindows is empty until set_frontmost.
        q = _FakeQuartz(windows=[_win(16, 501, x=0, y=0, w=1920, h=1080, onscreen=False)], ax=[])
        q.front = (900, 77)
        orig_set_front = q.set_frontmost

        def space_switch_front(pid):
            orig_set_front(pid)
            if pid == 501 and q.focus_ok:
                q.windows[0]["onscreen"] = True
                q.front = (16, 501)
            return True

        q.set_frontmost = space_switch_front
        utils = MacUtils(quartz=q)
        sleeps = []
        with mock.patch.object(wu.time, "sleep", side_effect=sleeps.append):
            self.assertEqual(utils.anti_afk_roblox(mode="fast"), 1)
        self.assertEqual(q.keys, [(wu.ESCAPE_KVK, True), (wu.ESCAPE_KVK, False)] * 2)
        self.assertIn(0.035, sleeps)  # key-down hold >2 frames at 60 FPS
        self.assertEqual(q.calls[-1], ("frontmost", 77))

    def test_fullscreen_window_above_layer_zero_counts_as_front_via_ax_frontmost(self):
        # Metal full screen: the window server's front layer-0 window belongs to another app.
        self.q.front = (900, 77)
        self.assertFalse(self.utils._is_window_frontmost(501, 11))  # a quartz without is_frontmost: never guess
        self.q.is_frontmost = lambda pid: pid == 501
        self.assertTrue(self.utils._is_window_frontmost(501, 11))
        self.assertFalse(self.utils._is_window_frontmost(502, 12))

    def test_full_screen_window_counts_as_focused_for_macros_and_the_recorder(self):
        self.q.front = (900, 77)  # the window server's front layer-0 window is another app's
        self.assertFalse(self.utils._is_hwnd_focused(11))  # a quartz without is_frontmost: never guess
        self.q.is_frontmost = lambda pid: pid == 501
        self.assertTrue(self.utils._is_hwnd_focused(11))
        self.assertFalse(self.utils._is_hwnd_focused(12))  # off screen: not the window keys go to
        self.assertFalse(self.utils._is_hwnd_focused(404))
        self.q.front = (16, 501)  # another window of the same app is in front: never counts
        self.assertFalse(self.utils._is_hwnd_focused(11))
        self.assertTrue(self.utils._is_hwnd_focused(16))

        def broken(_pid):
            raise OSError("AX gone")

        self.q.front = (900, 77)
        self.q.is_frontmost = broken
        self.assertFalse(self.utils._is_hwnd_focused(11))

    def test_anti_afk_reaches_a_roblox_pid_with_no_listed_window(self):
        # Hidden app / other Space: neither CGWindowList nor AXWindows lists it until it is activated.
        q = _FakeQuartz(windows=[], ax=[])
        q.front = (900, 77)
        active = set()
        orig_set_front = q.set_frontmost

        def activate(pid):
            orig_set_front(pid)
            if pid in (501, 502):
                active.clear()
                active.add(pid)
            return True

        q.set_frontmost = activate
        q.is_frontmost = lambda pid: pid in active
        utils = MacUtils(quartz=q)
        self.assertEqual(utils.anti_afk_roblox(mode="fast"), 2)
        self.assertEqual(q.keys, [(wu.ESCAPE_KVK, True), (wu.ESCAPE_KVK, False)] * 4)
        self.assertEqual(utils.last_afk_note, "")
        self.assertEqual(q.calls[-1], ("frontmost", 77))  # focus handed back

        # With a macro running, a PID without a known window id is never disturbed.
        q.keys.clear()
        self.assertEqual(utils.anti_afk_roblox(mode="fast", skip_hwnds={11}), 0)
        self.assertEqual(q.keys, [])
        self.assertEqual(utils.last_afk_note, "")

    def test_anti_afk_explains_when_roblox_runs_but_focus_is_refused(self):
        utils = MacUtils(quartz=_FakeQuartz(windows=[], ax=[]))
        with self.assertLogs(wu.logger, "WARNING"):
            self.assertEqual(utils.anti_afk_roblox(), 0)
        self.assertIn("PID 501, 502", utils.last_afk_note)
        self.assertIn("Accessibility", utils.last_afk_note)
        self.assertEqual(utils.quartz.keys, [])
        utils.anti_afk_roblox(skip_hwnds={11})
        self.assertEqual(utils.last_afk_note, "")  # reset on every run

    def test_framework_load_failure_is_reported_instead_of_missing_permission(self):
        def broken():
            raise OSError("dlopen CoreGraphics failed")

        self.q.is_trusted = broken
        with self.assertLogs(wu.logger, "WARNING"):
            problem = self.utils.window_control_problem()
        self.assertIn("could not load: dlopen CoreGraphics failed", problem)
        self.q.is_trusted = lambda: True
        self.assertEqual(self.utils.window_control_problem(), "")


class QuartzLoaderTests(unittest.TestCase):
    """`_load_framework` only: nothing is really loaded (ctypes.CDLL is faked)."""

    def setUp(self):
        from app.system.mac import quartz

        self.quartz = quartz

    def test_find_library_result_is_tried_first_then_the_fallbacks(self):
        tried = []

        def fake_cdll(path):
            tried.append(path)
            if path != "/fallback/B":
                raise OSError(f"no {path}")
            return "lib-B"

        with mock.patch.object(self.quartz.ctypes.util, "find_library", return_value="/found/A"), \
                mock.patch.object(self.quartz.ctypes, "CDLL", side_effect=fake_cdll):
            self.assertEqual(self.quartz._load_framework("X", "/fallback/A", "/found/A", "/fallback/B"), "lib-B")
        self.assertEqual(tried, ["/found/A", "/fallback/A", "/fallback/B"])  # no path tried twice

    def test_every_path_failing_raises_and_logs(self):
        with mock.patch.object(self.quartz.ctypes.util, "find_library", return_value=None), \
                mock.patch.object(self.quartz.ctypes, "CDLL", side_effect=OSError("missing")), \
                self.assertLogs(self.quartz.logger, "ERROR"):
            with self.assertRaises(OSError):
                self.quartz._load_framework("X", "/fallback/A")

    def test_event_tap_reports_a_load_failure_at_once(self):
        # Off macOS `_libs()` raises, like a missing framework on a Mac: start() must not wait out its timeout.
        tap = self.quartz.EventTap(1 << self.quartz.KEY_DOWN, lambda _d: False, name="TestTap")
        started = time.monotonic()
        with self.assertLogs(self.quartz.logger, "ERROR"):
            self.assertFalse(tap.start(timeout=5.0))
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertIn("only available on macOS", tap.error)
        tap.stop()

    def test_tap_problem_prefers_the_real_error(self):
        self.assertEqual(self.quartz.tap_problem("Recording", "", "grant it"), "grant it")
        self.assertEqual(
            self.quartz.tap_problem("Recording", "boom", "grant it"),
            "Recording could not start: macOS Quartz could not load: boom",
        )
        self.assertTrue(self.quartz.load_error())  # this test machine is not a Mac
        self.assertFalse(self.quartz.available())

    def test_frameworks_never_load_off_macos(self):
        with mock.patch.object(self.quartz, "_loaded", None), \
                mock.patch.object(self.quartz.sys, "platform", "win32"), \
                mock.patch.object(self.quartz, "_load_framework") as load:
            with self.assertRaises(OSError):
                self.quartz._libs()
        load.assert_not_called()


class MacUnsupportedFeatureTests(unittest.TestCase):
    def test_windows_only_switches_report_clear_messages(self):
        utils = MacUtils(quartz=_FakeQuartz())
        ok, msg = utils.enable_multi_roblox()
        self.assertFalse(ok)
        self.assertIn("not available on macOS", msg)
        ok, msg = utils.enable_773_fix()
        self.assertFalse(ok)
        self.assertIn("Windows-only", msg)
        self.assertFalse(utils.is_773_fix_active())
        self.assertEqual(utils.trim_ram_roblox(), 0)
        self.assertIsNone(utils.disable_multi_roblox())
        self.assertIsNone(utils.disable_773_fix())

    def test_feature_unavailable_is_empty_for_windows_and_mocks(self):
        mac = MacUtils(quartz=_FakeQuartz())
        for feature in ("multi_instance", "fix_773", "trim_ram"):
            self.assertTrue(platform_seam.feature_unavailable(mac, feature))
            self.assertEqual(platform_seam.feature_unavailable(mock.MagicMock(), feature), "")
            self.assertEqual(platform_seam.feature_unavailable(object(), feature), "")
        self.assertFalse(hasattr(WindowsUtils, "unsupported_features"))

    def test_seam_picks_macutils_on_darwin(self):
        with mock.patch.object(platform_seam, "IS_MAC", True):
            self.assertEqual(platform_seam.backend_source("WindowsUtils"), ("app.system.mac.window_utils", "MacUtils"))
        with mock.patch.object(platform_seam, "IS_MAC", False):
            self.assertEqual(platform_seam.backend_source("WindowsUtils"), ("app.system.win_utils", "WindowsUtils"))


class _Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


def _fake_app(win_utils):
    app = types.SimpleNamespace(
        win_utils=win_utils,
        status=[],
        toasts=[],
        multi_var=_Var(True),
        fix_773_var=_Var(True),
        auto_trim_var=_Var(True),
        auto_trim_10m_var=_Var(True),
        anti_afk_10m_var=_Var(True),
        fps_enabled_var=_Var(True),
        low_gfx_var=_Var(True),
        mute_vol_var=_Var(True),
        custom_fflags_var=_Var("C:/flags.json"),
    )
    app._set_status = lambda msg, log=False: app.status.append(msg)
    app._show_toast = lambda msg, duration_ms=0: app.toasts.append(msg)
    app._window_permission_problem = lambda explain=True: WindowToolsMixin._window_permission_problem(app, explain)
    return app


class MacToolsUiTests(unittest.TestCase):
    def test_platform_limits_switch_off_unsupported_settings_on_mac_only(self):
        mac_app = _fake_app(MacUtils(quartz=_FakeQuartz()))
        WindowToolsMixin._apply_platform_limits(mac_app)
        self.assertEqual(
            [mac_app.multi_var.get(), mac_app.fix_773_var.get(), mac_app.auto_trim_var.get(),
             mac_app.auto_trim_10m_var.get(), mac_app.anti_afk_10m_var.get()],
            [False, False, False, False, True],
        )
        self.assertEqual(
            [mac_app.fps_enabled_var.get(), mac_app.low_gfx_var.get(), mac_app.mute_vol_var.get(),
             mac_app.custom_fflags_var.get()],
            [False, False, False, ""],
        )
        win_app = _fake_app(mock.MagicMock())
        WindowToolsMixin._apply_platform_limits(win_app)
        self.assertTrue(all(v.get() for v in (win_app.multi_var, win_app.fix_773_var, win_app.auto_trim_var)))
        self.assertEqual(win_app.custom_fflags_var.get(), "C:/flags.json")

    def test_trim_ram_explains_instead_of_saying_no_clients(self):
        app = _fake_app(MacUtils(quartz=_FakeQuartz()))
        WindowToolsMixin._trim_ram(app, show_toast=True)
        self.assertIn("Windows-only", app.status[0])
        self.assertEqual(app.toasts, app.status)

    def test_missing_permission_is_explained_once_with_the_system_prompt(self):
        utils = MacUtils(quartz=_FakeQuartz(windows=[_win(11, 501)], trusted=False))
        utils._enum_roblox_pids = lambda: [501]
        app = _fake_app(utils)
        with mock.patch("app.ui.controllers.tools.messagebox.showinfo") as info:
            first = WindowToolsMixin._no_window_clients_msg(app)
            second = WindowToolsMixin._no_window_clients_msg(app)
        info.assert_called_once()
        self.assertEqual(utils.quartz.prompts, 1)
        self.assertIn("Accessibility", first)
        self.assertEqual(first, second)

    def test_no_clients_text_unchanged_for_windows_backends(self):
        app = _fake_app(mock.MagicMock())
        self.assertEqual(WindowToolsMixin._no_window_clients_msg(app), "No Roblox clients found.")
        app.win_utils._enum_roblox_pids.assert_not_called()  # Windows: no extra process scan
        app.win_utils._enum_roblox_windows.assert_not_called()

    def test_periodic_anti_afk_reports_why_roblox_got_no_esc(self):
        utils = MacUtils(quartz=_FakeQuartz(windows=[], ax=[]))
        utils._enum_roblox_pids = lambda: [501]
        app = _fake_app(utils)
        app.auto_trim_10m_var.set(False)
        app._schedule_next_periodic = lambda: None
        app.after = lambda _ms, fn: fn()

        class _SyncThread:
            def __init__(self, target, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with mock.patch("app.ui.controllers.tools.threading.Thread", _SyncThread), \
                mock.patch.object(wu.time, "sleep"), \
                self.assertLogs(wu.logger, "WARNING"):
            WindowToolsMixin._run_periodic_tasks(app, manual=True)
        self.assertEqual(len(app.status), 1)
        self.assertTrue(app.status[0].startswith("Every 10 min: Roblox is running (PID 501)"))

    def test_periodic_result_ignores_a_mock_afk_note(self):
        win = mock.MagicMock()
        win.anti_afk_roblox.return_value = 0
        app = _fake_app(win)
        app.auto_trim_10m_var.set(False)
        app._schedule_next_periodic = lambda: None

        class _SyncThread:
            def __init__(self, target, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with mock.patch("app.ui.controllers.tools.threading.Thread", _SyncThread):
            WindowToolsMixin._run_periodic_tasks(app, manual=True)
        self.assertFalse(any("Every 10 min: <MagicMock" in s for s in app.status))

    def test_anti_afk_run_now_prompts_for_accessibility_when_missing(self):
        utils = MacUtils(quartz=_FakeQuartz(windows=[_win(11, 501)], trusted=False))
        utils._enum_roblox_pids = lambda: [501]
        app = _fake_app(utils)
        app.auto_trim_10m_var.set(False)
        app._schedule_next_periodic = lambda: None
        app.after = lambda _ms, fn: fn()

        class _SyncThread:
            def __init__(self, target, daemon=True):
                self._target = target

            def start(self):
                self._target()

        with mock.patch("app.ui.controllers.tools.threading.Thread", _SyncThread), \
                mock.patch("app.ui.controllers.tools.messagebox.showinfo") as info:
            WindowToolsMixin._run_periodic_tasks(app, manual=True)
        info.assert_called_once()
        self.assertEqual(utils.quartz.prompts, 1)
        self.assertTrue(any("Accessibility" in s for s in app.status))


if __name__ == "__main__":
    unittest.main()
