"""Security Phase 4: detect loose write access on the app/data folder and restrict it only after
the user clicks and confirms. ACL changes run on temp folders only, never the real project."""

import os
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

import app.config as app_config
from app.system import folder_acl
from app.ui.controllers import tools as tools_mod
from app.ui.controllers.accounts import AccountsMixin
from app.ui.controllers.tools import WindowToolsMixin

ICACLS = folder_acl.icacls_exe()
MODIFY = 0x1301BF
READ_EXECUTE = 0x1200A9


def _icacls(*args):
    subprocess.run([ICACLS, *args], check=True, capture_output=True)


class ClassificationTests(unittest.TestCase):
    ME = "S-1-5-21-111-222-333-1001"

    def test_who_counts_as_another_local_user(self):
        loose = folder_acl.is_loose_principal
        for sid in ("S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-4", "S-1-5-32-546", "S-1-5-21-111-222-333-1002"):
            with self.subTest(sid=sid):
                self.assertTrue(loose(sid, self.ME))
        for sid in (self.ME, "S-1-5-18", "S-1-5-32-544", "S-1-3-0", "S-1-15-3-1-2-3", "S-1-5-80-956008885-1"):
            with self.subTest(sid=sid):
                self.assertFalse(loose(sid, self.ME))

    def test_which_rights_count_as_write(self):
        self.assertTrue(folder_acl.grants_write(MODIFY))
        self.assertTrue(folder_acl.grants_write(0x10000000))  # GENERIC_ALL
        self.assertTrue(folder_acl.grants_write(0x40000000))  # GENERIC_WRITE
        self.assertTrue(folder_acl.grants_write(0x4))  # add subfolder: could plant a module next to the code
        self.assertFalse(folder_acl.grants_write(READ_EXECUTE))


@unittest.skipUnless(sys.platform == "win32", "Windows ACLs")
class DetectAndRestrictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rml_acl_")
        self.dir = self.tmp.name
        real = os.path.normcase(os.path.abspath(app_config.BASE_DIR))
        self.assertFalse(os.path.normcase(self.dir).startswith(real), "tests must never touch the real folder")
        os.makedirs(os.path.join(self.dir, "sub"))
        self.file = os.path.join(self.dir, "sub", "f.txt")
        with open(self.file, "w") as f:
            f.write("x")

    def tearDown(self):
        subprocess.run([ICACLS, self.dir, "/reset", "/T", "/C", "/Q"], capture_output=True)
        self.tmp.cleanup()

    def _sids(self, path=None):
        return {a.sid for a in folder_acl.find_loose_write_access(path or self.dir)}

    def test_current_user_sid(self):
        sid = folder_acl.current_user_sid()
        self.assertTrue(sid.startswith("S-1-5-"), sid)

    def test_detects_authenticated_users_modify(self):
        _icacls(self.dir, "/grant", "*S-1-5-11:(OI)(CI)(M)")
        found = folder_acl.find_loose_write_access(self.dir)
        self.assertIn("S-1-5-11", {a.sid for a in found})
        self.assertIn("Authenticated Users", {a.name for a in found})

    def test_detects_inherit_only_grant_that_reaches_files(self):
        _icacls(self.dir, "/grant", "*S-1-1-0:(OI)(CI)(IO)(W)")
        self.assertIn("S-1-1-0", self._sids())

    def test_read_only_grant_is_not_loose(self):
        _icacls(self.dir, "/grant", "*S-1-5-11:(OI)(CI)(RX)")
        self.assertNotIn("S-1-5-11", self._sids())

    def test_restrict_cleans_folder_and_existing_files_and_keeps_access(self):
        _icacls(self.dir, "/grant", "*S-1-5-11:(OI)(CI)(M)")  # explicit on the folder
        _icacls(self.file, "/grant", "*S-1-1-0:(M)")  # explicit on a file inside
        ok, msg = folder_acl.restrict_to_current_user(self.dir)
        self.assertTrue(ok, msg)
        self.assertEqual(self._sids(), set())
        self.assertEqual(self._sids(self.file), set())
        # the current user can still create, read and delete files
        p = os.path.join(self.dir, "sub", "new.txt")
        with open(p, "w") as f:
            f.write("ok")
        with open(p) as f:
            self.assertEqual(f.read(), "ok")
        os.remove(p)

    def _guest_sid(self):
        """Built-in Guest (RID 501) of our own domain: a real account (icacls refuses unknown SIDs),
        not us and not one of the broad groups, so only a tree-wide scan can find it on a file."""
        me = folder_acl.current_user_sid()
        return me.rsplit("-", 1)[0] + "-501"

    def test_restrict_removes_a_grant_made_only_deep_inside(self):
        guest = self._guest_sid()
        _icacls(self.file, "/grant", f"*{guest}:(M)")
        loose, _ = folder_acl.find_loose_write_access_tree(self.dir)
        self.assertIn((os.path.join("sub", "f.txt"), guest), {(rel, a.sid) for rel, a in loose})
        self.assertNotIn(guest, self._sids(), "not visible on the folder itself")
        ok, msg = folder_acl.restrict_to_current_user(self.dir)
        self.assertTrue(ok, msg)
        self.assertEqual(self._sids(self.file), set())
        self.assertEqual(folder_acl.find_loose_write_access_tree(self.dir), ([], []))

    def test_check_after_restrict_names_where_access_is_left(self):
        _icacls(self.file, "/grant", f"*{self._guest_sid()}:(M)")
        done = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(folder_acl, "_run_icacls", return_value=done):  # icacls "succeeds" but changes nothing
            ok, msg = folder_acl.restrict_to_current_user(self.dir)
        self.assertFalse(ok)
        self.assertIn(f"({os.path.join('sub', 'f.txt')})", msg)

    def test_tree_scan_does_not_follow_junctions(self):
        import _winapi

        outside = tempfile.TemporaryDirectory(prefix="rml_acl_out_")
        self.addCleanup(outside.cleanup)
        self.addCleanup(subprocess.run, [ICACLS, outside.name, "/reset", "/T", "/C", "/Q"], capture_output=True)
        _icacls(outside.name, "/grant", "*S-1-1-0:(OI)(CI)(M)")
        link = os.path.join(self.dir, "link")
        _winapi.CreateJunction(outside.name, link)
        try:
            loose, unreadable = folder_acl.find_loose_write_access_tree(self.dir)
        finally:
            os.rmdir(link)  # removes the junction only, not its target
        self.assertFalse([rel for rel, _a in loose if rel.startswith("link")], loose)
        self.assertEqual(unreadable, [])

    def test_refuses_drive_root_and_missing_folder_without_running_icacls(self):
        with mock.patch("app.system.folder_acl.subprocess.run") as run:
            ok_root, _ = folder_acl.restrict_to_current_user(os.path.splitdrive(self.dir)[0] + "\\")
            ok_missing, _ = folder_acl.restrict_to_current_user(os.path.join(self.dir, "nope"))
        self.assertFalse(ok_root)
        self.assertFalse(ok_missing)
        run.assert_not_called()

    def test_missing_path_raises_oserror(self):
        with self.assertRaises(OSError):
            folder_acl.find_loose_write_access(os.path.join(self.dir, "nope"))


class _SyncThread:
    def __init__(self, target=None, args=(), daemon=None, **_):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


class _FakeApp(WindowToolsMixin):
    def __init__(self):
        self._folder_acl_ignore = False
        self.master_password = ""
        self.logs = []
        self.saved = 0
        self.scheduled = []

    def after(self, ms, fn=None):
        self.scheduled.append(ms)
        if fn:
            fn()
        return "after#1"

    def _save_accounts(self):
        self.saved += 1

    def _append_log(self, msg):
        self.logs.append(msg)

    def _set_status(self, msg, log=False):
        self.logs.append(msg)

    def _bring_to_front(self):
        pass


LOOSE = [folder_acl.LooseAccess("S-1-5-11", "Authenticated Users", MODIFY)]


class StartupWarningTests(unittest.TestCase):
    def setUp(self):
        self.app = _FakeApp()
        self.dirs = [os.path.join(tempfile.gettempdir(), "rml_fake_dir")]
        self.app._folder_access_targets = lambda: list(self.dirs)

    def _check(self, choice=None, confirm=True, loose=LOOSE, restrict_result=(True, "done"), find_error=None):
        find = mock.Mock(return_value=loose, side_effect=find_error)
        with mock.patch.object(tools_mod.folder_acl, "find_loose_write_access", find), mock.patch.object(
            tools_mod.folder_acl, "restrict_to_current_user", return_value=restrict_result
        ) as restrict, mock.patch.object(tools_mod, "ask_choice", return_value=choice) as ask, mock.patch.object(
            tools_mod, "messagebox"
        ) as mb, mock.patch.object(tools_mod.threading, "Thread", _SyncThread):
            mb.askyesno.return_value = confirm
            self.app._check_folder_access()
        return find, restrict, ask, mb

    def test_clean_folder_shows_nothing(self):
        _, restrict, ask, _ = self._check(loose=[])
        ask.assert_not_called()
        restrict.assert_not_called()

    def test_dont_ask_again_setting_skips_the_check(self):
        self.app._folder_acl_ignore = True
        find, _, ask, _ = self._check()
        find.assert_not_called()
        ask.assert_not_called()

    def test_warning_names_who_and_where(self):
        _, _, ask, _ = self._check(choice="later")
        message = ask.call_args.args[2]
        self.assertIn("Authenticated Users", message)
        self.assertIn(self.dirs[0], message)

    def test_not_now_changes_nothing(self):
        _, restrict, _, _ = self._check(choice="later")
        restrict.assert_not_called()
        self.assertFalse(self.app._folder_acl_ignore)
        self.assertEqual(self.app.saved, 0)

    def test_closing_the_warning_changes_nothing(self):
        _, restrict, _, _ = self._check(choice=None)
        restrict.assert_not_called()
        self.assertFalse(self.app._folder_acl_ignore)

    def test_dont_ask_again_is_saved(self):
        _, restrict, _, _ = self._check(choice="never")
        restrict.assert_not_called()
        self.assertTrue(self.app._folder_acl_ignore)
        self.assertEqual(self.app.saved, 1)

    def test_restrict_needs_confirmation(self):
        _, restrict, _, mb = self._check(choice="restrict", confirm=False)
        mb.askyesno.assert_called_once()
        restrict.assert_not_called()

    def test_restrict_after_confirmation(self):
        _, restrict, _, mb = self._check(choice="restrict", confirm=True)
        restrict.assert_called_once_with(self.dirs[0])
        mb.showerror.assert_not_called()
        self.assertTrue(any("restricted" in m.lower() for m in self.app.logs), self.app.logs)

    def test_failed_restrict_is_reported(self):
        _, _, _, mb = self._check(choice="restrict", restrict_result=(False, "Access is denied."))
        mb.showerror.assert_called_once()
        self.assertIn("Access is denied.", mb.showerror.call_args.args[1])

    def test_detection_error_is_logged_not_raised(self):
        _, _, ask, _ = self._check(find_error=OSError("boom"))
        ask.assert_not_called()

    def test_startup_check_is_scheduled_only_when_enabled(self):
        with mock.patch.object(tools_mod, "FOLDER_ACCESS_STARTUP_CHECK", False):
            self.app._schedule_folder_access_check()
        self.assertEqual(self.app.scheduled, [])
        with mock.patch.object(tools_mod, "FOLDER_ACCESS_STARTUP_CHECK", True), mock.patch.object(
            self.app, "_check_folder_access"
        ) as check:
            self.app._schedule_folder_access_check()
        check.assert_called_once()

    def test_targets_are_app_and_data_folders(self):
        app = _FakeApp()
        with mock.patch.object(app_config, "DATA_DIR", app_config.BASE_DIR):
            self.assertEqual(app._folder_access_targets(), [app_config.BASE_DIR])
        other = os.path.join(tempfile.gettempdir(), "rml_data")
        with mock.patch.object(app_config, "DATA_DIR", other):
            self.assertEqual(app._folder_access_targets(), [app_config.BASE_DIR, other])

    def test_setting_round_trips(self):
        obj = mock.MagicMock()
        obj._folder_acl_ignore = True
        self.assertIs(AccountsMixin._collect_settings(obj)["folder_acl_ignore"], True)
        obj2 = mock.MagicMock()
        AccountsMixin._apply_settings(obj2, {"folder_acl_ignore": True})
        self.assertIs(obj2._folder_acl_ignore, True)
        obj3 = mock.MagicMock()
        AccountsMixin._apply_settings(obj3, {})
        self.assertIs(obj3._folder_acl_ignore, False)


class AskChoiceDialogTests(unittest.TestCase):
    def _run(self, press):
        from app.ui.dialogs.input_dialog import ask_choice

        root = tk.Tk()
        root.geometry("+6000+50")

        def act():
            dlg = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
            if press is None:  # close button (same handler as Escape; key events need focus)
                dlg.tk.call(dlg.wm_protocol("WM_DELETE_WINDOW"))
                return
            stack = [dlg]
            while stack:
                w = stack.pop()
                if isinstance(w, tk.Button) and w.cget("text") == press:
                    w.invoke()
                    return
                stack.extend(w.winfo_children())

        try:
            root.after(200, act)
            return ask_choice(root, "T", "Message", [("a", "First"), ("b", "Second")])
        finally:
            root.destroy()

    def test_returns_the_key_of_the_clicked_button(self):
        self.assertEqual(self._run("Second"), "b")

    def test_closing_returns_none(self):
        self.assertIsNone(self._run(None))


if __name__ == "__main__":
    unittest.main()
