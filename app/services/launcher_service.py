"""Core launch, Auto-Relaunch Watcher, and Live Presence execution helpers."""

import os
import time

from app.core.fflags import ClientSettingsPatcher
from app.core.roblox_api import RobloxAPI


def prepare_launch_environment(app):
    """Ensure Multi-Roblox mutex, Error 773 lock, and FFlags/FPS settings are applied before launch."""
    if app.multi_var.get():
        ok, msg = app.win_utils.enable_multi_roblox()
        if not ok:
            app._append_log(f"WARNING: {msg}")
    if app.fix_773_var.get() and not app.win_utils.is_773_fix_active():
        ok, msg = app.win_utils.enable_773_fix()
        app._append_log(msg)
        app.after(0, app._update_773_status_label)
        app.after(0, app._update_header_pills)

    if app.fps_enabled_var.get() or app.low_gfx_var.get() or app.mute_vol_var.get():
        try:
            fps_val = int(app.fps_value_var.get().strip() or "60")
        except ValueError:
            fps_val = 60
        _, msg = ClientSettingsPatcher.apply_global_settings(
            fps_enabled=app.fps_enabled_var.get(),
            fps_value=fps_val,
            low_gfx=app.low_gfx_var.get(),
            mute_volume=app.mute_vol_var.get(),
        )
        app._append_log(msg)
        app.after(0, lambda: app._rescan_roblox_version(silent=True))

    # Roblox wipes ClientSettings/ on every update, so re-apply custom FFlags before each launch.
    # When no custom JSON is configured, clean up legacy/denied flags across every installed
    # Roblox version directory so stale files can never linger in the active version.
    custom_path = app.custom_fflags_var.get().strip()
    if custom_path:
        ver_dir = ClientSettingsPatcher.get_active_version_dir()
        if ver_dir:
            _, msg = ClientSettingsPatcher.apply_settings(ver_dir, custom_json_path=custom_path)
            app._append_log(msg)
    else:
        for ver_dir in ClientSettingsPatcher.find_roblox_version_dirs():
            if os.path.isfile(ClientSettingsPatcher.get_settings_path(ver_dir)):
                _, msg = ClientSettingsPatcher.apply_settings(ver_dir, custom_json_path="")
                app._append_log(msg)


def launch_single_account(
    app,
    acc: dict,
    override_target: str = "",
    override_job_id: str = "",
    follow_user_id: str = "",
    used_shuffle_jobs: set = None,
    allow_shuffle: bool = True,
    log_prefix: str = "",
):
    """
    Launch a single account cleanly:
    1) Auto-Close Duplicate Instance if enabled
    2) Auto-Shuffle Public Server if enabled and no explicit Job ID / Follow User is set
    3) Launch via RobloxAPI and track newly spawned PID(s)
    Returns (ok: bool, elapsed: float, info_msg: str).
    """
    uname = acc.get("username", "Unknown")
    uid = str(acc.get("user_id") or "")
    target = (override_target or acc.get("target") or "").strip()
    job_id = (override_job_id if override_job_id else (acc.get("job_id") or "")).strip()

    if not follow_user_id and not target:
        acc["_status"] = "No Map Set"
        return False, 0.0, "No Map Set"

    # 1) Auto-Close Duplicate Instance
    if app.auto_close_dup_var.get():
        existing_pids = app.win_utils.find_roblox_pids_for_account(
            tracked_pids=acc.get("_pids") or [],
            tracker_id=acc.get("_tracker_id") or "",
            username=uname,
            user_id=uid,
        )
        if existing_pids:
            closed = app.win_utils.close_roblox_pids_graceful(existing_pids, wait_sec=0.8)
            if closed:
                acc["_pids"] = []
                app._append_log(f"{log_prefix}Closed previous instance for {uname} (PID: {', '.join(map(str, closed))})")

    # 2) Auto-Shuffle Public Server
    shuffle_note = ""
    if allow_shuffle and app.shuffle_server_var.get() and not follow_user_id and not job_id:
        try:
            parsed = RobloxAPI.parse_target(target)
            if parsed.get("type") == "place":
                picked_job, srv = RobloxAPI.pick_server_job_id(
                    parsed["place_id"],
                    cookie=acc.get("cookie", ""),
                    prefer_smallest=app.prefer_smallest_var.get(),
                    exclude_ids=used_shuffle_jobs,
                )
                if picked_job:
                    job_id = picked_job
                    if used_shuffle_jobs is not None:
                        used_shuffle_jobs.add(picked_job)
                    if srv:
                        shuffle_note = f" [Shuffle {srv['playing']}/{srv['maxPlayers']}]"
        except Exception as e:
            app._append_log(f"{log_prefix}Shuffle lookup skipped for {uname}: {e}")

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

    t_start = time.time()
    new_pids = set()
    while time.time() - t_start < 3.0 and not app.stop_flag:
        time.sleep(0.25)
        diff = (set(app.win_utils._enum_roblox_pids()) - before_pids) - other_owned_pids
        if diff:
            # Prefer PIDs whose command line explicitly matches this launch's browserTrackerId
            # so a delayed child process from a previous account is never claimed here.
            tracker_hits = {
                pid for pid in diff if tracker_id and tracker_id in app.win_utils.get_process_cmdline(pid)
            }
            new_pids = tracker_hits or diff
            break
    elapsed = time.time() - t_start
    acc["_pids"] = sorted(new_pids)
    acc["_status"] = "Launched ✓"
    pid_info = f", PID={','.join(map(str, sorted(new_pids)))}" if new_pids else ""
    return True, elapsed, f"{details}{shuffle_note}{pid_info}"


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
