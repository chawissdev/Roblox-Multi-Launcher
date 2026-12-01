"""Pure-stdlib Chrome/Edge DevTools Protocol (CDP) browser login helper."""

import base64
import json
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

from app.core.roblox_api import RobloxAPI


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
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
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
        """Locate an installed Chromium-based browser on Windows. Returns (name, path) or (None, None)."""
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
    def _http_get_json(url: str, timeout: float = 1.5):
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    @staticmethod
    def login_and_get_cookie(cancel_event: threading.Event, on_status=None, timeout_sec: float = 300.0) -> dict:
        browser_name, exe_path = BrowserLoginHelper.find_browser()
        if not exe_path:
            raise RuntimeError("No supported browser found (Microsoft Edge, Google Chrome, or Brave required).")

        port = BrowserLoginHelper._pick_free_port()
        temp_dir = tempfile.mkdtemp(prefix="rbx_login_")
        proc = None
        ws = None
        use_browser_ws = True

        def notify(msg: str):
            if on_status:
                try:
                    on_status(msg)
                except Exception:
                    pass

        try:
            private_flag = "--inprivate" if "edge" in browser_name.lower() else "--incognito"
            private_label = "InPrivate" if private_flag == "--inprivate" else "Incognito"
            notify(f"Opening Roblox login ({browser_name} {private_label})...")
            cmd = [
                exe_path,
                private_flag,
                f"--user-data-dir={temp_dir}",
                f"--remote-debugging-port={port}",
                "--remote-allow-origins=*",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-extensions",
                "--disable-sync",
                "--new-window",
                "--window-size=680,760",
                "https://www.roblox.com/login",
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            # Wait for browser CDP endpoint to come online.
            # Prefer a page-level WebSocket first because Incognito/InPrivate tabs live in
            # a separate browserContextId where page Network.getAllCookies works directly.
            ws_url = ""
            browser_ws_url = ""
            start_deadline = time.time() + 15.0
            while time.time() < start_deadline and not cancel_event.is_set():
                if proc.poll() is not None:
                    raise RuntimeError("Browser closed before login could start.")
                try:
                    ver = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/version", timeout=1.0)
                    if ver.get("webSocketDebuggerUrl"):
                        browser_ws_url = ver["webSocketDebuggerUrl"]
                except Exception:
                    pass
                try:
                    targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/list", timeout=1.0)
                    page_targets = [
                        t for t in (targets or [])
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
                    ]
                    if page_targets:
                        picked = next(
                            (t for t in page_targets if "roblox.com" in str(t.get("url", "")).lower()),
                            page_targets[0],
                        )
                        ws_url = picked["webSocketDebuggerUrl"]
                        use_browser_ws = False
                        break
                except Exception:
                    pass
                if browser_ws_url and (start_deadline - time.time()) < 10.0:
                    ws_url = browser_ws_url
                    use_browser_ws = True
                    break
                time.sleep(0.3)

            if cancel_event.is_set():
                raise RuntimeError("Login cancelled.")
            if not ws_url:
                raise RuntimeError(f"Could not connect to {browser_name} login session.")

            ws = _MiniCDPWebSocket(ws_url, timeout=5.0)
            notify(f"Sign in to Roblox in {browser_name} {private_label} (Password / 2FA / Quick Login)...")

            deadline = time.time() + timeout_sec
            last_cookie_tried = ""

            while time.time() < deadline and not cancel_event.is_set():
                if proc.poll() is not None:
                    raise RuntimeError("Login window was closed before completing sign-in.")

                cookies = []
                try:
                    if use_browser_ws:
                        # Query default context + all Incognito/InPrivate browser contexts
                        ctx_ids = [None]
                        try:
                            ctxs = ws.call("Target.getBrowserContexts", timeout=2.0)
                            for cid in (ctxs.get("browserContextIds") or []):
                                if cid:
                                    ctx_ids.append(cid)
                        except Exception:
                            pass
                        for cid in ctx_ids:
                            params = {"browserContextId": cid} if cid else {}
                            try:
                                res = ws.call("Storage.getCookies", params=params, timeout=2.5)
                                cookies.extend(res.get("cookies") or [])
                            except Exception:
                                pass
                    else:
                        res = ws.call("Network.getAllCookies", timeout=3.0)
                        cookies = res.get("cookies") or []
                except (EOFError, ConnectionError, OSError):
                    # Page tab may have navigated/reloaded or closed; check if browser is still alive
                    if proc.poll() is not None:
                        raise RuntimeError("Login window was closed before completing sign-in.")
                    reconnected = False
                    try:
                        targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/list", timeout=1.0)
                        page_targets = [
                            t for t in (targets or [])
                            if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
                        ]
                        if page_targets:
                            ws.close()
                            ws = _MiniCDPWebSocket(page_targets[0]["webSocketDebuggerUrl"], timeout=5.0)
                            use_browser_ws = False
                            reconnected = True
                    except Exception:
                        pass
                    if not reconnected:
                        raise RuntimeError("Login window was closed before completing sign-in.")
                except Exception:
                    if use_browser_ws:
                        try:
                            targets = BrowserLoginHelper._http_get_json(f"http://127.0.0.1:{port}/json/list", timeout=1.0)
                            for t in targets or []:
                                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                                    ws.close()
                                    ws = _MiniCDPWebSocket(t["webSocketDebuggerUrl"], timeout=5.0)
                                    use_browser_ws = False
                                    break
                        except Exception:
                            pass

                for c in cookies:
                    if c.get("name") == ".ROBLOSECURITY" and "roblox.com" in str(c.get("domain", "")).lower():
                        val = str(c.get("value") or "").strip()
                        if len(val) > 40 and val != last_cookie_tried:
                            last_cookie_tried = val
                            notify("Login detected! Verifying Roblox account...")
                            try:
                                info = RobloxAPI.get_authenticated_user(val)
                                try:
                                    if use_browser_ws:
                                        ws.call("Browser.close", timeout=1.5)
                                    elif browser_ws_url:
                                        bws = _MiniCDPWebSocket(browser_ws_url, timeout=2.0)
                                        try:
                                            bws.call("Browser.close", timeout=1.5)
                                        finally:
                                            bws.close()
                                except Exception:
                                    pass
                                return {
                                    "cookie": val,
                                    "username": info.get("name", "Unknown"),
                                    "user_id": str(info.get("id", "")),
                                }
                            except Exception:
                                # Cookie might not be fully active yet; keep polling
                                pass

                time.sleep(0.8)

            if cancel_event.is_set():
                raise RuntimeError("Login cancelled.")
            raise RuntimeError("Login timed out. Please try again.")
        finally:
            if ws is not None:
                try:
                    if use_browser_ws:
                        ws.call("Browser.close", timeout=1.0)
                except Exception:
                    pass
                ws.close()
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
                        except Exception:
                            pass
            for _ in range(6):
                try:
                    shutil.rmtree(temp_dir)
                    break
                except OSError:
                    time.sleep(0.25)
            shutil.rmtree(temp_dir, ignore_errors=True)

