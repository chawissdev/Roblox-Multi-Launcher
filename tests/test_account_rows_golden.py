"""Golden test of the account list rows (`AccountsView.refresh`) through seeded sequences of changes.

Each case runs 6 steps on a booted app with synthetic accounts. A step adds, removes or replaces
accounts (up to 27, so rows are also built in background passes), changes statuses, aliases or
maps, switches Minimal / Ultra-Mini, toggles hidden usernames, or changes the selection. After
each step the test records:
- the rows' widget tree and wiring;
- each row's cached data;
- the selection and the summary line;
- the text of every row tooltip.

Recorded with `refresh` as it was before it was split up (code-quality Phase 4); old and new gave
identical results on 240 steps. The golden keeps a short hash per step.

See what a step records now:   python -m tests.test_account_rows_golden --show 17
Regenerate (only after an intended behaviour change):  python -m tests.test_account_rows_golden --regenerate
"""

import hashlib
import json
import pathlib
import random
import sys
import tempfile
import unittest

import app.config as app_config
import app.ui.views.accounts_view as accounts_view
from tests import test_ui_ux_regressions as ui_tests
from tests.test_ui_tree_golden import widget_tree
from tests.test_ui_wiring_golden import _Normaliser, _widget_wiring

GOLDEN = pathlib.Path(__file__).with_name("golden") / "account_rows.json"
CASES = 20
STEPS = 6


def _account(r: random.Random, i: int) -> dict:
    return {
        "username": f"Demo{i:03d}" + ("x" * r.choice([0, 0, 30])), "user_id": str(1000 + i), "cookie": "FAKE",
        "alias": r.choice(["", "", "Main", "alt account with a long alias"]),
        "target": r.choice(["", "1818", "https://www.roblox.com/games/1818/x", "https://www.roblox.com/share?code=abc&type=Server"]),
        "job_id": r.choice(["", "", "0f1e2d3c-aaaa-bbbb-cccc-111122223333"]), "checked": r.random() < 0.5,
        "_status": r.choice([None, "Idle", "Running ✓", "Launched ✓", "Launching...", "Error: x"]),
        "_pids": r.choice([[], [], [101], [101, 102]]), "_presence_text": r.choice(["", "—", "In Game", "Online"]),
    }


def _apply_step(r: random.Random, app, view) -> str:
    op = r.choice(["set", "set", "grow", "shrink", "mini", "hide", "status", "select"])
    accs = app.accounts
    if op == "set":
        app.accounts[:] = [_account(r, i) for i in range(r.choice([0, 1, 3, 5, 24, 27]))]
    elif op == "grow":
        app.accounts.append(_account(r, len(accs)))
    elif op == "shrink" and accs:
        del app.accounts[r.randrange(len(accs)):]
    elif op == "mini":
        view.set_mini_mode(r.random() < 0.5)
    elif op == "hide":
        app.hide_user_var.set(not app.hide_user_var.get())
    elif op == "status" and accs:
        r.choice(accs).update(
            _status=r.choice(["Idle", "Running ✓", "Error: y"]), _pids=r.choice([[], [7]]),
            alias=r.choice(["", "New alias"]), target=r.choice(["", "999"]),
        )
    elif op == "select" and accs:
        view.selected_indices = set(r.sample(range(len(accs) + 3), min(3, len(accs))))
    return op


def _snapshot(view, tips: dict) -> dict:
    norm = _Normaliser(view.rows_frame)
    wiring = {}

    def walk(w):
        wiring[norm.path(w)] = _widget_wiring(w, norm)
        for ch in w.winfo_children():
            walk(ch)

    walk(view.rows_frame)
    refs = [
        {k: (str(v) if hasattr(v, "winfo_exists") else v) for k, v in ref.items() if k not in ("bg_widgets", "applied")}
        | {"bg_widgets": [str(w) for w in ref["bg_widgets"]], "applied": sorted(map(str, ref["applied"].items()))}
        for ref in view._row_refs
    ]
    tip_text = {}
    for path, (fn, delay) in sorted(tips.items()):
        if not path.startswith(str(view.rows_frame)):
            continue
        try:
            alive = bool(view.nametowidget(path).winfo_exists())
        except KeyError:
            alive = False
        if alive:
            tip_text[path] = [fn() if callable(fn) else fn, delay]
    return {
        "tree": widget_tree(view.rows_frame), "wiring": wiring, "refs": refs, "sel": sorted(view.selected_indices),
        "built_mini": view._built_mini_mode, "pending": view._more_rows_id is not None, "tips": tip_text,
        "summary": view.summary_var.get(),
    }


def record_all(refresh=None) -> list:
    """One record per step; `refresh` replaces `AccountsView.refresh` while recording."""
    tips: dict = {}
    orig_tip = accounts_view.attach_tooltip
    orig_refresh = accounts_view.AccountsView.refresh

    def recording_tooltip(widget, text_or_fn, delay_ms=350):
        tips[str(widget)] = (text_or_fn, delay_ms)
        return orig_tip(widget, text_or_fn, delay_ms=delay_ms)

    accounts_view.attach_tooltip = recording_tooltip
    if refresh is not None:
        accounts_view.AccountsView.refresh = refresh
    helper = ui_tests.UiUxRegressionTests("test_shade_hex_clamps_and_handles_non_hex")
    orig_dir = app_config.DATA_DIR
    out = []
    try:
        with tempfile.TemporaryDirectory() as td:
            app, patches = helper._boot_app(td, accounts=[])
            try:
                view = app.accounts_view
                for case in range(CASES):
                    r = random.Random(case)
                    for step in range(STEPS):
                        op = _apply_step(r, app, view)
                        view.refresh()
                        passes = 0
                        while view._more_rows_id is not None and r.random() < 0.8:
                            view._build_more_rows()
                            passes += 1
                        app.update_idletasks()
                        out.append({"case": case, "step": step, "op": op, "passes": passes, **_snapshot(view, tips)})
            finally:
                helper._teardown_app(app, patches, orig_dir)
    finally:
        accounts_view.attach_tooltip = orig_tip
        accounts_view.AccountsView.refresh = orig_refresh
    return json.loads(json.dumps(out, ensure_ascii=False, default=str))


def step_hash(rec: dict) -> str:
    blob = json.dumps(rec, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


class AccountRowsGoldenTests(unittest.TestCase):
    def test_rows_match_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        records = record_all()
        self.assertEqual(len(records), len(golden["hashes"]))
        changed = [i for i, rec in enumerate(records) if step_hash(rec) != golden["hashes"][i]]
        self.assertEqual(
            changed[:20], [],
            f"{len(changed)} step(s) differ; see one with: python -m tests.test_account_rows_golden --show {changed[0] if changed else 0}",
        )

    def test_steps_reach_every_path(self):
        records = record_all()
        self.assertTrue(any(r["built_mini"] for r in records), "Ultra-Mini")
        self.assertTrue(any(not r["built_mini"] and r["refs"] for r in records), "Minimal")
        self.assertTrue(any(r["pending"] for r in records), "rows still to build in the background")
        self.assertTrue(any(len(r["refs"]) > accounts_view.ROWS_FIRST_PASS for r in records), "background passes")
        self.assertTrue(any(not r["refs"] for r in records), "empty list")


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.write_text(json.dumps({"hashes": [step_hash(r) for r in record_all()]}) + "\n", encoding="utf-8")
        print("wrote", GOLDEN)
    elif "--show" in sys.argv:
        print(json.dumps(record_all()[int(sys.argv[sys.argv.index("--show") + 1])], indent=1, ensure_ascii=False))
    else:
        unittest.main()
