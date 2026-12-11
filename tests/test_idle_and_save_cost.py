"""Performance Phase 3: master-password saves reuse the derived key, and the macro loops stop
waking the app 10 times a second when nothing is running. Synthetic data only."""

import hashlib
import json
import os
import re
import statistics
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import app.config as app_config
from app.core.crypto import decrypt_data
from app.core.storage import AccountStorage
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here


def _accounts(n):
    return [{"username": f"Demo{i:03d}", "user_id": str(100000 + i), "cookie": f"FAKE-{i}-" + "x" * 40} for i in range(n)]


class _Pbkdf2Counter:
    def __enter__(self):
        self._p = mock.patch("app.core.crypto.hashlib.pbkdf2_hmac", wraps=hashlib.pbkdf2_hmac)
        self.mock = self._p.start()
        return self

    def __exit__(self, *exc):
        self._p.stop()

    @property
    def count(self):
        return self.mock.call_count


class MasterPasswordSaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "accounts.enc.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _raw(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_repeated_saves_derive_the_key_once_and_stay_readable(self):
        st = AccountStorage(self.path)
        with _Pbkdf2Counter() as c:
            for i in range(3):
                st.save(_accounts(3), {"delay": str(i)}, "pw")
        self.assertEqual(c.count, 1)
        expected = {"accounts": _accounts(3), "settings": {"delay": "2"}}
        self.assertEqual(AccountStorage(self.path).decrypt(AccountStorage(self.path).read_raw(), "pw"), expected)
        self.assertEqual(decrypt_data(self._raw(), "pw"), expected)  # same file format as before

    def test_unlock_then_save_does_not_derive_again(self):
        AccountStorage(self.path).save(_accounts(2), {}, "pw")
        st = AccountStorage(self.path)
        with _Pbkdf2Counter() as c:
            st.decrypt(st.read_raw(), "pw")
            st.save(_accounts(2), {"x": "1"}, "pw")
        self.assertEqual(c.count, 1)

    def test_each_save_has_a_new_nonce(self):
        st = AccountStorage(self.path)
        st.save(_accounts(2), {}, "pw")
        first = self._raw()
        st.save(_accounts(2), {}, "pw")
        second = self._raw()
        self.assertEqual(first["salt"], second["salt"])
        self.assertNotEqual(first["nonce"], second["nonce"])
        self.assertNotEqual(first["ciphertext"], second["ciphertext"])

    def test_changing_the_password_derives_a_new_key_and_salt(self):
        st = AccountStorage(self.path)
        st.save(_accounts(1), {}, "old")
        old_salt = self._raw()["salt"]
        with _Pbkdf2Counter() as c:
            st.save(_accounts(1), {}, "new")
        self.assertEqual(c.count, 1)
        self.assertNotEqual(self._raw()["salt"], old_salt)
        with self.assertRaises(ValueError):
            decrypt_data(self._raw(), "old")
        self.assertEqual(decrypt_data(self._raw(), "new")["accounts"], _accounts(1))

    def test_wrong_password_does_not_replace_the_remembered_key(self):
        st = AccountStorage(self.path)
        st.save(_accounts(1), {}, "pw")
        with self.assertRaises(ValueError):
            st.decrypt(st.read_raw(), "wrong")
        with _Pbkdf2Counter() as c:
            st.save(_accounts(1), {}, "pw")
        self.assertEqual(c.count, 0)

    def test_switching_back_to_windows_protection_still_works(self):
        st = AccountStorage(self.path)
        st.save(_accounts(1), {}, "pw")
        st.save(_accounts(1), {}, "")
        self.assertEqual(st.scheme(self._raw()), "dpapi")

    def test_master_password_save_is_fast(self):
        st = AccountStorage(self.path)
        accs = _accounts(200)
        st.save(accs, {}, "pw")
        times = []
        for _ in range(5):
            t = time.perf_counter()
            st.save(accs, {}, "pw")
            times.append(time.perf_counter() - t)
        # Before Phase 3 every save took ~110 ms (PBKDF2 with 200 000 iterations each time).
        self.assertLess(statistics.median(times), 0.03, times)


class MacroWakeupTests(unittest.TestCase):
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def setUp(self):
        self.orig_dir = app_config.DATA_DIR
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.patches = self._boot_app(self.tmp.name)
        self.app._cancel_macro_poll()
        self.app._cancel_macro_scheduler_tick()

    def tearDown(self):
        try:
            self._teardown_app(self.app, self.patches, self.orig_dir)
        finally:
            self.tmp.cleanup()

    def _next_delays(self, fn, target):
        """Run fn and return the delays it asked `after` for when scheduling `target`."""
        delays = []
        real_after = self.app.after

        def fake_after(ms, func=None, *args):
            if getattr(func, "__name__", "") == target:
                delays.append(ms)
            return real_after(60000, lambda: None)

        with mock.patch.object(self.app, "after", fake_after):
            fn()
        return delays

    def test_idle_poll_slows_down(self):
        self.assertEqual(self._next_delays(self.app._poll_macro_events, "_poll_macro_events"), [1000])

    def test_running_macro_polls_fast(self):
        with mock.patch.object(self.app.macro_engine, "running_macro_ids", return_value={"m1"}):
            self.assertEqual(self._next_delays(self.app._poll_macro_events, "_poll_macro_events"), [100])

    def test_recording_polls_fast(self):
        with mock.patch.object(type(self.app.input_recorder), "is_recording", new_callable=mock.PropertyMock, return_value=True):
            self.assertEqual(self._next_delays(self.app._poll_macro_events, "_poll_macro_events"), [100])

    def test_poll_stays_fast_right_after_events(self):
        events = [{"event": "warning", "hwnd": 1, "message": "synthetic"}]
        with mock.patch.object(self.app.macro_engine, "drain_events", return_value=events):
            self.assertEqual(self._next_delays(self.app._poll_macro_events, "_poll_macro_events"), [100])

    def test_starting_a_macro_switches_to_fast_polling(self):
        self._next_delays(self.app._poll_macro_events, "_poll_macro_events")  # idle: slow poll pending
        with mock.patch.object(self.app.macro_engine, "start_macro", return_value=(True, "Started")):
            delays = self._next_delays(lambda: self.app._start_macro(SimpleNamespace(id="m1"), accounts=[]), "_poll_macro_events")
        self.assertEqual(delays, [100])

    def test_starting_while_already_fast_does_not_rearm_the_poll(self):
        self.app._schedule_macro_poll()
        with mock.patch.object(self.app.macro_engine, "start_macro", return_value=(True, "Started")):
            delays = self._next_delays(lambda: self.app._start_macro(SimpleNamespace(id="m1"), accounts=[]), "_poll_macro_events")
        self.assertEqual(delays, [])

    def test_every_macro_start_goes_through_the_helper(self):
        import app.ui.controllers.macros as macros_mod

        with open(macros_mod.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(len(re.findall(r"macro_engine\.start_macro\(", src)), 1, "start macros via self._start_macro()")

    def test_scheduler_ticks_slowly_without_schedules(self):
        self.app.macros = []
        self.assertEqual(self._next_delays(self.app._tick_macro_scheduler, "_tick_macro_scheduler"), [5000])

    def test_scheduler_ticks_every_second_with_an_enabled_schedule(self):
        self.app.macros = [SimpleNamespace(id="m1", enabled=True, schedule=SimpleNamespace(enabled=True))]
        self.app._selected_macro_id = None
        with mock.patch.object(self.app.macro_scheduler, "due", return_value=[]):
            self.assertEqual(self._next_delays(self.app._tick_macro_scheduler, "_tick_macro_scheduler"), [1000])


if __name__ == "__main__":
    unittest.main()
