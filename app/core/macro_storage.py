"""Atomic JSON storage for macros.json, decoupled from accounts.enc.json."""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from typing import Any

from app.core.macro_model import Macro, SCHEMA_VERSION, format_hotkey, parse_hotkey

_LEGACY_DEFAULT_STOP_HOTKEY = "Ctrl+Shift+F12"

DEFAULT_MACRO_SETTINGS: dict[str, Any] = {
    "record_hotkey": "F11",
    "play_stop_hotkey": "Ctrl+Shift+P",
    "record_mouse_move": False,
    "debug_log": False,
}


class SchemaVersionError(ValueError):
    """Raised when a macros.json file has a newer schema version than supported."""


class CorruptMacroFileError(ValueError):
    """Raised when macros.json cannot be parsed; original is backed up first."""

    def __init__(self, message: str, backup_path: str | None = None):
        super().__init__(message)
        self.backup_path = backup_path


def _normalize_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_MACRO_SETTINGS)
    if not isinstance(raw, dict):
        return out
    rec_val = raw.get("record_hotkey")
    if isinstance(rec_val, str) and rec_val.strip():
        mods, vk = parse_hotkey(rec_val)
        out["record_hotkey"] = format_hotkey(mods, vk)
    elif rec_val == "":
        out["record_hotkey"] = ""

    if "play_stop_hotkey" in raw:
        val = raw.get("play_stop_hotkey")
        if isinstance(val, str) and val.strip():
            mods, vk = parse_hotkey(val)
            out["play_stop_hotkey"] = format_hotkey(mods, vk)
        elif val == "":
            out["play_stop_hotkey"] = ""
    elif "emergency_stop_hotkey" in raw:
        # Seamless upgrade for v1 macros.json: migrate old default Ctrl+Shift+F12 -> Ctrl+Shift+P,
        # while preserving any user-customized value (or explicit disable "").
        legacy = raw.get("emergency_stop_hotkey")
        if legacy == "":
            out["play_stop_hotkey"] = ""
        elif isinstance(legacy, str) and legacy.strip():
            mods, vk = parse_hotkey(legacy)
            canon = format_hotkey(mods, vk)
            if canon != _LEGACY_DEFAULT_STOP_HOTKEY:
                out["play_stop_hotkey"] = canon

    if "record_mouse_move" in raw:
        out["record_mouse_move"] = bool(raw["record_mouse_move"])
    if "debug_log" in raw:
        out["debug_log"] = bool(raw["debug_log"])
    return out


class MacroStorage:
    """Handles reading, validating, backing up, and atomically saving macros.json."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self._blocked_newer_version: int | None = None
        self._blocked_corrupt_reason: str | None = None
        self._loaded_ok: bool = False

    def exists(self) -> bool:
        return os.path.exists(self.file_path)

    def _backup_corrupt_file(self) -> str:
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        base = f"{self.file_path}.{stamp}.bak"
        candidate = base
        counter = 1
        while os.path.exists(candidate):
            candidate = f"{self.file_path}.{stamp}_{counter}.bak"
            counter += 1
        shutil.copy2(self.file_path, candidate)
        return candidate

    def _inspect_disk_version(self) -> int | None:
        if not os.path.exists(self.file_path):
            return None
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("version"), int):
                return raw["version"]
        except Exception:
            return None
        return None

    def load(self) -> tuple[list[Macro], dict[str, Any]]:
        """Load macros and settings from disk.

        - Missing file -> returns empty list and default settings.
        - Newer schema version -> raises SchemaVersionError and blocks future saves.
        - Corrupt JSON or non-dict top level -> backs up to a timestamped .bak (leaving
          the original untouched) and raises CorruptMacroFileError.
        - Invalid macro / unknown step type -> raises ValueError without silently dropping.
        """
        self._blocked_newer_version = None
        self._blocked_corrupt_reason = None
        self._loaded_ok = False
        if not os.path.exists(self.file_path):
            self._loaded_ok = True
            return [], dict(DEFAULT_MACRO_SETTINGS)

        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            bak = self._backup_corrupt_file()
            self._blocked_corrupt_reason = f"Corrupt macros file backed up to {bak}: {exc}"
            raise CorruptMacroFileError(self._blocked_corrupt_reason, backup_path=bak) from exc

        if not isinstance(raw, dict):
            bak = self._backup_corrupt_file()
            self._blocked_corrupt_reason = (
                f"Invalid macros file root (expected JSON object); backed up to {bak}."
            )
            raise CorruptMacroFileError(self._blocked_corrupt_reason, backup_path=bak)

        version = raw.get("version", 1)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            bak = self._backup_corrupt_file()
            self._blocked_corrupt_reason = (
                f"Invalid macros schema version {version!r}; backed up to {bak}."
            )
            raise CorruptMacroFileError(self._blocked_corrupt_reason, backup_path=bak)
        if version > SCHEMA_VERSION:
            self._blocked_newer_version = version
            raise SchemaVersionError(
                f"macros.json uses schema version {version}, newer than supported version {SCHEMA_VERSION}."
            )

        macros_raw = raw.get("macros", [])
        if not isinstance(macros_raw, list):
            bak = self._backup_corrupt_file()
            self._blocked_corrupt_reason = f"Invalid 'macros' list in file; backed up to {bak}."
            raise CorruptMacroFileError(self._blocked_corrupt_reason, backup_path=bak)

        try:
            macros = [Macro.from_dict(item) for item in macros_raw]
            settings = _normalize_settings(raw.get("settings"))
        except ValueError as exc:
            bak = self._backup_corrupt_file()
            self._blocked_corrupt_reason = (
                f"Invalid macro data ({exc}); original backed up to {bak}."
            )
            raise CorruptMacroFileError(self._blocked_corrupt_reason, backup_path=bak) from exc

        # Deduplicate macro IDs so engine & scheduler keys never collide (L3)
        seen_ids: set[str] = set()
        for m in macros:
            if m.id in seen_ids:
                new_id = uuid.uuid4().hex[:12]
                while new_id in seen_ids:
                    new_id = uuid.uuid4().hex[:12]
                m.id = new_id
            seen_ids.add(m.id)

        self._loaded_ok = True
        return macros, settings

    def save(self, macros: list[Macro], settings: dict[str, Any] | None = None) -> None:
        """Atomically save macros and settings to macros.json."""
        # If save() is called on a fresh instance before load(), verify any existing file
        # on disk is neither a newer schema nor corrupt/unreadable so we never wipe it (N3).
        if not self._loaded_ok and os.path.exists(self.file_path):
            self.load()

        disk_ver = self._inspect_disk_version()
        if self._blocked_newer_version is not None or (
            disk_ver is not None and disk_ver > SCHEMA_VERSION
        ):
            ver = self._blocked_newer_version or disk_ver
            raise SchemaVersionError(
                f"Refusing to overwrite macros.json with newer schema version {ver}."
            )
        if self._blocked_corrupt_reason is not None:
            raise CorruptMacroFileError(
                f"Refusing to overwrite unrecovered macros.json: {self._blocked_corrupt_reason}"
            )

        payload = {
            "version": SCHEMA_VERSION,
            "settings": _normalize_settings(settings),
            "macros": [m.to_dict() for m in macros],
        }
        parent = os.path.dirname(os.path.abspath(self.file_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

        tmp = self.file_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.file_path)
            self._loaded_ok = True
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def export_macro(macro: Macro, export_path: str) -> None:
        """Export a single macro to a standalone JSON file."""
        payload = {"version": SCHEMA_VERSION, "macro": macro.to_dict()}
        parent = os.path.dirname(os.path.abspath(export_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = export_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
            os.replace(tmp, export_path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def import_macro(import_path: str, *, new_id: bool = True) -> Macro:
        """Import a single macro from an exported JSON file."""
        with open(import_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("Imported macro file must contain a JSON object.")
        version = raw.get("version", 1)
        if isinstance(version, int) and version > SCHEMA_VERSION:
            raise SchemaVersionError(
                f"Imported macro uses schema version {version}, newer than supported {SCHEMA_VERSION}."
            )
        macro_dict = raw.get("macro") if "macro" in raw else raw
        if not isinstance(macro_dict, dict):
            raise ValueError("Imported file does not contain a valid 'macro' object.")
        data = dict(macro_dict)
        if new_id:
            data["id"] = uuid.uuid4().hex[:12]
        return Macro.from_dict(data)
