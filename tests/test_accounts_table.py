"""Performance Phase 2: the accounts table changes only the rows that need it and skips
widget updates whose values did not change. Synthetic accounts only."""

import tempfile
import time
import tkinter
import unittest

import app.config as app_config
from app.config import THEME
from tests import test_ui_ux_regressions as ui_tests  # module import: don't re-collect its test classes here


def _accounts(n):
    return [
        {"username": f"Demo{i:03d}", "user_id": str(100000 + i), "alias": "", "target": "", "job_id": "", "cookie": "c", "enabled": True}
        for i in range(n)
    ]


class _ConfigureCounter:
    """Counts Tk configure calls that set options (reads like cget are not counted)."""

    def __enter__(self):
        self.calls = []
        self._orig = tkinter.Misc._configure
        counter = self

        def counting(widget, cmd, cnf, kw):
            if cnf or kw:
                counter.calls.append(str(widget))
            return counter._orig(widget, cmd, cnf, kw)

        tkinter.Misc._configure = counting
        return self

    def __exit__(self, *exc):
        tkinter.Misc._configure = self._orig


def _drain_row_builds(app, view, timeout=15.0):
    """Run the event loop until the background row building has finished."""
    end = time.monotonic() + timeout
    while view._more_rows_id is not None and time.monotonic() < end:
        app.update()
        time.sleep(0.002)
    app.update_idletasks()


class AccountsTableTests(unittest.TestCase):
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def setUp(self):
        self.orig_dir = app_config.DATA_DIR
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.patches = self._boot_app(self.tmp.name, accounts=_accounts(6))
        self.view = self.app.accounts_view

    def tearDown(self):
        try:
            self._teardown_app(self.app, self.patches, self.orig_dir)
        finally:
            self.tmp.cleanup()

    def _names(self):
        self.app.update_idletasks()
        return [ref["full_name"] for ref in self.view._row_refs]

    def _assert_layout(self):
        """Rows match the accounts, with one separator between neighbouring rows."""
        n = len(self.app.accounts)
        self.assertEqual(len(self.view._row_refs), n)
        self.assertEqual(self._names(), [a["username"] for a in self.app.accounts])
        self.assertEqual(len(self.view.rows_frame.winfo_children()), max(1, 2 * n - 1))
        for i, ref in enumerate(self.view._row_refs):
            self.assertEqual(ref["idx"], i)

    def test_adding_an_account_keeps_the_existing_rows(self):
        before = [ref["row"] for ref in self.view._row_refs]
        self.app.accounts.append(_accounts(7)[6])
        self.view.refresh()
        self._assert_layout()
        self.assertEqual([ref["row"] for ref in self.view._row_refs[:6]], before)

    def test_removing_an_account_reuses_rows_and_shows_the_right_accounts(self):
        before = [ref["row"] for ref in self.view._row_refs]
        self.app.accounts.pop(2)
        self.view.refresh()
        self._assert_layout()
        self.assertEqual([ref["row"] for ref in self.view._row_refs], before[:5])
        self.assertFalse(before[5].winfo_exists())

    def test_removing_all_then_adding_again(self):
        self.app.accounts.clear()
        self.view.refresh()
        self.assertEqual(self.view._row_refs, [])
        kids = self.view.rows_frame.winfo_children()
        self.assertEqual(len(kids), 1)
        self.assertIn("No accounts yet", kids[0].cget("text"))
        self.app.accounts.extend(_accounts(2))
        self.view.refresh()
        self._assert_layout()

    def test_unchanged_refresh_makes_no_widget_updates(self):
        self.view.refresh()
        with _ConfigureCounter() as c:
            self.view.refresh()
        self.assertEqual(c.calls, [])

    def test_a_status_change_updates_only_that_row(self):
        self.view.refresh()
        row3 = str(self.view._row_refs[3]["row"])
        self.app.accounts[3]["_status"] = "Running ✓"
        self.app.accounts[3]["_pids"] = [1234]
        with _ConfigureCounter() as c:
            self.view.refresh()
        self.assertTrue(c.calls)
        self.assertTrue(all(w.startswith(row3) for w in c.calls), c.calls)
        self.assertEqual(self.view._row_refs[3]["act_btn"].cget("text"), "✕")
        self.assertEqual(self.view._row_refs[3]["st_lbl"].cget("text"), "Running")

    def test_highlight_and_refresh_stay_in_sync(self):
        rows = self.view._row_refs
        self.view._select_row(1)
        self.view.refresh()
        self.assertEqual(rows[1]["row"].cget("bg"), THEME["surface_alt"])
        self.view._select_row(4)
        self.view.refresh()
        self.assertEqual(rows[1]["row"].cget("bg"), THEME["card"])
        self.assertEqual(rows[1]["name_lbl"].cget("bg"), THEME["card"])
        self.assertEqual(rows[4]["row"].cget("bg"), THEME["surface_alt"])
        self.assertEqual(rows[4]["st_lbl"].cget("bg"), THEME["surface_alt"])

    def test_hide_usernames_still_updates_every_row(self):
        self.app.hide_user_var.set(True)
        self.view.refresh()
        self.assertEqual(self._names(), [f"Account #{i + 1}" for i in range(6)])

    def test_mini_mode_switch_rebuilds_with_the_right_columns(self):
        self.view.set_mini_mode(True)
        self.assertTrue(all(ref["map_lbl"] is None for ref in self.view._row_refs))
        self.app.accounts.pop()
        self.view.refresh()
        self.view.set_mini_mode(False)
        self._assert_layout()
        self.assertTrue(all(ref["map_lbl"] is not None for ref in self.view._row_refs))


class LargeListStartupTests(unittest.TestCase):
    """Performance Phase 4: with many accounts the first rows are built right away and the rest
    in small batches afterwards, so the window appears without laying out every row first."""

    N = 60
    _boot_app = ui_tests.UiUxRegressionTests._boot_app
    _teardown_app = ui_tests.UiUxRegressionTests._teardown_app

    def setUp(self):
        from app.ui.views import accounts_view

        self.mod = accounts_view
        self.orig_dir = app_config.DATA_DIR
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.patches = self._boot_app(self.tmp.name, accounts=_accounts(self.N))
        self.view = self.app.accounts_view

    def tearDown(self):
        try:
            self._teardown_app(self.app, self.patches, self.orig_dir)
        finally:
            self.tmp.cleanup()

    def _assert_complete(self):
        n = len(self.app.accounts)
        self.assertEqual(len(self.view._row_refs), n)
        self.assertEqual([r["full_name"] for r in self.view._row_refs], [a["username"] for a in self.app.accounts])
        self.assertEqual(len(self.view.rows_frame.winfo_children()), 2 * n - 1)
        self.assertEqual([r["idx"] for r in self.view._row_refs], list(range(n)))

    def test_startup_builds_only_the_first_rows(self):
        self.assertEqual(len(self.view._row_refs), self.mod.ROWS_FIRST_PASS)
        self.assertIsNotNone(self.view._more_rows_id)

    def test_remaining_rows_are_built_in_the_background(self):
        _drain_row_builds(self.app, self.view)
        self._assert_complete()

    def test_each_background_pass_is_small(self):
        built = len(self.view._row_refs)
        self.view._build_more_rows()
        self.assertEqual(len(self.view._row_refs), built + self.mod.ROWS_PER_PASS)

    def test_a_new_account_appears_at_once_when_the_list_is_complete(self):
        _drain_row_builds(self.app, self.view)
        self.app.accounts.append({**_accounts(1)[0], "username": "Added"})
        self.view.refresh()
        self.assertIsNone(self.view._more_rows_id)
        self._assert_complete()

    def test_rows_built_later_show_the_selection(self):
        self.view.selected_indices = set(range(self.N))
        self.view._update_row_highlights()
        _drain_row_builds(self.app, self.view)
        for ref in self.view._row_refs:
            self.assertEqual(ref["row"].cget("bg"), THEME["surface_alt"])

    def test_accounts_removed_during_the_build(self):
        del self.app.accounts[30:]
        self.view.refresh()
        _drain_row_builds(self.app, self.view)
        self._assert_complete()

    def test_mini_mode_switch_during_the_build(self):
        self.view.set_mini_mode(True)
        _drain_row_builds(self.app, self.view)
        self._assert_complete()

    def test_closing_with_a_pending_build_cancels_it(self):
        pending = self.view._more_rows_id
        self.assertIsNotNone(pending)
        self.view.destroy()
        self.assertIsNone(self.view._more_rows_id)
        self.assertNotIn(pending, self.app.tk.call("after", "info"))


if __name__ == "__main__":
    unittest.main()
