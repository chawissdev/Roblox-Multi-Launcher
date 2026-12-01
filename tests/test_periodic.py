"""Tests for the "Every 10 minutes" task helpers (Trim RAM / Anti-AFK)."""

import time
import unittest

from app.core.periodic import PERIODIC_INTERVAL_MS, periodic_enabled, periodic_result_message, periodic_status


class PeriodicHelpersTests(unittest.TestCase):
    def test_interval_is_ten_minutes(self):
        self.assertEqual(PERIODIC_INTERVAL_MS, 10 * 60 * 1000)

    def test_enabled_if_any_task_ticked(self):
        self.assertFalse(periodic_enabled(False, False))
        self.assertTrue(periodic_enabled(True, False))
        self.assertTrue(periodic_enabled(False, True))

    def test_status_off(self):
        self.assertEqual(periodic_status(False, False), "Off")

    def test_status_lists_tasks_and_next_time(self):
        next_ts = time.mktime((2026, 12, 1, 14, 32, 0, 0, 0, -1))
        self.assertEqual(periodic_status(True, True, next_ts), "Trim RAM + Anti-AFK · next at 14:32")
        self.assertEqual(periodic_status(True, False, next_ts), "Trim RAM · next at 14:32")
        self.assertEqual(periodic_status(False, True, next_ts), "Anti-AFK · next at 14:32")

    def test_status_without_next_time(self):
        self.assertEqual(periodic_status(False, True), "Anti-AFK")

    def test_result_message(self):
        self.assertEqual(periodic_result_message(3, 2), "Every 10 min: Anti-AFK on 2 window(s), trimmed RAM for 3 client(s).")
        self.assertEqual(periodic_result_message(None, 2), "Every 10 min: Anti-AFK on 2 window(s).")
        self.assertEqual(periodic_result_message(3, None), "Every 10 min: trimmed RAM for 3 client(s).")

    def test_result_message_nothing_running(self):
        self.assertEqual(periodic_result_message(0, 0), "Every 10 min: no Roblox clients found.")
        self.assertEqual(periodic_result_message(None, -1), "Every 10 min: Anti-AFK skipped (previous run still busy).")


if __name__ == "__main__":
    unittest.main()
