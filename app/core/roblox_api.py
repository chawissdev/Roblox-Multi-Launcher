"""Official Roblox API client & roblox-player launch URI builder."""

import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ASCII digits only: str.isdigit() / \d also accept "١٢٣", "²", ...
_ASCII_ID_RE = re.compile(r"[0-9]{1,20}")
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _is_roblox_https(url: str) -> bool:
    """True for https://roblox.com/... and https://<anything>.roblox.com/... only."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme.lower() == "https" and (host == "roblox.com" or host.endswith(".roblox.com"))


def _check_id(value, what: str = "ID") -> str:
    s = str(value if value is not None else "").strip()
    if not _ASCII_ID_RE.fullmatch(s):
        raise ValueError(f"Invalid {what}: expected a number, got {s[:40]!r}.")
    return s


def _check_job_id(value) -> str:
    s = str(value or "").strip()
    if not _UUID_RE.fullmatch(s):
        raise ValueError(f"Invalid server Job ID: expected a Roblox server id (UUID), got {s[:40]!r}.")
    return s


class AuthExpiredError(RuntimeError):
    """Roblox answered 401: the account's cookie no longer signs in (signed out, password changed, ...).

    A RuntimeError like every other API failure, so existing `except RuntimeError` keeps working;
    callers that care (the Watcher, the startup sign-in check) can tell it apart.
    """


def is_network_error(exc: BaseException) -> bool:
    """True when `exc` means "could not reach the server" (no internet, DNS, timeout, reset), not an
    answer from Roblox. HTTPError is an answer, so it is not a network error."""
    if isinstance(exc, urllib.error.HTTPError):
        return False
    return isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError))


class _RobloxOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """urllib copies request headers (our Cookie header included) to wherever a redirect points,
    even another host or plain http. Follow only https redirects that stay on roblox.com."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_roblox_https(newurl):
            try:
                host = urllib.parse.urlsplit(newurl).hostname or "?"
            except ValueError:
                host = "?"
            raise urllib.error.URLError(f"Refused a redirect from Roblox to a non-Roblox address ({host}).")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener():
    """The opener for every Roblox request. macOS: python.org Python may have no root certificates, so
    Apple's are loaded when needed (app/system/mac/certs.py); Windows: the default context, as before."""
    handlers = [_RobloxOnlyRedirectHandler]
    if sys.platform == "darwin":
        from app.system.mac import certs

        ctx = certs.https_context()
        if ctx is not None:
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers)


# Windows builds the opener at import, exactly as before. macOS builds it on first use: finding Python's
# root certificates may run /usr/bin/security (up to 15 s), which must not hold up starting the app.
_OPENER = None if sys.platform == "darwin" else _build_opener()
_OPENER_LOCK = threading.Lock()


def _opener():
    """The shared opener, built once (on macOS by the first request, usually a background thread)."""
    global _OPENER
    if _OPENER is None:
        with _OPENER_LOCK:
            if _OPENER is None:
                _OPENER = _build_opener()
    return _OPENER


class RobloxAPI:
    USER_AGENT = "Roblox/WinInet"

    @staticmethod
    def _request(
        url: str, cookie: str = "", method: str = "GET", body: bytes = None, extra_headers: dict = None, timeout: float = 15
    ):
        headers = {
            "User-Agent": RobloxAPI.USER_AGENT,
            "Referer": "https://www.roblox.com/",
            "Origin": "https://www.roblox.com",
            "Accept": "application/json",
        }
        if cookie and cookie.strip():
            if not _is_roblox_https(url):
                raise ValueError("Refusing to send the Roblox cookie to a non-Roblox address.")
            headers["Cookie"] = f".ROBLOSECURITY={cookie.strip()}"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with _opener().open(req, timeout=timeout) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8", errors="replace")

    @staticmethod
    def _get_header_ci(headers: dict, name: str):
        target = name.lower()
        for k, v in headers.items():
            if k.lower() == target:
                return v
        return None

    @staticmethod
    def _post_with_csrf(url: str, cookie: str, body: bytes = b"", extra_headers: dict = None):
        """POST to a Roblox endpoint and automatically retry once with its x-csrf-token on HTTP 403."""
        hdrs = dict(extra_headers or {})
        status, headers, text = RobloxAPI._request(url, cookie, method="POST", body=body, extra_headers=hdrs)
        if status == 403:
            csrf = RobloxAPI._get_header_ci(headers, "x-csrf-token")
            if csrf:
                hdrs["X-CSRF-TOKEN"] = csrf
                status, headers, text = RobloxAPI._request(url, cookie, method="POST", body=body, extra_headers=hdrs)
        return status, headers, text

    @staticmethod
    def get_authenticated_user(cookie: str) -> dict:
        status, _, text = RobloxAPI._request("https://users.roblox.com/v1/users/authenticated", cookie)
        if status == 401:
            raise AuthExpiredError(f"Cookie invalid or expired (HTTP {status}): {text[:200]}")
        if status == 429 or status >= 500:  # says nothing about the cookie
            what = "rate limited" if status == 429 else "having problems"
            raise RuntimeError(f"Roblox is {what} (HTTP {status}); try again in a minute.")
        if status != 200:
            raise RuntimeError(f"Cookie invalid or expired (HTTP {status}): {text[:200]}")
        return json.loads(text)

    @staticmethod
    def check_connectivity(timeout: float = 6.0) -> str:
        """Can we reach Roblox right now? "online", "offline" (no answer at all: internet down,
        DNS, timeout) or "roblox_down" (Roblox answered 5xx). Any other answer, 4xx and 429
        included, means the connection works. No cookie is sent."""
        try:
            status, _, _ = RobloxAPI._request("https://users.roblox.com/v1/users/1", timeout=timeout)
        except Exception as e:
            return "offline" if is_network_error(e) or isinstance(e, OSError) else "online"
        return "roblox_down" if status >= 500 else "online"

    @staticmethod
    def get_auth_ticket(cookie: str) -> str:
        status, headers, text = RobloxAPI._post_with_csrf(
            "https://auth.roblox.com/v1/authentication-ticket",
            cookie,
            body=b"",
            extra_headers={"Content-Type": "application/json"},
        )
        if status == 401:
            raise AuthExpiredError(f"Signed out: the cookie no longer works (HTTP {status}): {text[:200]}")
        if status != 200:
            raise RuntimeError(f"Failed to get auth ticket (HTTP {status}): {text[:200]}")
        ticket = RobloxAPI._get_header_ci(headers, "rbx-authentication-ticket")
        if not ticket:
            raise RuntimeError("Auth ticket header missing in response.")
        return ticket

    @staticmethod
    def get_place_id_from_universe_id(cookie: str, universe_id: str) -> str:
        """Resolve a Universe ID to its Root Place ID (same endpoint Roblox web uses)."""
        url = f"https://games.roblox.com/v1/games?universeIds={urllib.parse.quote(str(universe_id))}"
        status, _, text = RobloxAPI._request(url, cookie, method="GET")
        if status != 200:
            raise RuntimeError(f"Failed to resolve Universe ID {universe_id} (HTTP {status}): {text[:200]}")
        payload = json.loads(text)
        games = payload.get("data") or []
        if not games or not games[0].get("rootPlaceId"):
            raise RuntimeError(f"Root Place ID not found for Universe ID {universe_id}.")
        return _check_id(games[0]["rootPlaceId"], "root place ID")

    @staticmethod
    def resolve_share_link(cookie: str, share_code: str) -> dict:
        """
        Resolve modern roblox.com/share?code=...&type=Server links.

        Note: Roblox's `sharelinks/v1/resolve-link` returns `universeId` and `linkCode`
        inside `privateServerInviteData` (usually WITHOUT `placeId`), so we resolve
        `universeId` -> `rootPlaceId` via `games.roblox.com/v1/games`.
        """
        payload = json.dumps({"linkId": share_code, "linkType": "Server"}).encode("utf-8")
        status, _, text = RobloxAPI._post_with_csrf(
            "https://apis.roblox.com/sharelinks/v1/resolve-link",
            cookie,
            body=payload,
            extra_headers={"Content-Type": "application/json"},
        )
        if status != 200:
            raise RuntimeError(f"Could not resolve share link (HTTP {status}): {text[:250]}")

        data = json.loads(text)
        ps_data = data.get("privateServerInviteData") or {}
        if not ps_data:
            raise RuntimeError(f"Share link did not return privateServerInviteData: {text[:250]}")

        link_status = str(ps_data.get("status") or "")
        if link_status.lower() in ("expired", "invalid", "revoked"):
            raise RuntimeError(f"Private server share link is {link_status} (code: {share_code}).")

        raw_place_id = ps_data.get("placeId")
        raw_universe_id = ps_data.get("universeId")
        # Values from the response go into the launch URL: accept plain numeric IDs only.
        place_id = _check_id(raw_place_id, "place ID") if raw_place_id else ""
        if not place_id and raw_universe_id:
            place_id = RobloxAPI.get_place_id_from_universe_id(cookie, _check_id(raw_universe_id, "universe ID"))

        link_code = str(ps_data.get("linkCode") or "")
        access_code = str(ps_data.get("accessCode") or "")
        private_server_id = str(ps_data.get("privateServerId") or "")

        if not place_id:
            raise RuntimeError(
                f"Share link resolved without Place ID or Universe ID (status={link_status or 'unknown'}): {text[:250]}"
            )
        if not link_code and not access_code:
            raise RuntimeError(
                f"Share link resolved without linkCode/accessCode (status={link_status or 'unknown'}): {text[:250]}"
            )

        return {
            "place_id": place_id,
            "universe_id": str(raw_universe_id or ""),
            "link_code": link_code,
            "access_code": access_code,
            "private_server_id": private_server_id,
            "status": link_status,
        }

    @staticmethod
    def parse_target(target: str) -> dict:
        """
        Parse user input target into structured launch info.
        Supports:
        - Numeric Place ID: "1234567890"
        - Game URL: "https://www.roblox.com/games/1234567890/Game-Name"
        - Legacy Private Server URL: "https://www.roblox.com/games/1234567890/...?privateServerLinkCode=XXXX"
        - Modern Share Link: "https://www.roblox.com/share?code=XXXX&type=Server"
          or "https://www.roblox.com/share-links?code=XXXX&type=Server"
          or "roblox://navigation/share_links?code=XXXX&type=Server"
        """
        t = target.strip()
        if not t:
            raise ValueError("Target Place ID or Server Link is empty.")

        if _ASCII_ID_RE.fullmatch(t):
            return {"type": "place", "place_id": t}

        parsed_url = urllib.parse.urlparse(t)
        qs = urllib.parse.parse_qs(parsed_url.query)
        qs_lower = {k.lower(): v for k, v in qs.items()}

        # Modern share link (roblox.com/share, roblox.com/share-links, roblox://navigation/share_links)
        if (
            re.search(r"roblox\.com/share(?:-links)?(?:\?|$)", t, re.IGNORECASE)
            or t.lower().startswith("roblox://navigation/share_links")
        ):
            code_list = qs_lower.get("code")
            if code_list and code_list[0].strip():
                return {"type": "share", "share_code": code_list[0].strip()}

        # Game URL (with optional privateServerLinkCode / linkCode)
        place_match = re.search(r"roblox\.com/games/([0-9]{1,20})(?![0-9])", t, re.IGNORECASE)
        if place_match:
            place_id = place_match.group(1)
            link_codes = qs_lower.get("privateserverlinkcode") or qs_lower.get("linkcode")
            access_codes = qs_lower.get("accesscode")
            if (link_codes and link_codes[0].strip()) or (access_codes and access_codes[0].strip()):
                return {
                    "type": "private",
                    "place_id": place_id,
                    "link_code": link_codes[0].strip() if link_codes else "",
                    "access_code": access_codes[0].strip() if access_codes else "",
                }
            return {"type": "place", "place_id": place_id}

        raise ValueError("Unsupported format. Use Place ID, Game URL, or Private Server Share Link.")

    PRESENCE_LABELS = {
        0: "Offline",
        1: "Online",
        2: "In-Game",
        3: "Studio",
        4: "Invisible",
    }

    @staticmethod
    def get_user_id_by_username(username: str, cookie: str = "") -> dict:
        """Resolve a Roblox username to {id, name, displayName}."""
        uname = (username or "").strip()
        if not uname:
            raise ValueError("Username cannot be empty.")
        payload = json.dumps({"usernames": [uname], "excludeBannedUsers": False}).encode("utf-8")
        status, _, text = RobloxAPI._request(
            "https://users.roblox.com/v1/usernames/users",
            cookie=cookie,
            method="POST",
            body=payload,
            extra_headers={"Content-Type": "application/json"},
        )
        if status != 200:
            raise RuntimeError(f"Username lookup failed (HTTP {status}): {text[:200]}")
        data = json.loads(text).get("data") or []
        if not data:
            raise RuntimeError(f"Roblox user '{uname}' not found.")
        return {
            "id": str(data[0].get("id", "")),
            "name": data[0].get("name", uname),
            "displayName": data[0].get("displayName", uname),
        }

    @staticmethod
    def get_presences(user_ids: list, cookie: str = "") -> dict:
        """
        Query Roblox Presence API for a batch of User IDs.
        Returns {str(user_id): {type, label, lastLocation, placeId, gameId, universeId}}.
        """
        clean_ids = []
        for uid in user_ids or []:
            s = str(uid).strip()
            if _ASCII_ID_RE.fullmatch(s):
                clean_ids.append(int(s))
        if not clean_ids:
            return {}

        results = {}
        # Chunk at 50 IDs per request
        for i in range(0, len(clean_ids), 50):
            chunk = clean_ids[i : i + 50]
            payload = json.dumps({"userIds": chunk}).encode("utf-8")
            status, _, text = RobloxAPI._request(
                "https://presence.roblox.com/v1/presence/users",
                cookie=cookie,
                method="POST",
                body=payload,
                extra_headers={"Content-Type": "application/json"},
            )
            if status != 200:
                raise RuntimeError(f"Presence API error (HTTP {status}): {text[:200]}")
            items = json.loads(text).get("userPresences") or []
            for item in items:
                uid_str = str(item.get("userId", ""))
                ptype = int(item.get("userPresenceType") or 0)
                label = RobloxAPI.PRESENCE_LABELS.get(ptype, "Offline")
                results[uid_str] = {
                    "type": ptype,
                    "label": label,
                    "lastLocation": str(item.get("lastLocation") or ""),
                    "placeId": str(item.get("placeId") or ""),
                    "gameId": str(item.get("gameId") or ""),
                    "universeId": str(item.get("universeId") or ""),
                }
        return results

    @staticmethod
    def get_public_servers(
        place_id: str,
        cookie: str = "",
        sort_order: str = "Asc",
        limit: int = 100,
        max_pages: int = 2,
    ) -> list:
        """Fetch public server list for `place_id` from Roblox Games API."""
        pid = str(place_id or "").strip()
        if not _ASCII_ID_RE.fullmatch(pid):
            raise ValueError("Place ID must be numeric to fetch public servers.")
        sort_val = "Desc" if str(sort_order).lower() == "desc" else "Asc"
        servers = []
        cursor = ""
        for _ in range(max(1, max_pages)):
            url = (
                f"https://games.roblox.com/v1/games/{pid}/servers/public"
                f"?sortOrder={sort_val}&limit={limit}"
            )
            if cursor:
                url += f"&cursor={urllib.parse.quote(cursor)}"
            status, _, text = RobloxAPI._request(url, cookie=cookie, method="GET")
            if status != 200:
                raise RuntimeError(f"Server list API error (HTTP {status}): {text[:200]}")
            payload = json.loads(text)
            for s in payload.get("data") or []:
                servers.append(
                    {
                        "id": str(s.get("id") or ""),
                        "playing": int(s.get("playing") or 0),
                        "maxPlayers": int(s.get("maxPlayers") or 0),
                        "ping": int(s.get("ping") or 0),
                        "fps": float(s.get("fps") or 0.0),
                    }
                )
            cursor = payload.get("nextPageCursor") or ""
            if not cursor:
                break
        return servers

    @staticmethod
    def pick_server_job_id(
        place_id: str,
        cookie: str = "",
        prefer_smallest: bool = True,
        exact_smallest: bool = False,
        exclude_ids: set = None,
    ):
        """
        Pick a non-full public server Job ID for `place_id`.
        - exact_smallest=True: picks the server with the fewest players.
        - prefer_smallest=True: picks randomly from the bottom-third smallest non-full servers
          (great for Shuffle mode so alts spread across small servers).
        - otherwise: picks randomly from all non-full servers.
        Returns (job_id, server_dict) or ("", None).
        """
        servers = RobloxAPI.get_public_servers(place_id, cookie=cookie, sort_order="Asc", limit=100, max_pages=2)
        non_full = [s for s in servers if s["id"] and (s["maxPlayers"] <= 0 or s["playing"] < s["maxPlayers"])]
        if not non_full:
            return "", None
        exclude_ids = exclude_ids or set()
        filtered = [s for s in non_full if s["id"] not in exclude_ids] or non_full
        filtered.sort(key=lambda s: (s["playing"], s["ping"]))

        if exact_smallest:
            chosen = filtered[0]
        elif prefer_smallest:
            pool_size = max(1, min(len(filtered), max(5, len(filtered) // 3)))
            chosen = random.choice(filtered[:pool_size])
        else:
            chosen = random.choice(filtered)
        return chosen["id"], chosen

    @staticmethod
    def build_launch_uri(cookie: str, target: str = "", job_id: str = "", follow_user_id: str = ""):
        """Return (uri, details_str, tracker_id) for launching the Roblox desktop client."""
        ticket = RobloxAPI.get_auth_ticket(cookie)
        tracker_id = str(random.randint(10000000000, 99999999999))
        launch_time = str(int(time.time() * 1000))

        if follow_user_id and str(follow_user_id).strip():
            fuid = _check_id(follow_user_id, "user ID to follow")
            place_launcher_url = (
                f"https://assetgame.roblox.com/game/PlaceLauncher.ashx?"
                f"request=RequestFollowUser&browserTrackerId={tracker_id}"
                f"&userId={urllib.parse.quote(fuid)}"
            )
            details = f"Follow UserID={fuid}"
        else:
            parsed = RobloxAPI.parse_target(target)
            if parsed["type"] == "share":
                resolved = RobloxAPI.resolve_share_link(cookie, parsed["share_code"])
                place_id = resolved["place_id"]
                link_code = resolved["link_code"]
                access_code = resolved["access_code"]
                place_launcher_url = (
                    f"https://assetgame.roblox.com/game/PlaceLauncher.ashx?"
                    f"request=RequestPrivateGame&browserTrackerId={tracker_id}"
                    f"&placeId={place_id}"
                    f"&accessCode={urllib.parse.quote(access_code)}"
                    f"&linkCode={urllib.parse.quote(link_code)}"
                )
                details = f"VIP Share -> PlaceId={place_id} (UniverseId={resolved.get('universe_id') or '?'})"
            elif parsed["type"] == "private":
                place_id = parsed["place_id"]
                link_code = parsed.get("link_code", "")
                access_code = parsed.get("access_code", "")
                place_launcher_url = (
                    f"https://assetgame.roblox.com/game/PlaceLauncher.ashx?"
                    f"request=RequestPrivateGame&browserTrackerId={tracker_id}"
                    f"&placeId={place_id}"
                    f"&accessCode={urllib.parse.quote(access_code)}"
                    f"&linkCode={urllib.parse.quote(link_code)}"
                )
                details = f"VIP Link -> PlaceId={place_id}"
            else:
                place_id = parsed["place_id"]
                if job_id and job_id.strip():
                    jid = _check_job_id(job_id)
                    place_launcher_url = (
                        f"https://assetgame.roblox.com/game/PlaceLauncher.ashx?"
                        f"request=RequestGameJob&browserTrackerId={tracker_id}"
                        f"&placeId={place_id}&gameId={urllib.parse.quote(jid)}"
                    )
                    details = f"PlaceId={place_id}, JobId={jid}"
                else:
                    place_launcher_url = (
                        f"https://assetgame.roblox.com/game/PlaceLauncher.ashx?"
                        f"request=RequestGame&browserTrackerId={tracker_id}"
                        f"&placeId={place_id}&isPlayTogetherGame=false"
                    )
                    details = f"PlaceId={place_id}"

        encoded_launcher = urllib.parse.quote(place_launcher_url, safe="")
        uri = (
            f"roblox-player:1+launchmode:play+gameinfo:{ticket}"
            f"+launchtime:{launch_time}+placelauncherurl:{encoded_launcher}"
            f"+browsertrackerid:{tracker_id}+robloxLocale:en_us+gameLocale:en_us"
        )
        return uri, details, tracker_id

    @staticmethod
    def launch_account(cookie: str, target: str = "", job_id: str = "", follow_user_id: str = ""):
        uri, details, tracker_id = RobloxAPI.build_launch_uri(
            cookie, target=target, job_id=job_id, follow_user_id=follow_user_id
        )
        if sys.platform == "win32":
            try:
                os.startfile(uri)
            except OSError as e:
                # The original message ends with the whole URI, auth ticket included, and launch
                # errors are shown in the status bar / Activity Log. Re-raise without it.
                reason = e.strerror or type(e).__name__
                raise OSError(f"Could not open Roblox (roblox-player protocol): {reason}") from None
            return details, tracker_id
        if sys.platform == "darwin":
            RobloxAPI._open_uri_mac(uri)
            return details, tracker_id
        raise RuntimeError("Launching Roblox client is only supported on Windows and macOS.")

    @staticmethod
    def _open_uri_mac(uri: str) -> None:
        """Hand the roblox-player: URI to Roblox.app through LaunchServices (`/usr/bin/open`).

        The URI holds a one-time auth ticket. subprocess errors (CalledProcessError, TimeoutExpired)
        print the whole command, so they are replaced by a message without it, raised outside the
        `except` block so the original error is not even kept as `__context__`.
        """
        import subprocess

        from app.system.mac.paths import OPEN

        reason = ""
        try:
            proc = subprocess.run([OPEN, uri], capture_output=True, timeout=30)
            if proc.returncode != 0:
                reason = f"open exit {proc.returncode}. Is Roblox installed in Applications?"
        except subprocess.TimeoutExpired:
            reason = "timed out"
        except OSError as e:
            reason = e.strerror or type(e).__name__
        if reason:
            raise OSError(f"Could not open Roblox (roblox-player protocol): {reason}")

