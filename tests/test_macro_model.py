"""Unit tests for macro_model and config data-dir override."""

import os
import unittest

from app.config import BASE_DIR, resolve_data_dir
from app.core.macro_model import (
    MOD_CONTROL,
    MOD_SHIFT,
    Macro,
    MacroSchedule,
    MacroStep,
    build_loop_jump_map,
    format_hotkey,
    name_from_vk,
    parse_hotkey,
    vk_from_name,
)


class DataDirOverrideTests(unittest.TestCase):
    def test_defaults_to_base_dir(self):
        self.assertEqual(resolve_data_dir(argv=[], env={}), BASE_DIR)

    def test_env_var_override(self):
        path = resolve_data_dir(argv=[], env={"RML_DATA_DIR": r"C:\tmp\rml_env"})
        self.assertEqual(path, os.path.abspath(r"C:\tmp\rml_env"))

    def test_cli_flag_beats_env_var(self):
        path = resolve_data_dir(
            argv=["--data-dir", r"C:\tmp\rml_cli"],
            env={"RML_DATA_DIR": r"C:\tmp\rml_env"},
        )
        self.assertEqual(path, os.path.abspath(r"C:\tmp\rml_cli"))

    def test_cli_equals_syntax(self):
        path = resolve_data_dir(argv=[r"--data-dir=C:\tmp\rml_eq"], env={})
        self.assertEqual(path, os.path.abspath(r"C:\tmp\rml_eq"))


class KeyAndHotkeyTests(unittest.TestCase):
    def test_vk_roundtrip(self):
        self.assertEqual(vk_from_name("w"), 0x57)
        self.assertEqual(name_from_vk(0x57), "W")
        self.assertEqual(vk_from_name("Space"), 0x20)
        self.assertEqual(vk_from_name("F12"), 0x7B)
        self.assertEqual(vk_from_name("0x1B"), 0x1B)

    def test_parse_and_format_hotkey(self):
        mods, vk = parse_hotkey("ctrl+shift+f12")
        self.assertEqual(mods, MOD_CONTROL | MOD_SHIFT)
        self.assertEqual(vk, 0x7B)
        self.assertEqual(format_hotkey(mods, vk), "Ctrl+Shift+F12")

    def test_invalid_hotkey_rejected(self):
        with self.assertRaises(ValueError):
            parse_hotkey("")
        with self.assertRaises(ValueError):
            parse_hotkey("Ctrl+Shift")
        with self.assertRaises(ValueError):
            parse_hotkey("Hyper+F1")


class MacroModelTests(unittest.TestCase):
    def test_unknown_step_type_rejected(self):
        with self.assertRaises(ValueError):
            MacroStep.from_dict({"type": "teleport_hack"})

    def test_roundtrip_all_step_types(self):
        steps = [
            MacroStep("key_tap", {"key": "e", "hold_ms": 50}),
            MacroStep("key_down", {"key": "W"}),
            MacroStep("wait", {"ms": 200, "jitter_ms": 50}),
            MacroStep("key_up", {"key": "W"}),
            MacroStep("key_combo", {"keys": ["Ctrl", "A"], "hold_ms": 30}),
            MacroStep("type_text", {"text": "สวัสดี 😀", "interval_ms": 15}),
            MacroStep("mouse_click", {"button": "left", "x": 100, "y": 200, "rx": 1.5, "ry": -0.2, "clicks": 2}),
            MacroStep("mouse_down", {"button": "right", "x": 10, "y": 20, "rx": 0.2, "ry": 0.3}),
            MacroStep("mouse_move", {"x": 50, "y": 60, "rx": 0.4, "ry": 0.5}),
            MacroStep("mouse_up", {"button": "right", "x": 50, "y": 60, "rx": 0.4, "ry": 0.5}),
            MacroStep("mouse_wheel", {"delta": -120, "x": 50, "y": 60, "rx": 0.5, "ry": 0.5}),
            MacroStep("loop_start", {"count": 2}),
            MacroStep("key_tap", {"key": "Space"}),
            MacroStep("loop_end", {}),
        ]
        m = Macro(
            name="Farm",
            delivery_mode="background",
            speed=0.5,
            hotkey="ctrl+f1",
            schedule=MacroSchedule(enabled=True, mode="daily", daily_time="23:59"),
            steps=steps,
        )
        # rx/ry clamped to [0, 1]
        self.assertEqual(m.steps[6].params["rx"], 1.0)
        self.assertEqual(m.steps[6].params["ry"], 0.0)
        self.assertEqual(m.hotkey, "Ctrl+F1")

        rebuilt = Macro.from_dict(m.to_dict())
        self.assertEqual(rebuilt.to_dict(), m.to_dict())

    def test_speed_bounds(self):
        self.assertEqual(Macro(name="Slow", speed=0.5).speed, 0.5)
        self.assertEqual(Macro(name="Fast", speed=4.0).speed, 4.0)
        for bad in (0.49, 4.01, 0.0, -1.0, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                Macro(name="Bad", speed=bad)

    def test_nested_and_unbalanced_loops(self):
        nested = [
            MacroStep("loop_start", {"count": 2}),
            MacroStep("loop_start", {"count": 0}),
            MacroStep("loop_end", {}),
            MacroStep("loop_end", {}),
        ]
        jmap = build_loop_jump_map(nested)
        self.assertEqual(jmap, {0: 3, 3: 0, 1: 2, 2: 1})

        with self.assertRaises(ValueError):
            Macro(name="Unclosed", steps=[MacroStep("loop_start", {"count": 2})])
        with self.assertRaises(ValueError):
            Macro(name="ExtraEnd", steps=[MacroStep("loop_end", {})])

    def test_schedule_validation(self):
        with self.assertRaises(ValueError):
            MacroSchedule(enabled=True, mode="interval", interval_sec=4)
        with self.assertRaises(ValueError):
            MacroSchedule(enabled=True, mode="daily", daily_time="24:00")


if __name__ == "__main__":
    unittest.main()
