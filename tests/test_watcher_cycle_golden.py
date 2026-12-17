"""Golden test of one Auto-Relaunch Watcher check (`WatcherMixin._run_watcher_cycle`) on random states.

Each case builds a seeded random set of synthetic accounts and Watcher settings. Fakes return
seeded random answers: processes found or gone, logs disconnected, presence, launch success or
error, and a manual launch starting part-way through. Everything the cycle does is recorded:
every call it makes, its log lines, the final account fields and the status line.

`tests/test_watcher.py` checks named situations; this one pins the whole decision table.
Recorded with the cycle as it was before it was split up (code-quality Phase 3); old and new gave
identical results on 3000 cases. Full records would be large, so the golden keeps a short hash
per case.

See what a case does now:   python -m tests.test_watcher_cycle_golden --show 17
Regenerate (only after an intended behaviour change):  python -m tests.test_watcher_cycle_golden --regenerate
"""

import contextlib
import copy
import hashlib
import json
import pathlib
import random
import sys
import threading
import types
import unittest
from unittest import mock

import app.ui.controllers.watcher as watcher

GOLDEN = pathlib.Path(__file__).with_name("golden") / "watcher_cycle.json"
CASES = 2000
NOW0 = 1_000_000.0


class _Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class _WinUtils:
    def __init__(self, r, rec, app):
        self.r, self.rec, self.app = r, rec, app

    def find_roblox_pids_for_account(self, tracked_pids, tracker_id, user_id):
        v = self.r.choice([[], [], [11], [11, 12], [13]])
        self.rec.append(("find", list(tracked_pids), tracker_id, user_id, v))
        if self.r.random() < 0.04:
            self.app.is_launching = True
            self.rec.append(("manual_launch_started",))
        return v

    def check_process_log_disconnected(self, pid):
        v = (self.r.random() < 0.4, self.r.choice(["", "Kicked"]))
        self.rec.append(("logcheck", pid, v))
        return v

    def close_roblox_pids_graceful(self, pids):
        self.rec.append(("close", list(pids)))

    def minimize_all_roblox(self):
        self.rec.append(("minimize",))


class _App(watcher.WatcherMixin):
    """Just enough of the main window for the Watcher; `after(0, fn)` runs `fn` at once."""

    def after(self, ms, fn=None):
        self.rec.append(("after", ms))
        if ms == 0 and fn is not None:
            fn()
        return "after#1"

    def after_cancel(self, _id):
        self.rec.append(("after_cancel",))

    def _refresh_table(self):
        self.rec.append(("refresh",))

    def _append_log(self, m):
        self.rec.append(("log", m))

    def _get_any_cookie(self):
        return "cookie"

    def _watcher_connectivity(self):
        # Pause/offline handling is covered in test_watcher.py; here the connection is always up,
        # which must leave the recorded decision table unchanged.
        return "online"


def _make_app(cls, r, rec):
    app = cls.__new__(cls)
    app.rec = rec
    app.accounts = []
    offsets = [5, 15, 50, 80, 200, 1000, 5000, 5000, 5000] + list(range(26, 34)) + list(range(71, 80)) + list(range(86, 94))
    for i in range(r.randint(0, 8)):
        app.accounts.append({
            "username": f"Demo{i:03d}",
            "user_id": r.choice(["", "123", "456", "x9"]) if r.random() < 0.9 else "",
            "target": r.choice(["", "  ", "1818"]) if r.random() < 0.3 else "1818",
            "enabled": r.random() < 0.8,
            "_was_launched": r.random() < 0.6,
            "_pids": r.choice([[], [11], [11, 12]]),
            "_tracker_id": r.choice(["", "t1"]),
            "_last_launch_ts": NOW0 - r.choice(offsets),
            "_presence_miss_count": r.choice([0, 1]),
        })
    app.win_utils = _WinUtils(r, rec, app)
    app.is_launching = False
    app._launch_lock = threading.Lock()
    app._watcher_busy = False
    app._watcher_timer_id = None
    app._watcher_enabled = True
    app.auto_relaunch_var = _Var(r.random() < 0.8)
    app.watcher_mode_var = _Var(r.choice(["Process", "Process + Log", "Process + Presence", "Process + Log + Presence"]))
    app.watcher_scope_var = _Var(r.choice(["Previously Launched Only", "All Enabled"]))
    app.watcher_server_var = _Var(r.choice([watcher.WATCHER_SERVER_DEFAULT, watcher.WATCHER_SERVER_SMALLEST]))
    app.relaunch_cooldown_var = _Var(r.choice(["", "10", "90", "abc", "40", "30"]))
    app.watcher_interval_var = _Var("30")
    app.watcher_status_var = _Var("")
    return app


def record(case: int, app_cls=_App) -> dict:
    r = random.Random(case)
    rec: list = []
    app = _make_app(app_cls, r, rec)
    clock = [NOW0]

    def t_time():
        clock[0] += 1.0
        return clock[0]

    fake_time = types.SimpleNamespace(
        time=t_time, strftime=lambda f: "12:00:00", monotonic=lambda: 77.0, sleep=lambda s: rec.append(("sleep", s))
    )

    class SyncThread:
        def __init__(self, target, daemon=None):
            self.target = target

        def start(self):
            self.target()

    def presences(uids, cookie=None):
        rec.append(("presences", list(uids)))
        if r.random() < 0.15:
            raise RuntimeError("api down")
        return {
            u: {"type": r.choice([0, 1, 2, 2]), "label": "X", "place_id": None, "game_id": None, "last_location": ""}
            for u in uids
            if r.random() < 0.8
        }

    def launch(_app, acc, **kw):
        rec.append(("launch", acc.get("username"), sorted(kw), kw.get("force_smallest_server"), kw.get("log_prefix")))
        if app.accounts and r.random() < 0.8:
            # Someone launched an account meanwhile (the real launch also stamps its own account).
            r.choice(app.accounts)["_last_launch_ts"] = clock[0] - r.choice([0, 20, 27, 28, 29, 30, 60, 87, 88, 89, 90, 100])
        k = r.random()
        if k < 0.05:
            app.is_launching = True
        elif k < 0.1:
            app._watcher_enabled = False
        if r.random() < 0.15:
            raise RuntimeError("boom " + "x" * 50)
        return (r.random() < 0.7, r.choice([0.5, 3.0, 9.0]), r.choice(["details", ""]))

    opts = {"delay": r.choice([2, 5]), "auto_min": r.random() < 0.5}

    @contextlib.contextmanager
    def scan(_wu):
        rec.append(("scan_enter",))
        yield
        rec.append(("scan_exit",))

    with mock.patch.object(watcher, "time", fake_time), mock.patch.object(watcher.threading, "Thread", SyncThread), \
            mock.patch.object(watcher.RobloxAPI, "get_presences", presences), \
            mock.patch.object(watcher, "launch_single_account", launch), \
            mock.patch.object(watcher, "prepare_launch_environment", lambda a, opts=None: rec.append(("prepare",))), \
            mock.patch.object(
                watcher, "run_post_launch_tasks",
                lambda a, o, check_stop=True: rec.append(("post", check_stop)) or r.choice([[], ["Tiny"]]),
            ), \
            mock.patch.object(watcher, "snapshot_launch_options", lambda a: dict(opts)), \
            mock.patch.object(watcher, "scan_session", scan):
        if r.random() < 0.1:
            app._watcher_busy = True
        app._run_watcher_cycle(manual=r.random() < 0.5)
    out = {
        "rec": rec, "accounts": copy.deepcopy(app.accounts), "status": app.watcher_status_var.get(),
        "busy": app._watcher_busy, "enabled": app._watcher_enabled,
        "extra": {k: getattr(app, k, None) for k in ("_last_presence_ts", "_last_watcher_checked_all", "_watcher_timer_id")},
    }
    return json.loads(json.dumps(out, default=str))


def case_hash(out: dict) -> str:
    blob = json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def record_all(app_cls=_App) -> dict:
    return {"cases": CASES, "hashes": [case_hash(record(c, app_cls)) for c in range(CASES)]}


class WatcherCycleGoldenTests(unittest.TestCase):
    def test_cycle_matches_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(golden["cases"], CASES)
        changed = [c for c in range(CASES) if case_hash(record(c)) != golden["hashes"][c]]
        self.assertEqual(
            changed[:20], [],
            f"{len(changed)} case(s) behave differently; see one with: python -m tests.test_watcher_cycle_golden --show {changed[0] if changed else 0}",
        )

    def test_cases_reach_every_branch(self):
        logs = [e[1] for c in range(0, CASES, 4) for e in record(c)["rec"] if e[0] == "log"]
        for needle in ("recently launched", "already running", "healthy client", "cooldown", "Presence API",
                       "Error on", "Relaunched", "Post-launch"):
            self.assertTrue(any(needle in m for m in logs), needle)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.write_text(json.dumps(record_all()) + "\n", encoding="utf-8")
        print("wrote", GOLDEN)
    elif "--show" in sys.argv:
        print(json.dumps(record(int(sys.argv[sys.argv.index("--show") + 1])), indent=1, ensure_ascii=False))
    else:
        unittest.main()
