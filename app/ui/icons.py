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

# 14x14 compact / Ultra-Mini icon (bottom-right inset frame)
_MINI_MODE_GRID = [
    "..............",
    ".############.",
    ".#..........#.",
    ".#..........#.",
    ".#..........#.",
    ".#..........#.",
    ".#.....#####..",
    ".#.....#####..",
    ".#.....#####..",
    ".#.....#####..",
    ".#.....#####..",
    ".#..........#.",
    ".############.",
    "..............",
]

# 14x14 expand-to-normal icon (diagonal outward arrows)
_EXPAND_MODE_GRID = [
    "..............",
    ".......######.",
    ".........####.",
    "........##.##.",
    ".......##...#.",
    "......##....#.",
    ".....##.......",
    "....##........",
    ".#.##.........",
    ".###..........",
    ".####.........",
    ".######.......",
    "..............",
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


def make_mini_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 14x14 Ultra-Mini toggle icon tinted to `color`."""
    return _render_grid_icon(master, _MINI_MODE_GRID, color)


def make_expand_icon(master, color: str) -> tk.PhotoImage:
    """Create a crisp 14x14 Expand-to-Normal toggle icon tinted to `color`."""
    return _render_grid_icon(master, _EXPAND_MODE_GRID, color)


def make_app_icon(master) -> tk.PhotoImage:
    """Create a crisp 16x16 dark-blue geometric multi-window app icon (replaces default Tk feather)."""
    palette = {
        "B": "#1e3a8a",
        "b": "#2563eb",
        "s": "#38bdf8",
        "w": "#f1f5f9",
        "d": "#111318",
    }
    grid = [
        "..BBBBBBBBBBBB..",
        ".BbbbbbbbbbbbbB.",
        "BbbssssssssssbbB",
        "BbbsddddddddsbbB",
        "BbbsddddddddsbbB",
        "BbbwwwwwwwddsbbB",
        "BbbwwwwwwwddsbbB",
        "BbbwdddddwdssbbB",
        "BbbwdddddwsssbbB",
        "BbbwdddddwbbbbbB",
        "BbbwdddddwbbbbbB",
        "BbbwdddddwbbbbbB",
        "BbbwwwwwwwbbbbbB",
        "BbbbbbbbbbbbbbbB",
        ".BbbbbbbbbbbbbB.",
        "..BBBBBBBBBBBB..",
    ]
    img = tk.PhotoImage(master=master, width=16, height=16)
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            col = palette.get(ch)
            if col:
                img.put(col, to=(x, y, x + 1, y + 1))
    return img
