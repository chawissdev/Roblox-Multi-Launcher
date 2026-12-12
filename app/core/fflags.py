"""FPS cap, Low-Graphics (GlobalBasicSettings_13.xml) & custom ClientAppSettings.json patcher."""

import json
import os
import re
import functools
import shutil
import sys
import threading

if sys.platform == "win32":
    import winreg

# Serializes read-modify-write of Roblox settings files: the launch thread and the UI
# thread (Apply / profile buttons) can patch the same file at the same time.
_FILE_LOCK = threading.RLock()


def _locked(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with _FILE_LOCK:
            return func(*args, **kwargs)

    return wrapper


def _atomic_write(path: str, text: str):
    """Write via temp file + os.replace so a crash never leaves a truncated settings file."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


class ClientSettingsPatcher:
    """
    Pure-stdlib patcher for Roblox settings: GlobalBasicSettings_13.xml (FPS cap, graphics
    quality, volume, window) and an optional user-supplied ClientAppSettings.json.
    """
    # Potato preset older versions of this app wrote into ClientAppSettings.json. No longer
    # written (removed by user decision); kept only so existing files get cleaned up.
    LEGACY_POTATO_FFLAGS = {
        "DFFlagTextureQualityOverrideEnabled": True,
        "DFIntTextureQualityOverride": 0,
        "DFFlagDebugPauseVoxelizer": True,
        "FFlagDebugSkyGray": True,
        "FIntDebugForceMSAASamples": 1,
        "DFIntDebugFRMQualityLevelOverride": 1,
        "FIntFRMMinGrassDistance": 0,
        "FIntFRMMaxGrassDistance": 0,
        "FIntGrassMovementReducedMotionFactor": 0,
        "DFIntCSGLevelOfDetailSwitchingDistance": 0,
        "DFIntCSGLevelOfDetailSwitchingDistanceL12": 0,
        "DFIntCSGLevelOfDetailSwitchingDistanceL23": 0,
        "DFIntCSGLevelOfDetailSwitchingDistanceL34": 0,
    }
    # Flags we used to write that Roblox now denies; always stripped (FPS cap lives in the XML now).
    DENIED_FFLAGS = ("DFIntTaskSchedulerTargetFps",)
    # MasterVolume used when un-muting and no pre-mute backup value exists.
    DEFAULT_VOLUME = "0.5"

    @staticmethod
    def find_roblox_version_dirs() -> list:
        """
        Find installed Roblox version directories containing RobloxPlayerBeta.exe.
        Windows Registry active client path(s) always rank first (most authoritative),
        followed by other Versions/version-* folders sorted newest-first by mtime.
        On macOS: each installed Roblox.app's Contents/MacOS folder (ClientSettings/ lives there).
        """
        if sys.platform == "darwin":
            from app.system.mac import paths as mac_paths

            return mac_paths.roblox_client_dirs()
        candidates = []
        seen = set()

        def add_dir(d: str, from_registry: bool = False):
            if not d:
                return
            norm = os.path.normpath(d)
            key = norm.lower()
            exe = os.path.join(norm, "RobloxPlayerBeta.exe")
            if key not in seen and os.path.isfile(exe):
                seen.add(key)
                try:
                    mtime = os.path.getmtime(exe)
                except OSError:
                    mtime = 0.0
                candidates.append((1 if from_registry else 0, mtime, norm))

        # 1) Windows Registry (most authoritative active Roblox client path)
        if sys.platform == "win32":
            for reg_path in (r"roblox-player\shell\open\command", r"roblox-player\DefaultIcon", r"roblox\DefaultIcon"):
                try:
                    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, reg_path) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val:
                            m = re.search(r'([A-Za-z]:\\[^"\r\n,]+?RobloxPlayer(?:Beta|Launcher)\.exe)', str(val), re.IGNORECASE)
                            if m:
                                add_dir(os.path.dirname(m.group(1)), from_registry=True)
                except OSError:
                    pass

        # 2) Standard Roblox Versions folders
        roots = []
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            roots.append(os.path.join(local_app, "Roblox", "Versions"))
        for pf in (os.environ.get("PROGRAMFILES(X86)", ""), os.environ.get("PROGRAMFILES", "")):
            if pf:
                roots.append(os.path.join(pf, "Roblox", "Versions"))

        for root in roots:
            if not os.path.isdir(root):
                continue
            try:
                for entry in os.listdir(root):
                    if entry.lower().startswith("version-"):
                        add_dir(os.path.join(root, entry), from_registry=False)
            except OSError:
                pass

        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [d for _, _, d in candidates]

    @staticmethod
    def get_active_version_dir():
        dirs = ClientSettingsPatcher.find_roblox_version_dirs()
        return dirs[0] if dirs else None

    @staticmethod
    def get_settings_path(version_dir: str) -> str:
        return os.path.join(version_dir, "ClientSettings", "ClientAppSettings.json")

    @staticmethod
    def sync_client_settings(custom_json_path: str = "", version_dirs=None):
        """
        Apply custom ClientAppSettings.json to the active Roblox version, or clean up
        legacy/denied flags across all installed versions when no custom JSON is set.
        Returns (all_ok: bool, messages: list[str], version_dirs: list[str]).
        """
        custom_path = (custom_json_path or "").strip()
        dirs = list(version_dirs) if version_dirs is not None else ClientSettingsPatcher.find_roblox_version_dirs()
        msgs = []
        all_ok = True
        if custom_path:
            if dirs:
                ok, msg = ClientSettingsPatcher.apply_settings(dirs[0], custom_json_path=custom_path)
                msgs.append(msg)
                if not ok:
                    all_ok = False
            else:
                msgs.append("Roblox version folder not found for FFlags.")
                all_ok = False
        else:
            for ver_dir in dirs:
                if os.path.isfile(ClientSettingsPatcher.get_settings_path(ver_dir)):
                    ok, msg = ClientSettingsPatcher.apply_settings(ver_dir, custom_json_path="")
                    msgs.append(msg)
                    if not ok:
                        all_ok = False
        return all_ok, msgs, dirs

    @staticmethod
    @_locked
    def apply_settings(version_dir: str, custom_json_path: str = ""):
        """
        Write or clean ClientSettings/ClientAppSettings.json in `version_dir`.
        - custom_json_path: write the user's own JSON (minus denied flags)
        - otherwise: keep the existing file's unrelated flags, strip flags this app used to
          write (legacy potato preset, denied FPS flag) and delete the file if nothing is left.
        Roblox wipes this folder on every update, so callers re-apply it before each launch.
        """
        if not version_dir or not os.path.isdir(version_dir):
            return False, "Roblox installation directory not found."

        custom_json_path = (custom_json_path or "").strip()
        settings_dir = os.path.join(version_dir, "ClientSettings")
        target_path = os.path.join(settings_dir, "ClientAppSettings.json")
        if not custom_json_path and not os.path.isfile(target_path):
            return True, "No ClientAppSettings.json to update."
        os.makedirs(settings_dir, exist_ok=True)

        data = {}
        note = ""
        if custom_json_path:
            if not os.path.isfile(custom_json_path):
                return False, f"Custom FFlags JSON not found: {custom_json_path}"
            try:
                with open(custom_json_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if not isinstance(loaded, dict):
                    return False, "Custom FFlags file must contain a JSON object ({...})."
                data.update(loaded)
            except Exception as e:
                return False, f"Invalid Custom FFlags JSON: {e}"
        else:
            # Preserve any existing unrelated flags already in ClientAppSettings.json
            if os.path.isfile(target_path):
                try:
                    with open(target_path, "r", encoding="utf-8") as f:
                        existing = json.load(f)
                    if isinstance(existing, dict):
                        data.update(existing)
                except (OSError, ValueError):
                    # Unreadable/invalid JSON: keep a copy instead of silently discarding the user's flags.
                    bad_copy = target_path + ".invalid.bak"
                    try:
                        shutil.copy2(target_path, bad_copy)
                        note = f" (invalid existing JSON backed up to {os.path.basename(bad_copy)})"
                    except OSError:
                        note = " (invalid existing JSON replaced)"
            # Remove flags this app used to manage
            for k in ClientSettingsPatcher.LEGACY_POTATO_FFLAGS:
                data.pop(k, None)

        for k in ClientSettingsPatcher.DENIED_FFLAGS:
            data.pop(k, None)

        if not data:
            # Nothing left to configure — clean up file if present
            if os.path.isfile(target_path):
                try:
                    os.remove(target_path)
                except OSError:
                    pass
            return True, f"ClientAppSettings.json cleared ({os.path.basename(version_dir)}).{note}"

        try:
            _atomic_write(target_path, json.dumps(data, indent=2, sort_keys=True))
            parts = []
            if custom_json_path:
                parts.append(f"Custom={os.path.basename(custom_json_path)}")
            summary = ", ".join(parts) if parts else f"{len(data)} flag(s)"
            return True, f"Applied ClientAppSettings ({summary}) -> {os.path.basename(version_dir)}{note}"
        except Exception as e:
            return False, f"Failed writing ClientAppSettings.json: {e}"

    @staticmethod
    def get_global_settings_path() -> str:
        """Locate Roblox's native GlobalBasicSettings_13.xml (honored by modern Roblox)."""
        if sys.platform == "darwin":
            from app.system.mac import paths as mac_paths

            return mac_paths.global_basic_settings_path()
        local_app = os.environ.get("LOCALAPPDATA", "")
        if not local_app:
            return ""
        for p in (
            os.path.join(local_app, "Roblox", "GlobalBasicSettings_13.xml"),
            os.path.join(local_app, "Roblox", "Settings", "GlobalBasicSettings_13.xml"),
        ):
            if os.path.isfile(p):
                return p
        return os.path.join(local_app, "Roblox", "GlobalBasicSettings_13.xml")

    @staticmethod
    def _set_xml_prop(xml_text: str, tag_type: str, prop_name: str, value: str) -> str:
        pattern = re.compile(
            rf'(<{re.escape(tag_type)}\s+name="{re.escape(prop_name)}"\s*>)([^<]*)(</{re.escape(tag_type)}>)'
        )
        if pattern.search(xml_text):
            return pattern.sub(rf"\g<1>{value}\g<3>", xml_text, count=1)
        # Insert before </Properties> if missing
        insertion = f'\t\t\t<{tag_type} name="{prop_name}">{value}</{tag_type}>\n\t\t</Properties>'
        if "</Properties>" in xml_text:
            return xml_text.replace("</Properties>", insertion, 1)
        return xml_text

    @staticmethod
    def _set_xml_vector2(xml_text: str, prop_name: str, x_val: int, y_val: int) -> str:
        pattern = re.compile(
            rf'(<Vector2\s+name="{re.escape(prop_name)}"\s*>\s*<X>)[^<]*(</X>\s*<Y>)[^<]*(</Y>\s*</Vector2>)',
            re.DOTALL,
        )
        if pattern.search(xml_text):
            return pattern.sub(rf"\g<1>{x_val}\g<2>{y_val}\g<3>", xml_text, count=1)
        insertion = (
            f'\t\t\t<Vector2 name="{prop_name}">\n'
            f"\t\t\t\t<X>{x_val}</X>\n"
            f"\t\t\t\t<Y>{y_val}</Y>\n"
            f"\t\t\t</Vector2>\n\t\t</Properties>"
        )
        if "</Properties>" in xml_text:
            return xml_text.replace("</Properties>", insertion, 1)
        return xml_text

    @staticmethod
    def _read_xml_float(xml_text: str, prop_name: str):
        m = re.search(rf'<float\s+name="{re.escape(prop_name)}"\s*>([^<]*)</float>', xml_text)
        if not m:
            return None
        try:
            return float(m.group(1).strip())
        except ValueError:
            return None

    @staticmethod
    def read_global_settings_summary(xml_path: str = None) -> dict:
        """Read current FramerateCap, SavedQualityLevel, GraphicsQualityLevel, MasterVolume & StartScreenSize."""
        path = xml_path or ClientSettingsPatcher.get_global_settings_path()
        if not path or not os.path.isfile(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            return {}
        out = {}
        for prop in ("FramerateCap", "SavedQualityLevel", "GraphicsQualityLevel", "MasterVolume"):
            m = re.search(rf'<[A-Za-z0-9_]+\s+name="{prop}"\s*>([^<]*)</[A-Za-z0-9_]+>', txt)
            if m:
                out[prop] = m.group(1).strip()
        vm = re.search(r'<Vector2\s+name="StartScreenSize"\s*>\s*<X>([^<]*)</X>\s*<Y>([^<]*)</Y>\s*</Vector2>', txt, re.DOTALL)
        if vm:
            out["StartScreenSize"] = f"{vm.group(1).strip()}x{vm.group(2).strip()}"
        return out

    @staticmethod
    @_locked
    def apply_global_settings(
        fps_enabled: bool = False,
        fps_value: int = 60,
        low_gfx: bool = False,
        mute_volume: bool = False,
        xml_path: str = None,
        auto_graphics: bool = False,
        restore_volume: bool = False,
    ):
        """
        Patch Roblox's native GlobalBasicSettings_13.xml directly:
        - FramerateCap (FPS limit — works on Roblox 2025/2026 even with FFlag allowlist!)
        - SavedQualityLevel=1, GraphicsQualityLevel=1, ReducedMotion=true, Fullscreen=false (Low Graphics)
        - MasterVolume=0 (Mute audio for AFK farming)
        - auto_graphics: SavedQualityLevel=0 (Automatic), ReducedMotion=false; ignored if low_gfx
        - restore_volume: if muted, bring MasterVolume back to the pre-mute backup value (left at 0
          if the user's own backup was 0; DEFAULT_VOLUME if no backup); ignored if mute_volume
        Saves a one-time `.bak` copy before first edit so Reset to Default can restore original settings.
        """
        path = xml_path or ClientSettingsPatcher.get_global_settings_path()
        if not path or not os.path.isfile(path):
            return False, "GlobalBasicSettings_13.xml not found (launch Roblox once first)."

        if not (fps_enabled or low_gfx or mute_volume or auto_graphics or restore_volume):
            return True, "No GlobalBasicSettings changes enabled."

        try:
            with open(path, "r", encoding="utf-8") as f:
                xml_text = f.read()
        except Exception as e:
            return False, f"Failed reading GlobalBasicSettings_13.xml: {e}"

        original_xml = xml_text
        bak_path = path + ".bak"
        had_backup = os.path.isfile(bak_path)  # a backup made in this call holds no pre-mute value
        if not had_backup:
            try:
                shutil.copy2(path, bak_path)
            except OSError:
                pass

        parts = []
        if fps_enabled:
            safe_fps = max(1, min(9999, int(fps_value)))
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "int", "FramerateCap", str(safe_fps))
            parts.append(f"FramerateCap={safe_fps}")

        if low_gfx:
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "token", "SavedQualityLevel", "1")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "int", "GraphicsQualityLevel", "1")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "bool", "ReducedMotion", "true")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "bool", "Fullscreen", "false")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "bool", "StartMaximized", "false")
            xml_text = ClientSettingsPatcher._set_xml_vector2(xml_text, "StartScreenSize", 800, 600)
            parts.append("Graphics=Min(1/10)")
        elif auto_graphics:
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "token", "SavedQualityLevel", "0")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "bool", "ReducedMotion", "false")
            parts.append("Graphics=Auto")

        if mute_volume:
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "float", "MasterVolume", "0")
            parts.append("Volume=Muted")
        elif restore_volume:
            current = ClientSettingsPatcher._read_xml_float(xml_text, "MasterVolume")
            if current is None or current <= 0:
                backup = None
                if had_backup:
                    try:
                        with open(bak_path, "r", encoding="utf-8") as f:
                            backup = ClientSettingsPatcher._read_xml_float(f.read(), "MasterVolume")
                    except OSError:
                        pass
                if backup is None:
                    vol = ClientSettingsPatcher.DEFAULT_VOLUME
                elif backup > 0:
                    vol = f"{backup:g}"
                else:
                    vol = None  # user was silent before we ever muted: respect that
                if vol is not None:
                    xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "float", "MasterVolume", vol)
                    parts.append(f"Volume={vol}")

        if not parts:
            return True, "No GlobalBasicSettings changes needed."

        if xml_text == original_xml:
            return True, f"GlobalBasicSettings_13.xml already up to date ({', '.join(parts)})"

        try:
            _atomic_write(path, xml_text)
            return True, f"Updated GlobalBasicSettings_13.xml ({', '.join(parts)})"
        except Exception as e:
            return False, f"Failed writing GlobalBasicSettings_13.xml: {e}"

    @staticmethod
    @_locked
    def reset_global_settings(xml_path: str = None):
        """Restore GlobalBasicSettings_13.xml from backup if present, else reset to balanced defaults."""
        path = xml_path or ClientSettingsPatcher.get_global_settings_path()
        if not path or not os.path.isfile(path):
            return True, "GlobalBasicSettings_13.xml not found."
        bak_path = path + ".bak"
        if os.path.isfile(bak_path):
            try:
                shutil.copy2(bak_path, path)
                os.remove(bak_path)
                return True, "Restored original GlobalBasicSettings_13.xml from backup."
            except Exception as e:
                return False, f"Failed restoring backup: {e}"
        try:
            with open(path, "r", encoding="utf-8") as f:
                xml_text = f.read()
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "int", "FramerateCap", "60")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "token", "SavedQualityLevel", "0")
            xml_text = ClientSettingsPatcher._set_xml_prop(xml_text, "bool", "ReducedMotion", "false")
            _atomic_write(path, xml_text)
            return True, "Reset GlobalBasicSettings_13.xml to defaults (60 FPS, Auto Graphics)."
        except Exception as e:
            return False, f"Failed resetting GlobalBasicSettings_13.xml: {e}"

    @staticmethod
    def reset_settings(version_dir: str):
        if not version_dir:
            return False, "Roblox installation directory not found."
        path = ClientSettingsPatcher.get_settings_path(version_dir)
        if not os.path.isfile(path):
            return True, "Already at default (no ClientAppSettings.json found)."
        try:
            os.remove(path)
            return True, f"Removed ClientAppSettings.json from {os.path.basename(version_dir)}."
        except Exception as e:
            return False, f"Failed to remove ClientAppSettings.json: {e}"

