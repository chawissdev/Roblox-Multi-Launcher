"""Pins the helpers that replaced repeated code (code-quality Phase 2, Q3).

Each was copied in two or three places before; these tests fix what the single copy must keep doing.
Stubs only: no Tk window, no network, no data files.
"""

import types
import unittest
from unittest import mock

from app.core import cdp_login
from app.core.cdp_login import BrowserLoginHelper
from app.ui.controllers.macros import LAUNCHER_HOTKEY_NAMES, LAUNCHER_HOTKEYS, MacrosMixin
from app.ui.controllers.servers import ServersMixin
from app.ui.controllers.watcher import WatcherMixin


class LauncherHotkeyTableTests(unittest.TestCase):
    def _stub(self):
        calls = []
        stub = types.SimpleNamespace(
            after=lambda ms, fn: calls.append(("after", ms)) or fn(),
            _trim_ram=lambda **kw: calls.append(("trim", kw)),
            _arrange_tiny_windows=lambda **kw: calls.append(("tiny", kw)),
            _arrange_windows=lambda **kw: calls.append(("grid", kw)),
            _toggle_launcher_window=lambda: calls.append(("show_hide", {})),
            _minimize_all=lambda **kw: calls.append(("min", kw)),
            _restore_all=lambda **kw: calls.append(("restore", kw)),
        )
        return stub, calls

    def test_ids_keys_and_actions(self):
        stub, calls = self._stub()
        bindings = MacrosMixin._launcher_hotkey_bindings(stub)
        self.assertEqual({k: v[0] for k, v in bindings.items()}, {1: 0x73, 2: 0x75, 3: 0x76, 4: 0x77, 5: 0x78, 6: 0x79})
        expected = {
            1: ("trim", {"show_toast": True}),
            2: ("tiny", {"show_toast": True}),
            3: ("grid", {"show_toast": True}),
            4: ("show_hide", {}),
            5: ("min", {"show_toast": True}),
            6: ("restore", {"show_toast": True}),
        }
        for hk_id, action in expected.items():
            calls.clear()
            bindings[hk_id][1]()
            # Always handed to the Tk thread first, then the action runs.
            self.assertEqual(calls, [("after", 0), action], hk_id)

    def test_names_and_labels(self):
        self.assertEqual(LAUNCHER_HOTKEY_NAMES, frozenset({"F4", "F6", "F7", "F8", "F9", "F10"}))
        labels = {hk_id: f"{name} ({label})" for hk_id, _vk, name, label in LAUNCHER_HOTKEYS}
        self.assertEqual(
            labels,
            {1: "F4 (Trim)", 2: "F6 (Tiny)", 3: "F7 (Grid)", 4: "F8 (Show/Hide)", 5: "F9 (Min)", 6: "F10 (Restore)"},
        )


class ServerSelectionGuardTests(unittest.TestCase):
    def _stub(self, server, selected):
        return types.SimpleNamespace(
            _get_selected_server=lambda: server,
            accounts_view=types.SimpleNamespace(get_selected_indices=lambda: selected),
        )

    def test_no_server(self):
        stub = self._stub(None, [0])
        with mock.patch("app.ui.controllers.servers.messagebox") as mb:
            self.assertIsNone(ServersMixin._server_and_accounts_or_warn(stub))
        mb.showinfo.assert_called_once_with("Select Server", "Click a server in the Server Browser list first.", parent=stub)

    def test_no_accounts(self):
        stub = self._stub({"id": "x"}, [])
        with mock.patch("app.ui.controllers.servers.messagebox") as mb:
            self.assertIsNone(ServersMixin._server_and_accounts_or_warn(stub))
        mb.showinfo.assert_called_once_with(
            "Select Accounts", "Select one or more accounts in the Accounts tab first.", parent=stub
        )

    def test_both_selected(self):
        srv = {"id": "x"}
        stub = self._stub(srv, [0, 2])
        with mock.patch("app.ui.controllers.servers.messagebox") as mb:
            self.assertEqual(ServersMixin._server_and_accounts_or_warn(stub), (srv, [0, 2]))
        mb.showinfo.assert_not_called()


class SwitchToPageSocketTests(unittest.TestCase):
    PAGE = {"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1:9333/devtools/page/A", "url": "about:blank"}

    def _run(self, targets):
        old = mock.Mock()
        with mock.patch.object(BrowserLoginHelper, "_http_get_json", return_value=targets) as get, mock.patch.object(
            cdp_login, "_MiniCDPWebSocket"
        ) as sock:
            new = BrowserLoginHelper._switch_to_page_ws(old, 9333)
        get.assert_called_once_with("http://127.0.0.1:9333/json/list", timeout=1.0)
        return old, new, sock

    def test_page_target_closes_old_then_connects(self):
        old, new, sock = self._run([{"type": "browser"}, self.PAGE])
        old.close.assert_called_once_with()
        sock.assert_called_once_with("ws://127.0.0.1:9333/devtools/page/A", timeout=5.0)
        self.assertIs(new, sock.return_value)

    def test_no_page_target_keeps_old_open(self):
        old, new, sock = self._run([{"type": "browser"}])
        self.assertIsNone(new)
        old.close.assert_not_called()
        sock.assert_not_called()

    def test_errors_propagate(self):
        old = mock.Mock()
        with mock.patch.object(BrowserLoginHelper, "_http_get_json", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                BrowserLoginHelper._switch_to_page_ws(old, 9333)
        old.close.assert_not_called()


class WatcherSummaryTests(unittest.TestCase):
    def _stub(self, interval, mode, server):
        stub = types.SimpleNamespace(
            watcher_interval_var=types.SimpleNamespace(get=lambda: interval),
            watcher_mode_var=types.SimpleNamespace(get=lambda: mode),
            watcher_server_var=types.SimpleNamespace(get=lambda: server),
        )
        stub._get_watcher_server_mode = lambda: WatcherMixin._get_watcher_server_mode(stub)
        return stub

    def test_blank_interval_defaults_to_30(self):
        stub = self._stub("  ", "Offline", "Account Default")
        self.assertEqual(WatcherMixin._watcher_options_summary(stub), ("30", "Offline", ""))

    def test_smallest_server_note(self):
        stub = self._stub(" 45 ", "Any", "Smallest Server")
        self.assertEqual(WatcherMixin._watcher_options_summary(stub), ("45", "Any", " · Smallest Server"))


if __name__ == "__main__":
    unittest.main()
