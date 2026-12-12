"""Keyboard-shortcut and mouse-button helpers that work on Windows and macOS, under any layout.

- Shortcuts use Ctrl on Windows and Command on macOS (`SHORTCUT_MOD`, `SHORTCUT_STATE`).
- `shortcut_key(event)` reads the physical key, not the keysym, so Ctrl/Cmd+C, V, X, A and 1-5 keep
  working with a Thai (or any non-Latin) layout. On Windows Tk's `event.keycode` is the Win32 VK
  code (67 = C ...); on macOS it packs the Mac virtual keycode (see app.system.mac.keycodes).
- `bind_right_click` binds Button-3 on Windows (exactly as before); on macOS also Button-2 (Tk 8.6
  Aqua reports the right button as 2) and Control-click (one-button trackpads).

On Windows every value here equals what the code used before the macOS port.
"""

import sys

IS_MAC = sys.platform == "darwin"

SHORTCUT_MOD = "Command" if IS_MAC else "Control"
SHORTCUT_LABEL = "Cmd" if IS_MAC else "Ctrl"  # as written in tooltips and menus ("Ctrl+C")
# Tk event.state bit for that modifier: Control = 0x4; on Aqua, Command is reported as Mod1 = 0x8.
SHORTCUT_STATE = 0x0008 if IS_MAC else 0x0004
SHIFT_STATE = 0x0001

# Win32 VK -> shortcut character, for the keys the app uses as shortcuts.
_WIN_SHORTCUT_VKS = {65: "a", 67: "c", 86: "v", 88: "x", **{0x30 + d: str(d) for d in range(10)}}


def _vk_of(event, platform: str) -> int:
    kc = int(getattr(event, "keycode", 0) or 0)
    if platform == "darwin":
        from app.system.mac.keycodes import vk_from_tk_keycode

        return vk_from_tk_keycode(kc) or 0
    return kc


def shortcut_key(event, platform: str | None = None) -> str:
    """'a', 'c', 'v', 'x' or '0'-'9' for the physical key of a KeyPress event, else ''."""
    return _WIN_SHORTCUT_VKS.get(_vk_of(event, platform or sys.platform), "")


def has_shortcut_mod(event) -> bool:
    return bool(int(getattr(event, "state", 0) or 0) & SHORTCUT_STATE)


def shortcut_sequence(detail: str = "KeyPress") -> str:
    """'<Control-KeyPress>' on Windows, '<Command-KeyPress>' on macOS."""
    return f"<{SHORTCUT_MOD}-{detail}>"


def right_click_sequences(platform: str | None = None) -> tuple:
    if (platform or sys.platform) == "darwin":
        return ("<Button-2>", "<Button-3>", "<Control-Button-1>")
    return ("<Button-3>",)


def bind_right_click(widget, handler, add=None) -> None:
    """Bind the context-menu click: Button-3 on Windows; Button-2/Button-3/Control-click on macOS."""
    for seq in right_click_sequences():
        widget.bind(seq, handler, add=add)
