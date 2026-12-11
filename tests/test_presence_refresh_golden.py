"""Golden test of the account status refresh (`PresenceMixin._refresh_statuses`) on seeded random states.

Each case builds synthetic accounts and settings; fakes give seeded answers for local clients,
user-ID lookup and Presence (including errors). Between the worker and the Tk-thread apply step,
accounts may change (status, launch time) or be removed, as they can in the app. Every call,
log line and status line, and the final accounts, are recorded.

Recorded with the refresh as it was before it was split up (code-quality Phase 3); old and new
gave identical results on 3000 cases. The golden keeps a short hash per case.

See what a case does now:   python -m tests.test_presence_refresh_golden --show 17
Regenerate (only after an intended behaviour change):  python -m tests.test_presence_refresh_golden --regenerate
"""

import contextlib
import copy
import hashlib
import json
import pathlib
import random
import sys
import types
import unittest
from unittest import mock

import app.ui.controllers.presence as presence

GOLDEN = pathlib.Path(__file__).with_name("golden") / "presence_refresh.json"
CASES = 3000


class _Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v


class _App(presence.PresenceMixin):
    """Just enough of the main window; `after(0, fn)` may change accounts, then runs `fn`."""

    def after(self, ms, f=None):
        self.rec.append(("after", ms))
        if ms == 0 and f is not None:
            k = self.r.random()
            if self.accounts and k < 0.15:
                victim = self.r.choice(self.accounts)
                victim["_status"] = "Launching..."
                self.rec.append(("mutate_status", victim.get("username")))
            elif self.accounts and k < 0.25:
                self.accounts.pop(self.r.randrange(len(self.accounts)))
                self.rec.append(("removed",))
            elif self.accounts and k < 0.3:
                self.r.choice(self.accounts)["_last_launch_ts"] = 999.0
                self.rec.append(("stamped",))
            f()
        return "id"

    def after_cancel(self, _id):
        self.rec.append(("after_cancel",))

    def _set_status(self, m, log=False):
        self.rec.append(("status", m, log))

    def _append_log(self, m):
        self.rec.append(("log", m))

    def _refresh_table(self):
        self.rec.append(("refresh",))

    def _save_accounts(self):
        self.rec.append(("save",))

    def _get_any_cookie(self):
        return "ck"

    def _schedule_next_presence_refresh(self):
        self.rec.append(("schedule",))

    def _presence_interval_sec(self):
        return 30


def record(case: int, app_cls=_App) -> dict:
    r = random.Random(case)
    rec: list = []
    app = app_cls.__new__(app_cls)
    app.rec, app.r = rec, random.Random(case * 7 + 1)
    app.accounts = []
    for i in range(r.randint(0, 6)):
        a = {
            "username": f"Demo{i:03d}", "user_id": r.choice(["", "", "12", "34", "x"]), "cookie": r.choice(["", "ck"]),
            "_status": r.choice([None, "Idle", "Error: x", "Running ✓"]), "_pids": r.choice([[], [5], [5, 6]]),
            "_tracker_id": r.choice(["", "t"]), "_last_launch_ts": r.choice([None, 10.0]),
        }
        if r.random() < 0.2:
            a["_uid_lookup_logged"] = True
        app.accounts.append(a)

    class WinUtils:
        def find_roblox_pids_for_account(self, tracked_pids, tracker_id, user_id, exclude_pids=None):
            v = [p for p in r.choice([[], [5], [5, 6], [7]]) if p not in (exclude_pids or set())]
            rec.append(("find", tracked_pids, tracker_id, user_id, sorted(exclude_pids or ()), v))
            return v

    app.win_utils = WinUtils()
    app.auto_presence_var = _Var(r.random() < 0.5)
    app.auto_relaunch_var = _Var(r.random() < 0.5)
    app.watcher_mode_var = _Var(r.choice(["Process", "Process + Presence", None]))
    app._last_watcher_checked_all = r.random() < 0.5
    app._last_presence_ts = r.choice([0.0, 95.0, 99.0, 80.0, 74.0, 74.5, 75.0])
    app._presence_busy = r.random() < 0.1
    app._presence_stale = False
    app.refresh_btn = "btn"
    hidden = r.random() < 0.15

    def auth(cookie):
        rec.append(("auth", cookie))
        if r.random() < 0.3:
            raise RuntimeError("expired " + "q" * 130)
        return r.choice([{"id": 88}, {"id": None}, {}])

    def presences(uids, cookie=None):
        rec.append(("presences", uids))
        if r.random() < 0.15:
            raise OSError("api down " + "w" * 70)
        return {
            u: {"type": r.choice([0, 1, 2]), "label": "L", "place_id": None, "game_id": None, "last_location": ""}
            for u in uids
            if r.random() < 0.8
        }

    @contextlib.contextmanager
    def scan(_wu):
        rec.append(("scan_enter",))
        yield
        rec.append(("scan_exit",))

    class SyncThread:
        def __init__(self, target, daemon=None):
            self.t = target

        def start(self):
            self.t()

    with mock.patch.object(presence, "RobloxAPI", types.SimpleNamespace(get_authenticated_user=auth, get_presences=presences)), \
            mock.patch.object(presence, "scan_session", scan), mock.patch.object(presence, "is_hidden", lambda a: hidden), \
            mock.patch.object(presence, "set_busy", lambda b, on, text=None: rec.append(("busy", on, text))), \
            mock.patch.object(presence, "time", types.SimpleNamespace(monotonic=lambda: 100.0)), \
            mock.patch.object(presence.threading, "Thread", SyncThread):
        try:
            app._refresh_statuses(silent=r.random() < 0.5)
            result = "ok"
        except Exception as e:
            result = f"{type(e).__name__}: {e}"
    out = {
        "result": result, "rec": rec, "accounts": copy.deepcopy(app.accounts), "busy": app._presence_busy,
        "stale": app._presence_stale, "ts": app._last_presence_ts,
    }
    return json.loads(json.dumps(out, default=str))


def case_hash(out: dict) -> str:
    blob = json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def record_all(app_cls=_App) -> dict:
    return {"cases": CASES, "hashes": [case_hash(record(c, app_cls)) for c in range(CASES)]}


class PresenceRefreshGoldenTests(unittest.TestCase):
    def test_refresh_matches_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(golden["cases"], CASES)
        changed = [c for c in range(CASES) if case_hash(record(c)) != golden["hashes"][c]]
        self.assertEqual(
            changed[:20], [],
            f"{len(changed)} case(s) behave differently; see one with: python -m tests.test_presence_refresh_golden --show {changed[0] if changed else 0}",
        )

    def test_cases_reach_every_branch(self):
        kinds = set()
        for c in range(0, CASES, 3):
            for e in record(c)["rec"]:
                kinds.add(e[0] if e[0] != "status" else e[1].split(":")[0][:10])
        for k in ("auth", "presences", "log", "save", "removed", "mutate_status", "stamped", "Refreshing", "Refreshed"):
            self.assertIn(k, kinds)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.write_text(json.dumps(record_all()) + "\n", encoding="utf-8")
        print("wrote", GOLDEN)
    elif "--show" in sys.argv:
        print(json.dumps(record(int(sys.argv[sys.argv.index("--show") + 1])), indent=1, ensure_ascii=False))
    else:
        unittest.main()
