"""macOS UI behaviour (Phase 3): shortcuts, keycodes, right-click, wheel, fonts. Mock only."""

import json
import os
import subprocess
import sys
import textwrap
import types
import unittest
from unittest import mock

from app.system.mac import keycodes
from app.ui import keys
from app.ui.scrolling import wheel_steps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tk_mac_keycode(kvk: int, char: str = "", new_tk: bool = True, option_shift_bits: int = 0) -> int:
    """The `event.keycode` Aqua Tk would report for a key (Tk >= 8.6.11 layout by default)."""
    ch = ord(char) if char else 0
    if new_tk:
        return (kvk << 24) | (option_shift_bits << 22) | ch
    return (kvk << 16) | ch


def evt(keycode=0, state=0, keysym=""):
    return types.SimpleNamespace(keycode=keycode, state=state, keysym=keysym)


class KeycodeTableTests(unittest.TestCase):
    def test_letters_digits_and_function_keys_round_trip(self):
        for vk in list(range(0x41, 0x5B)) + list(range(0x30, 0x3A)) + list(range(0x70, 0x7C)):
            kvk = keycodes.kvk_from_vk(vk)
            self.assertIsNotNone(kvk, hex(vk))
            self.assertEqual(keycodes.vk_from_kvk(kvk), vk, hex(vk))

    def test_known_positions(self):
        self.assertEqual(keycodes.kvk_from_vk(0x41), 0x00)  # A
        self.assertEqual(keycodes.kvk_from_vk(0x43), 0x08)  # C
        self.assertEqual(keycodes.kvk_from_vk(0x31), 0x12)  # 1
        self.assertEqual(keycodes.kvk_from_vk(0x35), 0x17)  # 5
        self.assertEqual(keycodes.kvk_from_vk(0x1B), 0x35)  # Esc
        self.assertEqual(keycodes.kvk_from_vk(0x20), 0x31)  # Space
        self.assertEqual(keycodes.kvk_from_vk(0x74), 0x60)  # F5
        self.assertIsNone(keycodes.kvk_from_vk(0x01))  # mouse button VK: no key

    def test_tables_are_consistent(self):
        for kvk, vk in keycodes.KVK_TO_VK.items():
            self.assertEqual(keycodes.kvk_from_vk(vk), kvk if kvk != 0x4C else 0x24)

    def test_modifiers_map_to_side_specific_vks(self):
        self.assertEqual(keycodes.vk_from_kvk(0x38), 0xA0)  # left Shift
        self.assertEqual(keycodes.vk_from_kvk(0x3B), 0xA2)  # left Control
        self.assertEqual(keycodes.vk_from_kvk(0x3A), 0xA4)  # left Option -> LAlt
        self.assertEqual(keycodes.vk_from_kvk(0x37), 0x5B)  # Command -> LWin
        self.assertEqual(keycodes.kvk_from_vk(0x12), 0x3A)  # generic Alt -> Option

    def test_tk_keycode_decoding_both_layouts(self):
        self.assertEqual(keycodes.kvk_from_tk_keycode(tk_mac_keycode(0x08, "c")), 0x08)
        self.assertEqual(keycodes.kvk_from_tk_keycode(tk_mac_keycode(0x08, "c", new_tk=False)), 0x08)
        self.assertEqual(keycodes.kvk_from_tk_keycode(tk_mac_keycode(0x00, "a")), 0x00)
        self.assertEqual(keycodes.kvk_from_tk_keycode(tk_mac_keycode(0x00, "a", option_shift_bits=1)), 0x00)
        self.assertEqual(keycodes.kvk_from_tk_keycode(tk_mac_keycode(0x00, "a", new_tk=False)), 0x00)
        # Thai layout: same physical key, a Thai character in the low bits
        self.assertEqual(keycodes.vk_from_tk_keycode(tk_mac_keycode(0x08, "แ")), 0x43)


class ShortcutKeyTests(unittest.TestCase):
    def test_windows_values_are_unchanged(self):
        self.assertEqual(keys.shortcut_key(evt(67), platform="win32"), "c")
        self.assertEqual(keys.shortcut_key(evt(65), platform="win32"), "a")
        self.assertEqual(keys.shortcut_key(evt(86), platform="win32"), "v")
        self.assertEqual(keys.shortcut_key(evt(88), platform="win32"), "x")
        self.assertEqual(keys.shortcut_key(evt(0x33), platform="win32"), "3")
        self.assertEqual(keys.shortcut_key(evt(0x70), platform="win32"), "")
        if sys.platform == "win32":
            self.assertEqual(keys.SHORTCUT_MOD, "Control")
            self.assertEqual(keys.SHORTCUT_STATE, 0x0004)
            self.assertEqual(keys.SHORTCUT_LABEL, "Ctrl")
            self.assertEqual(keys.shortcut_sequence(), "<Control-KeyPress>")
            self.assertEqual(keys.right_click_sequences(), ("<Button-3>",))

    def test_macos_physical_keys(self):
        for kvk, ch, want in ((0x08, "c", "c"), (0x09, "v", "v"), (0x07, "x", "x"), (0x00, "a", "a"),
                              (0x12, "1", "1"), (0x17, "5", "5"), (0x08, "แ", "c")):
            self.assertEqual(keys.shortcut_key(evt(tk_mac_keycode(kvk, ch)), platform="darwin"), want)
        self.assertEqual(keys.shortcut_key(evt(tk_mac_keycode(0x7A)), platform="darwin"), "")  # F1

    def test_macos_right_click_sequences(self):
        self.assertEqual(keys.right_click_sequences("darwin"), ("<Button-2>", "<Button-3>", "<Control-Button-1>"))

    def test_bind_right_click_binds_each_sequence(self):
        bound = []
        widget = types.SimpleNamespace(bind=lambda seq, fn, add=None: bound.append(seq))
        with mock.patch.object(keys, "right_click_sequences", lambda: ("<Button-2>", "<Button-3>")):
            keys.bind_right_click(widget, lambda e: None)
        self.assertEqual(bound, ["<Button-2>", "<Button-3>"])

    def test_tab_shortcut_on_macos(self):
        from app.ui.main_window import RobloxLauncherApp

        fake = types.SimpleNamespace(_switch_tab=mock.Mock())
        with mock.patch.object(sys, "platform", "darwin"):
            res = RobloxLauncherApp._on_tab_shortcut(fake, evt(tk_mac_keycode(0x14, "3"), state=0x8))
            self.assertEqual(res, "break")
            fake._switch_tab.assert_called_once_with("macros")
            self.assertIsNone(RobloxLauncherApp._on_tab_shortcut(fake, evt(tk_mac_keycode(0x16, "6"), state=0x8)))
            self.assertIsNone(RobloxLauncherApp._on_tab_shortcut(fake, evt(tk_mac_keycode(0x14, "3"), state=0x9)))


class MacroDialogKeyCaptureTests(unittest.TestCase):
    def test_thai_layout_key_capture_uses_physical_key_on_macos(self):
        from app.ui.dialogs.macro_step_dialog import tk_event_to_hotkey, tk_event_to_key_name

        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(tk_event_to_key_name(evt(tk_mac_keycode(0x0D, "ไ"), keysym="Thai_maimalai")), "W")
            # Option (Mod2 = 0x10) is Alt; Command (Mod1 = 0x8) is not
            hk = tk_event_to_hotkey(evt(tk_mac_keycode(0x12, "1"), state=0x10 | 0x1, keysym="exclam"))
            self.assertIn("Alt", hk)
            self.assertIn("Shift", hk)
            self.assertEqual(tk_event_to_hotkey(evt(tk_mac_keycode(0x12, "1"), state=0x8, keysym="1")), "1")


class WheelTests(unittest.TestCase):
    def test_macos_line_deltas(self):
        self.assertEqual(wheel_steps(1, platform="darwin"), -1)
        self.assertEqual(wheel_steps(-3, platform="darwin"), 3)
        self.assertEqual(wheel_steps(0, platform="darwin"), 0)
        self.assertEqual(wheel_steps(240, platform="darwin"), -2)  # Tk 8.7+/9 style
        self.assertEqual(wheel_steps(120, platform="win32"), -1)
        self.assertEqual(wheel_steps(30, platform="win32"), -1)


_FONTS_AS_DARWIN = textwrap.dedent(
    """
    import sys, json, tkinter  # noqa: F401
    sys.platform = "darwin"
    import app.config as c
    import app.ui.keys as k
    print(json.dumps({"family": c.FONT_FAMILY, "mono": c.FONTS["mono"], "base": c.FONTS["base"],
                      "title": c.FONTS["title"], "mod": k.SHORTCUT_MOD, "label": k.SHORTCUT_LABEL,
                      "state": k.SHORTCUT_STATE, "seq": k.shortcut_sequence()}))
    """
)


class MacFontTests(unittest.TestCase):
    def test_fonts_and_modifier_on_darwin(self):
        proc = subprocess.run(
            [sys.executable, "-c", _FONTS_AS_DARWIN], cwd=ROOT, capture_output=True, text=True, timeout=60,
            env=dict(os.environ, PYTHONPATH=ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(got["family"], "Helvetica Neue")
        self.assertEqual(got["mono"], ["Menlo", 10])
        self.assertEqual(got["base"], ["Helvetica Neue", 12])
        self.assertEqual(got["title"], ["Helvetica Neue", 17, "bold"])
        self.assertEqual((got["mod"], got["label"], got["state"], got["seq"]), ("Command", "Cmd", 8, "<Command-KeyPress>"))

    @unittest.skipUnless(sys.platform == "win32", "Windows font values")
    def test_windows_fonts_unchanged(self):
        from app import config

        self.assertEqual(config.FONT_FAMILY, "Segoe UI")
        self.assertEqual(config.FONTS["base"], ("Segoe UI", 9))
        self.assertEqual(config.FONTS["mono"], ("Consolas", 8))
        self.assertEqual(config.ui_font(12, "bold"), ("Segoe UI", 12, "bold"))


class LauncherScriptTests(unittest.TestCase):
    def test_command_launcher_is_lf_bash_running_the_app(self):
        path = os.path.join(ROOT, "Roblox Multi-Launcher.command")
        with open(path, "rb") as f:
            data = f.read()
        self.assertTrue(data.startswith(b"#!/bin/bash\n"))
        self.assertNotIn(b"\r", data)
        self.assertIn(b"roblox_multi_launcher.pyw", data)
        self.assertIn(b"(3, 10)", data)

    def test_command_launcher_runs_the_python_stub_only_with_developer_tools(self):
        # /usr/bin/python3 without Command Line Tools pops up an install dialog: it must come after the check.
        with open(os.path.join(ROOT, "Roblox Multi-Launcher.command"), "rb") as f:
            data = f.read()
        check = data.index(b"/usr/bin/xcode-select -p")
        self.assertEqual(data.count(b"/usr/bin/python3"), 2)  # the comment and the guarded entry
        self.assertLess(data.index(b"/usr/bin/python3"), check)  # the first is the comment above the check
        self.assertGreater(data.rindex(b"/usr/bin/python3"), check)
        self.assertIn(b"pythons+=(/usr/bin/python3)", data)


if __name__ == "__main__":
    unittest.main()
