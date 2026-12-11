"""Security Phase 1: secrets must not leave the app through the clipboard, the Activity Log,
the status bar, toasts, launch errors or git. Synthetic secrets only."""

import os
import shutil
import subprocess
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from app.core import error_log
from app.core.roblox_api import RobloxAPI
from app.ui.clipboard import _attach_entry_context_menu
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here

FAKE_TICKET = "FAKETICKET" + "7" * 40
FAKE_HEX_COOKIE = "C0FFEE" * 30  # cookie body pasted without its warning banner
FAKE_URI = (
    f"roblox-player:1+launchmode:play+gameinfo:{FAKE_TICKET}"
    "+launchtime:1+placelauncherurl:https%3A%2F%2Fassetgame.roblox.com+browsertrackerid:1"
)


class HiddenFieldClipboardTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("+6000+50")  # mapped (so <Button-3> is delivered) but off-screen
        self.entry = tk.Entry(self.root, show="*")
        self.entry.pack()
        self.entry.insert(0, "SECRET-VALUE")
        _attach_entry_context_menu(self.entry)
        self.root.update()
        self.menu = next(w for w in self.entry.winfo_children() if isinstance(w, tk.Menu))
        self.root.clipboard_clear()
        self.root.clipboard_append("before")

    def tearDown(self):
        self.root.destroy()

    def _index(self, label):
        for i in range(self.menu.index("end") + 1):
            if self.menu.type(i) == "command" and self.menu.entrycget(i, "label") == label:
                return i
        raise AssertionError(label)

    def _clipboard(self):
        return self.root.clipboard_get()

    def test_copy_from_a_hidden_field_copies_nothing(self):
        self.menu.invoke(self._index("Copy"))
        self.assertEqual(self._clipboard(), "before")

    def test_cut_from_a_hidden_field_changes_nothing(self):
        self.entry.selection_range(0, "end")
        self.menu.invoke(self._index("Cut"))
        self.assertEqual(self._clipboard(), "before")
        self.assertEqual(self.entry.get(), "SECRET-VALUE")

    def _open_menu(self):
        with mock.patch.object(tk.Menu, "tk_popup") as popup:
            self.entry.event_generate("<Button-3>", x=1, y=1)
            self.root.update()
        self.assertTrue(popup.called, "right-click handler did not run")

    def test_menu_disables_copy_and_cut_while_hidden(self):
        self._open_menu()
        self.assertEqual(self.menu.entrycget(self._index("Copy"), "state"), "disabled")
        self.assertEqual(self.menu.entrycget(self._index("Cut"), "state"), "disabled")
        self.assertEqual(self.menu.entrycget(self._index("Paste"), "state"), "normal")

    def test_copy_works_once_the_field_is_shown(self):
        self._open_menu()  # hidden first: Copy disabled
        self.entry.configure(show="")  # the cookie field's Show button
        self._open_menu()
        self.assertEqual(self.menu.entrycget(self._index("Copy"), "state"), "normal")
        self.menu.invoke(self._index("Copy"))
        self.assertEqual(self._clipboard(), "SECRET-VALUE")


class MaskPatternTests(unittest.TestCase):
    def test_new_secret_shapes_are_masked(self):
        samples = {
            FAKE_TICKET: f"Error on Demo001: [WinError 1155] No application: '{FAKE_URI}'",
            "csrf-value-123": "X-CSRF-TOKEN: csrf-value-123",
            "csrf-value-456": "{'x-csrf-token': 'csrf-value-456'}",
            "kw-cookie-1": "request failed cookie=kw-cookie-1 status=401",
            "kw-pass-2": "password = kw-pass-2",
            FAKE_HEX_COOKIE: f"pasted {FAKE_HEX_COOKIE} into the field",
        }
        for secret, text in samples.items():
            with self.subTest(text=text[:40]):
                self.assertNotIn(secret, error_log.mask_secrets(text))

    def test_ordinary_messages_stay_readable(self):
        for text in (
            "Launched Demo001 (PlaceId=123456, JobId=1b2c3d4e-0000-4000-8000-000000000000)",
            "Presence refresh: 3 in game, 2 online",
            "ValueError: could not parse place id 'abc' (cookie missing)",
            "Tracker 12345678901234 matched",
        ):
            self.assertEqual(error_log.mask_secrets(text), text)


class UiLogMaskingTests(unittest.TestCase):
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def setUp(self):
        self.orig_dir = app_config.DATA_DIR
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.patches = self._boot_app(self.tmp.name)

    def tearDown(self):
        try:
            self._teardown_app(self.app, self.patches, self.orig_dir)
        finally:
            self.tmp.cleanup()

    def test_status_and_activity_log_are_masked(self):
        self.app._set_status(f"Error on Demo001: '{FAKE_URI}'", log=True)
        self.app._append_log(f"[Auto-Relaunch] cookie={FAKE_HEX_COOKIE}")
        self.app.update()
        log = self.app.log_text.get("1.0", "end")
        self.assertNotIn(FAKE_TICKET, log)
        self.assertNotIn(FAKE_HEX_COOKIE, log)
        self.assertNotIn(FAKE_TICKET, self.app.status_var.get())
        self.assertIn("Error on Demo001", log)

    def test_toast_is_masked(self):
        texts = []
        real_label = tk.Label

        def spy(*a, **kw):
            texts.append(kw.get("text", ""))
            return real_label(*a, **kw)

        with mock.patch("app.ui.controllers.tools.tk.Label", side_effect=spy):
            self.app._show_toast(f"gameinfo:{FAKE_TICKET}")
            self.app.update()
        self.assertTrue(texts)
        self.assertFalse(any(FAKE_TICKET in t for t in texts))


class LaunchErrorTests(unittest.TestCase):
    def test_failed_launch_error_has_no_ticket(self):
        with mock.patch.object(RobloxAPI, "build_launch_uri", return_value=(FAKE_URI, "PlaceId=1", "1")), mock.patch(
            "app.core.roblox_api.sys.platform", "win32"
        ), mock.patch(
            "app.core.roblox_api.os.startfile",
            create=True,
            side_effect=OSError(22, "No application is associated with the specified file", FAKE_URI),
        ):
            with self.assertRaises(OSError) as ctx:
                RobloxAPI.launch_account("FAKE-COOKIE", target="123")
        err = ctx.exception
        self.assertNotIn(FAKE_TICKET, str(err))
        self.assertNotIn("gameinfo", str(err))
        self.assertIn("No application is associated", str(err))
        self.assertTrue(err.__suppress_context__)  # the original (with the URI) isn't chained into tracebacks


@unittest.skipUnless(shutil.which("git"), "git not installed")
class GitIgnoreTests(unittest.TestCase):
    def test_recovery_and_temp_files_are_ignored(self):
        root = app_config.BASE_DIR
        probe = subprocess.run(["git", "-C", root, "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True)
        if probe.returncode != 0:
            self.skipTest("not a git work tree")
        for name in ("accounts.enc.json", "accounts.enc.json.tmp", "accounts.enc.json.corrupt-20261210-101500.bak"):
            with self.subTest(name=name):
                r = subprocess.run(["git", "-C", root, "check-ignore", "-q", name], capture_output=True)
                self.assertEqual(r.returncode, 0, f"{name} is not ignored by git")


if __name__ == "__main__":
    unittest.main()
