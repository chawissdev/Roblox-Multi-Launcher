"""Stability Phase 3: saves never fail silently, a damaged accounts file is handled, and only
one copy of the app runs per data dir."""

import glob
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

import app.config as app_config
from app.core.storage import AccountStorage, DamagedFileError
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here


class SaveSnapshotTests(unittest.TestCase):
    """Finding 4: a worker adding runtime keys must not break a save on the Tk thread."""

    def test_save_while_another_thread_adds_runtime_keys(self):
        with tempfile.TemporaryDirectory() as td:
            storage = AccountStorage(os.path.join(td, "accounts.enc.json"))
            acc = {"username": "demo", "cookie": "FAKE", **{f"_k{i}": i for i in range(20000)}}
            stop = threading.Event()

            def add_keys():
                n = 0
                while not stop.is_set() and n < 400000:
                    acc[f"_n{n}"] = n
                    n += 1

            old_interval = sys.getswitchinterval()
            sys.setswitchinterval(1e-6)  # switch threads often so the race shows up reliably
            t = threading.Thread(target=add_keys)
            t.start()
            try:
                for _ in range(30):
                    storage.save([acc], {"delay": "5"}, password="pw")
            finally:
                stop.set()
                t.join(5)
                sys.setswitchinterval(old_interval)
            data = storage.decrypt(storage.read_raw(), "pw")
            self.assertEqual(data["accounts"], [{"username": "demo", "cookie": "FAKE"}])


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class DamagedFileDetectionTests(unittest.TestCase):
    """Finding 5 (storage level)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")
        self.storage = AccountStorage(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unparseable_or_wrong_shape_files_are_reported_as_damaged(self):
        for text in ("", "{", "[]", '"text"', "\x00\x01", '{"encrypted": false, "accounts": "x"}'):
            _write(self.path, text)
            with self.assertRaises(DamagedFileError, msg=repr(text)):
                self.storage.read_raw()

    def test_password_file_missing_fields_is_damaged_not_wrong_password(self):
        _write(self.path, '{"encrypted": true}')
        with self.assertRaises(DamagedFileError):
            self.storage.read_raw()
        _write(self.path, json.dumps({"encrypted": True, "salt": "!!", "nonce": "a", "ciphertext": "a", "tag": "a"}))
        with self.assertRaises(DamagedFileError):
            self.storage.read_raw()

    def test_wrong_password_is_still_a_plain_value_error(self):
        self.storage.save([{"username": "demo"}], {}, password="right")
        raw = self.storage.read_raw()  # valid file: no DamagedFileError
        with self.assertRaises(ValueError) as cm:
            self.storage.decrypt(raw, "wrong")
        self.assertNotIsInstance(cm.exception, DamagedFileError)

    def test_damaged_error_is_a_value_error_for_existing_callers(self):
        self.assertTrue(issubclass(DamagedFileError, ValueError))


class _AppBootMixin:
    def boot_with_file(self, td, text):
        from app.ui.main_window import RobloxLauncherApp

        _write(os.path.join(td, "accounts.enc.json"), text)
        app_config.configure_data_dir(td)
        patches = [
            mock.patch("app.ui.main_window.WindowsUtils", ui_tests._NoOpWinUtils),
            mock.patch.object(RobloxLauncherApp, "_rescan_roblox_version", lambda self, silent=False: None),
            mock.patch.object(RobloxLauncherApp, "_refresh_statuses", lambda self, silent=False: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        app = RobloxLauncherApp()
        app.withdraw()
        return app


class DamagedFileStartupTests(_AppBootMixin, unittest.TestCase):
    """Finding 5 (app level)."""

    def setUp(self):
        self.orig_dir = app_config.DATA_DIR
        self.addCleanup(app_config.configure_data_dir, self.orig_dir)

    def test_start_fresh_keeps_a_backup_and_opens_with_no_accounts(self):
        asked = []
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("app.ui.controllers.accounts.messagebox.askyesno", lambda t, m, **k: asked.append((t, m)) or True):
                app = self.boot_with_file(td, "{")
            try:
                self.assertEqual(app.accounts, [])
                self.assertEqual(len(asked), 1)
                self.assertIn("damaged", (asked[0][0] + asked[0][1]).lower())
                backups = glob.glob(os.path.join(td, "accounts.enc.json.corrupt-*.bak"))
                self.assertEqual(len(backups), 1)
                with open(backups[0], encoding="utf-8") as f:
                    self.assertEqual(f.read(), "{")
                AccountStorage(os.path.join(td, "accounts.enc.json")).read_raw()  # new file is valid
                app.update()
                self.assertIn(os.path.basename(backups[0]), app.log_text.get("1.0", "end"))
            finally:
                app._on_close()

    def test_declining_exits_and_leaves_the_file_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("app.ui.controllers.accounts.messagebox.askyesno", lambda *a, **k: False):
                with self.assertRaises(SystemExit):
                    self.boot_with_file(td, '{"encrypted": true}')
            self.assertEqual(os.listdir(td), ["accounts.enc.json"])
            with open(os.path.join(td, "accounts.enc.json"), encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"encrypted": true}')

    def test_damaged_password_file_does_not_ask_for_the_password(self):
        prompts = []
        with tempfile.TemporaryDirectory() as td:
            with mock.patch("app.ui.controllers.accounts.messagebox.askyesno", lambda *a, **k: True), mock.patch(
                "app.ui.controllers.accounts.ask_string", lambda *a, **k: prompts.append(a) or "pw"
            ):
                app = self.boot_with_file(td, '{"encrypted": true}')
            app._on_close()
        self.assertEqual(prompts, [])


class SettingsSaveFailureTests(unittest.TestCase):
    """Finding 4 (reporting)."""

    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def test_failed_settings_save_is_reported_once_per_error(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                def log_count():
                    app.update()
                    return app.log_text.get("1.0", "end").count("Could not save settings")

                with mock.patch.object(app, "_save_accounts", side_effect=OSError(28, "No space left on device")):
                    app._on_setting_changed()
                    app._on_setting_changed()  # same error again: no log spam
                    self.assertEqual(log_count(), 1)
                    self.assertIn("Could not save settings", app.status_var.get())
                    self.assertIn("No space left on device", app.log_text.get("1.0", "end"))
                app._on_setting_changed()  # save works again
                with mock.patch.object(app, "_save_accounts", side_effect=OSError(28, "No space left on device")):
                    app._on_setting_changed()  # a new failure after a success is reported again
                self.assertEqual(log_count(), 2)
            finally:
                self._teardown_app(app, patches, orig_dir)


@unittest.skipUnless(sys.platform == "win32", "named mutex is Windows-only")
class SingleInstanceTests(unittest.TestCase):
    """Finding 6."""

    def test_second_acquire_for_the_same_data_dir_is_refused(self):
        from app.system import single_instance

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as other:
            first = single_instance.acquire(td)
            try:
                self.assertTrue(first.acquired)
                second = single_instance.acquire(os.path.join(td, ".", ""))  # same folder, other spelling
                self.assertFalse(second.acquired)
                second.release()
                elsewhere = single_instance.acquire(other)  # another data dir is a separate app instance
                self.assertTrue(elsewhere.acquired)
                elsewhere.release()
            finally:
                first.release()
            again = single_instance.acquire(td)  # released: can be taken again
            self.assertTrue(again.acquired)
            again.release()

    def test_main_exits_without_building_a_second_window(self):
        import app as app_pkg
        from app.core import error_log
        from app.system import single_instance

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            first = single_instance.acquire(td)
            shown = []
            try:
                with mock.patch("app.ui.main_window.RobloxLauncherApp", side_effect=AssertionError("built")), mock.patch.object(
                    single_instance, "focus_existing_window", lambda title: False
                ), mock.patch.object(single_instance, "_show_already_running", lambda text: shown.append(text)):
                    rc = app_pkg.main(["--data-dir", td])
            finally:
                first.release()
                error_log.uninstall()
                app_config.configure_data_dir(orig_dir)
            self.assertEqual(rc, 2)
            self.assertEqual(len(shown), 1)
            self.assertIn("already running", shown[0])

    def test_main_brings_the_existing_window_forward_without_a_dialog(self):
        import app as app_pkg
        from app.core import error_log
        from app.system import single_instance

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            first = single_instance.acquire(td)
            shown = []
            try:
                with mock.patch("app.ui.main_window.RobloxLauncherApp", side_effect=AssertionError("built")), mock.patch.object(
                    single_instance, "focus_existing_window", lambda title: True
                ), mock.patch.object(single_instance, "_show_already_running", lambda text: shown.append(text)):
                    rc = app_pkg.main(["--data-dir", td])
            finally:
                first.release()
                error_log.uninstall()
                app_config.configure_data_dir(orig_dir)
            self.assertEqual(rc, 2)
            self.assertEqual(shown, [])


if __name__ == "__main__":
    unittest.main()
