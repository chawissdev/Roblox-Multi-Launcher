"""Tests for routing mouse-wheel events to the scroll area under the pointer."""

import unittest

from app.ui.scrolling import find_scroll_target, make_clamped_yview, update_clamped_scrollregion, wheel_steps


class FakeWidget:
    def __init__(self, cls="Frame", master=None):
        self._cls = cls
        self.master = master

    def winfo_class(self):
        return self._cls


class FindScrollTargetTests(unittest.TestCase):
    def setUp(self):
        self.root = FakeWidget("Tk")
        self.canvas = FakeWidget("Canvas", self.root)
        self.inner = FakeWidget("Frame", self.canvas)
        self.registry = {self.canvas}

    def test_pointer_on_deep_child_finds_canvas(self):
        label = FakeWidget("Label", FakeWidget("Frame", self.inner))
        self.assertIs(find_scroll_target(label, self.registry), self.canvas)

    def test_pointer_on_canvas_itself(self):
        self.assertIs(find_scroll_target(self.canvas, self.registry), self.canvas)

    def test_outside_any_scroll_area(self):
        other = FakeWidget("Button", self.root)
        self.assertIsNone(find_scroll_target(other, self.registry))

    def test_widgets_with_own_scrolling_are_left_alone(self):
        for cls in ("Text", "Treeview", "Listbox", "TCombobox"):
            w = FakeWidget(cls, self.inner)
            self.assertIsNone(find_scroll_target(w, self.registry), cls)

    def test_none_widget(self):
        self.assertIsNone(find_scroll_target(None, self.registry))


class WheelStepsTests(unittest.TestCase):
    def test_standard_notches(self):
        self.assertEqual(wheel_steps(120), -1)
        self.assertEqual(wheel_steps(-240), 2)

    def test_small_touchpad_delta_still_moves(self):
        self.assertEqual(wheel_steps(30), -1)
        self.assertEqual(wheel_steps(-15), 1)

    def test_zero(self):
        self.assertEqual(wheel_steps(0), 0)


class ClampedScrollTests(unittest.TestCase):
    def _make_pair(self, canvas_h, content_h):
        class _FakeCanvas:
            def __init__(self):
                self.scrollregion = None
                self.moveto = []
                self.yview_calls = []
                self._top = 0.25  # simulate drifted scroll offset

            def winfo_width(self):
                return 500

            def winfo_height(self):
                return canvas_h

            def configure(self, **kw):
                if "scrollregion" in kw:
                    self.scrollregion = kw["scrollregion"]

            def yview_moveto(self, pos):
                self._top = pos
                self.moveto.append(pos)

            def yview(self, *args):
                if not args:
                    return (self._top, 1.0)
                self.yview_calls.append(args)

        class _FakeContent:
            def winfo_reqwidth(self):
                return 480

            def winfo_reqheight(self):
                return content_h

        return _FakeCanvas(), _FakeContent()

    def test_non_overflowing_content_clamps_scrollregion_and_blocks_scroll(self):
        canvas, content = self._make_pair(canvas_h=300, content_h=150)
        update_clamped_scrollregion(canvas, content)
        self.assertEqual(canvas.scrollregion, (0, 0, 500, 300))
        self.assertEqual(canvas.moveto, [0.0])

        yview = make_clamped_yview(canvas, content)
        yview("scroll", -1, "units")
        self.assertEqual(canvas.yview_calls, [])
        self.assertEqual(canvas.moveto, [0.0])  # already at 0.0, no redundant moveto

    def test_overflowing_content_allows_scrolling(self):
        canvas, content = self._make_pair(canvas_h=200, content_h=450)
        update_clamped_scrollregion(canvas, content)
        self.assertEqual(canvas.scrollregion, (0, 0, 500, 450))
        self.assertEqual(canvas.moveto, [])

        yview = make_clamped_yview(canvas, content)
        yview("scroll", 1, "units")
        self.assertEqual(canvas.yview_calls, [("scroll", 1, "units")])


if __name__ == "__main__":
    unittest.main()
