"""Unit tests for upgraded GlobalHotkeyManager (2-tuple/3-tuple, reload on thread, error logging)."""

import queue
import threading
import unittest

from app.core.macro_model import MOD_CONTROL, MOD_SHIFT
from app.system.hotkeys import GlobalHotkeyManager, normalize_bindings


class _FakeKernel32:
    def GetCurrentThreadId(self):
        return threading.get_ident()


class _FakeUser32:
    def __init__(self, fail_vks=None):
        self.fail_vks = set(fail_vks or ())
        self.msg_q: queue.Queue = queue.Queue()
        self.registered = {}  # id -> (mods, vk, tid)
        self.unregistered = []
        self.reg_threads = []

    def RegisterHotKey(self, _hwnd, hk_id, mods, vk):
        tid = threading.get_ident()
        self.reg_threads.append(tid)
        if vk in self.fail_vks:
            return 0
        self.registered[hk_id] = (mods, vk, tid)
        return 1

    def UnregisterHotKey(self, _hwnd, hk_id):
        self.unregistered.append((hk_id, threading.get_ident()))
        self.registered.pop(hk_id, None)
        return 1

    def GetMessageW(self, msg_ptr, _hwnd, _min, _max):
        msg_id, wp, lp = self.msg_q.get(timeout=2.0)
        msg = msg_ptr._obj
        msg.message = msg_id
        msg.wParam = wp
        msg.lParam = lp
        if msg_id == GlobalHotkeyManager.WM_QUIT:
            return 0
        return 1

    def PostThreadMessageW(self, _tid, msg_id, wp, lp):
        self.msg_q.put((msg_id, wp, lp))
        return 1


class _FakeWinUtils:
    is_windows = True

    def __init__(self, fail_vks=None):
        self.user32 = _FakeUser32(fail_vks=fail_vks)
        self.kernel32 = _FakeKernel32()


class HotkeyManagerTests(unittest.TestCase):
    def test_normalize_supports_2tuple_and_3tuple(self):
        cb = lambda: None
        norm = normalize_bindings({1: (0x73, cb), 2: (MOD_CONTROL | MOD_SHIFT, 0x7B, cb)})
        self.assertEqual(norm[1], (0, 0x73, cb))
        self.assertEqual(norm[2], (MOD_CONTROL | MOD_SHIFT, 0x7B, cb))

    def test_dispatch_3tuple_reload_on_listener_thread_and_error_reporting(self):
        wu = _FakeWinUtils(fail_vks={0x7A})
        called = []
        errors = []
        done_ev = threading.Event()

        def ok_cb():
            called.append("ok")
            done_ev.set()

        def boom_cb():
            raise RuntimeError("boom")

        mgr = GlobalHotkeyManager(
            wu,
            {
                1: (0x73, ok_cb),  # legacy 2-tuple
                2: (MOD_CONTROL, 0x7B, boom_cb),  # 3-tuple with exception
                3: (0, 0x7A, ok_cb),  # will fail registration
            },
            on_error=lambda hk_id, exc: errors.append((hk_id, str(exc))),
        )
        reg = mgr.start()
        self.assertEqual(sorted(reg), [1, 2])
        self.assertEqual(mgr.failed_ids, [3])

        # Trigger hotkey 2 (exception must not kill loop) then hotkey 1
        wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, 2, 0)
        wu.user32.PostThreadMessageW(0, GlobalHotkeyManager.WM_HOTKEY, 1, 0)
        self.assertTrue(done_ev.wait(timeout=1.5))
        self.assertEqual(called, ["ok"])
        self.assertEqual(errors, [(2, "boom")])

        # Reload must happen on the SAME listener thread
        listener_tid = wu.user32.reg_threads[0]
        reg2, failed2 = mgr.reload({10: (MOD_SHIFT, 0x70, ok_cb)})
        self.assertEqual(reg2, [10])
        self.assertEqual(failed2, [])
        self.assertEqual(wu.user32.registered[10][2], listener_tid)
        # Old IDs 1 and 2 were unregistered on listener thread
        self.assertTrue(all(tid == listener_tid for _, tid in wu.user32.unregistered))

        mgr.stop()
        self.assertEqual(wu.user32.registered, {})


if __name__ == "__main__":
    unittest.main()
