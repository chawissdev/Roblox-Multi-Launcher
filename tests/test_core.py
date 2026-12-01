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


class CrashHandlerAndLogMatchTests(unittest.TestCase):
    def test_parse_crashhandler_cmdline(self):
        cmd = (
            r'C:\Users\HP\AppData\Local\Roblox\Versions\version-abc\RobloxCrashHandler.exe '
            r'--attachment=attachment_foo=C:\Users\HP\AppData\Local\Roblox\logs\0.748_Player_19351_last.log '
            r'--annotation=PID=4652 --annotation=PlatformId=2'
        )
        pid, paths = WindowsUtils._parse_crashhandler_cmdline(cmd)
        self.assertEqual(pid, 4652)
        self.assertEqual(paths, [r"C:\Users\HP\AppData\Local\Roblox\logs\0.748_Player_19351_last.log"])

    def test_parse_crashhandler_cmdline_quoted_path(self):
        cmd = r'RobloxCrashHandler.exe --attachment=att="C:\My Folder\Player_last.log" --annotation=PID=1234'
        pid, paths = WindowsUtils._parse_crashhandler_cmdline(cmd)
        self.assertEqual(pid, 1234)
        self.assertEqual(paths, [r"C:\My Folder\Player_last.log"])

    def test_log_matches_account_only_on_tracker_or_local_uid(self):
        log = (
            "LogWin32BTId set RBXEventTrackerV2 as CreateDate=12/01/2026&rbxuid=111222333&browserid=99988877766\n"
            "Asset load failed in Players.OtherAltName.PlayerGui.Main\n"
        )
        self.assertTrue(WindowsUtils._log_matches_account(log, tracker_id="99988877766"))
        self.assertTrue(WindowsUtils._log_matches_account(log, user_id="111222333"))
        # Another account in the same server must NEVER match just because its name appeared in the log
        self.assertFalse(WindowsUtils._log_matches_account(log, tracker_id="12345678901", user_id="444555666"))
        self.assertFalse(WindowsUtils._log_matches_account(log, tracker_id="", user_id="444555666"))

    def test_anti_afk_sends_even_esc_count(self):
        w = WindowsUtils()
        w.is_windows = True
        sent = []
        w.user32 = type(
            "FakeUser32",
            (),
            {
                "GetForegroundWindow": staticmethod(lambda: 0),
                "IsIconic": staticmethod(lambda _h: False),
                "ShowWindow": staticmethod(lambda _h, _c: True),
                "IsWindow": staticmethod(lambda _h: False),
            },
        )()
        w._enum_roblox_windows = lambda: [(101, 5000)]
        w._focus_window = lambda _h: None
        w._send_esc_input = lambda: sent.append("esc")

        orig_sleep = __import__("time").sleep
        __import__("time").sleep = lambda _s: None
        try:
            self.assertEqual(w.anti_afk_roblox("normal"), 1)
            self.assertEqual(len(sent), 4)
            sent.clear()
            self.assertEqual(w.anti_afk_roblox("fast"), 1)
            self.assertEqual(len(sent), 2)
        finally:
            __import__("time").sleep = orig_sleep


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
            storage = AccountStorage(path)
            storage.save([{"username": "demo", "_pids": [1]}], {"x": 1}, password="pw")
            saved = storage.decrypt(storage.read_raw(), "pw")
            self.assertEqual(saved["accounts"], [{"username": "demo"}])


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
