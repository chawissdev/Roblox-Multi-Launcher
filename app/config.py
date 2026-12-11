"""Application constants, paths, and theme configuration."""

import os
import sys

APP_TITLE = "Roblox Multi-Account Launcher"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_data_dir(argv=None, env=None) -> str:
    """Resolve data directory from CLI `--data-dir`, env `RML_DATA_DIR`, or `BASE_DIR`."""
    args = list(sys.argv[1:] if argv is None else argv)
    env_map = os.environ if env is None else env
    override = ""
    for i, token in enumerate(args):
        if token.startswith("--data-dir="):
            override = token.split("=", 1)[1].strip()
            break
        if token == "--data-dir" and i + 1 < len(args):
            override = args[i + 1].strip()
            break
    if not override:
        override = str(env_map.get("RML_DATA_DIR", "") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return BASE_DIR


DATA_DIR = resolve_data_dir()
DATA_FILE = os.path.join(DATA_DIR, "accounts.enc.json")
MACROS_FILE = os.path.join(DATA_DIR, "macros.json")
MACRO_DEBUG_LOG = os.path.join(DATA_DIR, "macro_debug.log")
ERROR_LOG = os.path.join(DATA_DIR, "error.log")


def configure_data_dir(data_dir: str) -> str:
    """Re-point module data paths (`DATA_DIR`, `DATA_FILE`, `MACROS_FILE`, `MACRO_DEBUG_LOG`, `ERROR_LOG`)."""
    global DATA_DIR, DATA_FILE, MACROS_FILE, MACRO_DEBUG_LOG, ERROR_LOG
    resolved = os.path.abspath(os.path.expanduser(data_dir)) if data_dir else BASE_DIR
    DATA_DIR = resolved
    DATA_FILE = os.path.join(DATA_DIR, "accounts.enc.json")
    MACROS_FILE = os.path.join(DATA_DIR, "macros.json")
    MACRO_DEBUG_LOG = os.path.join(DATA_DIR, "macro_debug.log")
    ERROR_LOG = os.path.join(DATA_DIR, "error.log")
    return resolved

# Compact Minimal Dark Theme (inspired by modern dark utility apps)
THEME = {
    "bg": "#111318",
    "card": "#171a22",
    "surface": "#1f232e",
    "surface_alt": "#282d3b",
    "border": "#262b38",
    "fg": "#f1f5f9",
    "fg_dim": "#94a3b8",
    "fg_muted": "#64748b",
    "blue": "#2563eb",
    "sky": "#38bdf8",
    "green": "#16a34a",
    "green_dark": "#15803d",
    "green_fg": "#4ade80",
    "red": "#dc2626",
    "red_dark": "#7f1d1d",
    "red_fg": "#f87171",
    "teal": "#0f766e",
    "purple": "#6d28d9",
    "purple_fg": "#c4b5fd",
    "amber_fg": "#fbbf24",
    "status_bg": "#0c0e13",
    # Text & accents (values match the literals previously scattered through app/ui)
    "white": "#ffffff",
    "fg_bright": "#f8fafc",
    "slate_light": "#cbd5e1",
    "ink": "#111827",
    # Deep fills for "on" pills and accent buttons
    "green_deep": "#166534",
    "purple_deep": "#5b21b6",
    "blue_deep": "#1e3a8a",
    "sky_deep": "#0369a1",
    "amber_deep": "#b45309",
    # Soft tints for icons/text drawn on deep fills
    "green_soft": "#bbf7d0",
    "purple_soft": "#ede9fe",
    "amber_soft": "#fef3c7",
    "sky_soft": "#e0f2fe",
    "blue_soft": "#dbeafe",
}

# Typography: every widget font comes from here (no inline ("Segoe UI", n) tuples in app/ui).
FONT_FAMILY = "Segoe UI"
MONO_FAMILY = "Consolas"


def ui_font(size: int, weight: str = "normal") -> tuple:
    """Font tuple for dynamic sizes/weights; prefer the named FONTS entries when one fits."""
    return (FONT_FAMILY, size, weight) if weight != "normal" else (FONT_FAMILY, size)


FONTS = {
    "xs": ui_font(7),
    "xs_bold": ui_font(7, "bold"),
    "sm": ui_font(8),
    "sm_bold": ui_font(8, "bold"),
    "base": ui_font(9),
    "md": ui_font(10),
    "lg_bold": ui_font(12, "bold"),
    "title": ui_font(13, "bold"),
    "mono": (MONO_FAMILY, 8),
}

WINDOW_NORMAL_SIZE = (660, 520)
WINDOW_NORMAL_MIN = (560, 360)
WINDOW_MINI_SIZE = (380, 320)
WINDOW_MINI_MIN = (320, 240)
