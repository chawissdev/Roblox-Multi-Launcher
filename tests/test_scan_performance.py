"""Performance Phase 1: the status scan parses each Roblox log once per cycle, with the same
matching rules as `WindowsUtils._log_matches_account`. Synthetic logs only."""

import os
import random
import shutil
import tempfile
import time
import unittest
from unittest import mock

from app.system.win_utils import WindowsUtils

_FILLER = "2026-12-09T10:00:00.000Z,12.345678,1a2b,6 [FLog::Output] Rendering frame stats id=12345 ok placeId=1234567890123\n"


def _fake_accounts(n):
    return [{"username": f"Demo{i:03d}", "user_id": str(100000 + i)} for i in range(n)]


class _FakeClients:
    """N fake Roblox processes, each with a synthetic log naming its own account."""

    def __init__(self, n_clients, n_accounts, log_bytes=600_000):
        self.dir = tempfile.mkdtemp(prefix="rml_scan_")
        self.accounts = _fake_accounts(n_accounts)
        self.proc_map, self.log_map, self.expected = {}, {}, {}
        body = _FILLER * (log_bytes // len(_FILLER))
        for i in range(n_clients):
            pid = 50000 + i
            path = os.path.join(self.dir, f"client_{i}.log")
            uid = self.accounts[i]["user_id"]
            # alternate where the identity line sits: head for some, tail (warm tray start) for others
            line = f"LogWin32BTId set RBXEventTrackerV2 as rbxuid={uid}&browserid={7000000000 + i}\n"
            with open(path, "w", encoding="utf-8") as f:
                f.write(line + body if i % 2 == 0 else body + line)
            self.proc_map[pid] = 4
            self.log_map[pid] = [path]
            self.expected[self.accounts[i]["username"]] = [pid]

    def win_utils(self):
        w = WindowsUtils()
        w.is_windows = True
        w._snapshot_roblox_and_crashhandlers = lambda: (dict(self.proc_map), [])
        w._enum_crashhandler_log_map = lambda: self.log_map
        return w

    def cycle(self, w, tracked=None):
        """One presence-style pass over all accounts, as `_refresh_statuses` does."""
        claimed, found = set(), {}
        with w.scan_cache():
            for acc in self.accounts:
                pids = w.find_roblox_pids_for_account(
                    tracked_pids=(tracked or {}).get(acc["username"], []),
                    user_id=acc["user_id"],
                    exclude_pids=claimed,
                )
                claimed.update(pids)
                found[acc["username"]] = pids
        return found

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class ScanResultTests(unittest.TestCase):
    def test_each_running_account_gets_its_own_process(self):
        clients = _FakeClients(6, 9, log_bytes=400_000)
        try:
            found = clients.cycle(clients.win_utils())
        finally:
            clients.cleanup()
        for acc in clients.accounts:
            self.assertEqual(found[acc["username"]], clients.expected.get(acc["username"], []), acc["username"])

    def test_tracker_id_still_matches_a_log(self):
        clients = _FakeClients(3, 3, log_bytes=50_000)
        try:
            w = clients.win_utils()
            with w.scan_cache():
                self.assertEqual(w.find_roblox_pids_for_account(tracker_id="7000000001"), [50001])
                self.assertEqual(w.find_roblox_pids_for_account(tracker_id="700000000"), [50000, 50001, 50002])  # substring of each
                self.assertEqual(w.find_roblox_pids_for_account(tracker_id="7000000009"), [])
        finally:
            clients.cleanup()


class ScanCostTests(unittest.TestCase):
    def test_each_log_is_parsed_once_per_cycle(self):
        clients = _FakeClients(8, 14, log_bytes=100_000)
        try:
            w = clients.win_utils()
            with mock.patch.object(WindowsUtils, "_extract_log_user_ids", wraps=WindowsUtils._extract_log_user_ids) as parse:
                clients.cycle(w)
            self.assertLessEqual(parse.call_count, len(clients.log_map))
        finally:
            clients.cleanup()

    def test_twenty_clients_scan_quickly(self):
        # Before Phase 1 this took about 1.3 s on the dev PC (O(accounts x clients) regex passes).
        clients = _FakeClients(20, 30)
        try:
            w = clients.win_utils()
            clients.cycle(w)  # warm the OS file cache
            times = []
            for _ in range(3):
                t = time.perf_counter()
                found = clients.cycle(w)
                times.append(time.perf_counter() - t)
            self.assertEqual(sum(1 for v in found.values() if v), 20)
            self.assertLess(min(times), 0.35, f"scan cycle took {min(times):.3f}s")
        finally:
            clients.cleanup()


class MatchingEquivalenceTests(unittest.TestCase):
    """The fast path must agree with `_log_matches_account` on every text, tracker and user id."""

    def _texts(self, rng):
        pieces = [
            "rbxuid={u}", "RBXUID={u}", "xrbxuid={u}", "rbxuid={u}abc", "rbxuid={u}_", "rbxuid={u}0",
            '"userid":{u}', '"userId": "{u}"', "userid = {u}", "UserID:\n {u}", "userid='{u}'", "rbxuserid={u}",
            "userid={u}٣", "browserid={t}", "job {t}99", "id=0{u}", '"userid"rbxuid={u}', "userid: x{u}",
            "Players.Demo{u}.PlayerGui", "rbxuid= {u}", "rbxuid={u}é",
        ]
        for _ in range(400):
            parts = []
            for _ in range(rng.randint(1, 5)):
                parts.append(rng.choice(pieces).format(u=rng.choice(["111", "1110", "222333", "0111"]), t=rng.choice(["12345678901", "99999"])))
                parts.append(rng.choice([" ", "\n", "&", ",", "", "ſ", "\t"]))
            yield "".join(parts)

    def test_fast_matching_agrees_with_the_original_rules(self):
        rng = random.Random(1234)
        w = WindowsUtils()
        users = ["111", "1110", "222333", "0111", " 111 ", "", "11a"]
        trackers = ["", "12345678901", "2345678901", "99999", "123"]
        checked = 0
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "x.log")
            for text in self._texts(rng):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                with w.scan_cache():
                    for uid in users:
                        for tid in trackers:
                            expected = WindowsUtils._log_matches_account(text, tracker_id=tid, user_id=uid)
                            got = w._log_snippet_matches(path, tracker_id=tid, user_id=uid)
                            self.assertEqual(got, expected, f"text={text!r} tracker={tid!r} user={uid!r}")
                            checked += 1
        self.assertGreater(checked, 10000)


if __name__ == "__main__":
    unittest.main()
