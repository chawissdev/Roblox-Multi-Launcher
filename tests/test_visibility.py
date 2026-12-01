"""Tests for the hidden-window check used to pause background polling."""

import tkinter as tk
import unittest

from app.ui.visibility import is_hidden


class FakeWindow:
    def __init__(self, state="normal", viewable=True, error=False):
        self._state, self._viewable, self._error = state, viewable, error

    def state(self):
        if self._error:
            raise tk.TclError("window destroyed")
        return self._state

    def winfo_viewable(self):
        return 1 if self._viewable else 0


class IsHiddenTests(unittest.TestCase):
    def test_visible_window(self):
        self.assertFalse(is_hidden(FakeWindow()))

    def test_minimized(self):
        self.assertTrue(is_hidden(FakeWindow(state="iconic")))

    def test_withdrawn(self):
        self.assertTrue(is_hidden(FakeWindow(state="withdrawn", viewable=False)))

    def test_not_viewable(self):
        self.assertTrue(is_hidden(FakeWindow(viewable=False)))

    def test_destroyed_window_counts_as_hidden(self):
        self.assertTrue(is_hidden(FakeWindow(error=True)))


if __name__ == "__main__":
    unittest.main()
