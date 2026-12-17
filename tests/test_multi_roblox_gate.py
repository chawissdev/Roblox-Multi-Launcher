"""Roblox v0.751 single-instance gate: handles are cleared before every Multi-Roblox launch."""

import inspect
import unittest
from unittest import mock

from app.services import launcher_service
from app.system import win_utils


class MultiRobloxGateTests(unittest.TestCase):
    def _launch(self, multi: bool) -> mock.MagicMock:
        app = mock.MagicMock()
        app.accounts = []
        app.stop_flag = False
        acc = {"username": "u", "user_id": "1", "cookie": "c", "target": "123"}
        opts = {"multi_roblox": multi, "auto_close_dup": False, "shuffle_server": False}
        with (
            mock.patch.object(launcher_service.RobloxAPI, "launch_account", return_value=("ok", "t")),
            mock.patch.object(launcher_service, "_wait_for_new_pids", return_value=(set(), 0.0)),
        ):
            launcher_service.launch_single_account(app, acc, opts=opts)
        return app.win_utils.close_roblox_singleton_handles

    def test_clears_gate_before_each_launch_when_multi_roblox_on(self):
        self.assertEqual(self._launch(True).call_count, 1)

    def test_leaves_gate_alone_when_multi_roblox_off(self):
        self.assertEqual(self._launch(False).call_count, 0)

    def test_closes_exe_path_mtx_and_shm_sections(self):
        src = inspect.getsource(win_utils.WindowsUtils.close_roblox_singleton_handles)
        for needle in ('"robloxplayerbeta.exe.mtx"', '"robloxplayerbeta.exe.shm"', '"Section"'):
            self.assertIn(needle, src)


if __name__ == "__main__":
    unittest.main()
