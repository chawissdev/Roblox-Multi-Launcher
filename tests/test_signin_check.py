"""Startup sign-in check (PresenceMixin) and the API pieces it and the Watcher rely on."""

import unittest
import urllib.error
from unittest import mock

from app.core.roblox_api import AuthExpiredError, RobloxAPI, is_network_error
from app.ui.controllers.presence import PresenceMixin


class _App(PresenceMixin):
    def __init__(self, accounts):
        self.accounts = accounts
        self.logs, self.statuses, self.events = [], [], []

    def after(self, ms, fn=None):
        if fn is not None:
            fn()

    def _append_log(self, m):
        self.logs.append(m)

    def _set_status(self, m, log=False):
        self.statuses.append(m)

    def _refresh_table(self):
        pass

    def _notify_event(self, kind, text):
        self.events.append(kind)


def _run(app, auth):
    with mock.patch("app.ui.controllers.presence.RobloxAPI.get_authenticated_user", side_effect=auth), \
            mock.patch("app.ui.controllers.presence.time.sleep"):
        jobs = [(a, a.get("cookie") or "") for a in app.accounts if a.get("cookie")]
        app._signin_check_worker(jobs)


class SignInCheckTests(unittest.TestCase):
    def test_marks_only_rejected_cookies(self):
        accs = [
            {"username": "Good", "cookie": "g"},
            {"username": "Gone", "cookie": "x"},
            {"username": "Busy", "cookie": "y", "_pids": [5]},  # running right now: leave it alone
            {"username": "NoCookie"},
        ]
        app = _App(accs)

        def auth(cookie):
            if cookie in ("x", "y"):
                raise AuthExpiredError("401")
            return {"id": 1}

        _run(app, auth)
        self.assertEqual(accs[1]["_status"], "Signed out ✕")
        self.assertNotIn("_status", accs[0])
        self.assertNotIn("_status", accs[2])
        self.assertIn("1 of 3", app.statuses[0])
        self.assertEqual(app.events, ["signed_out"])

    def test_offline_marks_nothing(self):
        accs = [{"username": "A", "cookie": "a"}, {"username": "B", "cookie": "b"}]
        app = _App(accs)
        _run(app, urllib.error.URLError("no route"))
        self.assertTrue(all("_status" not in a for a in accs))
        self.assertTrue(any("could not reach Roblox" in m for m in app.logs))
        self.assertEqual(app.events, [])

    def test_other_errors_prove_nothing(self):
        accs = [{"username": "A", "cookie": "a"}]
        app = _App(accs)
        _run(app, RuntimeError("HTTP 429"))
        self.assertNotIn("_status", accs[0])
        self.assertTrue(any("all 1 account(s)" in m for m in app.logs))


class ApiTests(unittest.TestCase):
    def test_401_raises_auth_expired(self):
        with mock.patch.object(RobloxAPI, "_request", return_value=(401, {}, "Unauthorized")):
            with self.assertRaises(AuthExpiredError):
                RobloxAPI.get_authenticated_user("c")
        with mock.patch.object(RobloxAPI, "_post_with_csrf", return_value=(401, {}, "Unauthorized")):
            with self.assertRaises(AuthExpiredError):
                RobloxAPI.get_auth_ticket("c")
        with mock.patch.object(RobloxAPI, "_post_with_csrf", return_value=(500, {}, "oops")):
            with self.assertRaises(RuntimeError) as cm:
                RobloxAPI.get_auth_ticket("c")
        self.assertNotIsInstance(cm.exception, AuthExpiredError)

    def test_rate_limit_and_server_errors_do_not_blame_the_cookie(self):
        for status, word in ((429, "rate limited"), (503, "having problems")):
            with mock.patch.object(RobloxAPI, "_request", return_value=(status, {}, "busy")):
                with self.assertRaises(RuntimeError) as cm:
                    RobloxAPI.get_authenticated_user("c")
            self.assertNotIsInstance(cm.exception, AuthExpiredError)
            self.assertIn(word, str(cm.exception))
            self.assertNotIn("Cookie invalid", str(cm.exception))
        with mock.patch.object(RobloxAPI, "_request", return_value=(403, {}, "nope")):
            with self.assertRaises(RuntimeError) as cm:
                RobloxAPI.get_authenticated_user("c")
        self.assertIn("Cookie invalid", str(cm.exception))

    def test_connectivity(self):
        for answer, expected in (((200, {}, ""), "online"), ((429, {}, ""), "online"), ((503, {}, ""), "roblox_down")):
            with mock.patch.object(RobloxAPI, "_request", return_value=answer):
                self.assertEqual(RobloxAPI.check_connectivity(), expected)
        with mock.patch.object(RobloxAPI, "_request", side_effect=urllib.error.URLError("dns")):
            self.assertEqual(RobloxAPI.check_connectivity(), "offline")
        with mock.patch.object(RobloxAPI, "_request", side_effect=TimeoutError()):
            self.assertEqual(RobloxAPI.check_connectivity(), "offline")

    def test_is_network_error(self):
        self.assertTrue(is_network_error(urllib.error.URLError("x")))
        self.assertTrue(is_network_error(ConnectionResetError()))
        self.assertFalse(is_network_error(urllib.error.HTTPError("u", 500, "x", {}, None)))
        self.assertFalse(is_network_error(OSError("Could not open Roblox")))
        self.assertFalse(is_network_error(RuntimeError("x")))


if __name__ == "__main__":
    unittest.main()
