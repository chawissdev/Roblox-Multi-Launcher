"""Launching, stopping and closing Roblox clients for selected accounts."""

import threading
import time
from tkinter import messagebox

from app.config import THEME
from app.core.roblox_api import RobloxAPI
from app.services.launcher_service import launch_single_account, prepare_launch_environment, snapshot_launch_options


class LaunchMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    def _get_any_cookie(self) -> str:
        for acc in self.accounts:
            c = (acc.get("cookie") or "").strip()
            if c:
                return c
        return ""

    # -----------------------------
    # Launch & Close Handlers
    # -----------------------------
    def _on_launch_or_stop_click(self):
        if self.is_launching:
            self._stop_launch()
        else:
            self._start_batch_launch()

    def _set_launch_button_state(self, launching: bool):
        if launching:
            self.launch_all_btn.configure(
                text="■" if self._mini_mode else "■ Stop",
                bg=THEME["red"],
            )
        else:
            self.launch_all_btn.configure(
                text="▶" if self._mini_mode else "▶ Launch",
                bg=THEME["green"],
            )

    def _start_batch_launch(self):
        indices = [i for i, a in enumerate(self.accounts) if a.get("enabled", True)]
        if not indices:
            messagebox.showwarning("No Accounts Checked", "Check at least one account (☑) first.", parent=self)
            return
        self._run_launch_thread(indices)

    def _launch_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showwarning("No Selection", "Select one or more accounts to launch.", parent=self)
            return
        self._run_launch_thread(sel)

    def _close_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showwarning("No Selection", "Select one or more accounts to close.", parent=self)
            return
        total_closed = 0
        closed_names = []
        not_found_names = []

        for idx in sel:
            acc = self.accounts[idx]
            uname = acc.get("username", "Unknown")
            uid = str(acc.get("user_id") or "")
            tracker_id = acc.get("_tracker_id") or ""
            tracked_pids = acc.get("_pids") or []

            candidate_pids = self.win_utils.find_roblox_pids_for_account(
                tracked_pids=tracked_pids,
                tracker_id=tracker_id,
                username=uname,
                user_id=uid,
            )

            if not candidate_pids and not uid and acc.get("cookie"):
                try:
                    info = RobloxAPI.get_authenticated_user(acc["cookie"])
                    uid = str(info.get("id") or "")
                    if uid:
                        acc["user_id"] = uid
                        self._save_accounts()
                        candidate_pids = self.win_utils.find_roblox_pids_for_account(
                            tracked_pids=tracked_pids,
                            tracker_id=tracker_id,
                            username=uname,
                            user_id=uid,
                        )
                except Exception:
                    pass

            if candidate_pids:
                closed = self.win_utils.close_roblox_pids_graceful(candidate_pids, wait_sec=0.8)
                if closed:
                    total_closed += len(closed)
                    closed_names.append(uname)
                    acc["_pids"] = []
                    acc["_was_launched"] = False
                    acc["_status"] = "Closed"
                else:
                    not_found_names.append(uname)
            else:
                not_found_names.append(uname)

        self._refresh_table()
        if total_closed > 0:
            msg = f"Closed {total_closed} Roblox client(s) for: {', '.join(closed_names)}"
            if not_found_names:
                msg += f" (not running: {', '.join(not_found_names)})"
            self._set_status(msg, log=True)
        else:
            self._set_status(f"No running Roblox client found for: {', '.join(not_found_names)}.", log=True)

    def _run_launch_thread(self, indices, override_target: str = "", override_job_id: str = "", follow_user_id: str = ""):
        if self.is_launching:
            return
        opts = snapshot_launch_options(self)
        delay = max(1, int(round(opts["delay"])))

        self.is_launching = True
        self.stop_flag = False
        self._set_launch_button_state(True)

        # Immediately stamp _last_launch_ts on the main thread for every account about to launch
        # so any in-flight Auto-Relaunch Watcher cycle immediately sees them in cooldown and
        # never opens a duplicate second tab on top of the user's manual launch.
        now_ts = time.time()
        for idx in indices:
            if 0 <= idx < len(self.accounts):
                acc = self.accounts[idx]
                acc["_last_launch_ts"] = now_ts
                acc["_presence_miss_count"] = 0

        # Prepare mutexes, 773 lock, and settings on the main thread so the Multi-Roblox mutex
        # stays owned by the main thread and worker() never touches Tk variables.
        prepare_launch_environment(self, opts=opts)

        def worker():
            with self._launch_lock:
                total = len(indices)
                errors = 0
                used_shuffle_jobs = set()

                for pos, idx in enumerate(indices, start=1):
                    if self.stop_flag:
                        self._set_status("Batch launch stopped by user.", log=True)
                        break
                    if idx >= len(self.accounts):
                        continue
                    acc = self.accounts[idx]
                    acc["_status"] = "Launching..."
                    self._set_status(f"[{pos}/{total}] Launching {acc['username']}...", log=True)
                    self.after(0, self._refresh_table)

                    launch_elapsed = 0.0
                    try:
                        ok, launch_elapsed, details = launch_single_account(
                            self,
                            acc,
                            override_target=override_target,
                            override_job_id=override_job_id,
                            follow_user_id=follow_user_id,
                            used_shuffle_jobs=used_shuffle_jobs,
                            allow_shuffle=not bool(override_job_id),
                            log_prefix=f"[{pos}/{total}] ",
                            opts=opts,
                        )
                        if ok:
                            self._append_log(f"[{pos}/{total}] Launched {acc['username']} ({details})")
                        else:
                            self._append_log(f"[{pos}/{total}] Skipped {acc['username']}: {details}")
                            self.after(0, self._refresh_table)
                            continue
                    except Exception as e:
                        errors += 1
                        acc["_status"] = f"Error: {str(e)[:40]}"
                        self._set_status(f"Error on {acc['username']}: {e}", log=True)

                    self.after(0, self._refresh_table)

                    if pos < total and not self.stop_flag:
                        remaining_wait = max(1, int(round(delay - launch_elapsed)))
                        for sec in range(remaining_wait, 0, -1):
                            if self.stop_flag:
                                break
                            self._set_status(f"[{pos}/{total}] Waiting {sec}s before next account...", log=False)
                            time.sleep(1)
                        if opts["auto_min"]:
                            self.win_utils.minimize_all_roblox()

                # Post-launch passes: minimize at 5s + 10s so slower-loading windows still get
                # minimized, and only trim RAM once at 15s (after clients finish initializing
                # DirectX/assets) so EmptyWorkingSet doesn't trigger page-fault freezes on boot.
                do_min = opts["auto_min"]
                do_trim = opts["auto_trim"]
                if (do_min or do_trim) and not self.stop_flag:
                    total_post_secs = 15 if do_trim else 10
                    for elapsed_sec in range(1, total_post_secs + 1):
                        if self.stop_flag:
                            break
                        time.sleep(1)
                        if do_min and elapsed_sec in (5, 10):
                            self.win_utils.minimize_all_roblox()
                        if do_trim and elapsed_sec == 15:
                            self.win_utils.trim_ram_roblox()

                self.is_launching = False
                self.after(0, lambda: self._set_launch_button_state(False))
                if not self.stop_flag:
                    summary = f"Finished launching {total} account(s)."
                    if errors:
                        summary += f" ({errors} error(s) — see Log)"
                    self._set_status(summary, log=True)

        threading.Thread(target=worker, daemon=True).start()

    def _stop_launch(self):
        self.stop_flag = True
        self._set_status("Stopping after current launch...", log=True)
