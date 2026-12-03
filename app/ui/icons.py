"""Crisp pure-Tkinter pixel icons (zero external dependencies, native transparency)."""

import tkinter as tk

# 14x14 overlapping windows icon (Multi-Roblox / Multi-Instance)
_MULTI_WINDOWS_GRID = [
    "..............",
    "....#########.",
    "....#########.",
    "....#.......#.",
    "....#.......#.",
    ".########...#.",
    ".########...#.",
    ".#......#...#.",
    ".#......#####.",
    ".#......#.....",
    ".#......#.....",
    ".#......#.....",
    ".########.....",
    "..............",
]

# 15x14 minimal eye icon (Auto-Relaunch Watcher)
_WATCHER_EYE_GRID = [
    "...............",
    "...............",
    ".....#####.....",
    "...##.....##...",
    "..#.........#..",
    ".#....###....#.",
    "#....#####....#",
    "#....##.##....#",
    ".#....###....#.",
    "..#.........#..",
    "...##.....##...",
    ".....#####.....",
    "...............",
    "...............",
]

# 14x14 minimal 3-bar usage chart icon (System & Per-Account Monitor)
_MONITOR_BARS_GRID = [
    "..............",
    "..............",
    ".........##...",
    ".........##...",
    ".........##...",
    ".....##..##...",
    ".....##..##...",
    ".....##..##...",
    ".##..##..##...",
    ".##..##..##...",
    ".##..##..##...",
    ".##..##..##...",
    ".############.",
    "..............",
]


# 14x14 minimal lightning-bolt icon (Macro System)
_MACRO_BOLT_GRID = [
    "..............",
    ".......####...",
    "......####....",
    ".....####.....",
    "....####......",
    "...#########..",
    "...#########..",
    "......####....",
    ".....####.....",
    "....####......",
    "...####.......",
    "..####........",
    "..##..........",
    "..............",
]


def _render_grid_icon(master, grid: list, color: str) -> tk.PhotoImage:
    """Render an ASCII pixel grid onto a transparent tk.PhotoImage."""
    height = len(grid)
    width = len(grid[0]) if height else 0
    img = tk.PhotoImage(master=master, width=width, height=height)
    for y, row in enumerate(grid):
        x = 0
        while x < width:
            if row[x] == "#":
                start = x
                while x < width and row[x] == "#":
                    x += 1
                img.put(color, to=(start, y, x, y + 1))
            else:
                x += 1
    return img


def make_multi_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 14x14 Multi-Window icon tinted to `color`."""
    return _render_grid_icon(master, _MULTI_WINDOWS_GRID, color)


def make_watcher_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 15x14 Watcher Eye icon tinted to `color`."""
    return _render_grid_icon(master, _WATCHER_EYE_GRID, color)


def make_monitor_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 14x14 Usage Monitor bar-chart icon tinted to `color`."""
    return _render_grid_icon(master, _MONITOR_BARS_GRID, color)


def make_macro_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 14x14 Macro lightning icon tinted to `color`."""
    return _render_grid_icon(master, _MACRO_BOLT_GRID, color)
