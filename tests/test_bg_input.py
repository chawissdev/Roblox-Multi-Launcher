"""Unit tests for BackgroundInput, lParam packing, UTF-16 encoding, and RawEventConverter."""

import unittest

from app.system.bg_input import (
    BackgroundInput,
    WM_CHAR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    build_key_lparam,
    make_client_lparam,
    resolve_client_point,
    utf16_code_units,
)
from app.system.input_recorder import (
    LLKHF_INJECTED,
    LLMHF_INJECTED,
    RawEventConverter,
    signed_high_word,
)


class BitPackingAndCoordTests(unittest.TestCase):
    def test_build_key_lparam_normal_and_extended(self):
        # Normal key down (W = 0x57, scan=0x11)
        lp_down = build_key_lparam(0x57, is_up=False, scan_code=0x11)
        self.assertEqual(lp_down & 0xFFFF, 1)
        self.assertEqual((lp_down >> 16) & 0xFF, 0x11)
        self.assertEqual((lp_down >> 24) & 1, 0)
        self.assertEqual((lp_down >> 30) & 3, 0)

        # Normal key up
        lp_up = build_key_lparam(0x57, is_up=True, scan_code=0x11)
        self.assertEqual((lp_up >> 30) & 3, 3)

        # Extended key (Right arrow = 0x27)
        lp_ext = build_key_lparam(0x27, is_up=False, scan_code=0x4D)
        self.assertEqual((lp_ext >> 24) & 1, 1)

    def test_signed_16bit_client_lparam(self):
        lp = make_client_lparam(320, 240)
        self.assertEqual(lp & 0xFFFF, 320)
        self.assertEqual((lp >> 16) & 0xFFFF, 240)

        # Negative coordinates pack cleanly into signed 16-bit halves
        lp_neg = make_client_lparam(-10, -25)
        self.assertEqual(lp_neg & 0xFFFF, (-10) & 0xFFFF)
        self.assertEqual((lp_neg >> 16) & 0xFFFF, (-25) & 0xFFFF)

    def test_resolve_client_point_handles_zero_and_resize(self):
        self.assertIsNone(resolve_client_point(0, 0, rx=0.5, ry=0.5))
        self.assertIsNone(resolve_client_point(800, 0, rx=0.5, ry=0.5))

        # Relative mode scales across window sizes
        self.assertEqual(resolve_client_point(800, 600, rx=0.5, ry=0.5, coord_mode="relative"), (400, 300))
        self.assertEqual(resolve_client_point(320, 240, rx=0.5, ry=0.5, coord_mode="relative"), (160, 120))
        # Clamp out-of-range ratios
        self.assertEqual(resolve_client_point(100, 50, rx=2.0, ry=-1.0, coord_mode="relative"), (99, 0))
        # Pixel mode uses exact x, y
        self.assertEqual(resolve_client_point(320, 240, x=123, y=45, coord_mode="pixel"), (123, 45))

    def test_utf16_thai_and_non_bmp_emoji(self):
        self.assertEqual(utf16_code_units("A"), [0x0041])
        thai = utf16_code_units("กข")
        self.assertEqual(thai, [0x0E01, 0x0E02])
        # Non-BMP emoji '😀' (U+1F600) -> UTF-16 surrogate pair 0xD83D, 0xDE00
        self.assertEqual(utf16_code_units("😀"), [0xD83D, 0xDE00])


class BackgroundInputInjectionTests(unittest.TestCase):
    def test_post_callable_dispatches_expected_messages(self):
        posted = []
        valid_hwnds = {42}

        bg = BackgroundInput(
            post=lambda hwnd, msg, wp, lp: (posted.append((hwnd, msg, wp, lp)) or True),
            is_window_fn=lambda h: h in valid_hwnds,
            client_size_fn=lambda _h: (800, 600),
            client_to_screen_fn=lambda _h, x, y: (x + 100, y + 50),
            map_vk_fn=lambda vk, _t: 0x11 if vk == 0x57 else 0,
        )

        self.assertTrue(bg.key_down(42, "W"))
        self.assertTrue(bg.key_up(42, "W"))
        self.assertTrue(bg.type_text(42, "ก😀", interval_ms=0))
        self.assertTrue(bg.mouse_down(42, "left", 100, 200))
        self.assertTrue(bg.mouse_up(42, "left", 100, 200))
        self.assertTrue(bg.mouse_wheel(42, -120, 100, 200))

        msgs = [m[1] for m in posted]
        self.assertEqual(
            msgs,
            [
                WM_KEYDOWN,
                WM_KEYUP,
                WM_CHAR,
                WM_CHAR,
                WM_CHAR,
                WM_MOUSEMOVE,
                WM_LBUTTONDOWN,
                WM_LBUTTONUP,
                WM_MOUSEWHEEL,
            ],
        )
        # Verify Thai + surrogate pair WM_CHAR payloads
        self.assertEqual([posted[2][2], posted[3][2], posted[4][2]], [0x0E01, 0xD83D, 0xDE00])
        # Closed window is skipped cleanly
        valid_hwnds.clear()
        self.assertFalse(bg.key_down(42, "W"))


class RawEventConverterTests(unittest.TestCase):
    def test_filters_injected_and_record_hotkey_and_outside_clicks(self):
        # Target window client rect 800x600 located at screen (100, 100)
        def to_client(_hwnd, sx, sy):
            return (sx - 100, sy - 100, 800, 600)

        conv = RawEventConverter(
            record_hotkey="F11",
            record_mouse_move=False,
            min_wait_ms=15,
            screen_to_client_fn=to_client,
            target_hwnd=999,
        )
        # Injected key & mouse skipped
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x57, LLKHF_INJECTED, 1.0))
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONDOWN, 200, 200, 0, LLMHF_INJECTED, 1.0))

        # F11 down and up filtered out
        self.assertIsNone(conv.feed_keyboard(WM_KEYDOWN, 0x7A, 0, 1.0))
        self.assertIsNone(conv.feed_keyboard(WM_KEYUP, 0x7A, 0, 1.05))

        # Click outside target window ignored
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONDOWN, 50, 50, 0, 0, 1.1))
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONDOWN, 950, 200, 0, 0, 1.1))

        # Valid key + click inside target window with wait inserted
        s1 = conv.feed_keyboard(WM_KEYDOWN, 0x57, 0, 2.0)
        s2 = conv.feed_mouse(WM_LBUTTONDOWN, 500, 400, 0, 0, 2.2)
        self.assertIsNotNone(s1)
        self.assertIsNotNone(s2)
        self.assertEqual([s.type for s in conv.steps], ["key_down", "wait", "mouse_down"])
        self.assertEqual(conv.steps[1].params["ms"], 200)
        self.assertEqual(conv.steps[2].params["x"], 400)
        self.assertEqual(conv.steps[2].params["y"], 300)

    def test_zero_client_rect_does_not_divide_by_zero(self):
        conv = RawEventConverter(
            screen_to_client_fn=lambda _h, sx, sy: (sx, sy, 0, 0),
            target_hwnd=999,
        )
        self.assertIsNone(conv.feed_mouse(WM_LBUTTONDOWN, 10, 10, 0, 0, 1.0))

    def test_signed_wheel_delta(self):
        self.assertEqual(signed_high_word(120 << 16), 120)
        self.assertEqual(signed_high_word(((-120) & 0xFFFF) << 16), -120)


if __name__ == "__main__":
    unittest.main()
