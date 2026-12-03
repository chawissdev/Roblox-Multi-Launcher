"""Standalone CLI to probe Background (PostMessageW) vs Foreground (SendInput) on Roblox windows.

Examples:
    python -m app.tools.probe_input --list
    python -m app.tools.probe_input --first --mode bg --key W --hold-ms 250 --debug
    python -m app.tools.probe_input --hwnd 123456 --mode bg --char a
    python -m app.tools.probe_input --hwnd 123456 --mode bg --click 0.5,0.5
    python -m app.tools.probe_input --hwnd 123456 --mode fg --key Space --hold-ms 100
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from app.core.macro_model import vk_from_name
from app.system.bg_input import BackgroundInput, ForegroundInput, utf16_code_units
from app.system.win_utils import WindowsUtils


def _parse_pair(raw: str, cast):
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"Expected 'x,y', got {raw!r}")
    return (cast(parts[0]), cast(parts[1]))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.tools.probe_input",
        description="Probe Background (PostMessageW) or Foreground (SendInput) input on Roblox windows.",
    )
    p.add_argument("--list", action="store_true", help="List visible Roblox windows and exit.")
    p.add_argument("--hwnd", type=int, default=0, help="Target Roblox HWND.")
    p.add_argument("--first", action="store_true", help="Use the first visible Roblox window.")
    p.add_argument(
        "--mode",
        choices=("fg", "bg"),
        default="fg",
        help="Delivery mode: fg=Foreground SendInput (recommended for Roblox), bg=Background PostMessageW (experimental).",
    )
    p.add_argument("--key", type=str, default="", help="Key name to press & release (e.g. W, Space, Esc).")
    p.add_argument("--hold-ms", type=int, default=80, help="Hold duration in ms for --key / --click.")
    p.add_argument("--char", type=str, default="", help="Single char / short text via WM_CHAR or Unicode.")
    p.add_argument("--text", type=str, default="", help="Full text string to type.")
    p.add_argument(
        "--click",
        type=lambda s: _parse_pair(s, float),
        default=None,
        help="Relative click 'rx,ry' in [0.0, 1.0], e.g. 0.5,0.5.",
    )
    p.add_argument(
        "--click-px",
        type=lambda s: _parse_pair(s, int),
        default=None,
        help="Pixel client click 'x,y', e.g. 400,300.",
    )
    p.add_argument("--button", choices=("left", "right", "middle"), default="left", help="Mouse button.")
    p.add_argument("--wheel", type=int, default=0, help="Mouse wheel delta (e.g. 120 or -120).")
    p.add_argument("--debug", action="store_true", help="Print dispatched Win32 messages.")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logger = logging.getLogger("probe_input")
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="[%(levelname)s] %(message)s")
    else:
        logging.basicConfig(level=logging.INFO, format="%(message)s")

    win_utils = WindowsUtils()
    if not win_utils.is_windows:
        print("probe_input requires Windows.", file=sys.stderr)
        return 2

    windows = win_utils.get_roblox_window_info()
    if args.list:
        if not windows:
            print("No visible Roblox windows found.")
            return 0
        print(f"Found {len(windows)} visible Roblox window(s):")
        for idx, info in enumerate(windows, 1):
            print(
                f"  [{idx}] hwnd={info['hwnd']} pid={info['pid']} "
                f"client={info['width']}x{info['height']} iconic={info['is_minimized']} "
                f"title={info['title']!r}"
            )
        return 0

    hwnd = args.hwnd
    if not hwnd and args.first:
        if not windows:
            print("No visible Roblox windows found.", file=sys.stderr)
            return 1
        hwnd = windows[0]["hwnd"]
    if not hwnd:
        parser.error("Provide --list, --hwnd N, or --first.")

    backend = (
        BackgroundInput(win_utils=win_utils, logger=logger if args.debug else None)
        if args.mode == "bg"
        else ForegroundInput(win_utils=win_utils, logger=logger if args.debug else None)
    )

    if not backend.is_window(hwnd):
        print(f"HWND {hwnd} is not a valid window.", file=sys.stderr)
        return 1

    w, h = backend.get_client_size(hwnd)
    iconic = backend.is_minimized(hwnd)
    print(f"Target hwnd={hwnd} mode={args.mode} client={w}x{h} iconic={iconic}")
    if args.mode == "bg" and iconic:
        print("WARNING: Window is minimized (iconic=True); Roblox usually ignores background input while minimized.")

    hold_s = max(0.0, args.hold_ms / 1000.0)
    did_action = False

    with backend.session(hwnd) as sess:
        if args.mode == "fg":
            print(f"Foreground focus acquired: {sess.get('focused')} (was_minimized={sess.get('was_minimized')})")

        if args.key:
            did_action = True
            vk = vk_from_name(args.key)
            ok_down = backend.key_down(hwnd, vk)
            if hold_s > 0:
                time.sleep(hold_s)
            ok_up = backend.key_up(hwnd, vk)
            print(f"key {args.key!r} (vk=0x{vk:X}, hold={args.hold_ms}ms): down={ok_down} up={ok_up}")

        text_payload = args.text or args.char
        if text_payload:
            did_action = True
            units = utf16_code_units(text_payload)
            ok = backend.type_text(hwnd, text_payload, interval_ms=20)
            print(f"text {text_payload!r} ({len(units)} UTF-16 unit(s)): ok={ok}")

        if args.click is not None or args.click_px is not None:
            did_action = True
            if args.click is not None:
                pt = backend.resolve_point(hwnd, rx=args.click[0], ry=args.click[1], coord_mode="relative")
            else:
                pt = backend.resolve_point(hwnd, x=args.click_px[0], y=args.click_px[1], coord_mode="pixel")
            if pt is None:
                print("Click skipped: client rect is 0x0 (window minimized or invalid).", file=sys.stderr)
                return 1
            cx, cy = pt
            ok_d = backend.mouse_down(hwnd, args.button, cx, cy)
            if hold_s > 0:
                time.sleep(hold_s)
            ok_u = backend.mouse_up(hwnd, args.button, cx, cy)
            print(f"click {args.button} at client=({cx},{cy}): down={ok_d} up={ok_u}")

        if args.wheel:
            did_action = True
            pt = backend.resolve_point(hwnd, rx=0.5, ry=0.5, coord_mode="relative")
            if pt is None:
                print("Wheel skipped: client rect is 0x0.", file=sys.stderr)
                return 1
            ok = backend.mouse_wheel(hwnd, args.wheel, pt[0], pt[1])
            print(f"wheel delta={args.wheel} at client={pt}: ok={ok}")

    if not did_action:
        print("No action specified (use --key, --char, --text, --click, --click-px, or --wheel).")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
