"""Launching, stopping and closing Roblox clients for selected accounts."""

import logging
import threading
import time
from tkinter import messagebox

from app.config import THEME
from app.core.roblox_api import RobloxAPI
from app.services.launcher_service import (
    launch_single_account,
    prepare_launch_environment,
    run_post_launch_tasks,
    snapshot_launch_options,
)
from app.system.win_utils import scan_session
from app.ui.theme import set_btn_colors

logger = logging.getLogger(__name__)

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
            set_btn_colors(
                self.launch_all_btn,
                THEME["red"],
                text="■" if self._mini_mode else "■ Stop",
            )
        else:
            set_btn_colors(
                self.launch_all_btn,
                THEME["green"],
                text="▶" if self._mini_mode else "▶ Launch",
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

    def _mac_unowned_pids(self, other_snapshots: list) -> list:
        """macOS single-instance fallback for a row showing ✕ whose client wasn't matched by PID/log."""
        active = set(self.win_utils._enum_roblox_pids())
        if not active:
            return []
        owned = set()
        for pids, tracker_id, uid in other_snapshots:
            owned.update(pids)
            owned.update(
                self.win_utils.find_roblox_pids_for_account(tracked_pids=pids, tracker_id=tracker_id, user_id=uid)
            )
        return sorted(active - owned)

    def _close_highlighted(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            messagebox.showwarning("No Selection", "Select one or more accounts to close.", parent=self)
            return
        self._close_accounts(sel)

    def _close_accounts(self, sel, on_done=None):
        """Close the Roblox clients of the accounts at rows `sel` (worker thread); `on_done()` runs
        on the Tk thread afterwards (used by the Discord bot's !relaunch)."""
        if getattr(self, "_close_busy", False):
            return  # a Close Selected is already running
        # Snapshot on the Tk thread; the worker only reads this, never Tk or self.accounts.
        chosen = [self.accounts[i] for i in sel if 0 <= i < len(self.accounts)]
        chosen_ids = {id(a) for a in chosen}
        others = [
            (list(a.get("_pids") or []), a.get("_tracker_id") or "", str(a.get("user_id") or ""))
            for a in self.accounts
            if id(a) not in chosen_ids
        ]
        jobs = [
            (
                acc,
                acc.get("username", "Unknown"),
                str(acc.get("user_id") or ""),
                acc.get("_tracker_id") or "",
                list(acc.get("_pids") or []),
                acc.get("cookie") or "",
                bool(acc.get("_was_launched") or acc.get("_status") in ("Running ✓", "Launched ✓")),
            )
            for acc in chosen
        ]
        self._close_busy = True
        self._set_status(f"Closing {len(jobs)} account(s)…")

        def worker():
            # The user-id lookup is a network call (up to 15 s), so it must not run on the Tk thread.
            results = []  # (acc, uname, resolved_uid, closed_pids)
            lookup_errors = []
            total_closed = 0
            try:
                with scan_session(self.win_utils):
                    for acc, uname, uid, tracker_id, tracked_pids, cookie, was_launched in jobs:
                        resolved_uid = ""
                        candidate_pids = self.win_utils.find_roblox_pids_for_account(
                            tracked_pids=tracked_pids, tracker_id=tracker_id, user_id=uid
                        )
                        if not candidate_pids and not uid and cookie:
                            try:
                                info = RobloxAPI.get_authenticated_user(cookie)
                                resolved_uid = str(info.get("id") or "")
                            except Exception as e:
                                lookup_errors.append(f"{uname}: {e}")
                            if resolved_uid:
                                candidate_pids = self.win_utils.find_roblox_pids_for_account(
                                    tracked_pids=tracked_pids, tracker_id=tracker_id, user_id=resolved_uid
                                )
                        if not candidate_pids and was_launched and getattr(self.win_utils, "is_mac", False):
                            candidate_pids = self._mac_unowned_pids(others)
                        closed = (
                            self.win_utils.close_roblox_pids_graceful(candidate_pids, cleanup_tray=False)
                            if candidate_pids
                            else []
                        )
                        total_closed += len(closed or [])
                        results.append((acc, uname, resolved_uid, closed or []))
                if total_closed > 0:
                    self.win_utils.cleanup_idle_tray_roblox()
            finally:
                try:
                    self.after(0, lambda: self._finish_close(results, lookup_errors, total_closed, on_done))
                except RuntimeError:  # app already closed
                    pass

        threading.Thread(target=worker, daemon=True, name="CloseSelected").start()

    def _finish_close(self, results, lookup_errors, total_closed, on_done=None):
        """Apply Close Selected results on the Tk thread."""
        self._close_busy = False
        live = {id(a) for a in self.accounts}
        closed_names, not_found_names = [], []
        uid_resolved = False
        for acc, uname, resolved_uid, closed in results:
            if resolved_uid and id(acc) in live and not acc.get("user_id"):
                acc["user_id"] = resolved_uid
                uid_resolved = True
            if closed:
                closed_names.append(uname)
                acc["_pids"] = []
                acc["_was_launched"] = False
                acc["_status"] = "Closed"
            else:
                not_found_names.append(uname)
        for err in lookup_errors:
            self._append_log(f"Could not look up user ID for {err}")
        if uid_resolved:
            self._save_accounts()
        self._refresh_table()
        if total_closed > 0:
            msg = f"Closed {total_closed} Roblox client(s) for: {', '.join(closed_names)}"
            if not_found_names:
                msg += f" (not running: {', '.join(not_found_names)})"
            self._set_status(msg, log=True)
        else:
            self._set_status(f"No running Roblox client found for: {', '.join(not_found_names)}.", log=True)
        if on_done is not None:
            on_done()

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

        # Keep the account dicts, not their row numbers: the user can remove rows while the batch
        # waits between accounts, which would shift every later index onto a different account.
        targets = [self.accounts[i] for i in indices if 0 <= i < len(self.accounts)]

        def worker():
            with self._launch_lock:
                total = len(targets)
                errors = 0
                used_shuffle_jobs = set()
                try:
                    for pos, acc in enumerate(targets, start=1):
                        if self.stop_flag:
                            self._set_status("Batch launch stopped by user.", log=True)
                            break
                        uname = acc.get("username", "Unknown")
                        if not any(a is acc for a in list(self.accounts)):
                            self._append_log(f"[{pos}/{total}] Skipped {uname}: removed from the list.")
                            continue
                        acc["_status"] = "Launching..."
                        self._set_status(f"[{pos}/{total}] Launching {uname}...", log=True)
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
                                self._append_log(f"[{pos}/{total}] Launched {uname} ({details})")
                            else:
                                self._append_log(f"[{pos}/{total}] Skipped {uname}: {details}")
                                self.after(0, self._refresh_table)
                                continue
                        except Exception as e:
                            errors += 1
                            acc["_status"] = f"Error: {str(e)[:40]}"
                            self._set_status(f"Error on {uname}: {e}", log=True)

                        self.after(0, self._refresh_table)

                        if pos < total and not self.stop_flag:
                            remaining_wait = max(1, int(round(delay - launch_elapsed)))
                            for sec in range(remaining_wait, 0, -1):
                                if self.stop_flag:
                                    break
                                self._set_status(f"[{pos}/{total}] Waiting {sec}s before next account...", log=False)
                                time.sleep(1)
                            if opts["auto_min"] and not self._launch_step("Auto-minimize", self.win_utils.minimize_all_roblox):
                                errors += 1

                    if not self.stop_flag and not self._launch_step(
                        "Post-launch tasks", lambda: run_post_launch_tasks(self, opts, check_stop=True)
                    ):
                        errors += 1
                finally:
                    # Always release the launch state, or the button stays on Stop and the Watcher
                    # skips every cycle until the app restarts. An unexpected error still reaches
                    # error.log through threading.excepthook.
                    self.is_launching = False
                    try:
                        self.after(0, lambda: self._set_launch_button_state(False))
                    except RuntimeError:  # app already closed
                        pass

                if not self.stop_flag:
                    summary = f"Finished launching {total} account(s)."
                    if errors:
                        summary += f" ({errors} error(s) — see Log)"
                    self._set_status(summary, log=True)

        threading.Thread(target=worker, daemon=True, name="BatchLaunch").start()

    def _launch_step(self, label: str, fn) -> bool:
        """Run a non-essential batch step (minimize, post-launch); log a failure instead of aborting."""
        try:
            fn()
            return True
        except Exception as e:
            logger.exception("%s failed during batch launch", label)
            self._append_log(f"{label} failed: {e} (details in error.log)")
            return False

    def _stop_launch(self):
        self.stop_flag = True
        self._set_status("Stopping after current launch...", log=True)
