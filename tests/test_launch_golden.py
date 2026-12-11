"""Characterization ("golden") tests for launch_single_account, written before refactoring it
(docs/code-quality-audit.md, Q2). Each scenario runs with a fake win_utils, a mocked RobloxAPI
(nothing is launched, no network) and a fake clock, and compares the result, the account's
fields, the log and every outside call with tests/golden/launch_single_account.json.

Regenerate on purpose only:  python -m tests.test_launch_golden --regenerate
"""

import json
import pathlib
import sys
import unittest
from unittest import mock

from app.services import launcher_service
from app.services.launcher_service import launch_single_account

GOLDEN = pathlib.Path(__file__).resolve().parent / "golden" / "launch_single_account.json"
TRACKER = "777000111"
JOB = "11111111-2222-3333-4444-555555555555"


class _Clock:
    def __init__(self):
        self.now = 5000.0

    def time(self):
        return self.now

    def sleep(self, sec):
        self.now += sec


class _WinUtils:
    def __init__(self, calls, pid_seq, cmdlines=None, existing=(), warm=()):
        self.calls = calls
        self._seq = [list(p) for p in pid_seq]
        self._cmd = cmdlines or {}
        self._existing = list(existing)
        self._warm = list(warm)

    def _enum_roblox_pids(self):
        pids = self._seq.pop(0) if len(self._seq) > 1 else self._seq[0]
        self.calls.append(["enum", sorted(pids)])
        return list(pids)

    def get_process_cmdline(self, pid):
        self.calls.append(["cmdline", pid])
        return self._cmd.get(pid, "")

    def find_roblox_pids_for_account(self, tracked_pids=(), tracker_id="", user_id="", exclude_pids=None):
        self.calls.append(["find", list(tracked_pids), tracker_id, user_id, sorted(exclude_pids or [])])
        # The duplicate check passes no exclude_pids; the warm-start scan after launch does.
        return list(self._existing if exclude_pids is None else self._warm)

    def close_roblox_pids_graceful(self, pids):
        self.calls.append(["close", list(pids)])
        return list(pids)


class _App:
    def __init__(self, wu, accounts, stop=False):
        self.win_utils = wu
        self.accounts = accounts
        self.stop_flag = stop
        self.logs = []

    def _append_log(self, msg):
        self.logs.append(msg)

    def _get_any_cookie(self):
        return "FAKE-ANY-COOKIE"


def _acc(**kw):
    base = {"username": "Demo001", "user_id": "100001", "cookie": "FAKE-COOKIE-1", "target": "1818"}
    base.update(kw)
    return base


OPTS = {"auto_close_dup": False, "shuffle_server": False, "prefer_smallest": False}

# name -> dict(acc, others, opts, kwargs, pid_seq, cmdlines, existing, warm, pick, stop)
SCENARIOS = {
    "no_map_set": dict(acc=_acc(target=""), pid_seq=[[]]),
    "basic_new_pid": dict(pid_seq=[[1], [1], [1, 50]]),
    "tracker_match_preferred": dict(pid_seq=[[], [50, 51]], cmdlines={51: f"--browsertrackerid {TRACKER}"}),
    "other_accounts_pids_excluded": dict(others=[{"username": "Other", "_pids": [60]}], pid_seq=[[], [60, 61]]),
    "timeout_no_pid": dict(pid_seq=[[]]),
    "stop_flag_set": dict(pid_seq=[[]], stop=True),
    "warm_start_handoff": dict(pid_seq=[[5]], warm=[5]),
    "auto_close_duplicate": dict(
        acc=_acc(_pids=[40], _tracker_id="old"), opts={**OPTS, "auto_close_dup": True}, existing=[40], pid_seq=[[], [70]]
    ),
    "shuffle_picks_server": dict(
        opts={**OPTS, "shuffle_server": True, "prefer_smallest": True},
        kwargs={"used_shuffle_jobs": set()},
        pick=(JOB, {"playing": 3, "maxPlayers": 10}),
        pid_seq=[[], [80]],
    ),
    "shuffle_skipped_with_job_id": dict(acc=_acc(job_id=JOB), opts={**OPTS, "shuffle_server": True}, pid_seq=[[], [81]]),
    "shuffle_lookup_error_logged": dict(opts={**OPTS, "shuffle_server": True}, pick=RuntimeError("API down"), pid_seq=[[], [82]]),
    "follow_user_no_shuffle": dict(
        acc=_acc(target=""), opts={**OPTS, "shuffle_server": True}, kwargs={"follow_user_id": "200002"}, pid_seq=[[], [83]]
    ),
    "smallest_server_capacity": dict(
        kwargs={"force_smallest_server": True, "smallest_full_jobs": set(), "smallest_join_counts": {JOB: 1}},
        pick=(JOB, {"playing": 8, "maxPlayers": 10, "ping": 42}),
        pid_seq=[[], [84]],
    ),
}


def _plain(value):
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, float):
        return round(value, 6)
    return value


def record(name: str) -> dict:
    sc = SCENARIOS[name]
    calls = []
    acc = dict(sc.get("acc") or _acc())
    accounts = [acc] + [dict(o) for o in sc.get("others", [])]
    wu = _WinUtils(calls, sc["pid_seq"], sc.get("cmdlines"), sc.get("existing", ()), sc.get("warm", ()))
    app = _App(wu, accounts, stop=bool(sc.get("stop")))
    kwargs = {k: (set(v) if isinstance(v, set) else dict(v) if isinstance(v, dict) else v) for k, v in sc.get("kwargs", {}).items()}
    clock = _Clock()

    def fake_launch(cookie, target="", job_id="", follow_user_id=""):
        calls.append(["launch_account", cookie, target, job_id, follow_user_id])
        return "Launched OK", TRACKER

    def fake_pick(place_id, **kw):
        calls.append(["pick_server", place_id, _plain(kw)])
        pick = sc.get("pick")
        if isinstance(pick, Exception):
            raise pick
        return pick if pick else (None, None)

    with mock.patch.object(launcher_service, "time", clock), mock.patch.object(
        launcher_service.RobloxAPI, "launch_account", side_effect=fake_launch
    ), mock.patch.object(launcher_service.RobloxAPI, "pick_server_job_id", side_effect=fake_pick):
        ok, elapsed, info = launch_single_account(app, acc, opts=dict(sc.get("opts", OPTS)), log_prefix="[T] ", **kwargs)
    return {
        "result": [ok, round(elapsed, 6), info],
        "account": _plain({k: v for k, v in acc.items() if k.startswith("_")}),
        "kwargs_after": _plain(kwargs),
        "logs": app.logs,
        "calls": _plain(calls),
    }


def record_all() -> dict:
    return {name: record(name) for name in SCENARIOS}


class LaunchSingleAccountGoldenTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_golden_covers_every_scenario(self):
        self.assertEqual(set(self.golden), set(SCENARIOS))

    def test_output_matches_golden(self):
        for name, expected in sorted(self.golden.items()):
            with self.subTest(scenario=name):
                self.assertEqual(record(name), expected)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(record_all(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        unittest.main()
