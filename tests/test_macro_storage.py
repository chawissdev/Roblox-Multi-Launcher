"""Unit tests for MacroStorage (atomic writes, corrupt backups, schema guards, import/export)."""

import json
import os
import tempfile
import unittest
from unittest import mock

from app.core.macro_model import Macro, MacroStep
from app.core.macro_storage import (
    CorruptMacroFileError,
    MacroStorage,
    SchemaVersionError,
)


class MacroStorageTests(unittest.TestCase):
    def test_missing_file_returns_empty_and_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            st = MacroStorage(os.path.join(td, "macros.json"))
            macros, settings = st.load()
            self.assertEqual(macros, [])
            self.assertEqual(settings["record_hotkey"], "F11")
            self.assertEqual(settings["play_stop_hotkey"], "Ctrl+Shift+P")

    def test_atomic_save_and_roundtrip_leaves_no_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            st = MacroStorage(path)
            m = Macro(name="Click Loop", steps=[MacroStep("key_tap", {"key": "E", "hold_ms": 30})])
            st.save([m], {"record_hotkey": "F11", "play_stop_hotkey": "F12", "debug_log": True})

            self.assertFalse(os.path.exists(path + ".tmp"))
            loaded, settings = st.load()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].name, "Click Loop")
            self.assertEqual(settings["play_stop_hotkey"], "F12")
            self.assertTrue(settings["debug_log"])

    def test_legacy_emergency_stop_default_migrates_to_ctrl_shift_p_while_custom_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = os.path.join(td, "legacy_default.json")
            with open(p1, "w", encoding="utf-8") as f:
                json.dump(
                    {"version": 1, "settings": {"record_hotkey": "F11", "emergency_stop_hotkey": "Ctrl+Shift+F12"}, "macros": []},
                    f,
                )
            _, s1 = MacroStorage(p1).load()
            self.assertEqual(s1["play_stop_hotkey"], "Ctrl+Shift+P")

            p2 = os.path.join(td, "legacy_custom.json")
            with open(p2, "w", encoding="utf-8") as f:
                json.dump(
                    {"version": 1, "settings": {"record_hotkey": "F11", "emergency_stop_hotkey": "F12"}, "macros": []},
                    f,
                )
            _, s2 = MacroStorage(p2).load()
            self.assertEqual(s2["play_stop_hotkey"], "F12")

    def test_corrupt_json_creates_backup_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{broken json!!!")

            st = MacroStorage(path)
            with self.assertRaises(CorruptMacroFileError) as ctx:
                st.load()
            self.assertTrue(ctx.exception.backup_path and os.path.exists(ctx.exception.backup_path))
            # Original is NOT overwritten
            with open(path, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "{broken json!!!")

    def test_newer_schema_version_refuses_load_and_save(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": 99, "macros": []}, f)

            st = MacroStorage(path)
            with self.assertRaises(SchemaVersionError):
                st.load()
            with self.assertRaises(SchemaVersionError):
                st.save([Macro(name="ShouldNotOverwrite")])
            # Original newer file remains untouched
            with open(path, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["version"], 99)

    def test_unknown_step_type_rejected_not_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "version": 1,
                        "macros": [{"name": "Bad", "steps": [{"type": "future_magic_step"}]}],
                    },
                    f,
                )
            st = MacroStorage(path)
            with self.assertRaises(ValueError):
                st.load()

    def test_failed_write_deletes_tmp_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "macros.json")
            st = MacroStorage(path)
            with mock.patch("os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    st.save([Macro(name="Test")])
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_export_and_import_macro(self):
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "sample.macro.json")
            m = Macro(name="Shared Farm", steps=[MacroStep("wait", {"ms": 100})])
            MacroStorage.export_macro(m, exp)
            imported = MacroStorage.import_macro(exp, new_id=True)
            self.assertEqual(imported.name, "Shared Farm")
            self.assertNotEqual(imported.id, m.id)
            self.assertEqual(len(imported.steps), 1)


if __name__ == "__main__":
    unittest.main()
