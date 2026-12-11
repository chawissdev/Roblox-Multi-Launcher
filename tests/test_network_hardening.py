"""Security Phase 2: redirects never carry the cookie off Roblox, IDs are strictly checked,
the login browser's DevTools endpoint must be ours, and processes are started/opened
safely. No network access, no real browser, synthetic values only."""

import email.message
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from app.core import roblox_api
from app.core.roblox_api import RobloxAPI

UUID = "1b2c3d4e-0000-4000-8000-00000000abcd"


class RedirectTests(unittest.TestCase):
    def _redirect(self, newurl):
        req = urllib.request.Request("https://users.roblox.com/v1/x", headers={"Cookie": ".ROBLOSECURITY=FAKE"})
        return roblox_api._RobloxOnlyRedirectHandler().redirect_request(
            req, io.BytesIO(b""), 302, "Found", email.message.Message(), newurl
        )

    def test_https_roblox_redirects_are_followed(self):
        for url in ("https://auth.roblox.com/v2/y", "https://roblox.com/home", "https://www.ROBLOX.com/x"):
            with self.subTest(url=url):
                self.assertIsNotNone(self._redirect(url))

    def test_other_redirects_are_refused(self):
        for url in (
            "http://users.roblox.com/v1/x",  # downgrade to plain http
            "https://roblox.com.evil.example/x",
            "https://evilroblox.com/x",
            "https://example.com/",
            "https://users.roblox.com@evil.example/",
            "ftp://roblox.com/x",
        ):
            with self.subTest(url=url):
                with self.assertRaises(urllib.error.URLError):
                    self._redirect(url)

    def test_requests_go_through_the_guarded_opener(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.status, resp.headers = 200, {}
        resp.read.return_value = b"{}"
        with mock.patch.object(roblox_api._OPENER, "open", return_value=resp) as opener, mock.patch(
            "urllib.request.urlopen", side_effect=AssertionError("unguarded urlopen")
        ):
            status, _, _ = RobloxAPI._request("https://users.roblox.com/v1/users/authenticated", cookie="FAKE")
        self.assertEqual(status, 200)
        self.assertTrue(opener.called)

    def test_cookie_is_never_sent_off_roblox(self):
        with self.assertRaises(ValueError):
            RobloxAPI._request("https://example.com/", cookie="FAKE")


class IdValidationTests(unittest.TestCase):
    def test_parse_target_accepts_ascii_ids_only(self):
        self.assertEqual(RobloxAPI.parse_target("123456")["place_id"], "123456")
        self.assertEqual(RobloxAPI.parse_target("https://www.roblox.com/games/920587237/Adopt-Me")["place_id"], "920587237")
        for bad in ("١٢٣٤", "12³", "https://www.roblox.com/games/١٢٣/x", "1" * 25):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    RobloxAPI.parse_target(bad)

    def _uri(self, **kw):
        with mock.patch.object(RobloxAPI, "get_auth_ticket", return_value="T"):
            return RobloxAPI.build_launch_uri("FAKE", **kw)

    def test_job_id_must_be_a_uuid(self):
        uri, details, _ = self._uri(target="123", job_id=UUID)
        self.assertIn(UUID, details)
        for bad in ("not-a-uuid", "srv-1&placeId=9", UUID + "x"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self._uri(target="123", job_id=bad)

    def test_follow_user_id_must_be_numeric(self):
        self._uri(follow_user_id="42")
        with self.assertRaises(ValueError):
            self._uri(follow_user_id="42&request=x")

    def test_place_id_from_share_link_response_is_checked(self):
        body = json.dumps({"privateServerInviteData": {"placeId": "1&evil=1", "linkCode": "abc", "status": "Valid"}})
        with mock.patch.object(RobloxAPI, "_post_with_csrf", return_value=(200, {}, body)):
            with self.assertRaises(ValueError):
                RobloxAPI.resolve_share_link("FAKE", "CODE")

    def test_root_place_id_from_universe_lookup_is_checked(self):
        with mock.patch.object(RobloxAPI, "_request", return_value=(200, {}, json.dumps({"data": [{"rootPlaceId": "9x"}]}))):
            with self.assertRaises(ValueError):
                RobloxAPI.get_place_id_from_universe_id("FAKE", "55")

    def test_public_servers_need_an_ascii_place_id(self):
        with self.assertRaises(ValueError):
            RobloxAPI.get_public_servers("١٢٣")


class CdpLoginTests(unittest.TestCase):
    def setUp(self):
        from app.core import cdp_login

        self.cdp = cdp_login
        self.H = cdp_login.BrowserLoginHelper

    def test_only_a_local_devtools_url_on_our_port_is_accepted(self):
        for ok in ("ws://127.0.0.1:9222/devtools/page/AB", "ws://localhost:9222/devtools/browser/x"):
            self.assertEqual(self.H._local_ws_url(ok, 9222), ok)
        for bad in (
            "ws://evil.example:9222/devtools/page/AB",
            "ws://127.0.0.1:9333/devtools/page/AB",
            "wss://127.0.0.1:9222/devtools/page/AB",
            "ws://10.0.0.5:9222/devtools/page/AB",
            "",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ConnectionError):
                    self.H._local_ws_url(bad, 9222)

    def test_browser_command_does_not_open_devtools_to_any_origin(self):
        cmd = self.H._browser_command("edge.exe", "Microsoft Edge", "C:/tmp/rbx_login_x", 9222)
        self.assertNotIn("--remote-allow-origins=*", cmd)
        self.assertFalse(any(a.startswith("--remote-allow-origins") for a in cmd))
        self.assertIn("--remote-debugging-port=9222", cmd)
        self.assertIn("--inprivate", cmd)

    def test_devtools_requests_skip_any_proxy(self):
        import http.server

        class DevTools(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"Browser": "Fake"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DevTools)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        # A proxy nobody listens on (port 9). `_opener` is reset so plain urlopen would pick it up.
        proxy_env = {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9", "NO_PROXY": "", "no_proxy": ""}
        with mock.patch.dict(os.environ, proxy_env), mock.patch.object(urllib.request, "_opener", None):
            got = self.H._http_get_json(f"http://127.0.0.1:{port}/json/version", timeout=3.0)
        self.assertEqual(got, {"Browser": "Fake"})

    def test_login_never_connects_to_a_foreign_devtools_url(self):
        cancel = threading.Event()
        calls = {"n": 0}
        page = [{"type": "page", "url": "https://www.roblox.com/login", "webSocketDebuggerUrl": "ws://evil.example:1/page"}]

        def fake_get(url, timeout=1.5):
            calls["n"] += 1
            if calls["n"] >= 4:
                cancel.set()
            return page if url.endswith("/json/list") else {"webSocketDebuggerUrl": "ws://evil.example:1/browser"}

        class _Proc:
            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

            terminate = kill = lambda self: None

        sockets = []
        with mock.patch.object(self.H, "find_browser", staticmethod(lambda: ("Microsoft Edge", "edge.exe"))), mock.patch.object(
            self.H, "_pick_free_port", staticmethod(lambda: 1)
        ), mock.patch.object(self.H, "_http_get_json", staticmethod(fake_get)), mock.patch(
            "app.core.cdp_login.subprocess.Popen", lambda *a, **k: _Proc()
        ), mock.patch.object(self.cdp, "_MiniCDPWebSocket", lambda url, timeout=5.0: sockets.append(url)), mock.patch(
            "app.core.cdp_login.time.sleep", lambda s: None
        ):
            with self.assertRaises(RuntimeError):
                self.H.login_and_get_cookie(cancel, timeout_sec=5.0)
        self.assertEqual(sockets, [])

    def test_stale_login_profiles_are_removed(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.path.join(td, "rbx_login_old")
            new = os.path.join(td, "rbx_login_new")
            other = os.path.join(td, "something_else")
            for d in (old, new, other):
                os.makedirs(os.path.join(d, "Default"))
                with open(os.path.join(d, "Default", "f.txt"), "w") as f:
                    f.write("x")
            past = time.time() - 3600
            for d in (old, other):
                os.utime(d, (past, past))
            removed = self.cdp.cleanup_stale_login_profiles(max_age_sec=600, tmp_root=td)
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(old))
            self.assertTrue(os.path.exists(new))
            self.assertTrue(os.path.exists(other))


class ProcessHardeningTests(unittest.TestCase):
    def test_powershell_is_started_by_full_path(self):
        from app.system import monitor

        exe = monitor.powershell_exe()
        self.assertTrue(os.path.isabs(exe), exe)
        self.assertTrue(exe.lower().endswith(os.path.join("windowspowershell", "v1.0", "powershell.exe")), exe)
        mon = monitor.SystemMonitor.__new__(monitor.SystemMonitor)
        mon.is_windows = True
        with mock.patch("app.system.monitor.subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="ok")
            mon._run_ps_one_liner("Write-Output ok")
        self.assertEqual(run.call_args[0][0][0], exe)

    def test_ram_trim_never_asks_for_full_process_access(self):
        from app.system.win_utils import WindowsUtils

        wu = WindowsUtils.__new__(WindowsUtils)
        wu.is_windows = True
        wu._enum_roblox_pids = lambda: [11, 22]
        wu.kernel32 = mock.Mock()
        wu.kernel32.OpenProcess.return_value = 0  # limited open fails (e.g. elevated Roblox)
        wu.psapi = mock.Mock()
        self.assertEqual(wu.trim_ram_roblox(), 0)
        rights = [c.args[0] for c in wu.kernel32.OpenProcess.call_args_list]
        self.assertEqual(len(rights), 2)
        self.assertNotIn(0x1F0FFF, rights)


if __name__ == "__main__":
    unittest.main()
