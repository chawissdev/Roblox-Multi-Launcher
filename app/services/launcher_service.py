"""Core launch, Auto-Relaunch Watcher, and Live Presence execution helpers."""

import time

from app.core.fflags import ClientSettingsPatcher
from app.core.roblox_api import RobloxAPI
from app.platform import feature_unavailable


def snapshot_launch_options(app) -> dict:
    """Read launch-related Tk variables on the main thread into a thread-safe plain dict."""
    try:
        fps_val = int(app.fps_value_var.get().strip() or "60")
    except ValueError:
        fps_val = 60
    try:
        delay_val = max(1.0, float(app.delay_var.get() or "5"))
    except ValueError:
        delay_val = 5.0
    return {
        "multi_roblox": bool(app.multi_var.get()),
        "fix_773": bool(app.fix_773_var.get()),
        "fps_enabled": bool(app.fps_enabled_var.get()),
        "fps_value": fps_val,
        "low_gfx": bool(app.low_gfx_var.get()),
        "mute_volume": bool(app.mute_vol_var.get()),
        "custom_fflags": app.custom_fflags_var.get().strip(),
        "auto_close_dup": bool(app.auto_close_dup_var.get()),
        "shuffle_server": bool(app.shuffle_server_var.get()),
        "prefer_smallest": bool(app.prefer_smallest_var.get()),
        "auto_min": bool(app.auto_min_var.get()),
        "auto_trim": bool(app.auto_trim_var.get()),
        "delay": delay_val,
    }


def prepare_launch_environment(app, opts: dict = None):
    """Ensure Multi-Roblox mutex, Error 773 lock, and FFlags/FPS settings are applied before launch."""
    cfg = opts if opts is not None else snapshot_launch_options(app)
    if cfg["multi_roblox"]:
        # Clear any idle `--launch-to-tray` helpers left over from previously closed clients
        # so they don't pile up in the tray or hijack new launches via WebPlay NoReload.
        app.win_utils.cleanup_idle_tray_roblox()
        ok, msg = app.win_utils.enable_multi_roblox()
        if not ok:
            app._append_log(f"WARNING: {msg}")
    if cfg["fix_773"] and not feature_unavailable(app.win_utils, "fix_773") and not app.win_utils.is_773_fix_active():
        ok, msg = app.win_utils.enable_773_fix()
        app._append_log(msg)
        app.after(0, app._update_773_status_label)
        app.after(0, app._update_header_pills)
    if feature_unavailable(app.win_utils, "fflags"):
        return  # macOS: FPS cap / graphics / FFlags are hidden and never written

    # Roblox wipes ClientSettings/ on every update, so re-apply custom FFlags before each launch.
    # When no custom JSON is configured, clean up legacy/denied flags across every installed
    # Roblox version directory so stale files can never linger in the active version.
    _, fflag_msgs, ver_dirs = ClientSettingsPatcher.sync_client_settings(cfg["custom_fflags"])
    for msg in fflag_msgs:
        app._append_log(msg)

    if cfg["fps_enabled"] or cfg["low_gfx"] or cfg["mute_volume"]:
        _, msg = ClientSettingsPatcher.apply_global_settings(
            fps_enabled=cfg["fps_enabled"],
            fps_value=cfg["fps_value"],
            low_gfx=cfg["low_gfx"],
            mute_volume=cfg["mute_volume"],
        )
        app._append_log(msg)
        active_ver = ver_dirs[0] if ver_dirs else None
        app.after(0, lambda vd=active_ver: app._rescan_roblox_version(silent=True, ver_dir=vd))


def run_post_launch_tasks(app, opts: dict, check_stop: bool = False):
    """
    Post-launch passes shared by manual batch launch and Auto-Relaunch Watcher:
    minimize at 5s + 10s so slower-loading windows still get minimized, and trim RAM
    once at 15s (after DirectX/assets initialize) so EmptyWorkingSet avoids boot freezes.
    """
    do_min = bool(opts.get("auto_min"))
    do_trim = bool(opts.get("auto_trim")) and not feature_unavailable(getattr(app, "win_utils", None), "trim_ram")
    if not (do_min or do_trim):
        return []
    total_post_secs = 15 if do_trim else 10
    for elapsed_sec in range(1, total_post_secs + 1):
        if check_stop and app.stop_flag:
            return []
        time.sleep(1)
        if do_min and elapsed_sec in (5, 10):
            app.win_utils.minimize_all_roblox()
        if do_trim and elapsed_sec == 15:
            app.win_utils.trim_ram_roblox()
    actions = []
    if do_min:
        actions.append("Auto-Minimized")
    if do_trim:
        actions.append("Auto-Trimmed RAM")
    return actions


def launch_single_account(
    app,
    acc: dict,
    override_target: str = "",
    override_job_id: str = "",
    follow_user_id: str = "",
    used_shuffle_jobs: set = None,
    allow_shuffle: bool = True,
    force_smallest_server: bool = False,
    smallest_full_jobs: set = None,
    smallest_join_counts: dict = None,
    log_prefix: str = "",
    opts: dict = None,
):
    """
    Launch a single account cleanly:
    1) Auto-Close Duplicate Instance if enabled
    2) Pick Smallest Public Server (if forced by Watcher) or Auto-Shuffle Public Server
    3) Launch via RobloxAPI and track newly spawned PID(s)
    Returns (ok: bool, elapsed: float, info_msg: str).
    """
    cfg = opts if opts is not None else snapshot_launch_options(app)
    uname = acc.get("username", "Unknown")
    uid = str(acc.get("user_id") or "")
    target = (override_target or acc.get("target") or "").strip()
    job_id = (override_job_id if override_job_id else (acc.get("job_id") or "")).strip()

    if not follow_user_id and not target:
        acc["_status"] = "No Map Set"
        return False, 0.0, "No Map Set"

    # 1) Auto-Close Duplicate Instance
    if cfg["auto_close_dup"]:
        _close_duplicate_instance(app, acc, uname, uid, log_prefix)

    # 2) Public Server Selection (Watcher Smallest Server or Auto-Shuffle)
    shuffle_note = ""
    if force_smallest_server and not follow_user_id and not override_job_id:
        job_id, shuffle_note = _pick_smallest_server(
            app, acc, target, job_id, smallest_full_jobs, smallest_join_counts, log_prefix
        )
    elif allow_shuffle and cfg["shuffle_server"] and not follow_user_id and not job_id:
        job_id, shuffle_note = _pick_shuffle_server(app, acc, target, job_id, cfg, used_shuffle_jobs, log_prefix)

    # 3) Launch and find the new client process
    if cfg.get("multi_roblox"):
        # Each running client holds its own single-instance gate (v0.751+: `<exe>.mtx`/`.shm`),
        # which the held mutexes can't pre-empt, so clear them right before every launch.
        app.win_utils.close_roblox_singleton_handles()
    before_pids = set(app.win_utils._enum_roblox_pids())
    other_owned_pids = set()
    for other in getattr(app, "accounts", ()):
        if other is not acc:
            other_owned_pids.update(other.get("_pids") or [])

    details, tracker_id = RobloxAPI.launch_account(
        acc["cookie"], target=target, job_id=job_id, follow_user_id=follow_user_id
    )
    acc["_tracker_id"] = tracker_id
    acc["_last_launch_ts"] = time.time()
    acc["_was_launched"] = True
    acc["_presence_miss_count"] = 0

    new_pids, elapsed = _wait_for_new_pids(app, tracker_id, before_pids, other_owned_pids)
    acc["_pids"] = sorted(new_pids)
    acc["_status"] = "Launched ✓"
    pid_info = f", PID={','.join(map(str, sorted(new_pids)))}" if new_pids else ""
    return True, elapsed, f"{details}{shuffle_note}{pid_info}"


def _close_duplicate_instance(app, acc: dict, uname: str, uid: str, log_prefix: str) -> None:
    """Close this account's running client(s) before launching it again."""
    existing_pids = app.win_utils.find_roblox_pids_for_account(
        tracked_pids=acc.get("_pids") or [],
        tracker_id=acc.get("_tracker_id") or "",
        user_id=uid,
    )
    if existing_pids:
        closed = app.win_utils.close_roblox_pids_graceful(existing_pids)
        if closed:
            acc["_pids"] = []
            app._append_log(f"{log_prefix}Closed previous instance for {uname} (PID: {', '.join(map(str, closed))})")


def _pick_smallest_server(
    app, acc: dict, target: str, job_id: str, full_jobs: set, join_counts: dict, log_prefix: str
) -> tuple[str, str]:
    """Watcher "Smallest Server": `(job_id, note)`; `job_id` is unchanged when nothing was picked.

    Counts the joins sent to each picked server in `join_counts` and adds a server to `full_jobs`
    once those joins would fill it, so the next account goes elsewhere.
    """
    uname = acc.get("username", "Unknown")
    note = ""
    try:
        parsed = RobloxAPI.parse_target(target)
        if parsed.get("type") == "place":
            cookie = acc.get("cookie", "") or (app._get_any_cookie() if hasattr(app, "_get_any_cookie") else "")
            picked_job, srv = RobloxAPI.pick_server_job_id(
                parsed["place_id"],
                cookie=cookie,
                exact_smallest=True,
                exclude_ids=full_jobs,
            )
            if picked_job:
                job_id = picked_job
                if srv:
                    ping_txt = f", {srv['ping']}ms" if srv.get("ping") else ""
                    note = f" [Smallest {srv['playing']}/{srv['maxPlayers']}{ping_txt}]"
                    if join_counts is not None:
                        new_count = join_counts.get(picked_job, 0) + 1
                        join_counts[picked_job] = new_count
                        max_p = int(srv.get("maxPlayers") or 0)
                        if full_jobs is not None and max_p > 0 and (int(srv.get("playing") or 0) + new_count) >= max_p:
                            full_jobs.add(picked_job)
            else:
                app._append_log(f"{log_prefix}No non-full public servers found for {uname}; using default target.")
    except Exception as e:
        app._append_log(f"{log_prefix}Smallest server lookup skipped for {uname}: {e}")
    return job_id, note


def _pick_shuffle_server(
    app, acc: dict, target: str, job_id: str, cfg: dict, used_jobs: set, log_prefix: str
) -> tuple[str, str]:
    """Auto-Shuffle: `(job_id, note)` for a public server not used yet this round; `job_id` unchanged if none."""
    note = ""
    try:
        parsed = RobloxAPI.parse_target(target)
        if parsed.get("type") == "place":
            picked_job, srv = RobloxAPI.pick_server_job_id(
                parsed["place_id"],
                cookie=acc.get("cookie", ""),
                prefer_smallest=cfg["prefer_smallest"],
                exclude_ids=used_jobs,
            )
            if picked_job:
                job_id = picked_job
                if used_jobs is not None:
                    used_jobs.add(picked_job)
                if srv:
                    note = f" [Shuffle {srv['playing']}/{srv['maxPlayers']}]"
    except Exception as e:
        app._append_log(f"{log_prefix}Shuffle lookup skipped for {acc.get('username', 'Unknown')}: {e}")
    return job_id, note


def _wait_for_new_pids(app, tracker_id: str, before_pids: set, other_owned_pids: set) -> tuple[set, float]:
    """Wait up to 5 s for the client this launch started: `(pids, seconds waited)`."""
    t_start = time.time()
    new_pids = set()
    unowned_before = before_pids - other_owned_pids
    tick = 0
    while time.time() - t_start < 5.0 and not app.stop_flag:
        time.sleep(0.25)
        tick += 1
        diff = (set(app.win_utils._enum_roblox_pids()) - before_pids) - other_owned_pids
        if diff:
            # Prefer PIDs whose command line explicitly matches this launch's browserTrackerId
            # so a delayed child process from a previous account is never claimed here.
            tracker_hits = {
                pid for pid in diff if tracker_id and tracker_id in app.win_utils.get_process_cmdline(pid)
            }
            new_pids = tracker_hits or diff
            break
        # Only check for warm-start handoff when an unowned pre-existing Roblox process
        # (e.g. `--launch-to-tray`) existed before launch; never scan already-owned clients.
        if tracker_id and unowned_before and (tick % 2 == 0):
            warm_hits = set(
                app.win_utils.find_roblox_pids_for_account(
                    tracked_pids=[], tracker_id=tracker_id, user_id="", exclude_pids=other_owned_pids
                )
            ) - other_owned_pids
            if warm_hits:
                new_pids = warm_hits
                break
    return new_pids, time.time() - t_start


def apply_presence_to_account(acc: dict, pres: dict):
    """Store Live Presence data on the runtime account dict."""
    ptype = pres.get("type", 0)
    loc = (pres.get("lastLocation") or "").strip()
    acc["_presence_type"] = ptype
    if ptype == 2:
        acc["_presence_text"] = f"● In-Game: {loc[:18]}" if loc and loc.lower() != "website" else "● In-Game"
    elif ptype == 1:
        acc["_presence_text"] = "● Online"
    elif ptype == 3:
        acc["_presence_text"] = "● Studio"
    else:
        acc["_presence_text"] = "○ Offline"
