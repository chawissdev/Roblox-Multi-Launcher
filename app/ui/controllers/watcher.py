"""Auto-relaunch watcher: periodic disconnect detection and rejoin."""

import threading
import time

from app.core.roblox_api import RobloxAPI
from app.services.launcher_service import (
    apply_presence_to_account,
    launch_single_account,
    prepare_launch_environment,
    run_post_launch_tasks,
    snapshot_launch_options,
)
from app.system.win_utils import scan_session

WATCHER_SERVER_DEFAULT = "Account Default"
WATCHER_SERVER_SMALLEST = "Smallest Server"
WATCHER_SERVER_OPTIONS = (WATCHER_SERVER_DEFAULT, WATCHER_SERVER_SMALLEST)


class WatcherMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    def _get_watcher_server_mode(self) -> str:
        var = getattr(self, "watcher_server_var", None)
        val = (var.get() if var is not None else "") or WATCHER_SERVER_DEFAULT
        return val if val in WATCHER_SERVER_OPTIONS else WATCHER_SERVER_DEFAULT

    def _on_watcher_option_changed(self):
        if self.auto_relaunch_var.get():
            interval = self.watcher_interval_var.get().strip() or "30"
            mode = self.watcher_mode_var.get()
            srv_note = (
                " · Smallest Server"
                if self._get_watcher_server_mode() == WATCHER_SERVER_SMALLEST
                else ""
            )
            self.watcher_status_var.set(f"Watcher ON · every {interval}s ({mode}{srv_note})")
        self._on_setting_changed()

    # -----------------------------
    # Auto-Relaunch Watcher
    # -----------------------------
    def _cancel_watcher_timer(self):
        if self._watcher_timer_id:
            try:
                self.after_cancel(self._watcher_timer_id)
            except Exception:
                pass
            self._watcher_timer_id = None

    def _toggle_auto_relaunch(self, save: bool = True):
        self._cancel_watcher_timer()
        self._watcher_enabled = bool(self.auto_relaunch_var.get())
        if self._watcher_enabled:
            self._schedule_next_watcher_cycle()
            interval = self.watcher_interval_var.get().strip() or "30"
            mode = self.watcher_mode_var.get()
            srv_note = (
                " · Smallest Server"
                if self._get_watcher_server_mode() == WATCHER_SERVER_SMALLEST
                else ""
            )
            self.watcher_status_var.set(f"Watcher ON · every {interval}s ({mode}{srv_note})")
            self._set_status(f"Auto-Relaunch Watcher enabled (every {interval}s, {mode}{srv_note}).", log=True)
        else:
            self.watcher_status_var.set("Watcher is OFF.")
            self._set_status("Auto-Relaunch Watcher disabled.", log=True)
        if save:
            self._on_setting_changed()
        else:
            self._update_header_pills()

    def _schedule_next_watcher_cycle(self):
        self._cancel_watcher_timer()
        if not self.auto_relaunch_var.get():
            return
        try:
            interval = max(10, int(float(self.watcher_interval_var.get() or "30")))
        except ValueError:
            interval = 30
        self._watcher_timer_id = self.after(interval * 1000, self._run_watcher_cycle)

    def _run_watcher_cycle_now(self):
        self._run_watcher_cycle(manual=True)

    def _run_watcher_cycle(self, manual: bool = False):
        if not manual:
            self._watcher_timer_id = None
            if not self.auto_relaunch_var.get():
                return
            self._schedule_next_watcher_cycle()

        if self._watcher_busy or self.is_launching:
            return
        self._watcher_busy = True

        mode = self.watcher_mode_var.get()
        scope = self.watcher_scope_var.get()
        force_smallest = self._get_watcher_server_mode() == WATCHER_SERVER_SMALLEST
        try:
            cooldown = max(30.0, float(self.relaunch_cooldown_var.get() or "90"))
        except ValueError:
            cooldown = 90.0
        opts = snapshot_launch_options(self)
        watcher_on = bool(self.auto_relaunch_var.get())
        self._watcher_enabled = watcher_on

        def worker():
            try:
                candidates = []
                for idx, acc in enumerate(list(self.accounts)):
                    if not (acc.get("target") or "").strip():
                        continue
                    if scope == "Previously Launched Only":
                        if not acc.get("_was_launched"):
                            continue
                    else:
                        if not acc.get("enabled", True):
                            continue
                    candidates.append((idx, acc))

                if not candidates:
                    self.after(0, lambda: self.watcher_status_var.set(f"Last check {time.strftime('%H:%M:%S')}: No eligible accounts."))
                    return

                presences = {}
                if "Presence" in mode:
                    uids = [str(a.get("user_id") or "") for _, a in candidates if str(a.get("user_id") or "").isdigit()]
                    if uids:
                        try:
                            presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
                            self._last_presence_ts = time.monotonic()
                            self._last_watcher_checked_all = len(candidates) == len(self.accounts)
                        except Exception as e:
                            self._append_log(f"[Watcher] Presence API skipped: {e}")

                now = time.time()
                relaunch_queue = []

                with scan_session(self.win_utils):
                    for idx, acc in candidates:
                        if self.is_launching:
                            return
                        uname = acc.get("username", "Unknown")
                        uid = str(acc.get("user_id") or "")
                        pids = self.win_utils.find_roblox_pids_for_account(
                            tracked_pids=acc.get("_pids") or [],
                            tracker_id=acc.get("_tracker_id") or "",
                            user_id=uid,
                        )
                        acc["_pids"] = pids

                        if uid in presences:
                            apply_presence_to_account(acc, presences[uid])

                        last_ts = float(acc.get("_last_launch_ts") or 0.0)
                        in_cooldown = (now - last_ts) < cooldown

                        reason = ""
                        if not pids:
                            acc["_presence_miss_count"] = 0
                            reason = "Process closed / crashed"
                        else:
                            healthy_pids = list(pids)
                            last_log_reason = ""
                            if "Log" in mode:
                                healthy_pids = []
                                for pid in pids:
                                    disc, log_reason = self.win_utils.check_process_log_disconnected(pid)
                                    if disc:
                                        last_log_reason = log_reason or "Disconnected in log"
                                    else:
                                        healthy_pids.append(pid)

                            if not healthy_pids:
                                reason = last_log_reason or "Disconnected in log"
                            else:
                                # At least one healthy client is running for this account; keep only
                                # healthy PIDs tracked so a leftover kicked duplicate never triggers
                                # a false relaunch cascade.
                                acc["_pids"] = healthy_pids
                                acc["_status"] = "Running ✓"
                                if "Presence" in mode and uid in presences:
                                    p = presences[uid]
                                    if p["type"] == 2:
                                        acc["_presence_miss_count"] = 0
                                    elif (now - last_ts) > max(cooldown, 75.0):
                                        misses = int(acc.get("_presence_miss_count") or 0) + 1
                                        acc["_presence_miss_count"] = misses
                                        # Require 2 consecutive non-In-Game checks so a brief Presence
                                        # blip (e.g. closing an old duplicate tab) never relaunches.
                                        if misses >= 2:
                                            reason = f"Presence={p['label']} (not In-Game)"

                        if reason:
                            if not pids and (now - last_ts) < 20.0:
                                acc["_status"] = "Launching..."
                            else:
                                acc["_status"] = "Disconnected"
                            if not in_cooldown:
                                relaunch_queue.append((idx, acc, reason, pids))
                            else:
                                rem = int(cooldown - (now - last_ts))
                                self._append_log(f"[Watcher] {uname}: {reason} (cooldown {rem}s left)")

                self.after(0, self._refresh_table)

                relaunched = 0
                if relaunch_queue and not self.is_launching:
                    delay = opts["delay"]
                    with self._launch_lock:
                        used_jobs = set()
                        smallest_full_jobs = set()
                        smallest_join_counts = {}
                        prepared = False
                        total_q = len(relaunch_queue)
                        for pos, (_, acc, reason, _stale_pids) in enumerate(relaunch_queue, start=1):
                            if self.is_launching or (not getattr(self, "_watcher_enabled", watcher_on) and not manual):
                                break
                            uname = acc.get("username", "Unknown")
                            uid = str(acc.get("user_id") or "")

                            # Re-verify live state inside _launch_lock: if the user manually
                            # launched this account while Watcher was scanning or waiting, skip!
                            check_now = time.time()
                            cur_last_ts = float(acc.get("_last_launch_ts") or 0.0)
                            if (check_now - cur_last_ts) < cooldown:
                                self._append_log(f"[Auto-Relaunch] Skipped {uname}: recently launched.")
                                continue

                            with scan_session(self.win_utils):
                                fresh_pids = self.win_utils.find_roblox_pids_for_account(
                                    tracked_pids=acc.get("_pids") or [],
                                    tracker_id=acc.get("_tracker_id") or "",
                                    user_id=uid,
                                )
                                if reason == "Process closed / crashed" and fresh_pids:
                                    acc["_pids"] = fresh_pids
                                    acc["_status"] = "Running ✓"
                                    self.after(0, self._refresh_table)
                                    self._append_log(f"[Auto-Relaunch] Skipped {uname}: client already running (PID: {', '.join(map(str, fresh_pids))}).")
                                    continue
                                if "Log" in mode and fresh_pids and reason != "Process closed / crashed" and not reason.startswith("Presence="):
                                    still_healthy = [
                                        p for p in fresh_pids if not self.win_utils.check_process_log_disconnected(p)[0]
                                    ]
                                    if still_healthy:
                                        acc["_pids"] = still_healthy
                                        acc["_status"] = "Running ✓"
                                        self.after(0, self._refresh_table)
                                        self._append_log(f"[Auto-Relaunch] Skipped {uname}: healthy client active.")
                                        continue

                            if not prepared:
                                prepare_launch_environment(self, opts=opts)
                                prepared = True

                            acc["_status"] = "Relaunching..."
                            self.after(0, self._refresh_table)
                            self._append_log(f"[Auto-Relaunch] {uname}: {reason} -> Relaunching...")
                            if fresh_pids:
                                self.win_utils.close_roblox_pids_graceful(fresh_pids)
                                acc["_pids"] = []
                            launch_elapsed = 0.0
                            try:
                                ok, launch_elapsed, details = launch_single_account(
                                    self,
                                    acc,
                                    used_shuffle_jobs=used_jobs,
                                    force_smallest_server=force_smallest,
                                    smallest_full_jobs=smallest_full_jobs,
                                    smallest_join_counts=smallest_join_counts,
                                    log_prefix="[Auto-Relaunch] ",
                                    opts=opts,
                                )
                                if ok:
                                    relaunched += 1
                                    self._append_log(f"[Auto-Relaunch] Relaunched {uname} ({details})")
                            except Exception as e:
                                acc["_status"] = f"Error: {str(e)[:40]}"
                                self._append_log(f"[Auto-Relaunch] Error on {uname}: {e}")
                            self.after(0, self._refresh_table)

                            if pos < total_q:
                                remaining_wait = max(1, int(round(delay - launch_elapsed)))
                                time.sleep(remaining_wait)
                                if opts["auto_min"]:
                                    self.win_utils.minimize_all_roblox()

                        if relaunched > 0:
                            actions = run_post_launch_tasks(self, opts, check_stop=False)
                            if actions:
                                self._append_log(f"[Auto-Relaunch] Post-launch: {' & '.join(actions)}.")

                ts = time.strftime("%H:%M:%S")
                msg = f"Last check {ts}: {len(candidates)} monitored · {relaunched} relaunched."
                self.after(0, lambda m=msg: self.watcher_status_var.set(m))
            finally:
                self._watcher_busy = False

        threading.Thread(target=worker, daemon=True).start()
