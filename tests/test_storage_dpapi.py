"""Tests for Windows-account (DPAPI) protection of accounts.enc.json."""

import json
import os
import sys
import tempfile
import unittest

from app.core import dpapi
from app.core.storage import AccountStorage

ACCOUNTS = [{"username": "demo", "cookie": "FAKE-COOKIE-123"}]
SETTINGS = {"delay": "2"}


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
class DpapiTests(unittest.TestCase):
    def test_roundtrip(self):
        blob = dpapi.protect(b"secret bytes")
        self.assertNotIn(b"secret bytes", blob)
        self.assertEqual(dpapi.unprotect(blob), b"secret bytes")

    def test_tampered_blob_fails(self):
        blob = bytearray(dpapi.protect(b"secret"))
        blob[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            dpapi.unprotect(bytes(blob))


class StorageSchemeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")
        self.storage = AccountStorage(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _raw_text(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
    def test_no_password_saves_with_windows_account(self):
        self.storage.save(ACCOUNTS, SETTINGS, password="")
        raw = self.storage.read_raw()
        self.assertEqual(AccountStorage.scheme(raw), "dpapi")
        self.assertNotIn("FAKE-COOKIE-123", self._raw_text())
        data = self.storage.decrypt_windows(raw)
        self.assertEqual(data, {"accounts": ACCOUNTS, "settings": SETTINGS})

    def test_password_scheme_unchanged(self):
        self.storage.save(ACCOUNTS, SETTINGS, password="pw")
        raw = self.storage.read_raw()
        self.assertEqual(AccountStorage.scheme(raw), "password")
        self.assertNotIn("FAKE-COOKIE-123", self._raw_text())
        self.assertEqual(self.storage.decrypt(raw, "pw")["accounts"], ACCOUNTS)

    def test_legacy_plain_file_detected(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"encrypted": False, "accounts": ACCOUNTS, "settings": SETTINGS}, f)
        self.assertEqual(AccountStorage.scheme(self.storage.read_raw()), "plain")

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
    def test_unreadable_windows_blob_raises_value_error(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"encrypted": True, "scheme": "dpapi", "blob": "bm90LWEtcmVhbC1ibG9i"}, f)
        with self.assertRaises(ValueError):
            self.storage.decrypt_windows(self.storage.read_raw())

    @unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows-only")
    def test_write_is_atomic(self):
        self.storage.save(ACCOUNTS, SETTINGS, password="")
        self.assertEqual(os.listdir(self.tmp.name), ["accounts.enc.json"])


if __name__ == "__main__":
    unittest.main()
