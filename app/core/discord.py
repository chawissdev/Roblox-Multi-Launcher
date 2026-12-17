"""Discord: webhook notifications and a small remote-control bot (stdlib only, no Tk).

Webhook: `DiscordNotifier` posts short event lines (relaunches, pauses, sign-outs) to a channel
webhook, batched a few seconds so a burst becomes one message.

Bot: `DiscordBot` polls one channel over the REST API every few seconds (no gateway connection,
no open port) and hands `!commands` from allow-listed Discord user IDs to a handler, then posts
the handler's reply. The bot needs the "Message Content" intent turned on in the Developer Portal
(Bot → Privileged Gateway Intents) or Discord sends it empty message text.

Only discord.com addresses are contacted; redirects elsewhere are refused. Tokens never appear
in errors raised here (and app.core.error_log masks them as well).
"""

import json
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/, 1.0) RobloxMultiLauncher"
MAX_MESSAGE = 2000
AUTH_FAILED_STATUS = "Stopped: the bot token is wrong or was reset"  # bot status after HTTP 401

_WEBHOOK_RE = re.compile(
    r"https://(?:canary\.|ptb\.)?(?:discord|discordapp)\.com/api/(?:v\d+/)?webhooks/\d{5,25}/[A-Za-z0-9_\-]{20,200}"
)
_ID_RE = re.compile(r"[0-9]{5,25}")
_ALLOWED_HOSTS = ("discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com")


class DiscordError(RuntimeError):
    """A Discord request failed. `status` is the HTTP status (0 = no answer: network)."""

    def __init__(self, message: str, status: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def is_webhook_url(url: str) -> bool:
    return bool(_WEBHOOK_RE.fullmatch((url or "").strip()))


def is_snowflake(value: str) -> bool:
    """A Discord ID (user, channel, ...)."""
    return bool(_ID_RE.fullmatch(str(value or "").strip()))


def parse_id_list(text: str) -> set:
    """Discord IDs from a comma/space separated string; anything else is dropped."""
    return {part for part in re.split(r"[\s,;]+", text or "") if is_snowflake(part)}


def _is_discord_https(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and (parts.hostname or "").lower() in _ALLOWED_HOSTS


class _DiscordOnlyRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_discord_https(newurl):
            raise urllib.error.URLError("Refused a redirect away from discord.com.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_DiscordOnlyRedirects)


def _http(method: str, url: str, payload=None, headers: dict = None, timeout: float = 15.0):
    """`(status, body_text, headers)`; raises DiscordError(status=0) when Discord can't be reached."""
    if not _is_discord_https(url):
        raise DiscordError("Refusing to contact a non-Discord address.")
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    hdrs.update(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace"), dict(e.headers or {})
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise DiscordError(f"Could not reach Discord ({reason}).") from None


def _retry_after(text: str, headers: dict) -> float:
    try:
        return float(json.loads(text).get("retry_after") or 0.0)
    except (ValueError, AttributeError):
        for k, v in (headers or {}).items():
            if k.lower() == "retry-after":
                try:
                    return float(v)
                except ValueError:
                    break
        return 1.0


def _error_for(status: int, text: str, headers: dict, what: str) -> DiscordError:
    if status == 429:
        wait = _retry_after(text, headers)
        return DiscordError(f"{what}: rate limited by Discord (retry in {wait:.0f}s).", status, wait)
    try:
        detail = str(json.loads(text).get("message") or "")[:120]
    except (ValueError, AttributeError):
        detail = ""
    hint = {
        401: "the token / webhook is wrong or was reset",
        403: "missing permission for that channel",
        404: "not found (deleted webhook, or wrong channel ID)",
    }.get(status, detail or "unexpected answer")
    return DiscordError(f"{what} failed (HTTP {status}): {hint}.", status)


def split_message(text: str, limit: int = MAX_MESSAGE) -> list:
    """Split on line breaks into chunks Discord accepts (a single over-long line is cut)."""
    chunks, cur = [], ""
    for line in (text or "").splitlines() or [""]:
        line = line[:limit]
        if cur and len(cur) + 1 + len(line) > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks


def post_webhook(url: str, content: str, username: str = "Roblox Multi-Launcher") -> None:
    """Post `content` to a channel webhook (waits once on a rate limit). Raises DiscordError."""
    if not is_webhook_url(url):
        raise DiscordError("That is not a Discord webhook URL (https://discord.com/api/webhooks/...).")
    for chunk in split_message(content):
        payload = {"content": chunk, "username": username, "allowed_mentions": {"parse": []}}
        for attempt in range(2):
            status, text, headers = _http("POST", url.strip(), payload)
            if status in (200, 204):
                break
            err = _error_for(status, text, headers, "Webhook")
            if status == 429 and attempt == 0 and err.retry_after <= 30:
                time.sleep(err.retry_after + 0.2)
                continue
            raise err


class DiscordNotifier:
    """Background webhook poster. `send()` never blocks; lines sent within `batch_secs` go together."""

    def __init__(self, on_error=None, batch_secs: float = 3.0, poster=post_webhook):
        self._q: queue.Queue = queue.Queue()
        self._on_error = on_error
        self._batch_secs = batch_secs
        self._poster = poster
        self._thread = None
        self._lock = threading.Lock()
        self._last_error = ""

    def send(self, url: str, text: str) -> None:
        if not url or not text:
            return
        self._q.put((url, text))
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name="DiscordNotifier")
                self._thread.start()

    def _collect(self) -> dict:
        """Wait for one line, then gather what arrives in the next `batch_secs`: {url: [lines]}."""
        url, text = self._q.get()
        batch = {url: [text]}
        deadline = time.monotonic() + self._batch_secs
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return batch
            try:
                url, text = self._q.get(timeout=left)
            except queue.Empty:
                return batch
            batch.setdefault(url, []).append(text)

    def _run(self) -> None:
        while True:
            for url, lines in self._collect().items():
                try:
                    self._poster(url, "\n".join(lines))
                    self._last_error = ""
                except DiscordError as e:
                    msg = str(e)
                    if msg != self._last_error and self._on_error:  # report each new problem once
                        self._on_error(msg)
                    self._last_error = msg


class BotClient:
    """The few Discord REST calls the bot needs."""

    def __init__(self, token: str, http=_http):
        self._auth = {"Authorization": f"Bot {token.strip()}"}
        self._http = http

    def _call(self, method: str, path: str, what: str, payload=None):
        status, text, headers = self._http(method, f"{API}{path}", payload, self._auth)
        if status not in (200, 201, 204):
            raise _error_for(status, text, headers, what)
        return json.loads(text) if text.strip() else None

    def get_me(self) -> dict:
        return self._call("GET", "/users/@me", "Bot login")

    def latest_message_id(self, channel_id: str) -> str:
        msgs = self._call("GET", f"/channels/{channel_id}/messages?limit=1", "Read channel") or []
        return str(msgs[0]["id"]) if msgs else "0"

    def messages_after(self, channel_id: str, after_id: str) -> list:
        msgs = self._call("GET", f"/channels/{channel_id}/messages?after={after_id}&limit=50", "Read channel") or []
        return sorted(msgs, key=lambda m: int(m.get("id") or 0))

    def send(self, channel_id: str, content: str, reply_to: str = "") -> None:
        for pos, chunk in enumerate(split_message(content)):
            payload = {"content": chunk, "allowed_mentions": {"parse": []}}
            if reply_to and pos == 0:
                payload["message_reference"] = {"message_id": reply_to, "fail_if_not_exists": False}
            self._call("POST", f"/channels/{channel_id}/messages", "Send message", payload)


def parse_command(content: str, prefix: str = "!") -> tuple:
    """`("launch", ["alt1"])` for "!launch alt1"; `("", [])` when it isn't a command."""
    text = (content or "").strip()
    if not text.startswith(prefix) or len(text) <= len(prefix):
        return "", []
    parts = text[len(prefix):].split()
    return (parts[0].lower(), parts[1:]) if parts else ("", [])


class DiscordBot:
    """Polls one channel and answers `!commands` from allowed users through `handler(cmd, args) -> str`.

    `on_status(text)` gets short state lines ("Connected as X", "Stopped: bad token", ...).
    """

    POLL_SECS = 4.0
    RETRY_SECS = 30.0

    def __init__(self, token, channel_id, allowed_ids, handler, on_status=None, client=None, poll_secs=None):
        self.channel_id = str(channel_id).strip()
        self.allowed_ids = {str(i) for i in allowed_ids}
        self._handler = handler
        self._on_status = on_status
        self._client = client or BotClient(token)
        self._poll = self.POLL_SECS if poll_secs is None else poll_secs
        self._stop = threading.Event()
        self._thread = None
        self._me = ""

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="DiscordBot")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    def _status(self, text: str) -> None:
        if self._on_status:
            self._on_status(text)

    def _connect(self) -> str:
        """Log in and return the newest message id (older messages are never executed)."""
        me = self._client.get_me()
        self._me = str(me.get("id") or "")
        last = self._client.latest_message_id(self.channel_id)
        self._status(f"Connected as {me.get('username', 'bot')}")
        return last

    def _run(self) -> None:
        last_id = ""
        while not self._stop.is_set():
            try:
                if not last_id:
                    last_id = self._connect()
                for msg in self._client.messages_after(self.channel_id, last_id):
                    if self._stop.is_set():  # stopped (or replaced) while the request was out
                        break
                    last_id = str(msg.get("id") or last_id)
                    self._handle_message(msg)
                wait = self._poll
            except DiscordError as e:
                if e.status == 401:
                    self._status(AUTH_FAILED_STATUS)
                    return
                if e.status == 429:
                    wait = max(self._poll, e.retry_after)
                else:
                    self._status(f"Error: {e} Retrying in {int(self.RETRY_SECS)}s")
                    wait = self.RETRY_SECS
            except (ValueError, KeyError, TypeError, AttributeError) as e:  # odd JSON from Discord
                self._status(f"Error: unexpected answer from Discord ({type(e).__name__}). Retrying")
                wait = self.RETRY_SECS
            self._stop.wait(wait)
        self._status("Stopped")

    def _handle_message(self, msg: dict) -> None:
        author = msg.get("author") or {}
        if author.get("bot") or str(author.get("id") or "") == self._me:
            return
        cmd, args = parse_command(msg.get("content") or "")
        if not cmd:
            return
        if str(author.get("id") or "") not in self.allowed_ids:
            reply = "⛔ You are not on this launcher's allow list."
        else:
            try:
                reply = self._handler(cmd, args) or "OK"
            except Exception as e:  # a command must never kill the bot thread
                reply = f"⚠️ Command failed: {str(e)[:150]}"
        self._client.send(self.channel_id, reply, reply_to=str(msg.get("id") or ""))
