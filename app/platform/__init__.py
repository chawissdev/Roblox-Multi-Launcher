"""Platform seam: picks the Windows or macOS backend for each OS-specific service.

Consumers import a service by name from here (``from app.platform import WindowsUtils``) instead of
from a backend module. Names resolve lazily on first use, so importing this package loads nothing.

On Windows (and any OS without its own backend) every name is the very object the app used before
the macOS port, e.g. ``app.system.win_utils.WindowsUtils``: Windows behaviour cannot change. The
Windows modules stay where they are; they guard every Win32 call with ``sys.platform`` and import
cleanly on other systems. macOS backends live in ``app.system.mac``.

The internal key language is Win32 virtual-key codes + ``MOD_*`` bits on every platform, so macros
and hotkeys saved on one OS work on the other; macOS backends translate at the edge.
"""

import importlib
import sys

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# What protects the accounts file when no master password is set, as shown in UI text
# ("protect them with your Windows account"). Windows wording is unchanged by the port.
USER_PROTECTION_NAME = "macOS Keychain" if IS_MAC else "Windows account"

# name -> ((windows_module, attribute), (mac_module, attribute) or None)
# attribute None means "the module itself". A None macOS entry means the Windows module is used
# everywhere (its Win32 calls are no-ops off Windows).
_BACKENDS = {
    "WindowsUtils": (("app.system.win_utils", "WindowsUtils"), ("app.system.mac.window_utils", "MacUtils")),
    "GlobalHotkeyManager": (("app.system.hotkeys", "GlobalHotkeyManager"), ("app.system.mac.hotkeys", "MacHotkeyManager")),
    "SystemMonitor": (("app.system.monitor", "SystemMonitor"), ("app.system.mac.monitor", "MacSystemMonitor")),
    "InputRecorder": (("app.system.input_recorder", "InputRecorder"), ("app.system.mac.input_recorder", "MacInputRecorder")),
    "pick_point_once": (("app.system.input_recorder", "pick_point_once"), ("app.system.mac.input_recorder", "pick_point_once")),
    "DEFAULT_IGNORED_HOTKEYS": (("app.system.input_recorder", "DEFAULT_IGNORED_HOTKEYS"), None),
    "ForegroundInput": (("app.system.bg_input", "ForegroundInput"), ("app.system.mac.input", "MacForegroundInput")),
    "folder_acl": (("app.system.folder_acl", None), ("app.system.mac.folder_perms", None)),
    "user_protect": (("app.core.dpapi", None), ("app.core.keychain", None)),
    "single_instance": (("app.system.single_instance", None), ("app.system.mac.single_instance", None)),
}


def feature_unavailable(win_utils, feature: str) -> str:
    """Why `feature` ("multi_instance", "fix_773", "trim_ram", "background_input") cannot work here.

    Returns "" when it can (always on Windows: WindowsUtils has no `unsupported_features`). Test mocks
    that answer every attribute are treated as supporting everything.
    """
    features = getattr(win_utils, "unsupported_features", None)
    if not isinstance(features, dict):
        return ""
    message = features.get(feature, "")
    return message if isinstance(message, str) else ""


def backend_source(name: str) -> tuple:
    """(module, attribute) that `name` resolves to on this OS."""
    win, mac = _BACKENDS[name]
    return mac if (IS_MAC and mac is not None) else win


def __getattr__(name: str):
    if name not in _BACKENDS:
        raise AttributeError(f"module 'app.platform' has no attribute {name!r}")
    module_name, attr = backend_source(name)
    module = importlib.import_module(module_name)
    value = module if attr is None else getattr(module, attr)
    globals()[name] = value  # resolve once
    return value


def __dir__():
    return sorted(list(globals()) + list(_BACKENDS))
