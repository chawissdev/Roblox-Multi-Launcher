"""Auto-relaunch watcher: periodic disconnect detection and rejoin."""

import threading
import time
from dataclasses import dataclass, field

from app.core.relaunch_guard import (
    PAUSE_OFFLINE,
    PAUSE_ROBLOX_DOWN,
    PAUSE_STATUS,
    PAUSE_TEXT,
    PAUSE_UPDATING,
    SIGNED_OUT_STATUS,
    PauseTracker,
    RelaunchBreaker,
    UpdateDetector,
    format_wait,
)
from app.core.roblox_api import AuthExpiredError, RobloxAPI, is_network_error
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
STUCK_UPDATE_SECS = 600  # paused for "Roblox updating" this long: tell the user to check the installer


@dataclass
class _WatcherGuards:
    """Watcher state kept between checks: crash breaker, pause reason, Roblox update detection."""

    breaker: RelaunchBreaker = field(default_factory=RelaunchBreaker)
    pause: PauseTracker = field(default_factory=PauseTracker)
    updates: UpdateDetector = field(default_factory=UpdateDetector)


@dataclass
class _WatcherCycle:
    """Settings read on the Tk thread when a Watcher check starts, for its worker thread."""

    mode: str
    scope: str
    force_smallest: bool
    cooldown: float
    opts: dict
    watcher_on: bool
    manual: bool


class WatcherMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    def _get_watcher_server_mode(self) -> str:
        var = getattr(self, "watcher_server_var", None)
        val = (var.get() if var is not None else "") or WATCHER_SERVER_DEFAULT
        return val if val in WATCHER_SERVER_OPTIONS else WATCHER_SERVER_DEFAULT

    def _watcher_options_summary(self) -> tuple[str, str, str]:
        """(interval text, mode, server note) as shown in the Watcher status lines."""
        interval = self.watcher_interval_var.get().strip() or "30"
        mode = self.watcher_mode_var.get()
        srv_note = " · Smallest Server" if self._get_watcher_server_mode() == WATCHER_SERVER_SMALLEST else ""
        return interval, mode, srv_note

    def _on_watcher_option_changed(self):
        if self.auto_relaunch_var.get():
            interval, mode, srv_note = self._watcher_options_summary()
            self.watcher_status_var.set(f"Watcher ON · every {interval}s ({mode}{srv_note})")
        self._on_setting_changed()

    # -----------------------------
    # Auto-Relaunch Watcher
    # -----------------------------
    def _cancel_watcher_timer(self):
        if self._watcher_timer_id:
            try:
                self.after_cancel(self._watcher_timer_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._watcher_timer_id = None

    def _toggle_auto_relaunch(self, save: bool = True):
        self._cancel_watcher_timer()
        self._watcher_enabled = bool(self.auto_relaunch_var.get())
        if self._watcher_enabled:
            self._schedule_next_watcher_cycle()
            interval, mode, srv_note = self._watcher_options_summary()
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
        cycle = _WatcherCycle(mode, scope, force_smallest, cooldown, opts, watcher_on, manual)
        threading.Thread(target=lambda: self._watcher_cycle_worker(cycle), daemon=True).start()

    def _watcher_cycle_worker(self, cycle: "_WatcherCycle") -> None:
        """One Watcher check (worker thread): find dropped accounts, then relaunch them."""
        try:
            candidates = self._watcher_candidates(cycle.scope)
            if not candidates:
                self.after(0, lambda: self.watcher_status_var.set(f"Last check {time.strftime('%H:%M:%S')}: No eligible accounts."))
                return
            presences = self._watcher_presences(candidates, cycle.mode)
            relaunch_queue = self._watcher_scan(candidates, presences, cycle)
            if relaunch_queue is None:  # a launch started meanwhile; it owns the accounts now
                return
            paused = self._watcher_check_pause(relaunch_queue)
            self.after(0, self._refresh_table)

            relaunched = 0
            if relaunch_queue and not paused and not self.is_launching:
                relaunched = self._watcher_relaunch(relaunch_queue, cycle)

            ts = time.strftime("%H:%M:%S")
            msg = f"Last check {ts}: {len(candidates)} monitored · {relaunched} relaunched."
            if paused:
                msg = f"Last check {ts}: paused ({PAUSE_TEXT[paused]}) · {len(relaunch_queue)} waiting."
            self.after(0, lambda m=msg: self.watcher_status_var.set(m))
        finally:
            self._watcher_busy = False

    def _watcher_candidates(self, scope: str) -> list:
        """(index, account) pairs the Watcher should check under `scope`."""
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
        return candidates

    def _watcher_presences(self, candidates: list, mode: str) -> dict:
        """Presence by user id when the mode uses Presence; empty when off or the API fails."""
        presences = {}
        if "Presence" in mode:
            uids = [str(a.get("user_id") or "") for _, a in candidates if str(a.get("user_id") or "").isdigit()]
            if uids:
                try:
                    presences = RobloxAPI.get_presences(uids, cookie=self._get_any_cookie())
                    self._last_presence_ts = time.monotonic()
                    self._last_watcher_checked_all = len(candidates) == len(self.accounts)
                except Exception as e:
                    if not self._watcher_guards().pause.reason:  # paused: already reported once
                        self._append_log(f"[Watcher] Presence API skipped: {e}")
        return presences

    def _watcher_scan(self, candidates: list, presences: dict, cycle: "_WatcherCycle"):
        """Check each candidate and update its status.

        Returns the relaunch queue `[(index, account, reason, pids)]`, or None when a launch
        started meanwhile (the check then stops without touching the rest).
        """
        now = time.time()
        relaunch_queue = []
        breaker = self._watcher_guards().breaker
        with scan_session(self.win_utils):
            for idx, acc in candidates:
                if self.is_launching:
                    return None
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

                if not pids and breaker.is_stopped(acc):
                    # Signed out: relaunching can't help, so it never joins the queue (no outage
                    # probe, no "Disconnected" flicker) until the user launches it by hand.
                    acc["_status"] = SIGNED_OUT_STATUS
                    continue

                last_ts = float(acc.get("_last_launch_ts") or 0.0)
                reason = self._watcher_health_reason(acc, pids, presences.get(uid), cycle, now, last_ts)
                if reason:
                    if not pids and (now - last_ts) < 20.0:
                        acc["_status"] = "Launching..."
                    else:
                        acc["_status"] = "Disconnected"
                    if (now - last_ts) >= cycle.cooldown:
                        relaunch_queue.append((idx, acc, reason, pids))
                    else:
                        rem = int(cycle.cooldown - (now - last_ts))
                        self._append_log(f"[Watcher] {uname}: {reason} (cooldown {rem}s left)")
        return relaunch_queue

    def _watcher_health_reason(
        self, acc: dict, pids: list, presence: dict | None, cycle: "_WatcherCycle", now: float, last_ts: float
    ) -> str:
        """Why this account needs a relaunch ("" when healthy); marks healthy accounts Running."""
        if not pids:
            acc["_presence_miss_count"] = 0
            return "Process closed / crashed"
        healthy_pids = list(pids)
        last_log_reason = ""
        if "Log" in cycle.mode:
            healthy_pids = []
            for pid in pids:
                disc, log_reason = self.win_utils.check_process_log_disconnected(pid)
                if disc:
                    last_log_reason = log_reason or "Disconnected in log"
                else:
                    healthy_pids.append(pid)
        if not healthy_pids:
            return last_log_reason or "Disconnected in log"

        # At least one healthy client is running for this account; keep only healthy PIDs tracked
        # so a leftover kicked duplicate never triggers a false relaunch cascade.
        acc["_pids"] = healthy_pids
        acc["_status"] = "Running ✓"
        if "Presence" in cycle.mode and presence is not None:
            if presence["type"] == 2:
                acc["_presence_miss_count"] = 0
            elif (now - last_ts) > max(cycle.cooldown, 75.0):
                misses = int(acc.get("_presence_miss_count") or 0) + 1
                acc["_presence_miss_count"] = misses
                # Require 2 consecutive non-In-Game checks so a brief Presence blip
                # (e.g. closing an old duplicate tab) never relaunches.
                if misses >= 2:
                    return f"Presence={presence['label']} (not In-Game)"
        return ""

    def _watcher_relaunch(self, relaunch_queue: list, cycle: "_WatcherCycle") -> int:
        """Relaunch the queued accounts one by one under the launch lock; returns how many succeeded."""
        relaunched = 0
        delay = cycle.opts["delay"]
        with self._launch_lock:
            # Shared by every launch in this pass so accounts spread over servers.
            server_state = {"used_shuffle_jobs": set(), "smallest_full_jobs": set(), "smallest_join_counts": {}}
            prepared = False
            total_q = len(relaunch_queue)
            for pos, (_, acc, reason, _stale_pids) in enumerate(relaunch_queue, start=1):
                if self.is_launching or (not getattr(self, "_watcher_enabled", cycle.watcher_on) and not cycle.manual):
                    break
                skip, fresh_pids = self._watcher_recheck_before_relaunch(acc, reason, cycle)
                if skip or not self._watcher_breaker_allows(acc):
                    continue

                if not prepared:
                    prepare_launch_environment(self, opts=cycle.opts)
                    prepared = True

                ok, launch_elapsed, offline = self._watcher_relaunch_one(acc, reason, fresh_pids, cycle, server_state)
                if offline:
                    self._watcher_set_pause(PAUSE_OFFLINE)
                    break
                if ok:
                    relaunched += 1

                if pos < total_q:
                    remaining_wait = max(1, int(round(delay - launch_elapsed)))
                    time.sleep(remaining_wait)
                    if cycle.opts["auto_min"]:
                        self.win_utils.minimize_all_roblox()

            if relaunched > 0:
                actions = run_post_launch_tasks(self, cycle.opts, check_stop=False)
                if actions:
                    self._append_log(f"[Auto-Relaunch] Post-launch: {' & '.join(actions)}.")
        return relaunched

    def _watcher_recheck_before_relaunch(self, acc: dict, reason: str, cycle: "_WatcherCycle") -> tuple[bool, list]:
        """Re-verify live state inside the launch lock: `(skip, fresh_pids)`.

        Skips when the user launched this account meanwhile, or a healthy client is running again.
        """
        uname = acc.get("username", "Unknown")
        uid = str(acc.get("user_id") or "")
        check_now = time.time()
        cur_last_ts = float(acc.get("_last_launch_ts") or 0.0)
        if (check_now - cur_last_ts) < cycle.cooldown:
            self._append_log(f"[Auto-Relaunch] Skipped {uname}: recently launched.")
            return True, []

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
                return True, fresh_pids
            if "Log" in cycle.mode and fresh_pids and reason != "Process closed / crashed" and not reason.startswith("Presence="):
                still_healthy = [p for p in fresh_pids if not self.win_utils.check_process_log_disconnected(p)[0]]
                if still_healthy:
                    acc["_pids"] = still_healthy
                    acc["_status"] = "Running ✓"
                    self.after(0, self._refresh_table)
                    self._append_log(f"[Auto-Relaunch] Skipped {uname}: healthy client active.")
                    return True, fresh_pids
        return False, fresh_pids

    def _watcher_relaunch_one(
        self, acc: dict, reason: str, fresh_pids: list, cycle: "_WatcherCycle", server_state: dict
    ) -> tuple[bool, float, bool]:
        """Close what is left of the account's client and launch it again.

        Returns `(launched, seconds taken, connection lost)`.
        """
        uname = acc.get("username", "Unknown")
        acc["_status"] = "Relaunching..."
        self.after(0, self._refresh_table)
        self._append_log(f"[Auto-Relaunch] {uname}: {reason} -> Relaunching...")
        if fresh_pids:
            self.win_utils.close_roblox_pids_graceful(fresh_pids)
            acc["_pids"] = []
        ok = False
        launch_elapsed = 0.0
        prev_launch_ts = float(acc.get("_last_launch_ts") or 0.0)
        breaker = self._watcher_guards().breaker
        try:
            launched, launch_elapsed, details = launch_single_account(
                self,
                acc,
                used_shuffle_jobs=server_state["used_shuffle_jobs"],
                force_smallest_server=cycle.force_smallest,
                smallest_full_jobs=server_state["smallest_full_jobs"],
                smallest_join_counts=server_state["smallest_join_counts"],
                log_prefix="[Auto-Relaunch] ",
                opts=cycle.opts,
            )
            breaker.record_attempt(acc, prev_launch_ts)
            if launched:
                ok = True
                self._append_log(f"[Auto-Relaunch] Relaunched {uname} ({details})")
                self._watcher_notify("relaunch", f"🔄 **{uname}** relaunched ({reason}).")
        except AuthExpiredError as e:
            breaker.stop(acc, "Signed out")
            acc["_status"] = SIGNED_OUT_STATUS
            msg = f"{uname} is signed out (cookie no longer works); the Watcher stops relaunching it."
            self._append_log(f"[Auto-Relaunch] {msg} Add the account again, then launch it once. ({e})")
            self._watcher_notify("signed_out", f"🔒 **{uname}** is signed out. Re-add the account to bring it back.")
        except Exception as e:
            if is_network_error(e):
                acc["_status"] = PAUSE_STATUS[PAUSE_OFFLINE]
                self._append_log(f"[Auto-Relaunch] {uname}: could not reach Roblox ({e}).")
                self.after(0, self._refresh_table)
                return False, launch_elapsed, True
            breaker.record_attempt(acc, prev_launch_ts)
            acc["_status"] = f"Error: {str(e)[:40]}"
            self._append_log(f"[Auto-Relaunch] Error on {uname}: {e}")
        self.after(0, self._refresh_table)
        return ok, launch_elapsed, False

    # -----------------------------
    # Pause (offline / Roblox down / updating) and crash breaker
    # -----------------------------
    def _watcher_guards(self) -> "_WatcherGuards":
        guards = getattr(self, "_watcher_guard_state", None)
        if guards is None:
            guards = self._watcher_guard_state = _WatcherGuards()
        return guards

    def _watcher_notify(self, kind: str, text: str) -> None:
        """Forward a Watcher event to the notifier (Discord), when the app has one."""
        notify = getattr(self, "_notify_event", None)
        if callable(notify):
            notify(kind, text)

    def _watcher_connectivity(self) -> str:
        """"online", "offline" or "roblox_down" (worker thread; one short request)."""
        return RobloxAPI.check_connectivity()

    def _watcher_roblox_updating(self) -> bool:
        procs_fn = getattr(self.win_utils, "roblox_updater_processes", None)
        procs = procs_fn() if callable(procs_fn) else ()
        if not isinstance(procs, (set, frozenset, list, tuple)):
            procs = ()
        return self._watcher_guards().updates.update(procs)

    def _watcher_pause_reason(self) -> str:
        if self._watcher_roblox_updating():
            return PAUSE_UPDATING
        net = self._watcher_connectivity()
        return net if net in (PAUSE_OFFLINE, PAUSE_ROBLOX_DOWN) else ""

    def _watcher_check_pause(self, relaunch_queue: list) -> str:
        """Pause reason for this check ("" = go ahead). Probes only when something needs a relaunch
        or the Watcher is already paused (to notice the end of the pause)."""
        if not relaunch_queue and not self._watcher_guards().pause.reason:
            return ""
        reason = self._watcher_pause_reason()
        self._watcher_set_pause(reason)
        if self._watcher_guards().pause.take_long_pause_notice(PAUSE_UPDATING, STUCK_UPDATE_SECS):
            # Updates take a minute or two; an installer open this long is usually an error dialog
            # ("another RobloxPlayerInstaller is running") waiting for OK.
            msg = (
                f"Roblox's installer has been open for over {format_wait(STUCK_UPDATE_SECS)}. If it shows an "
                "error, click OK (or close it) so the Watcher can relaunch accounts again."
            )
            self._append_log(f"[Watcher] {msg}")
            self._watcher_notify("paused", f"⚠️ {msg}")
        if reason:
            for _, acc, _, _ in relaunch_queue:
                if acc.get("_status") != SIGNED_OUT_STATUS:
                    acc["_status"] = PAUSE_STATUS[reason]
        return reason

    def _watcher_set_pause(self, reason: str) -> None:
        """Record the pause reason; log and notify only when it changes."""
        guards = self._watcher_guards()
        changed, prev, paused_secs = guards.pause.update(reason)
        if not changed:
            return
        if reason:
            msg = f"Watcher paused: {PAUSE_TEXT[reason]}. Nothing is relaunched or closed until it is back."
            self._append_log(f"[Watcher] {msg}")
            self._watcher_notify("paused", f"⏸️ {msg}")
            return
        # Disconnects caused by the outage/update say nothing about the accounts: reset the breaker.
        guards.breaker.forgive_all()
        what = "Roblox update finished" if prev == PAUSE_UPDATING else "Connection is back"
        msg = f"{what} after {format_wait(paused_secs)}; the Watcher relaunches dropped accounts again."
        self._append_log(f"[Watcher] {msg}")
        self._watcher_notify("resumed", f"▶️ {msg}")

    def _watcher_breaker_allows(self, acc: dict) -> bool:
        """False (and the row shows why) while the crash breaker holds this account back."""
        breaker = self._watcher_guards().breaker
        allowed, wait, stopped = breaker.check(acc)
        if allowed:
            return True
        uname = acc.get("username", "Unknown")
        if stopped:
            acc["_status"] = SIGNED_OUT_STATUS
        else:
            acc["_status"] = f"Retry in {format_wait(wait)}"
            if breaker.take_backoff_notice(acc):
                msg = f"{uname} keeps dropping soon after each launch; waiting longer between relaunches."
                self._append_log(f"[Auto-Relaunch] {msg} Next try in {format_wait(wait)}.")
                self._watcher_notify("backoff", f"⚠️ **{uname}** keeps crashing; next relaunch in {format_wait(wait)}.")
        self.after(0, self._refresh_table)
        return False
