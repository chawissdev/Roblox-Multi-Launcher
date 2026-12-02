"""Live presence refresh (status column), paused while the launcher is hidden."""

import threading
import time

from app.core.roblox_api import RobloxAPI
from app.services.launcher_service import apply_presence_to_account
from app.system.win_utils import scan_session
from app.ui.visibility import is_hidden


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
            except Exception:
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
        # Avoid redundant background polling when Watcher already refreshed every account's
        # PIDs and Presence recently (manual F5 / button click always runs immediately).
        if (
            silent
            and self.auto_relaunch_var.get()
            and "Presence" in (self.watcher_mode_var.get() or "")
            and getattr(self, "_last_watcher_checked_all", False)
            and (time.monotonic() - getattr(self, "_last_presence_ts", 0.0)) < self._presence_interval_sec() * 0.85
        ):
            return
        if self._presence_busy:
            return
        self._presence_busy = True
        if not silent:
            self.refresh_btn.config(state="disabled")
            self._set_status("Refreshing local clients & Live Presence...", log=False)

        def worker():
            try:
                running_count = 0
                idle_count = 0
                ingame_count = 0
                uid_resolved = False

                with scan_session(self.win_utils):
                    claimed_pids = set()
                    for acc in list(self.accounts):
                        uid = str(acc.get("user_id") or "")
                        if not uid and acc.get("cookie"):
                            try:
                                info = RobloxAPI.get_authenticated_user(acc["cookie"])
                                uid = str(info.get("id") or "")
                                if uid:
                                    acc["user_id"] = uid
                                    uid_resolved = True
                            except Exception:
                                pass

                        pids = self.win_utils.find_roblox_pids_for_account(
                            tracked_pids=acc.get("_pids") or [],
                            tracker_id=acc.get("_tracker_id") or "",
                            user_id=uid,
                            exclude_pids=claimed_pids,
                        )
                        if pids:
                            acc["_pids"] = pids
                            claimed_pids.update(pids)
                            acc["_status"] = "Running ✓"
                            running_count += 1
                        else:
                            acc["_pids"] = []
                            if not str(acc.get("_status", "")).startswith("Error"):
                                acc["_status"] = "Idle"
                            idle_count += 1

                uids = [str(a.get("user_id") or "") for a in self.accounts if str(a.get("user_id") or "").isdigit()]
                presence_err = ""
                if uids:
                    try:
                        presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
                        self._last_presence_ts = time.monotonic()
                        for acc in self.accounts:
                            uid = str(acc.get("user_id") or "")
                            if uid in presences:
                                apply_presence_to_account(acc, presences[uid])
                                if presences[uid].get("type") == 2:
                                    ingame_count += 1
                    except Exception as e:
                        presence_err = str(e)

                if uid_resolved:
                    self.after(0, self._save_accounts)

                def finish():
                    self._refresh_table()
                    self.refresh_btn.config(state="normal")
                    if not silent:
                        msg = f"Refreshed: {running_count} running locally, {ingame_count} in-game, {idle_count} idle."
                        if presence_err:
                            msg += f" (Presence API: {presence_err[:60]})"
                        self._set_status(msg, log=True)

                self.after(0, finish)
            finally:
                self._presence_busy = False

        threading.Thread(target=worker, daemon=True).start()
