"""Pure data models, validation, and key/hotkey mapping for the Macro System."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = 1

VALID_DELIVERY_MODES = ("background", "foreground")
VALID_TARGET_SCOPES = ("all", "checked", "accounts", "active_roblox")
VALID_COORD_MODES = ("relative", "pixel")
VALID_LOOP_MODES = ("once", "count", "infinite")
VALID_SCHEDULE_MODES = ("interval", "daily")
VALID_MOUSE_BUTTONS = ("left", "right", "middle")

VALID_STEP_TYPES = (
    "key_tap",
    "key_down",
    "key_up",
    "key_combo",
    "type_text",
    "mouse_click",
    "mouse_down",
    "mouse_up",
    "mouse_move",
    "mouse_wheel",
    "wait",
    "loop_start",
    "loop_end",
)

MIN_SPEED = 0.5
MAX_SPEED = 4.0
MIN_INTERVAL_SEC = 5
MAX_INTERVAL_SEC = 7 * 24 * 60 * 60  # 7 days
MAX_DELAY_MS = 24 * 60 * 60 * 1000   # 24 hours
MAX_LOOP_COUNT = 100_000
MAX_CLICKS = 100

# Win32 RegisterHotKey modifier flags
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Extended virtual-key codes (require bit 24 set in WM_KEYDOWN/WM_KEYUP lParam
# and KEYEVENTF_EXTENDEDKEY in SendInput).
EXTENDED_VKS = frozenset(
    {
        0x21,  # PageUp
        0x22,  # PageDown
        0x23,  # End
        0x24,  # Home
        0x25,  # Left
        0x26,  # Up
        0x27,  # Right
        0x28,  # Down
        0x2C,  # PrintScreen
        0x2D,  # Insert
        0x2E,  # Delete
        0x5B,  # LWin
        0x5C,  # RWin
        0x5D,  # Apps
        0x6F,  # NumpadDivide
        0x90,  # NumLock
        0xA3,  # RCtrl
        0xA5,  # RAlt
    }
)

_CANONICAL_VK_TO_NAME: dict[int, str] = {
    0x08: "Backspace",
    0x09: "Tab",
    0x0D: "Enter",
    0x10: "Shift",
    0x11: "Ctrl",
    0x12: "Alt",
    0x13: "Pause",
    0x14: "CapsLock",
    0x1B: "Esc",
    0x20: "Space",
    0x21: "PageUp",
    0x22: "PageDown",
    0x23: "End",
    0x24: "Home",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
    0x2C: "PrintScreen",
    0x2D: "Insert",
    0x2E: "Delete",
    0x5B: "LWin",
    0x5C: "RWin",
    0x6A: "NumpadMultiply",
    0x6B: "NumpadAdd",
    0x6D: "NumpadSubtract",
    0x6E: "NumpadDecimal",
    0x6F: "NumpadDivide",
    0x90: "NumLock",
    0x91: "ScrollLock",
    0xA0: "LShift",
    0xA1: "RShift",
    0xA2: "LCtrl",
    0xA3: "RCtrl",
    0xA4: "LAlt",
    0xA5: "RAlt",
    0xBA: ";",
    0xBB: "=",
    0xBC: ",",
    0xBD: "-",
    0xBE: ".",
    0xBF: "/",
    0xC0: "`",
    0xDB: "[",
    0xDC: "\\",
    0xDD: "]",
    0xDE: "'",
}

for _c in range(ord("A"), ord("Z") + 1):
    _CANONICAL_VK_TO_NAME[_c] = chr(_c)
for _d in range(ord("0"), ord("9") + 1):
    _CANONICAL_VK_TO_NAME[_d] = chr(_d)
for _n in range(1, 25):
    _CANONICAL_VK_TO_NAME[0x6F + _n] = f"F{_n}"
for _n in range(10):
    _CANONICAL_VK_TO_NAME[0x60 + _n] = f"Numpad{_n}"

_NAME_TO_VK: dict[str, int] = {name.lower(): vk for vk, name in _CANONICAL_VK_TO_NAME.items()}
_NAME_TO_VK.update(
    {
        "return": 0x0D,
        "escape": 0x1B,
        "back": 0x08,
        "control": 0x11,
        "menu": 0x12,
        "win": 0x5B,
        "pgup": 0x21,
        "pgdn": 0x22,
        "ins": 0x2D,
        "del": 0x2E,
        "spacebar": 0x20,
        " ": 0x20,
        "minus": 0xBD,
        "equal": 0xBB,
        "equals": 0xBB,
        "plus": 0xBB,
        "comma": 0xBC,
        "period": 0xBE,
        "slash": 0xBF,
        "backslash": 0xDC,
        "semicolon": 0xBA,
        "quote": 0xDE,
        "grave": 0xC0,
        "backtick": 0xC0,
        "lbracket": 0xDB,
        "rbracket": 0xDD,
    }
)

_MOD_TOKENS: dict[str, int] = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
}


def vk_from_name(name: str | int) -> int:
    """Resolve a human key name (e.g. 'W', 'Space', 'F11', '0x57') to a Win32 VK code."""
    if isinstance(name, int) and not isinstance(name, bool):
        if 1 <= name <= 0xFE:
            return name
        raise ValueError(f"Invalid virtual-key code: {name}")
    if not isinstance(name, str):
        raise ValueError(f"Invalid key name: {name!r}")
    raw = name.strip()
    if not raw:
        raise ValueError("Key name cannot be empty.")
    low = raw.lower()
    if low in _NAME_TO_VK:
        return _NAME_TO_VK[low]
    if low.startswith("0x"):
        try:
            vk = int(low, 16)
        except ValueError as exc:
            raise ValueError(f"Invalid hex key code: {name!r}") from exc
        if 1 <= vk <= 0xFE:
            return vk
    if low.startswith("vk_") and low[3:].isdigit():
        vk = int(low[3:])
        if 1 <= vk <= 0xFE:
            return vk
    raise ValueError(f"Unknown key name: {name!r}")


def name_from_vk(vk: int) -> str:
    """Convert a Win32 virtual-key code back to a canonical display name."""
    if not isinstance(vk, int) or isinstance(vk, bool) or not (1 <= vk <= 0xFE):
        raise ValueError(f"Invalid virtual-key code: {vk!r}")
    return _CANONICAL_VK_TO_NAME.get(vk, f"VK_{vk}")


def parse_hotkey(hotkey_str: str) -> tuple[int, int]:
    """Parse a hotkey string such as 'F11' or 'Ctrl+Shift+F12' into (modifiers, vk_code)."""
    if not isinstance(hotkey_str, str) or not hotkey_str.strip():
        raise ValueError("Hotkey string cannot be empty.")
    parts = [p.strip() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Invalid hotkey: {hotkey_str!r}")
    mods = 0
    key_part = parts[-1]
    for token in parts[:-1]:
        mod = _MOD_TOKENS.get(token.lower())
        if mod is None:
            raise ValueError(f"Unknown hotkey modifier {token!r} in {hotkey_str!r}")
        mods |= mod
    if key_part.lower() in _MOD_TOKENS:
        raise ValueError(f"Hotkey must end with a non-modifier key: {hotkey_str!r}")
    vk = vk_from_name(key_part)
    return mods, vk


def format_hotkey(modifiers: int, vk: int) -> str:
    """Format (modifiers, vk_code) into a canonical string such as 'Ctrl+Shift+F12'."""
    parts = []
    if modifiers & MOD_CONTROL:
        parts.append("Ctrl")
    if modifiers & MOD_ALT:
        parts.append("Alt")
    if modifiers & MOD_SHIFT:
        parts.append("Shift")
    if modifiers & MOD_WIN:
        parts.append("Win")
    parts.append(name_from_vk(vk))
    return "+".join(parts)


# Virtual keys safe to register globally without a modifier (won't hijack typing or Roblox movement)
SAFE_BARE_HOTKEY_VKS = frozenset(
    {
        *range(0x70, 0x88),  # F1..F24
        *range(0x60, 0x70),  # Numpad0..9 + Numpad operators
        0x13,  # Pause
        0x2C,  # PrintScreen
        0x2D,  # Insert
        0x91,  # ScrollLock
    }
)


def is_safe_global_hotkey(hotkey_str: str) -> tuple[bool, str]:
    """Check whether `hotkey_str` is safe for Win32 RegisterHotKey without hijacking normal keys.

    Bare keys like W/E/Space/Esc swallow input system-wide and also trigger on injected SendInput.
    Returns `(is_safe, reason_message)`.
    """
    if not hotkey_str or not str(hotkey_str).strip():
        return True, ""
    try:
        mods, vk = parse_hotkey(hotkey_str)
    except ValueError as exc:
        return False, str(exc)
    if mods not in (0, MOD_SHIFT) or vk in SAFE_BARE_HOTKEY_VKS:
        return True, ""
    canonical = format_hotkey(mods, vk)
    if mods == MOD_SHIFT:
        return (
            False,
            f"'{canonical}' uses Shift alone on a normal key; add Ctrl or Alt (or use F1–F24 / Numpad) "
            f"so capital letters and Shift-movement still work.",
        )
    return (
        False,
        f"'{canonical}' needs Ctrl or Alt (or use F1–F24, Numpad, Pause, Insert, ScrollLock) "
        f"so it won't block normal typing or self-trigger during playback.",
    )


_VK_TO_MOD_BIT: dict[int, int] = {
    0x10: MOD_SHIFT,
    0xA0: MOD_SHIFT,
    0xA1: MOD_SHIFT,
    0x11: MOD_CONTROL,
    0xA2: MOD_CONTROL,
    0xA3: MOD_CONTROL,
    0x12: MOD_ALT,
    0xA4: MOD_ALT,
    0xA5: MOD_ALT,
    0x5B: MOD_WIN,
    0x5C: MOD_WIN,
}


def find_hotkey_step_collisions(
    steps: list["MacroStep"],
    hotkeys: list[str] | set[str],
    *,
    relaxed_hotkeys: list[str] | set[str] | None = None,
) -> list[str]:
    """Return hotkeys from `hotkeys` / `relaxed_hotkeys` triggered by injected key steps in `steps`.

    Simulates up to 2 passes of inner `loop_start`/`loop_end` blocks so modifiers left held across
    a loop boundary are detected, and matches single-extra-modifier aliases for `relaxed_hotkeys`.
    """
    exact_parsed: dict[tuple[int, int], str] = {}
    for hk in hotkeys or ():
        if not hk:
            continue
        try:
            mods, vk = parse_hotkey(hk)
            exact_parsed[(mods, vk)] = format_hotkey(mods, vk)
        except ValueError:
            continue
    relaxed_parsed: list[tuple[int, int, str]] = []
    for hk in relaxed_hotkeys or ():
        if not hk:
            continue
        try:
            mods, vk = parse_hotkey(hk)
            relaxed_parsed.append((mods, vk, format_hotkey(mods, vk)))
        except ValueError:
            continue
    if not exact_parsed and not relaxed_parsed:
        return []

    hits: list[str] = []
    seen_hits: set[str] = set()
    held_mod_vks: set[int] = set()
    relaxed_extra_bits = (0, MOD_ALT, MOD_CONTROL, MOD_SHIFT)

    def _current_mods() -> int:
        m = 0
        for mv in held_mod_vks:
            m |= _VK_TO_MOD_BIT.get(mv, 0)
        return m

    def _record_hit(label: str) -> None:
        if label not in seen_hits:
            seen_hits.add(label)
            hits.append(label)

    def _check(mods: int, vk: int) -> None:
        label = exact_parsed.get((mods, vk))
        if label:
            _record_hit(label)
        for base_mods, base_vk, rlabel in relaxed_parsed:
            if vk == base_vk and (mods & base_mods) == base_mods:
                extra = mods & ~base_mods
                if extra in relaxed_extra_bits:
                    _record_hit(rlabel)

    try:
        jump_map = build_loop_jump_map(steps)
    except ValueError:
        jump_map = {}

    loop_rem: dict[int, int] = {}
    pc = 0
    max_iters = max(1000, len(steps) * 4)
    iters = 0
    while pc < len(steps) and iters < max_iters:
        iters += 1
        step = steps[pc]
        t = step.type
        p = step.params
        if t == "loop_start":
            count = int(p.get("count", 1))
            if count == 0 and pc in jump_map:
                pc = jump_map[pc] + 1
                continue
            loop_rem[pc] = min(count, 2)
            pc += 1
            continue
        if t == "loop_end":
            start_pc = jump_map.get(pc)
            if start_pc is not None and loop_rem.get(start_pc, 1) > 1:
                loop_rem[start_pc] -= 1
                pc = start_pc + 1
            else:
                if start_pc is not None:
                    loop_rem.pop(start_pc, None)
                pc += 1
            continue
        if t == "key_down":
            vk = vk_from_name(p["key"])
            if vk in _VK_TO_MOD_BIT:
                held_mod_vks.add(vk)
            else:
                _check(_current_mods(), vk)
        elif t == "key_up":
            vk = vk_from_name(p["key"])
            held_mod_vks.discard(vk)
        elif t == "key_tap":
            vk = vk_from_name(p["key"])
            if vk not in _VK_TO_MOD_BIT:
                _check(_current_mods(), vk)
        elif t == "key_combo":
            combo_mods = _current_mods()
            non_mod_vks: list[int] = []
            for k in p["keys"]:
                vk = vk_from_name(k)
                bit = _VK_TO_MOD_BIT.get(vk, 0)
                if bit:
                    combo_mods |= bit
                else:
                    non_mod_vks.append(vk)
            for vk in non_mod_vks:
                _check(combo_mods, vk)
        pc += 1
    return hits


def clamp_unit(val: float) -> float:
    """Clamp a relative coordinate into [0.0, 1.0]."""
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"Relative coordinate must be finite, got {val!r}")
    return max(0.0, min(1.0, f))


def _require_non_neg_int(
    val: Any,
    field_name: str,
    default: int = 0,
    *,
    max_val: int | None = None,
) -> int:
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a number, got {val!r}")
    if isinstance(val, float) and not math.isfinite(val):
        raise ValueError(f"{field_name} must be finite, got {val!r}")
    iv = int(round(val))
    if iv < 0:
        raise ValueError(f"{field_name} must be >= 0, got {val!r}")
    if max_val is not None and iv > max_val:
        raise ValueError(f"{field_name} must be <= {max_val}, got {val!r}")
    return iv


def _require_int(val: Any, field_name: str, default: int = 0) -> int:
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a number, got {val!r}")
    if isinstance(val, float) and not math.isfinite(val):
        raise ValueError(f"{field_name} must be finite, got {val!r}")
    return int(round(val))


def validate_daily_time(time_str: str) -> str:
    """Validate and normalize 'HH:MM' 24-hour clock string."""
    if not isinstance(time_str, str):
        raise ValueError(f"daily_time must be a string 'HH:MM', got {time_str!r}")
    raw = time_str.strip()
    parts = raw.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(f"Invalid daily_time {time_str!r}; expected 'HH:MM'.")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"daily_time out of range: {time_str!r}")
    return f"{hh:02d}:{mm:02d}"


@dataclass
class MacroStep:
    """Single executable action inside a macro."""

    type: str
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        self.params = self._validate_and_normalize(self.type, dict(self.params or {}))

    @staticmethod
    def _validate_and_normalize(step_type: str, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(step_type, str) or step_type not in VALID_STEP_TYPES:
            raise ValueError(f"Unknown macro step type: {step_type!r}")

        if step_type in ("key_tap", "key_down", "key_up"):
            key = params.get("key")
            vk = vk_from_name(key)
            out: dict[str, Any] = {"key": name_from_vk(vk)}
            if step_type == "key_tap":
                out["hold_ms"] = _require_non_neg_int(
                    params.get("hold_ms"), "hold_ms", 40, max_val=MAX_DELAY_MS
                )
            return out

        if step_type == "key_combo":
            keys = params.get("keys")
            if not isinstance(keys, list) or not keys:
                raise ValueError("key_combo requires a non-empty 'keys' list.")
            norm_keys = [name_from_vk(vk_from_name(k)) for k in keys]
            return {
                "keys": norm_keys,
                "hold_ms": _require_non_neg_int(
                    params.get("hold_ms"), "hold_ms", 40, max_val=MAX_DELAY_MS
                ),
            }

        if step_type == "type_text":
            text = params.get("text", "")
            if not isinstance(text, str):
                raise ValueError("type_text 'text' must be a string.")
            return {
                "text": text,
                "interval_ms": _require_non_neg_int(
                    params.get("interval_ms"), "interval_ms", 20, max_val=MAX_DELAY_MS
                ),
            }

        if step_type in ("mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_wheel"):
            out = {
                "x": _require_int(params.get("x"), "x", 0),
                "y": _require_int(params.get("y"), "y", 0),
                "rx": clamp_unit(params.get("rx", 0.5)),
                "ry": clamp_unit(params.get("ry", 0.5)),
            }
            if step_type in ("mouse_click", "mouse_down", "mouse_up"):
                button = str(params.get("button", "left")).lower()
                if button not in VALID_MOUSE_BUTTONS:
                    raise ValueError(f"Invalid mouse button: {button!r}")
                out["button"] = button
            if step_type == "mouse_click":
                clicks = _require_non_neg_int(
                    params.get("clicks"), "clicks", 1, max_val=MAX_CLICKS
                )
                if clicks < 1:
                    raise ValueError("mouse_click 'clicks' must be >= 1.")
                out["clicks"] = clicks
                out["hold_ms"] = _require_non_neg_int(
                    params.get("hold_ms"), "hold_ms", 40, max_val=MAX_DELAY_MS
                )
            if step_type == "mouse_wheel":
                out["delta"] = _require_int(params.get("delta"), "delta", 120)
            return out

        if step_type == "wait":
            return {
                "ms": _require_non_neg_int(params.get("ms"), "ms", 100, max_val=MAX_DELAY_MS),
                "jitter_ms": _require_non_neg_int(
                    params.get("jitter_ms"), "jitter_ms", 0, max_val=MAX_DELAY_MS
                ),
            }

        if step_type == "loop_start":
            return {
                "count": _require_non_neg_int(
                    params.get("count"), "count", 1, max_val=MAX_LOOP_COUNT
                )
            }

        # loop_end
        return {}

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"type": self.type}
        data.update(self.params)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MacroStep":
        if not isinstance(data, dict):
            raise ValueError(f"Macro step must be a dict, got {type(data).__name__}")
        if "type" not in data:
            raise ValueError("Macro step missing required 'type' field.")
        step_type = data["type"]
        params = {k: v for k, v in data.items() if k != "type"}
        return cls(type=step_type, params=params)

    def summary(self) -> str:
        """Short human-readable description for Step Editor table."""
        t = self.type
        p = self.params
        if t == "key_tap":
            return f"{p['key']} ({p['hold_ms']} ms)"
        if t in ("key_down", "key_up"):
            return p["key"]
        if t == "key_combo":
            return "+".join(p["keys"]) + f" ({p['hold_ms']} ms)"
        if t == "type_text":
            txt = p["text"]
            preview = txt if len(txt) <= 24 else txt[:23] + "…"
            return f'"{preview}" ({p["interval_ms"]} ms/char)'
        if t == "mouse_click":
            return (
                f"{p['button']} x{p['clicks']} @ ({p['x']},{p['y']}) "
                f"[{p['rx']:.2f},{p['ry']:.2f}]"
            )
        if t in ("mouse_down", "mouse_up"):
            return f"{p['button']} @ ({p['x']},{p['y']}) [{p['rx']:.2f},{p['ry']:.2f}]"
        if t == "mouse_move":
            return f"({p['x']},{p['y']}) [{p['rx']:.2f},{p['ry']:.2f}]"
        if t == "mouse_wheel":
            return f"delta={p['delta']} @ ({p['x']},{p['y']})"
        if t == "wait":
            if p["jitter_ms"] > 0:
                return f"{p['ms']} ms (±{p['jitter_ms']} ms)"
            return f"{p['ms']} ms"
        if t == "loop_start":
            return f"Repeat {p['count']}x"
        return "End Repeat"


@dataclass
class MacroSchedule:
    """Automatic trigger schedule for a macro."""

    enabled: bool = False
    mode: str = "interval"
    interval_sec: int = 300
    daily_time: str = "00:00"

    def __post_init__(self):
        self.enabled = bool(self.enabled)
        if self.mode not in VALID_SCHEDULE_MODES:
            raise ValueError(f"Invalid schedule mode: {self.mode!r}")
        self.interval_sec = _require_non_neg_int(
            self.interval_sec, "interval_sec", 300, max_val=MAX_INTERVAL_SEC
        )
        if self.interval_sec < MIN_INTERVAL_SEC:
            raise ValueError(f"interval_sec must be >= {MIN_INTERVAL_SEC}, got {self.interval_sec}")
        self.daily_time = validate_daily_time(self.daily_time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "interval_sec": self.interval_sec,
            "daily_time": self.daily_time,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "MacroSchedule":
        if not data:
            return cls()
        if not isinstance(data, dict):
            raise ValueError(f"Macro schedule must be a dict, got {type(data).__name__}")
        return cls(
            enabled=data.get("enabled", False),
            mode=data.get("mode", "interval"),
            interval_sec=data.get("interval_sec", 300),
            daily_time=data.get("daily_time", "00:00"),
        )


def build_loop_jump_map(steps: list[MacroStep]) -> dict[int, int]:
    """Validate nested loop_start/loop_end balance and return bidirectional index map."""
    stack: list[int] = []
    jumps: dict[int, int] = {}
    for idx, step in enumerate(steps):
        if step.type == "loop_start":
            stack.append(idx)
        elif step.type == "loop_end":
            if not stack:
                raise ValueError(f"Unmatched loop_end at step #{idx + 1}.")
            start_idx = stack.pop()
            jumps[start_idx] = idx
            jumps[idx] = start_idx
    if stack:
        unclosed = ", ".join(f"#{i + 1}" for i in stack)
        raise ValueError(f"Unclosed loop_start at step(s): {unclosed}.")
    return jumps


def validate_steps(steps: list[MacroStep]) -> None:
    """Validate a sequence of MacroStep instances including loop balance."""
    if not isinstance(steps, list):
        raise ValueError("steps must be a list.")
    for idx, s in enumerate(steps):
        if not isinstance(s, MacroStep):
            raise ValueError(f"Step #{idx + 1} is not a MacroStep.")
    build_loop_jump_map(steps)


@dataclass
class Macro:
    """Complete macro profile definition."""

    name: str
    steps: list[MacroStep] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    enabled: bool = True
    delivery_mode: str = "foreground"
    target_scope: str = "all"
    target_accounts: list[str] = field(default_factory=list)
    coord_mode: str = "relative"
    loop_mode: str = "once"
    loop_count: int = 1
    loop_delay_ms: int = 0
    loop_jitter_ms: int = 0
    speed: float = 1.0
    hotkey: str = ""
    schedule: MacroSchedule = field(default_factory=MacroSchedule)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Macro name cannot be empty.")
        self.name = self.name.strip()
        if not isinstance(self.id, str) or not self.id.strip():
            self.id = uuid.uuid4().hex[:12]
        else:
            self.id = self.id.strip()
        self.enabled = bool(self.enabled)
        if self.delivery_mode not in VALID_DELIVERY_MODES:
            raise ValueError(f"Invalid delivery_mode: {self.delivery_mode!r}")
        if self.target_scope not in VALID_TARGET_SCOPES:
            raise ValueError(f"Invalid target_scope: {self.target_scope!r}")
        if not isinstance(self.target_accounts, list):
            raise ValueError("target_accounts must be a list of strings.")
        self.target_accounts = [str(a).strip() for a in self.target_accounts if str(a).strip()]
        if self.coord_mode not in VALID_COORD_MODES:
            raise ValueError(f"Invalid coord_mode: {self.coord_mode!r}")
        if self.loop_mode not in VALID_LOOP_MODES:
            raise ValueError(f"Invalid loop_mode: {self.loop_mode!r}")
        self.loop_count = _require_non_neg_int(
            self.loop_count, "loop_count", 1, max_val=MAX_LOOP_COUNT
        )
        self.loop_delay_ms = _require_non_neg_int(
            self.loop_delay_ms, "loop_delay_ms", 0, max_val=MAX_DELAY_MS
        )
        self.loop_jitter_ms = _require_non_neg_int(
            self.loop_jitter_ms, "loop_jitter_ms", 0, max_val=MAX_DELAY_MS
        )

        if isinstance(self.speed, bool) or not isinstance(self.speed, (int, float)):
            raise ValueError(f"speed must be a number, got {self.speed!r}")
        sp = float(self.speed)
        if not math.isfinite(sp) or not (MIN_SPEED <= sp <= MAX_SPEED):
            raise ValueError(f"speed must be within [{MIN_SPEED}, {MAX_SPEED}], got {self.speed!r}")
        self.speed = sp

        if self.hotkey:
            mods, vk = parse_hotkey(self.hotkey)
            self.hotkey = format_hotkey(mods, vk)
        else:
            self.hotkey = ""

        if isinstance(self.schedule, dict):
            self.schedule = MacroSchedule.from_dict(self.schedule)
        elif not isinstance(self.schedule, MacroSchedule):
            raise ValueError("schedule must be a MacroSchedule or dict.")

        norm_steps: list[MacroStep] = []
        for s in self.steps:
            norm_steps.append(s if isinstance(s, MacroStep) else MacroStep.from_dict(s))
        self.steps = norm_steps
        validate_steps(self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "delivery_mode": self.delivery_mode,
            "target_scope": self.target_scope,
            "target_accounts": list(self.target_accounts),
            "coord_mode": self.coord_mode,
            "loop_mode": self.loop_mode,
            "loop_count": self.loop_count,
            "loop_delay_ms": self.loop_delay_ms,
            "loop_jitter_ms": self.loop_jitter_ms,
            "speed": self.speed,
            "hotkey": self.hotkey,
            "schedule": self.schedule.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Macro":
        if not isinstance(data, dict):
            raise ValueError(f"Macro must be a dict, got {type(data).__name__}")
        steps_raw = data.get("steps", [])
        if not isinstance(steps_raw, list):
            raise ValueError("Macro 'steps' must be a list.")
        return cls(
            id=data.get("id") or uuid.uuid4().hex[:12],
            name=data.get("name", ""),
            enabled=data.get("enabled", True),
            delivery_mode=data.get("delivery_mode", "foreground"),
            target_scope=data.get("target_scope", "all"),
            target_accounts=data.get("target_accounts", []),
            coord_mode=data.get("coord_mode", "relative"),
            loop_mode=data.get("loop_mode", "once"),
            loop_count=data.get("loop_count", 1),
            loop_delay_ms=data.get("loop_delay_ms", 0),
            loop_jitter_ms=data.get("loop_jitter_ms", 0),
            speed=data.get("speed", 1.0),
            hotkey=data.get("hotkey", ""),
            schedule=MacroSchedule.from_dict(data.get("schedule")),
            steps=[MacroStep.from_dict(s) for s in steps_raw],
        )
