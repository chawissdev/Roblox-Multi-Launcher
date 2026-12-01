"""Tests for one-click performance profiles."""

import unittest

from app.core.profiles import PROFILE_KEYS, PROFILE_ORDER, PROFILES, detect_profile, profile_settings


class ProfileDefinitionTests(unittest.TestCase):
    def test_order_and_labels(self):
        self.assertEqual(PROFILE_ORDER, ("eco", "balanced", "max"))
        for key in PROFILE_ORDER:
            self.assertTrue(PROFILES[key].label)
            self.assertTrue(PROFILES[key].hint)

    def test_every_profile_sets_every_managed_key(self):
        for key in PROFILE_ORDER:
            self.assertEqual(set(profile_settings(key)), set(PROFILE_KEYS), key)

    def test_eco_is_lightest(self):
        eco = profile_settings("eco")
        self.assertTrue(eco["low_gfx"])
        self.assertTrue(eco["potato_fflags"])
        self.assertTrue(eco["mute_volume"])
        self.assertTrue(eco["auto_trim_10m"])
        self.assertLess(int(eco["fps_value"]), int(profile_settings("balanced")["fps_value"]))

    def test_max_restores_quality(self):
        self.assertFalse(profile_settings("max")["low_gfx"])
        self.assertFalse(profile_settings("max")["potato_fflags"])
        self.assertTrue(PROFILES["max"].auto_graphics)
        self.assertFalse(PROFILES["eco"].auto_graphics)

    def test_profile_settings_returns_copy(self):
        s = profile_settings("eco")
        s["fps_value"] = "999"
        self.assertNotEqual(profile_settings("eco")["fps_value"], "999")

    def test_unknown_profile_raises(self):
        with self.assertRaises(KeyError):
            profile_settings("turbo")


class DetectProfileTests(unittest.TestCase):
    def test_detects_each_profile(self):
        for key in PROFILE_ORDER:
            self.assertEqual(detect_profile(profile_settings(key)), key)

    def test_extra_unrelated_keys_are_ignored(self):
        s = dict(profile_settings("balanced"), delay="5", hotkeys=False)
        self.assertEqual(detect_profile(s), "balanced")

    def test_fps_value_compared_numerically(self):
        s = profile_settings("eco")
        s["fps_value"] = " 30 "
        self.assertEqual(detect_profile(s), "eco")

    def test_manual_tweak_is_custom(self):
        s = profile_settings("eco")
        s["mute_volume"] = False
        self.assertIsNone(detect_profile(s))

    def test_missing_keys_is_custom(self):
        self.assertIsNone(detect_profile({}))

    def test_bad_fps_value_is_custom(self):
        s = profile_settings("eco")
        s["fps_value"] = "abc"
        self.assertIsNone(detect_profile(s))


if __name__ == "__main__":
    unittest.main()
