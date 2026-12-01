"""Tests for ClientAppSettings.json (FFlags) writing and the graphics XML auto mode."""

import json
import os
import tempfile
import unittest
from unittest import mock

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

    def test_legacy_potato_and_denied_flags_are_cleaned_up(self):
        self._write_existing(dict(P.LEGACY_POTATO_FFLAGS, DFIntTaskSchedulerTargetFps=240))
        ok, _ = P.apply_settings(self.ver)
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(self.path))

    def test_unrelated_existing_flags_are_preserved(self):
        self._write_existing(dict(P.LEGACY_POTATO_FFLAGS, FFlagHandleAltEnterFullscreenManually=False))
        P.apply_settings(self.ver)
        self.assertEqual(self._read(), {"FFlagHandleAltEnterFullscreenManually": False})

    def test_custom_json_is_written_without_denied_flags(self):
        custom = os.path.join(self.tmp.name, "custom.json")
        with open(custom, "w", encoding="utf-8") as f:
            json.dump({"FFlagDebugGraphicsPreferD3D11": True, "DFIntTaskSchedulerTargetFps": 999}, f)
        ok, _ = P.apply_settings(self.ver, custom_json_path=custom)
        self.assertTrue(ok)
        self.assertEqual(self._read(), {"FFlagDebugGraphicsPreferD3D11": True})

    def test_corrupt_existing_json_is_backed_up_not_lost(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"FFlagMine": true,}')  # trailing comma = invalid JSON
        ok, msg = P.apply_settings(self.ver)
        self.assertTrue(ok)
        with open(self.path + ".invalid.bak", encoding="utf-8") as f:
            self.assertIn("FFlagMine", f.read())
        self.assertIn("backed up", msg)

    def test_no_temp_file_left_behind(self):
        self._write_existing({"FFlagHandleAltEnterFullscreenManually": False})
        P.apply_settings(self.ver)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["ClientAppSettings.json"])

    def test_nothing_to_do_without_file(self):
        ok, _ = P.apply_settings(self.ver)
        self.assertTrue(ok)
        self.assertFalse(os.path.exists(self.path))

    def test_missing_custom_json_fails(self):
        ok, msg = P.apply_settings(self.ver, custom_json_path=os.path.join(self.ver, "nope.json"))
        self.assertFalse(ok)
        self.assertIn("not found", msg)

    def test_missing_version_dir_fails(self):
        ok, _ = P.apply_settings(os.path.join(self.ver, "missing"))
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

    def test_low_gfx_sets_non_maximized_800x600_window(self):
        ok, _ = P.apply_global_settings(low_gfx=True, xml_path=self.xml)
        self.assertTrue(ok)
        summary = P.read_global_settings_summary(self.xml)
        self.assertEqual(summary["StartScreenSize"], "800x600")
        with open(self.xml, encoding="utf-8") as f:
            xml_txt = f.read()
        self.assertIn('<bool name="StartMaximized">false</bool>', xml_txt)
        self.assertIn('<bool name="Fullscreen">false</bool>', xml_txt)

    def test_apply_global_settings_skips_write_when_unchanged(self):
        ok1, _ = P.apply_global_settings(fps_enabled=True, fps_value=30, low_gfx=True, mute_volume=True, xml_path=self.xml)
        self.assertTrue(ok1)
        with mock.patch("app.core.fflags._atomic_write") as write_mock:
            ok2, msg2 = P.apply_global_settings(fps_enabled=True, fps_value=30, low_gfx=True, mute_volume=True, xml_path=self.xml)
        self.assertTrue(ok2)
        self.assertIn("already up to date", msg2)
        write_mock.assert_not_called()


class VersionDetectionTests(unittest.TestCase):
    def test_registry_version_outranks_newer_mtime_folder(self):
        with tempfile.TemporaryDirectory() as root:
            ver_root = os.path.join(root, "Roblox", "Versions")
            active_dir = os.path.join(ver_root, "version-active")
            newer_dir = os.path.join(ver_root, "version-newer")
            os.makedirs(active_dir)
            os.makedirs(newer_dir)
            active_exe = os.path.join(active_dir, "RobloxPlayerBeta.exe")
            newer_exe = os.path.join(newer_dir, "RobloxPlayerBeta.exe")
            open(active_exe, "wb").close()
            open(newer_exe, "wb").close()
            os.utime(active_exe, (1000, 1000))
            os.utime(newer_exe, (999999999, 999999999))

            class _FakeKey:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            fake_winreg = mock.Mock()
            fake_winreg.HKEY_CLASSES_ROOT = 0
            fake_winreg.OpenKey.return_value = _FakeKey()
            fake_winreg.QueryValueEx.return_value = (f'"{active_exe}" %1', 1)

            with (
                mock.patch("app.core.fflags.sys.platform", "win32"),
                mock.patch("app.core.fflags.winreg", fake_winreg, create=True),
                mock.patch.dict(os.environ, {"LOCALAPPDATA": root, "PROGRAMFILES": "", "PROGRAMFILES(X86)": ""}),
            ):
                dirs = P.find_roblox_version_dirs()

            self.assertEqual(dirs, [os.path.normpath(active_dir), os.path.normpath(newer_dir)])
            self.assertEqual(dirs[0], os.path.normpath(active_dir))


if __name__ == "__main__":
    unittest.main()
