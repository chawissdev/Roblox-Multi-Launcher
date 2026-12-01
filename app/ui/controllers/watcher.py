"""Auto-relaunch watcher: periodic disconnect detection and rejoin."""

import threading
import time

from app.core.roblox_api import RobloxAPI
from app.services.launcher_service import apply_presence_to_account, launch_single_account, prepare_launch_environment


class WatcherMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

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
        if self.auto_relaunch_var.get():
            self._schedule_next_watcher_cycle()
            interval = self.watcher_interval_var.get().strip() or "30"
            mode = self.watcher_mode_var.get()
            self.watcher_status_var.set(f"Watcher ON · every {interval}s ({mode})")
            self._set_status(f"Auto-Relaunch Watcher enabled (every {interval}s, {mode}).", log=True)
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
        try:
            cooldown = max(30.0, float(self.relaunch_cooldown_var.get() or "90"))
        except ValueError:
            cooldown = 90.0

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
                        except Exception as e:
                            self._append_log(f"[Watcher] Presence API skipped: {e}")

                now = time.time()
                relaunch_queue = []

                for idx, acc in candidates:
                    uname = acc.get("username", "Unknown")
                    uid = str(acc.get("user_id") or "")
                    pids = self.win_utils.find_roblox_pids_for_account(
                        tracked_pids=acc.get("_pids") or [],
                        tracker_id=acc.get("_tracker_id") or "",
                        username=uname,
                        user_id=uid,
                    )
                    acc["_pids"] = pids

                    if uid in presences:
                        apply_presence_to_account(acc, presences[uid])

                    last_ts = float(acc.get("_last_launch_ts") or 0.0)
                    in_cooldown = (now - last_ts) < cooldown

                    reason = ""
                    if not pids:
                        reason = "Process closed / crashed"
                    else:
                        acc["_status"] = "Running ✓"
                        if "Log" in mode:
                            for pid in pids:
                                disc, log_reason = self.win_utils.check_process_log_disconnected(pid)
                                if disc:
                                    reason = log_reason or "Disconnected in log"
                                    break
                        if not reason and "Presence" in mode and uid in presences:
                            p = presences[uid]
                            if p["type"] != 2 and (now - last_ts) > 75.0:
                                reason = f"Presence={p['label']} (not In-Game)"

                    if reason:
                        acc["_status"] = "Disconnected"
                        if not in_cooldown:
                            relaunch_queue.append((idx, acc, reason, pids))
                        else:
                            rem = int(cooldown - (now - last_ts))
                            self._append_log(f"[Watcher] {uname}: {reason} (cooldown {rem}s left)")

                self.after(0, self._refresh_table)

                relaunched = 0
                if relaunch_queue and not self.is_launching:
                    try:
                        delay = max(1.0, float(self.delay_var.get() or "2"))
                    except ValueError:
                        delay = 2.0
                    with self._launch_lock:
                        prepare_launch_environment(self)
                        used_jobs = set()
                        total_q = len(relaunch_queue)
                        for pos, (_, acc, reason, pids) in enumerate(relaunch_queue, start=1):
                            if not self.auto_relaunch_var.get() and not manual:
                                break
                            uname = acc.get("username", "Unknown")
                            acc["_status"] = "Relaunching..."
                            self.after(0, self._refresh_table)
                            self._append_log(f"[Auto-Relaunch] {uname}: {reason} -> Relaunching...")
                            if pids:
                                self.win_utils.close_roblox_pids_graceful(pids, wait_sec=0.8)
                                acc["_pids"] = []
                            launch_elapsed = 0.0
                            try:
                                ok, launch_elapsed, details = launch_single_account(
                                    self, acc, used_shuffle_jobs=used_jobs, log_prefix="[Auto-Relaunch] "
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
                                if self.auto_min_var.get():
                                    self.win_utils.minimize_all_roblox()

                        if relaunched > 0 and (self.auto_min_var.get() or self.auto_trim_var.get()):
                            do_min = bool(self.auto_min_var.get())
                            do_trim = bool(self.auto_trim_var.get())
                            total_post_secs = 15 if do_trim else 10
                            for elapsed_sec in range(1, total_post_secs + 1):
                                time.sleep(1)
                                if do_min and elapsed_sec in (5, 10):
                                    self.win_utils.minimize_all_roblox()
                                if do_trim and elapsed_sec == 15:
                                    self.win_utils.trim_ram_roblox()
                            actions = []
                            if do_min:
                                actions.append("Auto-Minimized")
                            if do_trim:
                                actions.append("Auto-Trimmed RAM")
                            self._append_log(f"[Auto-Relaunch] Post-launch: {' & '.join(actions)}.")

                ts = time.strftime("%H:%M:%S")
                msg = f"Last check {ts}: {len(candidates)} monitored · {relaunched} relaunched."
                self.after(0, lambda m=msg: self.watcher_status_var.set(m))
            finally:
                self._watcher_busy = False

        threading.Thread(target=worker, daemon=True).start()
