"""Fixes from the first run on a real Mac, verified with mocks.

1. Buttons were white/grey: Aqua's tk.Button ignores colors, so macOS uses FlatButton (a Label).
2. Adding an account failed: python.org Python on macOS has no root certificates, so every HTTPS call
   to Roblox failed; Apple's system roots are loaded instead. Plus the browser launch command on Mac.
"""

import os
import ssl
import subprocess
import sys
import threading
import tkinter as tk
import types
import unittest
from unittest import mock

from app.core import cdp_login, roblox_api
from app.core.cdp_login import BrowserLoginHelper, _LoginSession
from app.system.mac import certs
from app.ui import theme
from app.ui.controllers.accounts import AccountsMixin
from app.ui.theme import FlatButton, make_btn, set_btn_colors, set_busy


def _release(btn, x=1, y=1):
    btn._release(types.SimpleNamespace(x=x, y=y))


class FlatButtonTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.clicks = []

    def _btn(self, **kw):
        btn = FlatButton(self.root, text="Go", command=lambda: self.clicks.append(1), bg="#2563eb", fg="#ffffff",
                         activebackground="#3b82f6", disabledforeground="#64748b", **kw)
        btn.pack()
        self.root.update_idletasks()
        return btn

    def test_honours_colors_and_command_options(self):
        btn = self._btn()
        self.assertEqual(btn.cget("bg"), "#2563eb")
        self.assertTrue(callable(btn.cget("command")))
        self.assertTrue(callable(btn["command"]))
        self.assertEqual(btn.configure("command")[0], "command")
        btn.configure(command=lambda: self.clicks.append(2), text="Again")
        btn["bg"] = "#dc2626"
        self.assertEqual((btn.cget("text"), btn.cget("bg")), ("Again", "#dc2626"))
        self.assertEqual(btn.invoke(), None)
        self.assertEqual(self.clicks, [2])
        self.assertIn("text", btn.configure())  # full option dict still works

    def test_click_fires_on_release_inside_only(self):
        btn = self._btn()
        btn._press(True)
        self.assertEqual(str(btn.cget("state")), "active")  # pressed look = activebackground
        _release(btn)
        self.assertEqual(self.clicks, [1])
        self.assertEqual(str(btn.cget("state")), "normal")
        btn._press(True)
        btn._hover_pressed(False)  # dragged off while held
        self.assertEqual(str(btn.cget("state")), "normal")
        _release(btn, x=-5, y=-5)
        self.assertEqual(self.clicks, [1])

    def test_disabled_ignores_clicks_and_keys(self):
        btn = self._btn(state="disabled")
        btn._press(True)
        _release(btn)
        btn.invoke()
        self.assertEqual(self.clicks, [])
        self.assertEqual(str(btn.cget("state")), "disabled")

    def test_command_that_disables_the_button_is_not_undone(self):
        btn = self._btn()
        btn.configure(command=lambda: btn.configure(state="disabled"))
        btn._press(True)
        _release(btn)
        self.assertEqual(str(btn.cget("state")), "disabled")

    def test_own_bindtag_survives_unbinding_enter(self):
        btn = self._btn()
        self.assertEqual(btn.bindtags()[1], "FlatButton")
        btn.unbind("<Enter>")  # what disable_unavailable() does
        self.assertTrue(btn.bind_class("FlatButton", "<ButtonRelease-1>"))
        self.assertTrue(btn.bind_class("FlatButton", "<KeyPress-space>"))

    def test_make_btn_helpers_work_with_flat_buttons(self):
        with mock.patch.object(theme, "USE_FLAT_BUTTONS", True):
            btn = make_btn(self.root, "Fetch", lambda: self.clicks.append(3), bg="#2563eb")
        self.assertIsInstance(btn, FlatButton)
        btn.pack()
        set_btn_colors(btn, "#dc2626", text="✕ Cancel")
        self.assertEqual((btn.cget("bg"), btn.cget("text")), ("#dc2626", "✕ Cancel"))
        set_busy(btn, True, "Fetching…")
        self.assertEqual(str(btn.cget("state")), "disabled")
        btn.invoke()
        set_busy(btn, False)
        self.assertEqual((str(btn.cget("state")), btn.cget("text"), btn.cget("bg")), ("normal", "✕ Cancel", "#dc2626"))
        btn.invoke()
        self.assertEqual(self.clicks, [3])
        btn._hover_state["shown"] = None
        btn.event_generate("<Enter>")  # make_btn's hover still shades the real fill
        self.root.update_idletasks()

    def test_windows_keeps_tk_button(self):
        with mock.patch.object(theme, "USE_FLAT_BUTTONS", False):
            btn = make_btn(self.root, "Go", lambda: None)
        self.assertIs(type(btn), tk.Button)
        self.assertIs(type(theme.ButtonWidget(self.root)), tk.Button)


def _one_root_pem() -> str:
    # Windows test machine: borrow a real root that OpenSSL counts as a CA (legacy v1 roots without
    # basicConstraints are counted as plain x509, not x509_ca, and the store's order varies).
    for der, enc, _trust in ssl.enum_certificates("ROOT"):
        if enc != "x509_asn":
            continue
        pem = ssl.DER_cert_to_PEM_cert(der)
        probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            probe.load_verify_locations(cadata=pem)
        except (ssl.SSLError, ValueError):
            continue
        if probe.cert_store_stats().get("x509_ca", 0) == 1:
            return pem
    return ""


@unittest.skipUnless(hasattr(ssl, "enum_certificates"), "needs a Windows root store to borrow one certificate")
class MacCertificateTests(unittest.TestCase):
    def test_python_without_roots_gets_apples_and_still_verifies(self):
        pem = _one_root_pem()
        empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with mock.patch.object(certs.ssl, "create_default_context", return_value=empty), \
                mock.patch.object(certs, "system_roots_pem", return_value=pem):
            ctx = certs.https_context()
        self.assertIs(ctx, empty)
        self.assertEqual(ctx.cert_store_stats()["x509_ca"], 1)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_python_with_roots_is_left_alone(self):
        with mock.patch.object(certs, "system_roots_pem") as read:
            self.assertIsNone(certs.https_context())  # this machine's default context has roots
        read.assert_not_called()

    def test_unreadable_roots_keep_the_default(self):
        empty = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with mock.patch.object(certs.ssl, "create_default_context", return_value=empty), \
                mock.patch.object(certs, "system_roots_pem", return_value=""), \
                self.assertLogs("app.system.mac.certs", level="WARNING"):
            self.assertIsNone(certs.https_context())

    def test_security_is_called_by_full_path(self):
        done = subprocess.CompletedProcess([], 0, stdout="-----BEGIN CERTIFICATE-----\nx\n", stderr="")
        with mock.patch.object(certs.subprocess, "run", return_value=done) as run:
            self.assertIn("BEGIN CERTIFICATE", certs.system_roots_pem())
        self.assertEqual(run.call_args[0][0][:2], ["/usr/bin/security", "find-certificate"])
        with mock.patch.object(certs.subprocess, "run", side_effect=OSError("no security")), \
                self.assertLogs("app.system.mac.certs", level="WARNING"):
            self.assertEqual(certs.system_roots_pem(), "")

    def test_roblox_opener_uses_the_mac_context_on_darwin_only(self):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with mock.patch.object(roblox_api, "sys", types.SimpleNamespace(platform="darwin")), \
                mock.patch.object(certs, "https_context", return_value=ctx):
            opener = roblox_api._build_opener()
        self.assertTrue(any(getattr(h, "_context", None) is ctx for h in opener.handlers))
        self.assertTrue(any(isinstance(h, roblox_api._RobloxOnlyRedirectHandler) for h in opener.handlers))
        with mock.patch.object(certs, "https_context", side_effect=AssertionError("not on Windows")):
            roblox_api._build_opener()  # win32: never asks for the Mac context

    def test_windows_builds_the_opener_at_import_as_before(self):
        self.assertIsNotNone(roblox_api._OPENER)
        self.assertIs(roblox_api._opener(), roblox_api._OPENER)

    def test_mac_builds_the_opener_once_on_first_request_not_at_import(self):
        # Import as darwin in a fresh interpreter: reading the certificates there would delay startup.
        code = (
            "import sys, urllib.request\n"  # urllib first: as darwin it would want _scproxy
            "from app.system.mac import certs\n"
            "sys.platform = 'darwin'\n"
            "def at_import(): raise AssertionError('certificates read at import')\n"
            "certs.https_context = at_import\n"
            "from app.core import roblox_api\n"
            "assert roblox_api._OPENER is None\n"
            "print('lazy')\n"
        )
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.stdout.strip(), "lazy", proc.stderr)

        built = []
        with mock.patch.object(roblox_api, "_OPENER", None), \
                mock.patch.object(roblox_api, "_build_opener", side_effect=lambda: built.append(1) or object()):
            threads = [threading.Thread(target=roblox_api._opener) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            first = roblox_api._opener()
            self.assertIs(roblox_api._opener(), first)
        self.assertEqual(built, [1])  # once, even with requests racing


class MacBrowserLaunchTests(unittest.TestCase):
    def test_private_flag_per_browser_and_full_binary_path(self):
        cmd = BrowserLoginHelper._browser_command
        edge = cmd("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "Microsoft Edge", "/tmp/p", 9222)
        chrome = cmd("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "Google Chrome", "/tmp/p", 9222)
        brave = cmd("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser", "Brave", "/tmp/p", 9222)
        self.assertEqual([edge[1], chrome[1], brave[1]], ["--inprivate", "--incognito", "--incognito"])
        for c in (edge, chrome, brave):
            self.assertTrue(c[0].startswith("/Applications/") and "/Contents/MacOS/" in c[0])
            self.assertIn("--user-data-dir=/tmp/p", c)
            self.assertIn("--remote-debugging-port=9222", c)

    def test_the_binary_is_started_directly_not_through_open(self):
        session = _LoginSession("Google Chrome", 9222, "/tmp/p")
        exe = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        with mock.patch("app.core.cdp_login.subprocess.Popen") as popen:
            session.open_browser(exe)
        argv = popen.call_args[0][0]
        self.assertEqual(argv[0], exe)  # `open -a` would hand off to a running Chrome and drop the debug port
        self.assertNotIn("/usr/bin/open", argv)



class _FakeEdge:
    """Edge with a fresh profile: a regular new-tab page first, the InPrivate roblox.com/login tab later.
    Only the roblox tab's page socket sees the sign-in cookie; the browser socket lists no contexts."""

    PORT = 9333
    COOKIE = "C" * 60

    def __init__(self):
        self.list_calls = 0
        self.opened = []
        self.clock = [100.0]

    def http_get_json(self, url, timeout=1.5):
        if url.endswith("/json/version"):
            return {"webSocketDebuggerUrl": f"ws://127.0.0.1:{self.PORT}/devtools/browser/B"}
        self.list_calls += 1
        pages = [{"type": "page", "url": "edge://newtab/", "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.PORT}/devtools/page/1"}]
        if self.list_calls > 3:
            pages.append({"type": "page", "url": "https://www.roblox.com/login",
                          "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.PORT}/devtools/page/2"})
        return pages

    def ws_class(self):
        edge = self

        class WS:
            def __init__(self, url, timeout=5.0):
                edge.opened.append(url)
                self.url = url

            def call(self, method, params=None, timeout=None):
                if method == "Target.getBrowserContexts":
                    return {"browserContextIds": []}
                if method == "Network.getAllCookies" and self.url.endswith("/page/2"):
                    return {"cookies": [{"name": ".ROBLOSECURITY", "domain": ".roblox.com", "value": edge.COOKIE}]}
                return {"cookies": []}

            def close(self):
                pass

        return WS

    def run(self, prefer_roblox_tab: bool):
        def t_time():
            self.clock[0] += 0.1
            return self.clock[0]

        def t_sleep(sec):
            self.clock[0] += sec

        proc = types.SimpleNamespace(poll=lambda: None, wait=lambda timeout=None: 0)
        with mock.patch.object(cdp_login, "_PREFER_ROBLOX_TAB", prefer_roblox_tab), \
                mock.patch.object(cdp_login, "time", types.SimpleNamespace(time=t_time, sleep=t_sleep)), \
                mock.patch.object(cdp_login, "subprocess", types.SimpleNamespace(Popen=lambda cmd, **k: proc, DEVNULL=-3)), \
                mock.patch.object(cdp_login, "tempfile", types.SimpleNamespace(mkdtemp=lambda prefix="": "TMP")), \
                mock.patch.object(cdp_login, "shutil", types.SimpleNamespace(rmtree=lambda p, ignore_errors=False: None)), \
                mock.patch.object(cdp_login, "cleanup_stale_login_profiles", lambda: 0), \
                mock.patch.object(cdp_login, "_MiniCDPWebSocket", self.ws_class()), \
                mock.patch.object(cdp_login, "RobloxAPI", types.SimpleNamespace(
                    get_authenticated_user=lambda v: {"name": "Demo", "id": 7})), \
                mock.patch.object(BrowserLoginHelper, "find_browser", staticmethod(
                    lambda: ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"))), \
                mock.patch.object(BrowserLoginHelper, "_pick_free_port", staticmethod(lambda: self.PORT)), \
                mock.patch.object(BrowserLoginHelper, "_http_get_json", staticmethod(self.http_get_json)):
            return BrowserLoginHelper.login_and_get_cookie(threading.Event(), timeout_sec=30.0)


class MacLoginTabTests(unittest.TestCase):
    def test_login_is_found_when_the_new_tab_page_is_listed_first(self):
        edge = _FakeEdge()
        result = edge.run(prefer_roblox_tab=True)
        self.assertEqual((result["username"], result["user_id"], result["cookie"]), ("Demo", "7", _FakeEdge.COOKIE))
        self.assertEqual(edge.opened[0], "ws://127.0.0.1:9333/devtools/page/1")  # the new-tab page came first
        self.assertIn("ws://127.0.0.1:9333/devtools/page/2", edge.opened)

    def test_windows_flow_is_unchanged_and_logs_why_it_stopped(self):
        # Windows keeps the recorded behaviour (golden); this is the case it cannot see. It now leaves a trace.
        edge = _FakeEdge()
        with self.assertLogs("app.core.cdp_login", level="WARNING") as logs:
            with self.assertRaises(RuntimeError):
                edge.run(prefer_roblox_tab=False)
        self.assertNotIn("ws://127.0.0.1:9333/devtools/page/2", edge.opened)
        self.assertIn("stopped", logs.output[-1])

    def test_only_loopback_roblox_tabs_are_used(self):
        self.assertTrue(cdp_login._is_roblox_page("https://www.roblox.com/login"))
        self.assertFalse(cdp_login._is_roblox_page("https://roblox.com.evil.example/login"))
        self.assertFalse(cdp_login._is_roblox_page("edge://newtab/"))
        session = _LoginSession("Microsoft Edge", 9333, "TMP")
        targets = [{"type": "page", "url": "https://www.roblox.com/login", "webSocketDebuggerUrl": "ws://10.0.0.5:9333/x"}]
        with mock.patch.object(BrowserLoginHelper, "_http_get_json", staticmethod(lambda url, timeout=1.0: targets)), \
                mock.patch.object(cdp_login, "_MiniCDPWebSocket", side_effect=AssertionError("must not connect")):
            session._prefer_roblox_tab()
        self.assertIsNone(session.ws)



class BrowserLoginFinishTests(unittest.TestCase):
    def _app(self, save_error=None):
        app = types.SimpleNamespace(
            accounts=[{"username": "Old", "user_id": "1", "cookie": "x"}],
            _add_login_running=True,
            accounts_view=types.SimpleNamespace(add_btn=mock.MagicMock()),
            status=[],
        )

        def save():
            if save_error:
                raise save_error

        app._save_accounts = save
        app._refresh_table = mock.MagicMock()
        app._bring_to_front = mock.MagicMock()
        app._set_status = lambda msg, log=False: app.status.append(msg)
        return app

    def test_new_account_is_added_saved_and_shown(self):
        app = self._app()
        AccountsMixin._finish_browser_login(app, {"username": "Demo", "user_id": 7, "cookie": "c"}, "Microsoft Edge")
        self.assertFalse(app._add_login_running)
        self.assertEqual([a["username"] for a in app.accounts], ["Old", "Demo"])
        self.assertEqual(app.status, ["Added account via Microsoft Edge: Demo"])
        app._refresh_table.assert_called_once()

    def test_failed_save_is_reported_and_the_account_stays_listed(self):
        app = self._app(save_error=ValueError("Could not use the macOS Keychain: TimeoutExpired"))
        with self.assertLogs("app.ui.controllers.accounts", level="WARNING"):
            AccountsMixin._finish_browser_login(app, {"username": "Demo", "user_id": 7, "cookie": "c"}, "Microsoft Edge")
        self.assertFalse(app._add_login_running)
        self.assertIn("Signed in as Demo, but the accounts file could not be saved", app.status[0])
        self.assertIn("Keychain", app.status[0])
        app._refresh_table.assert_called_once()
        self.assertEqual(app.accounts[-1]["username"], "Demo")


if __name__ == "__main__":
    unittest.main()
