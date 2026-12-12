"""Platform seam: every app module imports on macOS, and Windows keeps its exact backends."""

import json
import os
import subprocess
import sys
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Runs in a fresh interpreter so the patched sys.platform and the removed Win32 bits cannot leak
# into the rest of the test run. Stdlib modules that branch on sys.platform at import time
# (subprocess, urllib, ...) are imported first: on a Mac they would already be the macOS versions.
_IMPORT_ALL_AS = textwrap.dedent(
    """
    import sys, ctypes, importlib, pkgutil, json
    import subprocess, urllib.request, http.client, ssl, socket, tkinter, tkinter.ttk  # noqa: F401
    import threading, asyncio, webbrowser, shutil, tempfile, uuid, hashlib  # noqa: F401
    sys.platform = {platform!r}
    for name in ("windll", "WinDLL", "WINFUNCTYPE", "oledll", "OleDLL", "WinError", "FormatError",
                 "GetLastError", "get_last_error", "set_last_error"):
        if hasattr(ctypes, name):
            delattr(ctypes, name)
    for name in ("winreg", "msvcrt", "_winapi", "winsound"):
        sys.modules[name] = None
    import app
    import app.platform as seam
    failures = []
    for info in pkgutil.walk_packages(app.__path__, "app."):
        try:
            importlib.import_module(info.name)
        except Exception as e:
            failures.append([info.name, repr(e)])
    sources = {{}}
    for name in sorted(seam._BACKENDS):
        try:
            value = getattr(seam, name)
            sources[name] = getattr(value, "__module__", None) or getattr(value, "__name__", "")
        except Exception as e:
            failures.append(["app.platform." + name, repr(e)])
    print(json.dumps({{"failures": failures, "sources": sources}}))
    """
)


def run_as(platform: str) -> dict:
    """Import every app module (and every seam name) with sys.platform set to `platform`."""
    env = dict(os.environ, PYTHONPATH=ROOT, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_ALL_AS.format(platform=platform)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"import script failed:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


class PlatformImportTests(unittest.TestCase):
    def test_every_module_imports_as_darwin_without_win32(self):
        self.assertEqual(run_as("darwin")["failures"], [])

    def test_every_module_imports_as_linux_without_win32(self):
        self.assertEqual(run_as("linux")["failures"], [])


class WindowsSeamIdentityTests(unittest.TestCase):
    """On Windows the seam must hand out the very same objects the app used before the port."""

    @unittest.skipUnless(sys.platform == "win32", "Windows backend identity")
    def test_seam_returns_original_windows_backends(self):
        import app.platform as seam
        from app.core import dpapi
        from app.system import folder_acl, monitor
        from app.system.bg_input import ForegroundInput
        from app.system.hotkeys import GlobalHotkeyManager
        from app.system.input_recorder import DEFAULT_IGNORED_HOTKEYS, InputRecorder, pick_point_once
        from app.system.win_utils import WindowsUtils

        self.assertIs(seam.WindowsUtils, WindowsUtils)
        self.assertIs(seam.GlobalHotkeyManager, GlobalHotkeyManager)
        self.assertIs(seam.SystemMonitor, monitor.SystemMonitor)
        self.assertIs(seam.InputRecorder, InputRecorder)
        self.assertIs(seam.pick_point_once, pick_point_once)
        self.assertIs(seam.DEFAULT_IGNORED_HOTKEYS, DEFAULT_IGNORED_HOTKEYS)
        self.assertIs(seam.ForegroundInput, ForegroundInput)
        self.assertIs(seam.folder_acl, folder_acl)
        self.assertIs(seam.user_protect, dpapi)

    @unittest.skipUnless(sys.platform == "win32", "Windows backend identity")
    def test_consumers_see_windows_backends(self):
        from app.core import dpapi, storage
        from app.services import macro_engine
        from app.system.bg_input import ForegroundInput
        from app.system.win_utils import WindowsUtils
        from app.ui import main_window
        from app.ui.controllers import tools

        self.assertIs(main_window.WindowsUtils, WindowsUtils)
        self.assertIs(macro_engine.ForegroundInput, ForegroundInput)
        self.assertIs(storage.user_protect, dpapi)
        self.assertEqual(storage.user_scheme(), "dpapi")
        self.assertEqual(tools.folder_acl.__name__, "app.system.folder_acl")

    def test_unknown_name_raises_attribute_error(self):
        import app.platform as seam

        with self.assertRaises(AttributeError):
            seam.NoSuchBackend  # noqa: B018


if __name__ == "__main__":
    unittest.main()
