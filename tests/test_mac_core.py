"""macOS core backends (Phase 2), verified with mocks only: no Mac, Keychain or Roblox is used.

Synthetic data only. Nothing here reads the real accounts file.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from app import config as app_config
from app.core import keychain
from app.core import storage as storage_mod
from app.core.roblox_api import RobloxAPI
from app.system.mac import paths as mac_paths
from app.system.mac import single_instance as mac_single


class _FakeSecurity:
    """Stands in for /usr/bin/security: a dict-backed Keychain that records every call."""

    def __init__(self, stored_hex=None):
        self.stored_hex = stored_hex
        self.calls = []

    def run(self, args, input=None, capture_output=None, text=None, timeout=None):
        self.calls.append((list(args), input))
        assert args[0] == keychain.SECURITY
        if args[1] == "find-generic-password":
            if self.stored_hex is None:
                return subprocess.CompletedProcess(args, 44, "", "not found")
            return subprocess.CompletedProcess(args, 0, self.stored_hex + "\n", "")
        if args[1] == "-i":
            parts = input.split()
            if parts[0] == "add-generic-password" and self.stored_hex is None:
                self.stored_hex = parts[parts.index("-w") + 1]
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(f"unexpected security call {args}")


class KeychainTests(unittest.TestCase):
    def test_seal_round_trip_and_tamper_detection(self):
        key = os.urandom(32)
        blob = keychain.seal(b"cookie data \xf0\x9f\x94\x92", key)
        self.assertTrue(blob.startswith(keychain.MAGIC))
        self.assertEqual(keychain.open_sealed(blob, key), b"cookie data \xf0\x9f\x94\x92")
        bad = bytearray(blob)
        bad[len(keychain.MAGIC) + 20] ^= 1
        with self.assertRaises(ValueError):
            keychain.open_sealed(bytes(bad), key)
        with self.assertRaises(ValueError):
            keychain.open_sealed(blob, os.urandom(32))
        with self.assertRaises(ValueError):
            keychain.open_sealed(b"short", key)

    def test_empty_payload(self):
        key = os.urandom(32)
        self.assertEqual(keychain.open_sealed(keychain.seal(b"", key), key), b"")

    def test_not_available_off_macos(self):
        with mock.patch.object(keychain.sys, "platform", "win32"):
            self.assertFalse(keychain.available())
            with self.assertRaises(ValueError):
                keychain.protect(b"x")

    def _patched(self, fake):
        return (
            mock.patch.object(keychain, "available", lambda: True),
            mock.patch.object(keychain.subprocess, "run", fake.run),
        )

    def test_first_protect_creates_key_without_putting_it_in_argv(self):
        fake = _FakeSecurity()
        p1, p2 = self._patched(fake)
        with p1, p2:
            blob = keychain.protect(b"secret")
            self.assertEqual(keychain.unprotect(blob), b"secret")
        self.assertIsNotNone(fake.stored_hex)
        self.assertEqual(len(bytes.fromhex(fake.stored_hex)), 32)
        for args, stdin in fake.calls:
            self.assertNotIn(fake.stored_hex, " ".join(args), "key must never be a command-line argument")
        adds = [stdin for args, stdin in fake.calls if args[1] == "-i"]
        self.assertEqual(len(adds), 1)
        self.assertIn(fake.stored_hex, adds[0])
        self.assertNotIn("-U", adds[0].split(), "an existing key must never be overwritten")

    def test_existing_key_is_reused(self):
        key = os.urandom(32)
        fake = _FakeSecurity(stored_hex=key.hex())
        p1, p2 = self._patched(fake)
        with p1, p2:
            blob = keychain.protect(b"abc")
        self.assertEqual(keychain.open_sealed(blob, key), b"abc")
        self.assertFalse([a for a, _ in fake.calls if a[1] == "-i"])

    def test_unprotect_without_key_fails_cleanly(self):
        fake = _FakeSecurity()
        p1, p2 = self._patched(fake)
        with p1, p2:
            with self.assertRaises(ValueError):
                keychain.unprotect(keychain.seal(b"x", os.urandom(32)))
        self.assertIsNone(fake.stored_hex, "reading must not create a key")

    def test_keychain_refusal_and_malformed_entry(self):
        def refuse(args, **kw):
            return subprocess.CompletedProcess(args, 51, "", "denied")

        with mock.patch.object(keychain, "available", lambda: True), mock.patch.object(keychain.subprocess, "run", refuse):
            with self.assertRaises(ValueError):
                keychain.protect(b"x")
        fake = _FakeSecurity(stored_hex="zz-not-hex")
        p1, p2 = self._patched(fake)
        with p1, p2:
            with self.assertRaises(ValueError):
                keychain.protect(b"x")

    def test_timeout_becomes_value_error(self):
        def slow(args, **kw):
            raise subprocess.TimeoutExpired(args, 60)

        with mock.patch.object(keychain, "available", lambda: True), mock.patch.object(keychain.subprocess, "run", slow):
            with self.assertRaises(ValueError):
                keychain.protect(b"x")


class _FakeProtect(types.SimpleNamespace):
    pass


class StorageKeychainSchemeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.path = os.path.join(self.td.name, "accounts.enc.json")
        key = os.urandom(32)
        self.fake = _FakeProtect(
            SCHEME="keychain",
            available=lambda: True,
            protect=lambda data: keychain.seal(data, key),
            unprotect=lambda blob: keychain.open_sealed(blob, key),
        )

    def test_save_and_read_keychain_file(self):
        with mock.patch.object(storage_mod, "user_protect", self.fake):
            st = storage_mod.AccountStorage(self.path)
            st.save([{"username": "synthetic_user", "cookie": "SYNTHETIC", "_pids": [1]}], {"delay": "5"}, "")
            raw = st.read_raw()
            self.assertEqual(raw["scheme"], "keychain")
            self.assertEqual(st.scheme(raw), "keychain")
            data = st.decrypt_windows(raw)
        self.assertEqual(data["accounts"], [{"username": "synthetic_user", "cookie": "SYNTHETIC"}])
        with open(self.path, encoding="utf-8") as f:
            self.assertNotIn("SYNTHETIC", f.read())

    def test_file_from_other_os_is_unreadable_not_damaged(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"encrypted": True, "scheme": "dpapi", "blob": base64.b64encode(b"x" * 40).decode()}, f)
        with mock.patch.object(storage_mod, "user_protect", self.fake):
            st = storage_mod.AccountStorage(self.path)
            raw = st.read_raw()  # valid structure: not a DamagedFileError
            with self.assertRaises(ValueError):
                st.decrypt_windows(raw)

    def test_keychain_file_missing_blob_is_damaged(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"encrypted": True, "scheme": "keychain"}, f)
        with self.assertRaises(storage_mod.DamagedFileError):
            storage_mod.AccountStorage(self.path).read_raw()

    def test_master_password_format_unchanged(self):
        with mock.patch.object(storage_mod, "user_protect", self.fake):
            st = storage_mod.AccountStorage(self.path)
            st.save([{"username": "u"}], {}, "correct horse battery")
            raw = st.read_raw()
        self.assertEqual(st.scheme(raw), "password")
        self.assertEqual(raw["v"], 2)
        self.assertNotIn("scheme", raw)


class DataDirTests(unittest.TestCase):
    def test_default_data_dir(self):
        self.assertEqual(app_config.default_data_dir("win32"), app_config.BASE_DIR)
        mac = app_config.default_data_dir("darwin")
        self.assertTrue(mac.endswith(os.path.join("Library", "Application Support", "Roblox Multi-Launcher")))
        self.assertTrue(mac.startswith(os.path.expanduser("~")))

    def test_overrides_still_win_on_mac(self):
        with mock.patch.object(app_config.sys, "platform", "darwin"):
            self.assertEqual(
                app_config.resolve_data_dir(argv=[], env={}), app_config.default_data_dir("darwin")
            )
            got = app_config.resolve_data_dir(argv=["--data-dir", "~/rml"], env={})
        self.assertEqual(got, os.path.abspath(os.path.expanduser("~/rml")))


class MacSingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def _fake_fcntl(self, held: set):
        def flock(fd, op):
            if op & 8:  # LOCK_UN
                held.discard(fd)
                return
            if held:
                raise BlockingIOError(35, "Resource temporarily unavailable")
            held.add(fd)

        return types.SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=flock)

    def test_second_copy_is_refused_and_lock_is_released(self):
        held = set()
        with mock.patch.dict(sys.modules, {"fcntl": self._fake_fcntl(held)}):
            first = mac_single.acquire(self.td.name)
            self.assertTrue(first.acquired)
            second = mac_single.acquire(os.path.join(self.td.name, ".", ""))
            self.assertFalse(second.acquired)
            second.release()
            first.release()
            self.assertFalse(held)
            again = mac_single.acquire(self.td.name)
            self.assertTrue(again.acquired)
            again.release()
        self.assertTrue(os.path.isfile(mac_single.lock_path(self.td.name)))

    def test_no_fcntl_or_unwritable_dir_never_blocks_startup(self):
        with mock.patch.dict(sys.modules, {"fcntl": None}):
            self.assertTrue(mac_single.acquire(self.td.name).acquired)
        with mock.patch.dict(sys.modules, {"fcntl": self._fake_fcntl(set())}):
            self.assertTrue(mac_single.acquire(os.path.join(self.td.name, "missing", "dir")).acquired)
        self.assertFalse(mac_single.focus_existing_window("x"))


class MacPathsTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.home = self.td.name

    def _touch(self, *parts):
        path = os.path.join(self.home, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def test_find_browser_prefers_chrome_then_edge_then_brave(self):
        self.assertEqual(mac_paths.find_browser(self.home), (None, None))
        brave = self._touch("Applications", "Brave Browser.app", "Contents", "MacOS", "Brave Browser")
        self.assertEqual(mac_paths.find_browser(self.home), ("Brave", brave))
        edge = self._touch("Applications", "Microsoft Edge.app", "Contents", "MacOS", "Microsoft Edge")
        self.assertEqual(mac_paths.find_browser(self.home), ("Microsoft Edge", edge))
        chrome = self._touch("Applications", "Google Chrome.app", "Contents", "MacOS", "Google Chrome")
        self.assertEqual(mac_paths.find_browser(self.home), ("Google Chrome", chrome))

    def test_roblox_dirs_and_settings_paths(self):
        self.assertEqual(mac_paths.roblox_client_dirs(self.home), [])
        self._touch("Applications", "Roblox.app", "Contents", "MacOS", "RobloxPlayer")
        dirs = mac_paths.roblox_client_dirs(self.home)
        self.assertEqual(dirs, [os.path.join(self.home, "Applications", "Roblox.app", "Contents", "MacOS")])
        default = mac_paths.global_basic_settings_path(self.home)
        self.assertEqual(default, os.path.join(self.home, "Library", "Roblox", "GlobalBasicSettings_13.xml"))
        alt = self._touch("Library", "Application Support", "Roblox", "GlobalBasicSettings_13.xml")
        self.assertEqual(mac_paths.global_basic_settings_path(self.home), alt)
        self.assertEqual(mac_paths.roblox_logs_dir(self.home), os.path.join(self.home, "Library", "Logs", "Roblox"))

    def test_core_modules_use_mac_paths_on_darwin(self):
        from app.core.cdp_login import BrowserLoginHelper
        from app.core.fflags import ClientSettingsPatcher

        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(
            mac_paths, "find_browser", lambda: ("Google Chrome", "/x/Google Chrome")
        ), mock.patch.object(mac_paths, "roblox_client_dirs", lambda: ["/A/Roblox.app/Contents/MacOS"]), mock.patch.object(
            mac_paths, "global_basic_settings_path", lambda: "/H/Library/Roblox/GlobalBasicSettings_13.xml"
        ):
            self.assertEqual(BrowserLoginHelper.find_browser(), ("Google Chrome", "/x/Google Chrome"))
            self.assertEqual(ClientSettingsPatcher.find_roblox_version_dirs(), ["/A/Roblox.app/Contents/MacOS"])
            self.assertEqual(
                ClientSettingsPatcher.get_settings_path("/A/Roblox.app/Contents/MacOS"),
                os.path.join("/A/Roblox.app/Contents/MacOS", "ClientSettings", "ClientAppSettings.json"),
            )
            self.assertEqual(
                ClientSettingsPatcher.get_global_settings_path(), "/H/Library/Roblox/GlobalBasicSettings_13.xml"
            )


class MacLaunchTests(unittest.TestCase):
    URI = "roblox-player:1+launchmode:play+gameinfo:SYNTHETIC-TICKET-123+launchtime:1"

    def test_open_is_called_by_full_path(self):
        calls = []

        def run(args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, b"", b"")

        with mock.patch("subprocess.run", run):
            RobloxAPI._open_uri_mac(self.URI)
        self.assertEqual(calls, [["/usr/bin/open", self.URI]])

    def test_errors_never_contain_the_ticket(self):
        def timeout(args, **kw):
            raise subprocess.TimeoutExpired(args, 30)

        def failed(args, **kw):
            return subprocess.CompletedProcess(args, 1, b"", b"LSOpenURLsWithRole() failed for " + self.URI.encode())

        def missing(args, **kw):
            raise FileNotFoundError(2, "No such file or directory", args[0])

        for fn in (timeout, failed, missing):
            with mock.patch("subprocess.run", fn):
                with self.assertRaises(OSError) as ctx:
                    RobloxAPI._open_uri_mac(self.URI)
            text = str(ctx.exception) + repr(ctx.exception.__cause__) + repr(ctx.exception.__context__)
            self.assertNotIn("SYNTHETIC-TICKET", text, fn.__name__)
            self.assertIsNone(ctx.exception.__cause__)

    def test_launch_account_uses_open_on_darwin(self):
        opened = []
        with mock.patch.object(RobloxAPI, "build_launch_uri", lambda *a, **k: (self.URI, {"d": 1}, "777")), mock.patch.object(
            RobloxAPI, "_open_uri_mac", staticmethod(opened.append)
        ), mock.patch.object(sys, "platform", "darwin"):
            details, tracker = RobloxAPI.launch_account("SYNTHETIC-COOKIE", target="1")
        self.assertEqual((details, tracker), ({"d": 1}, "777"))
        self.assertEqual(opened, [self.URI])


if __name__ == "__main__":
    unittest.main()
