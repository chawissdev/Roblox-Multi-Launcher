"""Stability Phase 1: unexpected errors are written to error.log (secrets masked) instead of vanishing."""

import logging
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

import app.config as app_config
from app.core import error_log
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here

FAKE_COOKIE = "_|WARNING:-DO-NOT-SHARE-THIS.--Sharing-this-will-allow-someone-to-log-in-as-you.|_ABCDEF0123456789"


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _raise(exc):
    try:
        raise exc
    except type(exc):
        return sys.exc_info()


class MaskSecretsTests(unittest.TestCase):
    def test_masks_cookie_values_in_common_shapes(self):
        samples = [
            f"bad cookie {FAKE_COOKIE} here",
            f"Cookie: .ROBLOSECURITY={FAKE_COOKIE[30:]}; path=/",
            "{'cookie': 'secret-value-1', 'username': 'Alice'}",
            '{"cookie": "secret-value-2", "password": "hunter2"}',
        ]
        out = "\n".join(error_log.mask_secrets(s) for s in samples)
        for secret in ("DO-NOT-SHARE", "ABCDEF0123456789", "secret-value-1", "secret-value-2", "hunter2"):
            self.assertNotIn(secret, out)
        self.assertIn("Alice", out)  # non-secret fields stay readable
        self.assertIn("bad cookie", out)

    def test_plain_text_is_unchanged(self):
        text = "ValueError: could not parse place id 'abc' (cookie missing)"
        self.assertEqual(error_log.mask_secrets(text), text)


class ErrorLogFileTests(unittest.TestCase):
    def test_log_exception_writes_masked_traceback_without_holding_the_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "error.log")
            error_log.log_exception(path, "unit", *_raise(RuntimeError(f"boom {FAKE_COOKIE}")))
            text = _read(path)
            self.assertIn("[unit]", text)
            self.assertIn("Traceback", text)
            self.assertIn("RuntimeError: boom", text)
            self.assertNotIn("DO-NOT-SHARE", text)
            os.remove(path)  # no handle left open (Windows refuses to delete open files)

    def test_rotation_keeps_size_bounded_and_names_match_gitignore(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "error.log")
            for i in range(40):
                error_log.append(path, f"entry {i} " + "x" * 200, max_bytes=1000, backups=2)
            names = sorted(os.listdir(td))
            self.assertEqual(names, ["error.1.log", "error.2.log", "error.log"])  # all match *.log
            for name in names:
                self.assertLessEqual(os.path.getsize(os.path.join(td, name)), 1000)
            self.assertIn("entry 39", _read(path))

    def test_unwritable_path_never_raises(self):
        with tempfile.TemporaryDirectory() as td:
            blocker = os.path.join(td, "file")
            open(blocker, "w").close()
            error_log.append(os.path.join(blocker, "error.log"), "x")  # parent is a file


class NativeCrashLogTests(unittest.TestCase):
    def test_crash_log_keeps_a_native_crash_stack(self):
        import subprocess

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "crash.log")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = (
            "import faulthandler, sys\n"
            "from app.core import error_log\n"
            "assert error_log.enable_native_crash_log(sys.argv[1])\n"
            "faulthandler._sigsegv()\n"  # what a bad ctypes call does
        )
        proc = subprocess.run([sys.executable, "-c", code, path], cwd=root, capture_output=True, timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("--- launcher started", text)
        self.assertIn("Fatal Python error", text)

    def test_crash_log_path_is_next_to_error_log_and_big_files_restart(self):
        import faulthandler

        self.assertEqual(os.path.dirname(error_log.crash_log_path()), os.path.dirname(app_config.ERROR_LOG))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "crash.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("x" * (error_log.MAX_BYTES + 10))
        was_enabled = faulthandler.is_enabled()
        try:
            self.assertTrue(error_log.enable_native_crash_log(path))
            self.assertLess(os.path.getsize(path), 200)
        finally:
            faulthandler.disable()
            if was_enabled:
                faulthandler.enable()
            error_log._state.pop("crash_file").close()

    def test_only_macos_turns_it_on(self):
        import inspect

        import app

        src = inspect.getsource(app.main)
        self.assertIn('if sys.platform == "darwin":', src)
        self.assertIn("error_log.enable_native_crash_log()", src)


class ErrorLogHookTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.orig_dir = app_config.DATA_DIR
        app_config.configure_data_dir(self.td.name)
        self.notified = []
        error_log.install(notify=self.notified.append)

    def tearDown(self):
        error_log.uninstall()
        app_config.configure_data_dir(self.orig_dir)
        self.td.cleanup()

    def test_error_log_path_follows_data_dir(self):
        self.assertEqual(app_config.ERROR_LOG, os.path.join(self.td.name, "error.log"))

    def test_existing_module_loggers_reach_the_file(self):
        try:
            raise OSError("RegisterHotKey failed")
        except OSError:
            logging.getLogger("app.system.hotkeys").exception("Unhandled exception in hotkey id=%s callback", 3)
        logging.getLogger("app.system.hotkeys").info("routine message")  # below WARNING: not written
        text = _read(app_config.ERROR_LOG)
        self.assertIn("hotkey id=3", text)
        self.assertIn("OSError: RegisterHotKey failed", text)
        self.assertNotIn("routine message", text)

    def test_worker_thread_exception_is_logged_and_notified(self):
        def worker():
            raise KeyError("username")

        with mock.patch.object(error_log, "_prev_thread_hook", lambda _args: None):
            t = threading.Thread(target=worker, name="LaunchWorker")
            t.start()
            t.join(5)
        text = _read(app_config.ERROR_LOG)
        self.assertIn("[thread LaunchWorker]", text)
        self.assertIn("KeyError: 'username'", text)
        self.assertEqual(self.notified, ["KeyError: 'username'"])

    def test_uninstall_restores_previous_hooks(self):
        error_log.uninstall()
        self.assertIs(sys.excepthook, sys.__excepthook__)
        self.assertIs(threading.excepthook, threading.__excepthook__)
        self.assertFalse(any(isinstance(h, error_log.ErrorFileHandler) for h in logging.getLogger().handlers))
        error_log.install()  # tearDown uninstalls again; must be safe to repeat


class AppErrorReportingTests(unittest.TestCase):
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def test_tk_callback_exception_goes_to_log_status_and_activity_log(self):
        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            app, patches = self._boot_app(td)
            try:
                def bad_callback():
                    raise ValueError(f"bad cookie {FAKE_COOKIE}")

                app.after(0, bad_callback)
                for _ in range(5):
                    app.update()
                text = _read(os.path.join(td, "error.log"))
                self.assertIn("[Tk callback]", text)
                self.assertIn("in bad_callback", text)
                self.assertNotIn("DO-NOT-SHARE", text)
                self.assertIn("error.log", app.status_var.get())
                log_text = app.log_text.get("1.0", "end")
                self.assertIn("ValueError: bad cookie", log_text)
                self.assertIn(os.path.join(td, "error.log"), log_text)
                self.assertNotIn("DO-NOT-SHARE", log_text)
            finally:
                self._teardown_app(app, patches, orig_dir)


class StartupFailureTests(unittest.TestCase):
    def tearDown(self):
        error_log.uninstall()

    def test_startup_crash_is_logged_and_shown(self):
        import app as app_pkg

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            shown = []
            try:
                with mock.patch(
                    "app.ui.main_window.RobloxLauncherApp", side_effect=RuntimeError(f"init failed {FAKE_COOKIE}")
                ), mock.patch.object(error_log, "_show_startup_dialog", lambda title, text: shown.append((title, text))):
                    rc = app_pkg.main(["--data-dir", td])
            finally:
                error_log.uninstall()
                app_config.configure_data_dir(orig_dir)
            self.assertEqual(rc, 1)
            log_path = os.path.join(td, "error.log")
            text = _read(log_path)
            self.assertIn("[startup]", text)
            self.assertIn("RuntimeError: init failed", text)
            self.assertNotIn("DO-NOT-SHARE", text)
            self.assertEqual(len(shown), 1)
            title, body = shown[0]
            self.assertIn("could not start", title)
            self.assertIn(log_path, body)
            self.assertNotIn("DO-NOT-SHARE", body)

    def test_user_cancel_exit_is_not_reported_as_a_crash(self):
        import app as app_pkg

        orig_dir = app_config.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            shown = []
            try:
                with mock.patch(
                    "app.ui.main_window.RobloxLauncherApp", side_effect=SystemExit(0)
                ), mock.patch.object(error_log, "_show_startup_dialog", lambda *a: shown.append(a)):
                    with self.assertRaises(SystemExit):
                        app_pkg.main(["--data-dir", td])
            finally:
                error_log.uninstall()
                app_config.configure_data_dir(orig_dir)
            self.assertEqual(shown, [])
            self.assertFalse(os.path.exists(os.path.join(td, "error.log")))


if __name__ == "__main__":
    unittest.main()
