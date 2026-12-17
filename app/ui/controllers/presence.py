"""Live presence refresh (status column), paused while the launcher is hidden."""

import threading
import time
from dataclasses import dataclass, field

from app.core.relaunch_guard import SIGNED_OUT_STATUS
from app.core.roblox_api import AuthExpiredError, RobloxAPI, is_network_error
from app.services.launcher_service import apply_presence_to_account
from app.system.win_utils import scan_session
from app.ui.theme import set_busy
from app.ui.visibility import is_hidden

SIGNIN_CHECK_GAP_SECS = 0.4  # between accounts, to stay far below Roblox's rate limits


@dataclass
class _PresenceScan:
    """Result of one status refresh's worker, applied on the Tk thread."""

    pending_updates: list = field(default_factory=list)  # (account, update, status, pids, launch ts) per account
    uid_errors: list = field(default_factory=list)  # (account, error text) for failed user-ID lookups
    uid_resolved: bool = False
    running_count: int = 0
    idle_count: int = 0
    ingame_count: int = 0
    presences: dict = field(default_factory=dict)
    presence_err: str = ""


class PresenceMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    def _on_main_map(self, event):
        """Launcher shown again: catch up on a presence refresh skipped while it was hidden."""
        if event.widget is self and self._presence_stale:
            self._presence_stale = False
            self.after(300, lambda: self._refresh_statuses(silent=True))

    # -----------------------------
    # Live Presence & Status Refresh
    # -----------------------------
    def _cancel_presence_timer(self):
        if self._presence_timer_id:
            try:
                self.after_cancel(self._presence_timer_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._presence_timer_id = None

    def _toggle_auto_presence(self):
        self._cancel_presence_timer()
        if self.auto_presence_var.get():
            self._schedule_next_presence_refresh()
        self._on_setting_changed()

    def _presence_interval_sec(self) -> int:
        try:
            return max(15, int(float(self.presence_interval_var.get() or "60")))
        except ValueError:
            return 60

    def _schedule_next_presence_refresh(self):
        self._cancel_presence_timer()
        if not self.auto_presence_var.get():
            return
        self._presence_timer_id = self.after(self._presence_interval_sec() * 1000, lambda: self._refresh_statuses(silent=True))

    def _refresh_statuses(self, silent: bool = False):
        if self.auto_presence_var.get():
            self._schedule_next_presence_refresh()
        if silent and is_hidden(self):
            # Launcher minimized: skip the presence API call; refresh once it is shown again.
            # (The Watcher does its own presence checks, so auto-rejoin is unaffected.)
            self._presence_stale = True
            return
        if silent and self._watcher_presence_is_fresh():
            return
        if self._presence_busy:
            return
        self._presence_busy = True
        if not silent:
            set_busy(self.refresh_btn, True, "…")
            self._set_status("Refreshing local clients & Live Presence...", log=False)

        # Snapshot account references and pre-refresh runtime state on the UI thread (L4)
        acc_snapshot = [
            (acc, acc.get("_status"), tuple(acc.get("_pids") or ()), acc.get("_last_launch_ts"))
            for acc in list(self.accounts)
        ]
        threading.Thread(target=lambda: self._presence_refresh_worker(acc_snapshot, silent), daemon=True).start()

    def _watcher_presence_is_fresh(self) -> bool:
        """True when the Watcher refreshed every account's PIDs and Presence recently.

        Background polling then has nothing to add (manual F5 / button click always runs).
        """
        return bool(
            self.auto_relaunch_var.get()
            and "Presence" in (self.watcher_mode_var.get() or "")
            and getattr(self, "_last_watcher_checked_all", False)
            and (time.monotonic() - getattr(self, "_last_presence_ts", 0.0)) < self._presence_interval_sec() * 0.85
        )

    def _presence_refresh_worker(self, acc_snapshot: list, silent: bool) -> None:
        """Worker thread: scan local clients and Presence, then apply the result on the Tk thread."""
        try:
            scan = self._scan_local_clients(acc_snapshot)
            self._fetch_presence_for_scan(scan)
            self.after(0, lambda: self._apply_presence_refresh(scan, silent))
        finally:
            self._presence_busy = False
            if not silent:
                self.after(0, lambda: set_busy(self.refresh_btn, False))

    def _scan_local_clients(self, acc_snapshot: list) -> "_PresenceScan":
        """Find each account's running client(s); resolves missing user IDs from the cookie."""
        scan = _PresenceScan()
        with scan_session(self.win_utils):
            claimed_pids = set()
            for acc, snap_status, snap_pids, snap_launch_ts in acc_snapshot:
                upd: dict = {}
                uid = str(acc.get("user_id") or "")
                if not uid and acc.get("cookie"):
                    try:
                        info = RobloxAPI.get_authenticated_user(acc["cookie"])
                        uid = str(info.get("id") or "")
                        if uid:
                            upd["user_id"] = uid
                            scan.uid_resolved = True
                    except Exception as e:
                        scan.uid_errors.append((acc, str(e)[:120]))

                pids = self.win_utils.find_roblox_pids_for_account(
                    tracked_pids=list(snap_pids),
                    tracker_id=acc.get("_tracker_id") or "",
                    user_id=uid,
                    exclude_pids=claimed_pids,
                )
                if pids:
                    upd["_pids"] = pids
                    claimed_pids.update(pids)
                    upd["_status"] = "Running ✓"
                    scan.running_count += 1
                else:
                    upd["_pids"] = []
                    if not str(snap_status or "").startswith(("Error", "Signed out")):
                        upd["_status"] = "Idle"
                    scan.idle_count += 1
                scan.pending_updates.append((acc, upd, snap_status, snap_pids, snap_launch_ts))
        return scan

    def _fetch_presence_for_scan(self, scan: "_PresenceScan") -> None:
        """Fill in Presence for the scanned accounts and count those in-game (errors are reported, not raised)."""
        uids = [
            str(upd.get("user_id") or acc.get("user_id") or "")
            for acc, upd, _, _, _ in scan.pending_updates
            if str(upd.get("user_id") or acc.get("user_id") or "").isdigit()
        ]
        if not uids:
            return
        try:
            scan.presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
            self._last_presence_ts = time.monotonic()
            for acc, upd, _, _, _ in scan.pending_updates:
                uid = str(upd.get("user_id") or acc.get("user_id") or "")
                if uid in scan.presences and scan.presences[uid].get("type") == 2:
                    scan.ingame_count += 1
        except Exception as e:
            scan.presence_err = str(e)

    def _apply_presence_refresh(self, scan: "_PresenceScan", silent: bool) -> None:
        """Apply a refresh on the Tk main thread.

        Skips removed accounts and rows whose runtime state changed during the scan
        (e.g. Launch/Watcher started).
        """
        live_ids = {id(a) for a in self.accounts}
        for acc, err in scan.uid_errors:
            # Once per account per session: this retries on every refresh (e.g. expired cookie).
            if id(acc) in live_ids and not acc.get("_uid_lookup_logged"):
                acc["_uid_lookup_logged"] = True
                uname = acc.get("username", "Unknown")
                self._append_log(f"Could not look up user ID for {uname}: {err}")
        for acc, upd, snap_status, snap_pids, snap_launch_ts in scan.pending_updates:
            if id(acc) not in live_ids:
                continue
            if "user_id" in upd and not acc.get("user_id"):
                acc["user_id"] = upd["user_id"]
            if (
                acc.get("_status") != snap_status
                or tuple(acc.get("_pids") or ()) != snap_pids
                or acc.get("_last_launch_ts") != snap_launch_ts
            ):
                continue
            acc.update(upd)
            uid = str(acc.get("user_id") or "")
            if uid in scan.presences:
                apply_presence_to_account(acc, scan.presences[uid])
        if scan.uid_resolved:
            self._save_accounts()
        self._refresh_table()
        if not silent:
            msg = f"Refreshed: {scan.running_count} running locally, {scan.ingame_count} in-game, {scan.idle_count} idle."
            if scan.presence_err:
                msg += f" (Presence API: {scan.presence_err[:60]})"
            self._set_status(msg, log=True)

    # -----------------------------
    # Startup sign-in check
    # -----------------------------
    def _check_signed_out_accounts(self):
        """Ask Roblox once whether each saved cookie still signs in, and mark the ones that don't.

        Runs off the Tk thread. A network failure ends the check quietly (nothing is marked);
        only a clear HTTP 401 marks an account "Signed out".
        """
        self._signin_check_id = None
        jobs = [(acc, acc.get("cookie") or "") for acc in list(self.accounts) if (acc.get("cookie") or "").strip()]
        if not jobs:
            return
        threading.Thread(target=lambda: self._signin_check_worker(jobs), daemon=True, name="SignInCheck").start()

    def _signin_check_worker(self, jobs: list) -> None:
        expired = []
        for pos, (acc, cookie) in enumerate(jobs):
            if pos:
                time.sleep(SIGNIN_CHECK_GAP_SECS)
            try:
                RobloxAPI.get_authenticated_user(cookie)
            except AuthExpiredError:
                expired.append(acc)
            except Exception as e:
                if is_network_error(e):
                    self._append_log(f"Sign-in check skipped: could not reach Roblox ({e}).")
                    return
                # Rate limit, 5xx, odd answer: proves nothing about this cookie, so keep going.
                self._append_log(f"Sign-in check for {acc.get('username', 'Unknown')} inconclusive: {str(e)[:80]}")
        self.after(0, lambda: self._apply_signin_check(expired, len(jobs)))

    def _apply_signin_check(self, expired: list, checked: int) -> None:
        """Tk thread: mark signed-out accounts (unless they run a client right now) and report once."""
        live = {id(a) for a in self.accounts}
        names = []
        for acc in expired:
            if id(acc) not in live or acc.get("_pids"):
                continue
            acc["_status"] = SIGNED_OUT_STATUS
            names.append(acc.get("username", "Unknown"))
        if names:
            self._refresh_table()
            msg = f"{len(names)} of {checked} account(s) are signed out: {', '.join(names)}. Re-add them with a fresh login."
            self._set_status(msg, log=True)
            notify = getattr(self, "_notify_event", None)
            if callable(notify):
                notify("signed_out", f"🔒 Signed out at startup: {', '.join(f'**{n}**' for n in names)}.")
        else:
            self._append_log(f"Sign-in check: all {checked} account(s) are still signed in.")
