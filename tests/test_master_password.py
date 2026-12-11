"""Security Phase 3: master-password changes need the current password and a confirmation,
and the password-protected file uses format v2 (PBKDF2 600k, 32-byte master key) while old
files still open. Synthetic accounts and passwords only."""

import hashlib
import json
import os
import secrets
import tempfile
import unittest
from unittest import mock

from app.core import crypto
from app.core.storage import AccountStorage, DamagedFileError
from app.ui.controllers.accounts import AccountsMixin
from app.ui.controllers.tools import WindowToolsMixin

ACCOUNTS = [{"username": "Demo001", "user_id": "100001", "cookie": "FAKE-COOKIE-1"}]


def _write_v1_file(path, payload, password):
    """A file exactly as the app wrote it before format v2 (200k rounds, 64-byte PBKDF2, no 'v')."""
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000, dklen=64)
    blob = crypto.encrypt_with_key(payload, salt, key)
    assert "v" not in blob
    with open(path, "w", encoding="utf-8") as f:
        json.dump(blob, f)


class FileFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _raw(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def _put(self, raw):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(raw, f)

    def test_saves_write_format_v2(self):
        AccountStorage(self.path).save(ACCOUNTS, {}, "correct horse")
        raw = self._raw()
        self.assertEqual((raw["v"], raw["kdf"], raw["iter"]), (2, "pbkdf2-sha256", 600_000))
        st = AccountStorage(self.path)
        self.assertEqual(st.decrypt(st.read_raw(), "correct horse")["accounts"], ACCOUNTS)

    def test_v2_derives_one_32_byte_key(self):
        with mock.patch("app.core.crypto.hashlib.pbkdf2_hmac", wraps=hashlib.pbkdf2_hmac) as kdf:
            crypto.encrypt_data({"a": 1}, "pw-12345678")
        self.assertEqual(kdf.call_count, 1)
        args, kwargs = kdf.call_args
        self.assertEqual(args[3], 600_000)
        self.assertEqual(kwargs.get("dklen"), 32)

    def test_old_files_still_open_and_are_rewritten_as_v2(self):
        _write_v1_file(self.path, {"accounts": ACCOUNTS, "settings": {"x": "1"}}, "oldpw")
        st = AccountStorage(self.path)
        raw = st.read_raw()
        self.assertTrue(st.needs_upgrade(raw))
        self.assertEqual(st.decrypt(raw, "oldpw")["settings"], {"x": "1"})
        st.save(ACCOUNTS, {"x": "1"}, "oldpw")
        new_raw = self._raw()
        self.assertEqual(new_raw["v"], 2)
        self.assertFalse(st.needs_upgrade(new_raw))
        self.assertEqual(crypto.decrypt_data(new_raw, "oldpw")["accounts"], ACCOUNTS)

    def test_wrong_password_still_raises_value_error(self):
        AccountStorage(self.path).save(ACCOUNTS, {}, "right-password")
        with self.assertRaises(ValueError):
            AccountStorage(self.path).decrypt(self._raw(), "wrong-password")

    def test_tampered_header_is_rejected_without_hanging(self):
        AccountStorage(self.path).save(ACCOUNTS, {}, "pw-12345678")
        good = self._raw()
        for change in ({"iter": 10**12}, {"iter": "600000"}, {"iter": 10}, {"v": 3}, {"kdf": "md5"}):
            with self.subTest(change=change):
                self._put({**good, **change})
                with self.assertRaises(DamagedFileError):
                    AccountStorage(self.path).read_raw()
                with self.assertRaises(ValueError):
                    crypto.decrypt_data({**good, **change}, "pw-12345678")

    def test_a_different_round_count_in_range_fails_authentication(self):
        AccountStorage(self.path).save(ACCOUNTS, {}, "pw-12345678")
        raw = {**self._raw(), "iter": 600_001}
        with self.assertRaises(ValueError):
            crypto.decrypt_data(raw, "pw-12345678")


class _FakeApp(AccountsMixin, WindowToolsMixin):
    """Just enough of the app for the password flows; storage is real, in a temp dir."""

    def __init__(self, path, master_password=""):
        self.storage = AccountStorage(path)
        self.accounts = [dict(a) for a in ACCOUNTS]
        self.master_password = master_password
        self.logs = []
        self.loaded = None

    def _collect_settings(self):
        return {}

    def _bring_to_front(self):
        pass

    def _update_protection_label(self):
        pass

    def _refresh_table(self):
        pass

    def _set_status(self, msg, log=False):
        self.logs.append(msg)

    def _append_log(self, msg):
        self.logs.append(msg)

    def _load_data(self, data):
        self.loaded = data
        self.accounts = data.get("accounts", [])


def _run_flow(fn, answers):
    """Run a password flow with scripted dialog answers; returns (prompts, error titles)."""
    answers = list(answers)
    prompts = []

    def fake_ask(parent, title, prompt, show="", initialvalue=""):
        prompts.append(prompt)
        return answers.pop(0) if answers else None

    with mock.patch("app.ui.controllers.tools.ask_string", fake_ask), mock.patch(
        "app.ui.controllers.accounts.ask_string", fake_ask
    ), mock.patch("app.ui.controllers.tools.messagebox") as mb1, mock.patch("app.ui.controllers.accounts.messagebox") as mb2:
        fn()
    errors = [c.args[0] for c in mb1.showerror.call_args_list + mb2.showerror.call_args_list]
    return prompts, errors


class PasswordFlowTests(unittest.TestCase):
    OLD = "old-password-1"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")
        self.app = _FakeApp(self.path, self.OLD)
        self.app._save_accounts()

    def tearDown(self):
        self.tmp.cleanup()

    def _file_password_is(self, pw):
        crypto.decrypt_data(AccountStorage(self.path).read_raw(), pw)  # raises ValueError if not

    def test_wrong_current_password_changes_nothing(self):
        _, errors = _run_flow(self.app._change_password, ["not-the-password", "newpassword1", "newpassword1"])
        self.assertEqual(self.app.master_password, self.OLD)
        self._file_password_is(self.OLD)
        self.assertTrue(errors)

    def test_mismatched_confirmation_changes_nothing(self):
        _, errors = _run_flow(self.app._change_password, [self.OLD, "newpassword1", "newpassword2", None])
        self.assertEqual(self.app.master_password, self.OLD)
        self._file_password_is(self.OLD)
        self.assertTrue(any("Match" in e for e in errors), errors)

    def test_short_new_password_is_refused(self):
        _, errors = _run_flow(self.app._change_password, [self.OLD, "short", None])
        self.assertEqual(self.app.master_password, self.OLD)
        self.assertTrue(any("Short" in e for e in errors), errors)

    def test_change_with_current_password_and_confirmation(self):
        prompts, errors = _run_flow(self.app._change_password, [self.OLD, "newpassword1", "newpassword1"])
        self.assertEqual(errors, [])
        self.assertEqual(self.app.master_password, "newpassword1")
        self._file_password_is("newpassword1")
        with self.assertRaises(ValueError):
            self._file_password_is(self.OLD)
        self.assertIn("current", prompts[0].lower())

    def test_blank_switches_to_windows_protection(self):
        _run_flow(self.app._change_password, [self.OLD, ""])
        self.assertEqual(self.app.master_password, "")
        st = AccountStorage(self.path)
        self.assertEqual(st.scheme(st.read_raw()), "dpapi")

    def test_failed_save_keeps_the_old_password(self):
        with mock.patch.object(self.app.storage, "save", side_effect=OSError("disk full")):
            _, errors = _run_flow(self.app._change_password, [self.OLD, "newpassword1", "newpassword1"])
        self.assertEqual(self.app.master_password, self.OLD)
        self._file_password_is(self.OLD)
        self.assertTrue(errors)

    def test_no_current_password_needed_when_none_is_set(self):
        app = _FakeApp(self.path, "")
        app._save_accounts()
        prompts, _ = _run_flow(app._change_password, ["newpassword1", "newpassword1"])
        self.assertEqual(app.master_password, "newpassword1")
        self.assertNotIn("current", prompts[0].lower())


class FirstRunAndUnlockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_first_password_needs_confirmation_and_minimum_length(self):
        app = _FakeApp(self.path)
        _, errors = _run_flow(app._load_accounts, ["short", "goodpassword1", "typo-password", "goodpassword1", "goodpassword1"])
        self.assertEqual(app.master_password, "goodpassword1")
        self.assertEqual(len(errors), 2)  # too short, then mismatch
        self.assertEqual(AccountStorage(self.path).read_raw()["v"], 2)

    def test_first_run_blank_or_cancel_uses_windows_protection(self):
        app = _FakeApp(self.path)
        _run_flow(app._load_accounts, [None])
        self.assertEqual(app.master_password, "")
        st = AccountStorage(self.path)
        self.assertEqual(st.scheme(st.read_raw()), "dpapi")

    def test_unlocking_an_old_file_upgrades_it_to_v2(self):
        _write_v1_file(self.path, {"accounts": ACCOUNTS, "settings": {}}, "legacy-pw")
        app = _FakeApp(self.path)
        _run_flow(app._load_accounts, ["legacy-pw"])
        self.assertEqual(app.master_password, "legacy-pw")
        self.assertEqual(app.loaded["accounts"], ACCOUNTS)
        raw = AccountStorage(self.path).read_raw()
        self.assertEqual(raw["v"], 2)
        self.assertEqual(crypto.decrypt_data(raw, "legacy-pw")["accounts"], ACCOUNTS)


if __name__ == "__main__":
    unittest.main()
