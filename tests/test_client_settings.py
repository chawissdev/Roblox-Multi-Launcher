"""Tests for ClientAppSettings.json (FFlags) writing and the graphics XML auto mode."""

import json
import os
import tempfile
import unittest

from app.core.fflags import ClientSettingsPatcher as P

from tests.test_core import SAMPLE_XML


class ApplyClientSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ver = self.tmp.name
        self.path = P.get_settings_path(self.ver)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_existing(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def _read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_potato_writes_only_allowlisted_flags(self):
        ok, _ = P.apply_settings(self.ver, potato=True)
        self.assertTrue(ok)
        self.assertEqual(self._read(), P.POTATO_FFLAGS)

    def test_potato_flags_are_all_on_roblox_allowlist(self):
        self.assertTrue(set(P.POTATO_FFLAGS) <= P.ALLOWLISTED_FFLAGS)

    def test_denied_fps_flag_is_never_written(self):
        self._write_existing({"DFIntTaskSchedulerTargetFps": 240})
        P.apply_settings(self.ver, potato=True)
        self.assertNotIn("DFIntTaskSchedulerTargetFps", self._read())

    def test_unrelated_existing_flags_are_preserved(self):
        self._write_existing({"FFlagHandleAltEnterFullscreenManually": False})
        P.apply_settings(self.ver, potato=True)
        self.assertIs(self._read()["FFlagHandleAltEnterFullscreenManually"], False)

    def test_turning_potato_off_removes_file_when_nothing_left(self):
        P.apply_settings(self.ver, potato=True)
        ok, _ = P.apply_settings(self.ver, potato=False)
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(self.path))

    def test_custom_json_merges_with_potato_and_drops_denied(self):
        custom = os.path.join(self.tmp.name, "custom.json")
        with open(custom, "w", encoding="utf-8") as f:
            json.dump({"FFlagDebugGraphicsPreferD3D11": True, "DFIntTaskSchedulerTargetFps": 999}, f)
        ok, _ = P.apply_settings(self.ver, potato=True, custom_json_path=custom)
        self.assertTrue(ok)
        data = self._read()
        self.assertTrue(data["FFlagDebugGraphicsPreferD3D11"])
        self.assertEqual(data["DFIntTextureQualityOverride"], 0)
        self.assertNotIn("DFIntTaskSchedulerTargetFps", data)

    def test_corrupt_existing_json_is_backed_up_not_lost(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"FFlagMine": true,}')  # trailing comma = invalid JSON
        ok, msg = P.apply_settings(self.ver, potato=True)
        self.assertTrue(ok)
        with open(self.path + ".invalid.bak", encoding="utf-8") as f:
            self.assertIn("FFlagMine", f.read())
        self.assertIn("backed up", msg)
        self.assertEqual(self._read(), P.POTATO_FFLAGS)

    def test_no_temp_file_left_behind(self):
        P.apply_settings(self.ver, potato=True)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["ClientAppSettings.json"])

    def test_missing_custom_json_fails(self):
        ok, msg = P.apply_settings(self.ver, custom_json_path=os.path.join(self.ver, "nope.json"))
        self.assertFalse(ok)
        self.assertIn("not found", msg)

    def test_missing_version_dir_fails(self):
        ok, _ = P.apply_settings(os.path.join(self.ver, "missing"), potato=True)
        self.assertFalse(ok)


class AutoGraphicsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.xml = os.path.join(self.tmp.name, "GlobalBasicSettings_13.xml")
        with open(self.xml, "w", encoding="utf-8") as f:
            f.write(SAMPLE_XML.replace(">10<", ">1<"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_graphics_sets_automatic_quality(self):
        ok, msg = P.apply_global_settings(auto_graphics=True, xml_path=self.xml)
        self.assertTrue(ok)
        self.assertEqual(P.read_global_settings_summary(self.xml)["SavedQualityLevel"], "0")
        self.assertIn("Auto", msg)

    def test_restore_volume_uses_backup_value(self):
        P.apply_global_settings(mute_volume=True, xml_path=self.xml)  # creates .bak with 0.8
        ok, msg = P.apply_global_settings(restore_volume=True, xml_path=self.xml)
        self.assertTrue(ok)
        self.assertEqual(P.read_global_settings_summary(self.xml)["MasterVolume"], "0.8")
        self.assertIn("Volume", msg)

    def test_restore_volume_without_backup_uses_default(self):
        P.apply_global_settings(mute_volume=True, xml_path=self.xml)
        os.remove(self.xml + ".bak")
        P.apply_global_settings(restore_volume=True, xml_path=self.xml)
        self.assertEqual(P.read_global_settings_summary(self.xml)["MasterVolume"], P.DEFAULT_VOLUME)

    def test_restore_volume_keeps_nonzero_volume(self):
        with open(self.xml, encoding="utf-8") as f:
            before = f.read()
        ok, msg = P.apply_global_settings(restore_volume=True, xml_path=self.xml)
        self.assertTrue(ok)
        self.assertIn("No GlobalBasicSettings changes", msg)
        with open(self.xml, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_restore_volume_respects_originally_silent_user(self):
        with open(self.xml, "w", encoding="utf-8") as f:
            f.write(SAMPLE_XML.replace("0.8", "0"))
        P.apply_global_settings(mute_volume=True, xml_path=self.xml)  # .bak keeps the user's own 0
        P.apply_global_settings(restore_volume=True, xml_path=self.xml)
        self.assertEqual(P.read_global_settings_summary(self.xml)["MasterVolume"], "0")

    def test_mute_wins_over_restore_volume(self):
        P.apply_global_settings(mute_volume=True, restore_volume=True, xml_path=self.xml)
        self.assertEqual(P.read_global_settings_summary(self.xml)["MasterVolume"], "0")

    def test_low_gfx_wins_over_auto_graphics(self):
        P.apply_global_settings(low_gfx=True, auto_graphics=True, xml_path=self.xml)
        self.assertEqual(P.read_global_settings_summary(self.xml)["SavedQualityLevel"], "1")


if __name__ == "__main__":
    unittest.main()
