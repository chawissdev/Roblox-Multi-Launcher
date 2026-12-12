"""Where things live on macOS: browsers, the Roblox app, its settings and logs.

Roblox locations come from community sources, not official docs (see docs/mac-port-plan.md, Phase 2):
- the client is /Applications/Roblox.app (or ~/Applications), executable Contents/MacOS/RobloxPlayer;
- ClientAppSettings.json goes in Roblox.app/Contents/MacOS/ClientSettings/;
- client logs are written to ~/Library/Logs/Roblox/.
"""

import os

OPEN = "/usr/bin/open"  # full path: never a planted `open` from the current folder

# (display name, bundle name, executable inside Contents/MacOS). The display names match the
# Windows finder, so the CDP code picks the same private-window flag ("edge" -> --inprivate).
BROWSERS = (
    ("Google Chrome", "Google Chrome.app", "Google Chrome"),
    ("Microsoft Edge", "Microsoft Edge.app", "Microsoft Edge"),
    ("Brave", "Brave Browser.app", "Brave Browser"),
)

ROBLOX_APP = "Roblox.app"
ROBLOX_PLAYER_EXE = "RobloxPlayer"


def application_dirs(home: str | None = None) -> list:
    home = home or os.path.expanduser("~")
    return ["/Applications", os.path.join(home, "Applications")]


def find_browser(home: str | None = None):
    """Locate an installed Chromium-based browser. Returns (name, executable path) or (None, None)."""
    for name, bundle, exe in BROWSERS:
        for apps in application_dirs(home):
            path = os.path.join(apps, bundle, "Contents", "MacOS", exe)
            if os.path.isfile(path):
                return name, path
    return None, None


def roblox_app_paths(home: str | None = None) -> list:
    """Installed Roblox.app bundles, /Applications first."""
    out = []
    for apps in application_dirs(home):
        app = os.path.join(apps, ROBLOX_APP)
        if os.path.isfile(os.path.join(app, "Contents", "MacOS", ROBLOX_PLAYER_EXE)):
            out.append(app)
    return out


def roblox_client_dirs(home: str | None = None) -> list:
    """The macOS counterpart of the Windows `Versions/version-*` folders: each Roblox.app's
    Contents/MacOS folder, which holds RobloxPlayer and (when used) ClientSettings/."""
    return [os.path.join(app, "Contents", "MacOS") for app in roblox_app_paths(home)]


def roblox_support_dir(home: str | None = None) -> str:
    return os.path.join(home or os.path.expanduser("~"), "Library", "Roblox")


def global_basic_settings_path(home: str | None = None) -> str:
    """GlobalBasicSettings_13.xml: the first one that exists, else the most likely location."""
    home = home or os.path.expanduser("~")
    candidates = (
        os.path.join(roblox_support_dir(home), "GlobalBasicSettings_13.xml"),
        os.path.join(home, "Library", "Application Support", "Roblox", "GlobalBasicSettings_13.xml"),
    )
    for p in candidates:
        if os.path.isfile(p):
            return p
    return candidates[0]


def roblox_logs_dir(home: str | None = None) -> str:
    return os.path.join(home or os.path.expanduser("~"), "Library", "Logs", "Roblox")
