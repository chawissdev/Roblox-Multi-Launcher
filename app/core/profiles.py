"""One-click performance profiles.

A profile is just a bundle of values for settings the launcher already has
(FPS cap, lowest graphics, potato FFlags, mute, auto-trim). Applying a profile
sets those toggles; changing any toggle by hand turns the profile into "Custom".
"""

from dataclasses import dataclass, field

# Settings keys a profile controls (same keys as in accounts.enc.json "settings").
PROFILE_KEYS = ("fps_enabled", "fps_value", "low_gfx", "potato_fflags", "mute_volume", "auto_trim_10m")


@dataclass(frozen=True)
class Profile:
    label: str
    hint: str
    settings: dict = field(default_factory=dict)
    # One-shot action: switch Roblox graphics quality back to "Automatic" when applied.
    auto_graphics: bool = False


PROFILES = {
    "eco": Profile(
        label="Eco",
        hint="AFK / many clients",
        settings={
            "fps_enabled": True,
            "fps_value": "30",
            "low_gfx": True,
            "potato_fflags": True,
            "mute_volume": True,
            "auto_trim_10m": True,
        },
    ),
    "balanced": Profile(
        label="Balanced",
        hint="Everyday play",
        settings={
            "fps_enabled": True,
            "fps_value": "60",
            "low_gfx": True,
            "potato_fflags": False,
            "mute_volume": False,
            "auto_trim_10m": True,
        },
    ),
    "max": Profile(
        label="Max",
        hint="Main client, full quality",
        settings={
            "fps_enabled": True,
            "fps_value": "240",
            "low_gfx": False,
            "potato_fflags": False,
            "mute_volume": False,
            "auto_trim_10m": False,
        },
        auto_graphics=True,
    ),
}

PROFILE_ORDER = ("eco", "balanced", "max")


def profile_settings(key: str) -> dict:
    """Return a fresh copy of the settings a profile applies. Raises KeyError if unknown."""
    return dict(PROFILES[key].settings)


def _normalize(name: str, value):
    if name == "fps_value":
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None
    return bool(value)


def detect_profile(settings: dict):
    """Return the profile key whose values all match `settings`, or None for "Custom"."""
    if not all(k in settings for k in PROFILE_KEYS):
        return None
    current = {k: _normalize(k, settings[k]) for k in PROFILE_KEYS}
    if current["fps_value"] is None:
        return None
    for key in PROFILE_ORDER:
        wanted = {k: _normalize(k, v) for k, v in PROFILES[key].settings.items()}
        if current == wanted:
            return key
    return None
