"""Application constants, paths, and theme configuration."""

import os

APP_TITLE = "Roblox Multi-Account Launcher"
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_FILE = os.path.join(BASE_DIR, "accounts.enc.json")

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
    "blue_soft": "#1d4ed8",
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
    "amber": "#d97706",
    "amber_fg": "#fbbf24",
    "status_bg": "#0c0e13",
}

WINDOW_NORMAL_SIZE = (700, 440)
WINDOW_NORMAL_MIN = (580, 360)
WINDOW_MINI_SIZE = (380, 320)
WINDOW_MINI_MIN = (320, 240)
