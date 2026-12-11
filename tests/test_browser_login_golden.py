"""Golden test of the browser sign-in flow (`BrowserLoginHelper.login_and_get_cookie`) with seeded fakes.

Nothing real is started: the browser process, DevTools HTTP endpoint, DevTools socket, account
check, temp folder and clock are all fakes that give seeded random answers. These include a
browser that exits, foreign DevTools addresses, socket errors of every kind, cookies that are
short, foreign or not yet active, a failed or odd account check, cancel part-way, a status
callback that throws, and a temp folder that is slow to delete. Every call the flow makes and
its result (or error) are recorded.

Recorded with the flow as it was before it was split up (code-quality Phase 3); old and new gave
identical results on 3000 cases. The golden keeps a short hash per case.

See what a case does now:   python -m tests.test_browser_login_golden --show 17
Regenerate (only after an intended behaviour change):  python -m tests.test_browser_login_golden --regenerate
"""

import hashlib
import json
import pathlib
import random
import subprocess as real_subprocess
import sys
import threading
import types
import unittest
from unittest import mock

import app.core.cdp_login as cdp_login

H = cdp_login.BrowserLoginHelper
GOLDEN = pathlib.Path(__file__).with_name("golden") / "browser_login.json"
CASES = 1500
PORT = 9333
GOOD = "A" * 60


def record(case: int, login=None) -> dict:
    login = login or H.login_and_get_cookie
    r = random.Random(case)
    rec: list = []
    clock = [100.0]
    cancel = threading.Event()
    cancel_at = r.choice([None, None, None, 103.0, 112.0, 130.0])

    def t_time():
        clock[0] += 0.5
        if cancel_at is not None and clock[0] >= cancel_at and not cancel.is_set():
            cancel.set()
            rec.append(("cancel",))
        return clock[0]

    def t_sleep(s):
        rec.append(("sleep", s))
        clock[0] += s

    class Proc:
        def __init__(self, cmd, stdout=None, stderr=None):
            rec.append(("popen", cmd))
            self.exited = False
            self.exit_p = r.choice([0.0, 0.0, 0.01, 0.05])

        def poll(self):
            if not self.exited and r.random() < self.exit_p:
                self.exited = True
            rec.append(("poll", self.exited))
            return 0 if self.exited else None

        def wait(self, timeout=None):
            rec.append(("wait", timeout))
            if r.random() < 0.4:
                raise real_subprocess.TimeoutExpired("x", timeout)

        def terminate(self):
            rec.append(("terminate",))
            if r.random() < 0.3:
                raise OSError("no")

        def kill(self):
            rec.append(("kill",))
            if r.random() < 0.3:
                raise OSError("no")

    def http_get_json(url, timeout=1.5):
        rec.append(("http", url, timeout))
        if r.random() < 0.3:
            raise OSError("refused")
        if url.endswith("/json/version"):
            return {"webSocketDebuggerUrl": r.choice([f"ws://127.0.0.1:{PORT}/devtools/browser/B", "ws://evil:1/x", ""])}
        pages = []
        for i in range(r.randint(0, 3)):
            pages.append({
                "type": r.choice(["page", "page", "worker"]),
                "webSocketDebuggerUrl": r.choice([f"ws://127.0.0.1:{PORT}/devtools/page/{i}", f"ws://127.0.0.1:1/p{i}", ""]),
                "url": r.choice(["https://www.roblox.com/login", "about:blank"]),
            })
        return pages

    def cookies():
        return [
            {
                "name": r.choice([".ROBLOSECURITY", ".ROBLOSECURITY", "other"]),
                "domain": r.choice([".roblox.com", "evil.com"]),
                "value": r.choice([GOOD, "B" * 60, "short", "  " + GOOD + " "]),
            }
            for _ in range(r.randint(0, 3))
        ]

    class WS:
        def __init__(self, url, timeout=5.0):
            rec.append(("ws_open", url, timeout))
            if r.random() < 0.05:
                raise ConnectionError("cannot connect")
            self.url = url

        def call(self, method, params=None, timeout=None):
            rec.append(("call", self.url, method, params, timeout))
            if r.random() < 0.08:
                raise r.choice([EOFError("eof"), ConnectionError("gone"), OSError("os"), ValueError("bad"), TimeoutError("slow")])
            if method == "Target.getBrowserContexts":
                return {"browserContextIds": r.choice([[], ["c1"], ["c1", "", "c2"]])}
            if method in ("Storage.getCookies", "Network.getAllCookies"):
                return {"cookies": cookies()} if r.random() < 0.9 else {}
            return {}

        def close(self):
            rec.append(("ws_close", self.url))

    def verify(val):
        rec.append(("verify", val))
        k = r.random()
        if k < 0.4:
            raise RuntimeError("HTTP 401 " + "z" * 130)
        if k < 0.45:
            return None
        return {"name": "Demo", "id": 7}

    def rmtree(path, ignore_errors=False):
        rec.append(("rmtree", path, ignore_errors))
        if not ignore_errors and r.random() < 0.3:
            raise OSError("busy")

    def on_status(msg):
        rec.append(("status", msg))
        if r.random() < 0.1:
            raise RuntimeError("ui gone")

    browser = r.choice([(None, None), ("Microsoft Edge", "msedge.exe"), ("Google Chrome", "chrome.exe"), ("Brave", "brave.exe")])
    timeout_sec = r.choice([3.0, 10.0, 30.0])
    with mock.patch.object(cdp_login, "time", types.SimpleNamespace(time=t_time, sleep=t_sleep)), \
            mock.patch.object(cdp_login, "subprocess", types.SimpleNamespace(Popen=Proc, DEVNULL=-3)), \
            mock.patch.object(cdp_login, "tempfile", types.SimpleNamespace(mkdtemp=lambda prefix="": rec.append(("mkdtemp", prefix)) or "TMP")), \
            mock.patch.object(cdp_login, "shutil", types.SimpleNamespace(rmtree=rmtree)), \
            mock.patch.object(cdp_login, "_MiniCDPWebSocket", WS), \
            mock.patch.object(cdp_login, "cleanup_stale_login_profiles", lambda: rec.append(("cleanup_stale",))), \
            mock.patch.object(cdp_login, "RobloxAPI", types.SimpleNamespace(get_authenticated_user=verify)), \
            mock.patch.object(H, "find_browser", staticmethod(lambda: browser)), \
            mock.patch.object(H, "_pick_free_port", staticmethod(lambda: PORT)), \
            mock.patch.object(H, "_http_get_json", staticmethod(http_get_json)):
        try:
            result = ["ok", login(cancel, on_status=on_status if r.random() < 0.8 else None, timeout_sec=timeout_sec)]
        except Exception as e:
            result = ["error", type(e).__name__, str(e)]
    return json.loads(json.dumps({"result": result, "rec": rec}, default=str))


def case_hash(out: dict) -> str:
    blob = json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def record_all(login=None) -> dict:
    return {"cases": CASES, "hashes": [case_hash(record(c, login)) for c in range(CASES)]}


class BrowserLoginGoldenTests(unittest.TestCase):
    def test_login_flow_matches_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        self.assertEqual(golden["cases"], CASES)
        changed = [c for c in range(CASES) if case_hash(record(c)) != golden["hashes"][c]]
        self.assertEqual(
            changed[:20], [],
            f"{len(changed)} case(s) behave differently; see one with: python -m tests.test_browser_login_golden --show {changed[0] if changed else 0}",
        )

    def test_cases_reach_every_outcome(self):
        outcomes = set()
        for c in range(0, CASES, 3):
            res = record(c)["result"]
            outcomes.add("ok" if res[0] == "ok" else res[2].split(" (")[0][:30])
        for needle in ("ok", "No supported browser found", "Login cancelled.", "Login window was closed bef",
                       "Login timed out. Please try a", "Login timed out: signed in, b", "Browser closed before login c"):
            self.assertTrue(any(o.startswith(needle[:25]) for o in outcomes), needle)


if __name__ == "__main__":
    if "--regenerate" in sys.argv:
        GOLDEN.write_text(json.dumps(record_all()) + "\n", encoding="utf-8")
        print("wrote", GOLDEN)
    elif "--show" in sys.argv:
        print(json.dumps(record(int(sys.argv[sys.argv.index("--show") + 1])), indent=1, ensure_ascii=False))
    else:
        unittest.main()
