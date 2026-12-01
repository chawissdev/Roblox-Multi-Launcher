"""Baseline tests for pure core helpers (no Roblox, no network, no GUI)."""

import json
import os
import tempfile
import unittest

from app.core.crypto import decrypt_data, encrypt_data
from app.core.fflags import ClientSettingsPatcher as P
from app.core.roblox_api import RobloxAPI
from app.core.storage import AccountStorage
from app.system.win_utils import WindowsUtils

SAMPLE_XML = """<roblox>
\t<Item class="UserGameSettings">
\t\t<Properties>
\t\t\t<int name="FramerateCap">240</int>
\t\t\t<int name="GraphicsQualityLevel">21</int>
\t\t\t<float name="MasterVolume">0.8</float>
\t\t\t<token name="SavedQualityLevel">10</token>
\t\t\t<bool name="ReducedMotion">false</bool>
\t\t</Properties>
\t</Item>
</roblox>
"""


class ParseTargetTests(unittest.TestCase):
    def test_numeric_place_id(self):
        self.assertEqual(RobloxAPI.parse_target("  123456 "), {"type": "place", "place_id": "123456"})

    def test_game_url(self):
        r = RobloxAPI.parse_target("https://www.roblox.com/games/920587237/Adopt-Me")
        self.assertEqual(r, {"type": "place", "place_id": "920587237"})

    def test_private_server_url(self):
        r = RobloxAPI.parse_target("https://www.roblox.com/games/1/x?privateServerLinkCode=ABC")
        self.assertEqual(r["type"], "private")
        self.assertEqual(r["link_code"], "ABC")

    def test_share_link(self):
        r = RobloxAPI.parse_target("https://www.roblox.com/share?code=XYZ&type=Server")
        self.assertEqual(r, {"type": "share", "share_code": "XYZ"})

    def test_empty_and_unsupported_raise(self):
        with self.assertRaises(ValueError):
            RobloxAPI.parse_target("   ")
        with self.assertRaises(ValueError):
            RobloxAPI.parse_target("not a link")


class DisconnectDetectionTests(unittest.TestCase):
    detect = staticmethod(WindowsUtils.detect_disconnect_in_log_text)

    def test_empty_log(self):
        self.assertEqual(self.detect(""), (False, ""))

    def test_disconnect_after_join(self):
        log = "! Joining game 123\n...\nSending disconnect with reason: Kicked by server\n"
        disc, reason = self.detect(log)
        self.assertTrue(disc)
        self.assertIn("Kicked", reason)

    def test_rejoin_after_disconnect_is_healthy(self):
        log = "Connection lost\n! Joining game 456\n"
        self.assertEqual(self.detect(log), (False, ""))


class CryptoAndStorageTests(unittest.TestCase):
    def test_roundtrip(self):
        data = {"accounts": [{"username": "demo", "cookie": "FAKE"}], "settings": {"delay": "2"}}
        blob = encrypt_data(data, "pw")
        self.assertTrue(blob["encrypted"])
        self.assertEqual(decrypt_data(blob, "pw"), data)

    def test_wrong_password_rejected(self):
        blob = encrypt_data({"a": 1}, "right")
        with self.assertRaises(ValueError):
            decrypt_data(blob, "wrong")

    def test_storage_strips_runtime_fields(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "accounts.enc.json")
            AccountStorage(path).save([{"username": "demo", "_pids": [1]}], {"x": 1}, password="")
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["accounts"], [{"username": "demo"}])
            self.assertFalse(saved["encrypted"])


class GlobalSettingsXmlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.xml = os.path.join(self.tmp.name, "GlobalBasicSettings_13.xml")
        with open(self.xml, "w", encoding="utf-8") as f:
            f.write(SAMPLE_XML)

    def tearDown(self):
        self.tmp.cleanup()

    def test_summary(self):
        s = P.read_global_settings_summary(self.xml)
        self.assertEqual(s["FramerateCap"], "240")
        self.assertEqual(s["SavedQualityLevel"], "10")

    def test_apply_fps_low_gfx_mute_and_backup(self):
        ok, _ = P.apply_global_settings(fps_enabled=True, fps_value=30, low_gfx=True, mute_volume=True, xml_path=self.xml)
        self.assertTrue(ok)
        s = P.read_global_settings_summary(self.xml)
        self.assertEqual((s["FramerateCap"], s["SavedQualityLevel"], s["MasterVolume"]), ("30", "1", "0"))
        self.assertTrue(os.path.isfile(self.xml + ".bak"))

    def test_reset_restores_backup(self):
        P.apply_global_settings(fps_enabled=True, fps_value=15, xml_path=self.xml)
        P.reset_global_settings(self.xml)
        self.assertEqual(P.read_global_settings_summary(self.xml)["FramerateCap"], "240")
        self.assertFalse(os.path.exists(self.xml + ".bak"))

    def test_set_xml_prop_inserts_missing(self):
        out = P._set_xml_prop(SAMPLE_XML, "bool", "StartMaximized", "false")
        self.assertIn('<bool name="StartMaximized">false</bool>', out)


if __name__ == "__main__":
    unittest.main()
