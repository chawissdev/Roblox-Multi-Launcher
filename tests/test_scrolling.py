"""Tests for routing mouse-wheel events to the scroll area under the pointer."""

import unittest

from app.ui.scrolling import find_scroll_target, wheel_steps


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


if __name__ == "__main__":
    unittest.main()
