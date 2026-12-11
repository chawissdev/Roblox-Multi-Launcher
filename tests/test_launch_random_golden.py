"""Golden test of `launch_single_account` on seeded random inputs (complements test_launch_golden).

`test_launch_golden` pins 13 named situations. This one runs 3000 seeded random combinations:
- **Accounts:** account fields, overrides, follow-user, and the shuffle/smallest switches.
- **Server state:** the shared used/full/join-count sets.
- **Fakes, all seeded:** `win_utils`, the Roblox API (targets, server picks with odd server
  data, launch errors) and time.

Every call made, the result or error, the account afterwards and the shared sets are recorded.

Recorded with the function as it was before it was split up (code-quality Phase 3); old and new
gave identical results on 4000 cases. The golden keeps a short hash per case.

See what a case does now:   python -m tests.test_launch_random_golden --show 17
Regenerate (only after an intended behaviour change):  python -m tests.test_launch_random_golden --regenerate
"""

import copy
import hashlib
import json
import pathlib
import random
import sys
import types
import unittest
from unittest import mock

import app.services.launcher_service as launcher_service

GOLDEN = pathlib.Path(__file__).with_name("golden") / "launch_random.json"
CASES = 3000


def record(case: int, launch=None) -> dict:
    launch = launch or launcher_service.launch_single_account
    r = random.Random(case)
    rec: list = []
    clock = [500.0]

    def t_time():
        clock[0] += 0.1
        return clock[0]

    def t_sleep(s):
        rec.append(("sleep", s))
        clock[0] += s

    class WinUtils:
        def find_roblox_pids_for_account(self, tracked_pids, tracker_id, user_id, exclude_pids=None):
            v = r.choice([[], [], [21], [21, 22], [31]])
            rec.append(("find", list(tracked_pids), tracker_id, user_id, sorted(exclude_pids) if exclude_pids else exclude_pids, v))
            return v

        def close_roblox_pids_graceful(self, pids):
            v = [p for p in pids if r.random() < 0.7]
            rec.append(("close", list(pids), v))
            return v

        def _enum_roblox_pids(self):
            v = r.choice([[], [21], [21, 40], [40, 41], [31, 40]])
            rec.append(("enum", v))
            return v

        def get_process_cmdline(self, pid):
            v = r.choice(["", "x --tracker T1", "T2"])
            rec.append(("cmdline", pid, v))
            return v

    app = types.SimpleNamespace()
    app.win_utils = WinUtils()
    app.stop_flag = r.random() < 0.1
    app._append_log = lambda m: rec.append(("log", m))
    if r.random() < 0.7:
        app._get_any_cookie = lambda: "any-cookie"
    acc = {
        "username": r.choice(["Demo001", None]) or "Demo001", "user_id": r.choice(["7", "", None]),
        "target": r.choice(["1818", "", "  ", "https://www.roblox.com/games/1818"]),
        "job_id": r.choice(["", "", "abc-job"]), "cookie": r.choice(["c1", ""]),
        "_pids": r.choice([[], [21]]), "_tracker_id": r.choice(["", "T0"]),
    }
    if r.random() < 0.2:
        del acc["username"]
    others = [{"username": "o1", "_pids": r.choice([[], [31], [40]])}, {"username": "o2"}]
    app.accounts = [acc] + others if r.random() < 0.8 else others

    def parse_target(t):
        rec.append(("parse", t))
        k = r.random()
        if k < 0.1:
            raise ValueError("bad target")
        return {"type": "place", "place_id": "1818"} if k < 0.8 else {"type": "user"}

    def pick(place_id, cookie="", exclude_ids=None, prefer_smallest=False, exact_smallest=False):
        rec.append(("pick", place_id, cookie, sorted(exclude_ids) if exclude_ids is not None else None, prefer_smallest, exact_smallest))
        k = r.random()
        if k < 0.1:
            raise OSError("api")
        if k < 0.25:
            return None, None
        job = r.choice(["j1", "j2", "j3"])
        srv = r.choice([
            None, {"playing": 3, "maxPlayers": 5, "ping": 40}, {"playing": 4, "maxPlayers": 5},
            {"playing": "x", "maxPlayers": "y"}, {"maxPlayers": 5}, {"playing": 1, "maxPlayers": 0, "ping": 0},
        ])
        return job, srv

    def launch_account(cookie, target="", job_id="", follow_user_id=""):
        rec.append(("launch", cookie, target, job_id, follow_user_id))
        if r.random() < 0.05:
            raise RuntimeError("launch failed")
        return "details", r.choice(["", "T1", "T2"])

    kwargs = {}
    for k, choices in (("override_target", ["", "999"]), ("override_job_id", ["", "ovr-job"]), ("follow_user_id", ["", "55"]),
                       ("allow_shuffle", [True, False]), ("force_smallest_server", [False, True]), ("log_prefix", ["", "[W] "])):
        if r.random() < 0.5:
            kwargs[k] = r.choice(choices)
    used = set(r.choice([[], ["j1"]])) if r.random() < 0.7 else None
    full = set(r.choice([[], ["j2"]])) if r.random() < 0.7 else None
    counts = {"j1": r.choice([0, 1, 3])} if r.random() < 0.7 else None
    kwargs.update(used_shuffle_jobs=used, smallest_full_jobs=full, smallest_join_counts=counts)
    opts = {"auto_close_dup": r.random() < 0.5, "shuffle_server": r.random() < 0.6, "prefer_smallest": r.random() < 0.5}
    if r.random() < 0.7:
        kwargs["opts"] = opts

    with mock.patch.object(launcher_service, "time", types.SimpleNamespace(time=t_time, sleep=t_sleep)), \
            mock.patch.object(launcher_service, "snapshot_launch_options", lambda a: rec.append(("snapshot",)) or dict(opts)), \
            mock.patch.object(
                launcher_service, "RobloxAPI",
                types.SimpleNamespace(parse_target=parse_target, pick_server_job_id=pick, launch_account=launch_account),
            ):
        try:
            result = ["ok", launch(app, acc, **kwargs)]
        except Exception as e:
            result = ["error", type(e).__name__, str(e)]
    out = {
        "result": result, "rec": rec, "acc": copy.deepcopy(acc),
        "sets": [sorted(used) if used is not None else None, sorted(full) if full is not None else None, counts],
    }
    return json.loads(json.dumps(out, default=str))


def case_hash(out: dict) -> str:
    blob = json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def record_all(launch=None) -> dict:
    return {"cases": CASES, "hashes": [case_hash(record(c, launch)) for c in range(CASES)]}


class LaunchRandomGoldenTests(unittest.TestCase):
    def test_launch_matches_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(golden["cases"], CASES)
        changed = [c for c in range(CASES) if case_hash(record(c)) != golden["hashes"][c]]
        self.assertEqual(
            changed[:20], [],
            f"{len(changed)} case(s) behave differently; see one with: python -m tests.test_launch_random_golden --show {changed[0] if changed else 0}",
        )

    def test_cases_reach_every_branch(self):
        logs = [e[1] for c in range(0, CASES, 3) for e in record(c)["rec"] if e[0] == "log"]
        for needle in ("Closed previous instance", "Shuffle lookup skipped", "Smallest server lookup skipped",
                       "No non-full public servers"):
            self.assertTrue(any(needle in m for m in logs), needle)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.write_text(json.dumps(record_all()) + "\n", encoding="utf-8")
        print("wrote", GOLDEN)
    elif "--show" in sys.argv:
        print(json.dumps(record(int(sys.argv[sys.argv.index("--show") + 1])), indent=1, ensure_ascii=False))
    else:
        unittest.main()
