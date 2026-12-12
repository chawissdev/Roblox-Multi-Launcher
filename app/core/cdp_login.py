"""Pure-stdlib Chrome/Edge DevTools Protocol (CDP) browser login helper."""

import base64
import json
import logging
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

if sys.platform == "win32":
    import winreg

from app.core import error_log
from app.core.roblox_api import RobloxAPI

logger = logging.getLogger(__name__)

# For the browser's DevTools endpoints on 127.0.0.1 only. urllib's default opener sends even
# loopback requests through a system or HTTP_PROXY proxy (it has no automatic localhost bypass),
# which can't reach our browser, so login would time out on PCs that use a proxy.
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_VERIFY_MAX_ATTEMPTS = 5  # per cookie value
_VERIFY_RETRY_DELAY = 2.0  # seconds between attempts
_PROFILE_PREFIX = "rbx_login_"
# macOS: Edge/Chrome with a fresh profile can list a new-tab/welcome page before the login tab, and a
# page socket only sees its own tab's cookies (InPrivate is a separate context), so the sign-in was
# never seen. There the login keeps moving to the roblox.com tab once it exists. Windows keeps the
# recorded behaviour (tests/golden/browser_login.json).
_PREFER_ROBLOX_TAB = sys.platform == "darwin"


def _is_roblox_page(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    return host == "roblox.com" or host.endswith(".roblox.com")


def cleanup_stale_login_profiles(max_age_sec: float = 600.0, tmp_root: str | None = None) -> int:
    """Delete temporary login browser profiles left behind by a crash or a killed app.

    Only folders named rbx_login_* that are older than `max_age_sec` are touched, so a login
    in progress (in this or another instance) is never affected. Best effort; returns the count.
    """
    root = tmp_root or tempfile.gettempdir()
    removed = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    now = time.time()
    for name in names:
        if not name.startswith(_PROFILE_PREFIX):
            continue
        path = os.path.join(root, name)
        try:
            if not os.path.isdir(path) or os.path.islink(path) or now - os.path.getmtime(path) < max_age_sec:
                continue
            shutil.rmtree(path)
            removed += 1
        except OSError:
            pass
    return removed


class _MiniCDPWebSocket:
    """Minimal pure-stdlib RFC 6455 WebSocket client for localhost Chrome/Edge CDP."""

    def __init__(self, ws_url: str, timeout: float = 5.0):
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._msg_id = 0

        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        )
        self.sock.sendall(req.encode("ascii"))

        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket handshake closed unexpectedly.")
            resp += chunk
            if len(resp) > 65536:
                raise ConnectionError("CDP WebSocket handshake header too large.")

        header_line = resp.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if "101" not in header_line:
            raise ConnectionError(f"CDP WebSocket upgrade rejected: {header_line}")

        # Keep any leftover bytes received right after HTTP headers
        self._buf = bytearray(resp.split(b"\r\n\r\n", 1)[1])

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("CDP WebSocket connection closed.")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes):
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = secrets.token_bytes(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_json(self, obj: dict):
        data = json.dumps(obj).encode("utf-8")
        self._send_frame(0x1, data)

    def recv_text(self) -> str:
        fragments = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            payload = self._recv_exact(length) if length else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                raise EOFError("CDP WebSocket closed by browser.")
            if opcode == 0x9:  # Ping -> reply Pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict = None, timeout: float = 5.0) -> dict:
        self._msg_id += 1
        req_id = self._msg_id
        self.sock.settimeout(timeout)
        self.send_json({"id": req_id, "method": method, "params": params or {}})
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = self.recv_text()
            msg = json.loads(raw)
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}
        raise TimeoutError(f"CDP {method} timed out.")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except Exception:  # socket may already be gone
            pass
        try:
            self.sock.close()
        except Exception:  # already closed
            pass


class BrowserLoginHelper:
    """
    Opens an isolated, temporary Microsoft Edge / Google Chrome window directly to
    https://www.roblox.com/login so the user can sign in normally (Password, 2FA,
    Quick Login, or CAPTCHA) without copying cookies manually. Once Roblox sets
    `.ROBLOSECURITY`, it reads it via localhost CDP, verifies the account, closes
    the login window cleanly, and wipes the temporary browser profile.
    """

    @staticmethod
    def find_browser():
        """Locate an installed Chromium-based browser (Windows or macOS). Returns (name, path) or (None, None)."""
        if sys.platform == "darwin":
            from app.system.mac import paths as mac_paths

            return mac_paths.find_browser()
        if sys.platform != "win32":
            return None, None

        candidates = [
            ("Microsoft Edge", [
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
            ], "msedge.exe"),
            ("Google Chrome", [
                os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
            ], "chrome.exe"),
            ("Brave", [
                os.path.join(os.environ.get("PROGRAMFILES", ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
            ], "brave.exe"),
        ]

        for name, paths, reg_exe in candidates:
            for p in paths:
                if p and os.path.isfile(p):
                    return name, p
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{reg_exe}") as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and os.path.isfile(val):
                            return name, val
                except OSError:
                    pass
        return None, None

    @staticmethod
    def _pick_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    @staticmethod
    def _local_ws_url(url: str, port: int) -> str:
        """Return `url` only if it is the DevTools socket of *our* browser (ws://, loopback, our port).

        The port is found by bind-then-release, so another local program could grab it before the
        browser starts and answer /json/list with its own URLs; never connect anywhere else.
        """
        try:
            parts = urllib.parse.urlsplit(url or "")
            host, url_port = (parts.hostname or "").lower(), parts.port
        except ValueError:
            host, url_port, parts = "", None, None
        if parts is None or parts.scheme != "ws" or host not in ("127.0.0.1", "localhost") or url_port != port:
            raise ConnectionError("Refusing a DevTools address that is not this login browser.")
        return url

    @staticmethod
    def _browser_command(exe_path: str, browser_name: str, temp_dir: str, port: int) -> list:
        private_flag = "--inprivate" if "edge" in browser_name.lower() else "--incognito"
        # No --remote-allow-origins: our client sends no Origin header, so the browser's default
        # origin check (which blocks web pages from reaching the debug port) can stay on.
        return [
            exe_path,
            private_flag,
            f"--user-data-dir={temp_dir}",
            f"--remote-debugging-port={port}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-sync",
            "--new-window",
            "--window-size=680,760",
            "https://www.roblox.com/login",
        ]

    @staticmethod
    def _page_ws_urls(targets, port: int) -> list:
        """(url, page_url) for page targets whose DevTools socket belongs to our browser."""
        out = []
        for t in targets or []:
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            try:
                out.append((BrowserLoginHelper._local_ws_url(t["webSocketDebuggerUrl"], port), str(t.get("url", ""))))
            except ConnectionError:
                pass
        return out

    @staticmethod
    def _switch_to_page_ws(ws, port: int):
        """Close `ws` and connect to the first page target of our browser.

        Returns the new socket, or None (with `ws` left open) when there is no page target.
        Network and connection errors propagate to the caller.
        """
        targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/list", timeout=1.0)
        page_targets = BrowserLoginHelper._page_ws_urls(targets, port)
        if not page_targets:
            return None
        ws.close()
        return _MiniCDPWebSocket(page_targets[0][0], timeout=5.0)

    @staticmethod
    def _http_get_json(url: str, timeout: float = 1.5):
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    @staticmethod
    def login_and_get_cookie(cancel_event: threading.Event, on_status=None, timeout_sec: float = 300.0) -> dict:
        browser_name, exe_path = BrowserLoginHelper.find_browser()
        if not exe_path:
            raise RuntimeError("No supported browser found (Microsoft Edge, Google Chrome, or Brave required).")

        cleanup_stale_login_profiles()
        port = BrowserLoginHelper._pick_free_port()
        session = _LoginSession(browser_name, port, tempfile.mkdtemp(prefix=_PROFILE_PREFIX), on_status)
        try:
            session.open_browser(exe_path)
            session.connect(cancel_event)
            return session.wait_for_login(cancel_event, timeout_sec)
        except Exception as exc:
            # The trace for error.log: where the sign-in stopped (no cookie values in these messages).
            logger.warning("Browser login with %s stopped: %s", browser_name, error_log.mask_secrets(str(exc)))
            raise
        finally:
            session.cleanup()


class _LoginSession:
    """One browser sign-in for `BrowserLoginHelper.login_and_get_cookie`.

    Holds the browser process, its DevTools socket and the cookie-verify retries; `cleanup()`
    closes the window and wipes the temporary profile.
    """

    def __init__(self, browser_name: str, port: int, temp_dir: str, on_status=None):
        self.browser_name = browser_name
        self.private_label = ""
        self.port = port
        self.temp_dir = temp_dir
        self.on_status = on_status
        self.proc = None
        self.ws = None
        # True while on the browser-level socket (reads every context); False once on a page socket.
        self.use_browser_ws = True
        self.browser_ws_url = ""
        self.page_url = ""  # URL of the tab the page socket is attached to
        # A new cookie may not be active yet, or the check may hit a network blip / HTTP 429:
        # retry the same value a few times before giving up on it.
        self.verify_attempts: dict[str, int] = {}
        self.next_verify_at = 0.0
        self.last_verify_error = ""

    def notify(self, msg: str) -> None:
        if self.on_status:
            try:
                self.on_status(msg)
            except Exception:
                # The login itself goes on; the trace shows why the dialog stopped updating.
                logger.warning("Login status callback failed", exc_info=True)

    def open_browser(self, exe_path: str) -> None:
        self.private_label = "InPrivate" if "edge" in self.browser_name.lower() else "Incognito"
        self.notify(f"Opening Roblox login ({self.browser_name} {self.private_label})...")
        cmd = BrowserLoginHelper._browser_command(exe_path, self.browser_name, self.temp_dir, self.port)
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def connect(self, cancel_event: threading.Event) -> None:
        ws_url = self._wait_for_devtools(cancel_event)
        if cancel_event.is_set():
            raise RuntimeError("Login cancelled.")
        if not ws_url:
            raise RuntimeError(f"Could not connect to {self.browser_name} login session.")
        self.ws = _MiniCDPWebSocket(ws_url, timeout=5.0)
        self.notify(f"Sign in to Roblox in {self.browser_name} {self.private_label} (Password / 2FA / Quick Login)...")

    def _wait_for_devtools(self, cancel_event: threading.Event) -> str:
        """Wait for the browser's DevTools endpoint; returns the socket URL to use ("" on timeout or cancel).

        Prefers a page-level WebSocket because Incognito/InPrivate tabs live in a separate
        browserContextId where page Network.getAllCookies works directly.
        """
        port = self.port
        start_deadline = time.time() + 15.0
        while time.time() < start_deadline and not cancel_event.is_set():
            if self.proc.poll() is not None:
                raise RuntimeError("Browser closed before login could start.")
            try:
                ver = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/version", timeout=1.0)
                if ver.get("webSocketDebuggerUrl"):
                    self.browser_ws_url = BrowserLoginHelper._local_ws_url(ver["webSocketDebuggerUrl"], port)
            except Exception:  # DevTools not up yet: poll again
                pass
            try:
                targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/list", timeout=1.0)
                page_targets = BrowserLoginHelper._page_ws_urls(targets, port)
                if page_targets:
                    picked = next(
                        (t for t in page_targets if "roblox.com" in t[1].lower()),
                        page_targets[0],
                    )
                    self.use_browser_ws = False
                    self.page_url = picked[1]
                    return picked[0]
            except Exception:  # DevTools not up yet: poll again
                pass
            if self.browser_ws_url and (start_deadline - time.time()) < 10.0:
                self.use_browser_ws = True
                return self.browser_ws_url
            time.sleep(0.3)
        return ""

    def wait_for_login(self, cancel_event: threading.Event, timeout_sec: float) -> dict:
        """Poll the browser's cookies until a `.ROBLOSECURITY` verifies; returns cookie, username, user_id."""
        deadline = time.time() + timeout_sec
        while time.time() < deadline and not cancel_event.is_set():
            if self.proc.poll() is not None:
                raise RuntimeError("Login window was closed before completing sign-in.")
            if _PREFER_ROBLOX_TAB:
                self._prefer_roblox_tab()
            result = self._try_cookies(self._read_cookies())
            if result is not None:
                return result
            time.sleep(0.8)

        if cancel_event.is_set():
            raise RuntimeError("Login cancelled.")
        if self.last_verify_error:
            raise RuntimeError(
                f"Login timed out: signed in, but the Roblox account could not be verified ({self.last_verify_error}). "
                "Please try again."
            )
        raise RuntimeError("Login timed out. Please try again.")

    def _read_cookies(self) -> list:
        """Every cookie the browser has now; moves to a page socket when the current one is gone."""
        if self.use_browser_ws:
            return self._read_cookies_from_browser_socket()
        try:
            res = self.ws.call("Network.getAllCookies", timeout=3.0)
            return res.get("cookies") or []
        except (EOFError, ConnectionError, OSError):
            # Page tab may have navigated/reloaded or closed; check if browser is still alive
            if self.proc.poll() is not None:
                raise RuntimeError("Login window was closed before completing sign-in.")
            if not self._switch_to_page_socket():
                raise RuntimeError("Login window was closed before completing sign-in.")
            return []
        except Exception:
            return []  # e.g. an error reply from the page: no cookies this time, the next poll retries

    def _read_cookies_from_browser_socket(self) -> list:
        """Cookies of the default context and every Incognito/InPrivate context.

        Every call here handles its own errors, so this never raises (a lost socket shows up as
        no cookies, and the login wait times out or notices the browser closing).
        """
        cookies = []
        for cid in self._browser_context_ids():
            params = {"browserContextId": cid} if cid else {}
            try:
                res = self.ws.call("Storage.getCookies", params=params, timeout=2.5)
                cookies.extend(res.get("cookies") or [])
            except Exception:  # this context may have closed meanwhile: read the others
                pass
        return cookies

    def _browser_context_ids(self) -> list:
        """[None (default context)] plus every browser context id the browser reports."""
        ctx_ids = [None]
        try:
            ctxs = self.ws.call("Target.getBrowserContexts", timeout=2.0)
            for cid in (ctxs.get("browserContextIds") or []):
                if cid:
                    ctx_ids.append(cid)
        except Exception:  # older browsers lack this call: read the default context only (polled, so no log)
            pass
        return ctx_ids

    def _prefer_roblox_tab(self) -> None:
        """macOS: move to the roblox.com tab once it is listed, unless already on one. Its page socket
        sees that tab's (InPrivate) cookies; the browser socket may not list that context at all."""
        if not self.use_browser_ws and _is_roblox_page(self.page_url):
            return
        try:
            targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{self.port}/json/list", timeout=1.0)
            pick = next((t for t in BrowserLoginHelper._page_ws_urls(targets, self.port) if _is_roblox_page(t[1])), None)
            if pick is None:
                return
            new_ws = _MiniCDPWebSocket(pick[0], timeout=5.0)
        except Exception as exc:  # DevTools busy or the tab just closed: try again on the next poll
            logger.debug("Login: could not move to the Roblox tab yet: %s", exc)
            return
        if self.ws is not None:
            self.ws.close()
        self.ws, self.use_browser_ws, self.page_url = new_ws, False, pick[1]
        logger.info("Login: reading cookies from the Roblox sign-in tab")

    def _switch_to_page_socket(self) -> bool:
        """Move to a page-level socket of our browser; True if it did (errors count as not moved)."""
        try:
            new_ws = BrowserLoginHelper._switch_to_page_ws(self.ws, self.port)
            if new_ws is not None:
                self.ws = new_ws
                self.use_browser_ws = False
                return True
        except Exception:  # counts as not moved (see docstring)
            pass
        return False

    def _try_cookies(self, cookies: list) -> dict | None:
        """Verify each new `.ROBLOSECURITY` value (with retries); the account details once one works."""
        for c in cookies:
            if c.get("name") == ".ROBLOSECURITY" and "roblox.com" in str(c.get("domain", "")).lower():
                val = str(c.get("value") or "").strip()
                attempts = self.verify_attempts.get(val, 0)
                if len(val) > 40 and attempts < _VERIFY_MAX_ATTEMPTS and time.time() >= self.next_verify_at:
                    self.verify_attempts[val] = attempts + 1
                    self.notify("Login detected! Verifying Roblox account...")
                    try:
                        info = RobloxAPI.get_authenticated_user(val)
                        self._close_browser_window()
                        return {
                            "cookie": val,
                            "username": info.get("name", "Unknown"),
                            "user_id": str(info.get("id", "")),
                        }
                    except Exception as e:
                        # Cookie might not be fully active yet; retry it after a pause
                        self.last_verify_error = str(e)[:120]
                        self.next_verify_at = time.time() + _VERIFY_RETRY_DELAY
                        logger.warning(
                            "Login: signed in, but the account check failed (attempt %d): %s",
                            attempts + 1,
                            error_log.mask_secrets(self.last_verify_error),
                        )
        return None

    def _close_browser_window(self) -> None:
        """Ask the browser to close (best effort) once the sign-in is verified."""
        try:
            if self.use_browser_ws:
                self.ws.call("Browser.close", timeout=1.5)
            elif self.browser_ws_url:
                bws = _MiniCDPWebSocket(self.browser_ws_url, timeout=2.0)
                try:
                    bws.call("Browser.close", timeout=1.5)
                finally:
                    bws.close()
        except Exception:  # best effort: cleanup() ends the process anyway
            pass

    def cleanup(self) -> None:
        """Close the socket and the browser, then delete the temporary profile."""
        if self.ws is not None:
            try:
                if self.use_browser_ws:
                    self.ws.call("Browser.close", timeout=1.0)
            except Exception:  # best effort: the process is ended below
                pass
            self.ws.close()
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:  # process already gone
                        pass
        for _ in range(6):
            try:
                shutil.rmtree(self.temp_dir)
                break
            except OSError:
                time.sleep(0.25)
        shutil.rmtree(self.temp_dir, ignore_errors=True)
