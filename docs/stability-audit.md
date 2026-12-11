# Stability Audit — Roblox Multi Launcher

Date: 2026-12-09. Scope: everything under `app/` (macros were only skimmed, because they already have six rounds of regression tests). This audit changes no code.

Each finding gives where it is, how to reproduce it, and the proposed fix. "Repro" says how a failing test will trigger the bug before it is fixed (TDD).

Severity combines how bad the result is and how likely it is:
- **High:** the app gets stuck or fails without any message.
- **Med:** data loss, wrong behaviour or a frozen UI in a realistic situation.
- **Low:** rare, or the result is mild.

## Summary

| # | Finding | Severity | Phase |
|---|---|---|---|
| 1 | ✅ Launch button stays stuck on "Stop" and the Watcher stops for good after an unexpected error in a batch launch | High | 2 |
| 2 | ✅ Errors vanish with no trace: no console under `pythonw`, no log file | High | 1 |
| 3 | ✅ Removing accounts during a batch launch launches the wrong accounts | Med | 2 |
| 4 | ✅ Saving can fail at random, and settings-save failures are hidden | Med | 3 |
| 5 | ✅ A damaged `accounts.enc.json` stops the app from opening, with no message | Med | 3 |
| 6 | ✅ Two copies of the app can run at once and overwrite each other's accounts | Med | 3 |
| 7 | ✅ One failing shutdown step stops the window from closing | Low | 4 |
| 8 | ✅ 66 `except Exception: pass` sites: 61 are fine, 5 should change | Low | 4 |
| 9 | ✅ Close Selected can freeze the UI for up to 15 s per account | Med | 2 |
| 10 | ✅ "Start fresh" macros message claims a backup exists when the backup failed | Low | 4 |
| 11 | ✅ Browser login can time out after a successful sign-in | Low | 4 |

Findings 9 to 11 were found during this audit. They were not in the plan, so their phase is a proposal.

## Findings

### 1. Launch stays stuck after an unexpected error (High)
- **Where:** `app/ui/controllers/launch.py:153-209`, inside `_run_launch_thread.worker`.
- **The bug:** `self.is_launching = False` and the button reset run only at the end of the worker, not in a `finally`. Only `launch_single_account` is wrapped in `try`. The following can raise and skip the reset:
  - `acc['username']` at `:166-167`;
  - `win_utils.minimize_all_roblox()` in the wait loop at `:197-198`;
  - `run_post_launch_tasks()` at `:201`;
  - `self._set_status`.
- **Result:**
  - The header button stays "■ Stop" and clicking it only sets `stop_flag`.
  - Every later launch returns at `:130` (`if self.is_launching: return`).
  - The Watcher skips every cycle (`watcher.py:94`, `:143`, `:210`, `:219`), and so does the monitor window (`monitor_window.py:269`).
  - The only way out is to restart the app, and with finding 2 there is no hint why.
- **Likelihood:** low per launch, because these ctypes calls rarely raise. The result is severe and permanent, so the severity is High.
- **Repro:** patch `run_post_launch_tasks` (or `minimize_all_roblox`) to raise, run `_run_launch_thread([0])` with fakes, wait for the worker, then assert that `is_launching` is False and the button text is "▶ Launch".
- **Fix:**
  - Put the end of the worker in `try/finally`: reset `is_launching` and schedule the button reset.
  - Wrap the wait-loop minimize and the post-launch tasks so an error is logged and the batch continues.
  - Use `acc.get("username", "Unknown")`.

### 2. Errors vanish with no trace (High)
- **Where:** `roblox_multi_launcher.pyw` and `app/__init__.py:main`. There is no `report_callback_exception`, `sys.excepthook` or `threading.excepthook`, and no logging handler.
- **The bug:** the app runs under `pythonw`, which has no console, so:
  - an exception in a Tk callback is printed to a stderr nobody sees;
  - an exception in a worker thread kills the thread with no trace;
  - an exception during startup (for example finding 5) means the window never appears and there is no message.
- **Logs are lost too:** `system/hotkeys.py:16` and `system/input_recorder.py:38` already call `logger.exception(...)`, but no handler is configured, so that output is lost as well.
- **Repro:** boot the app with `_boot_app`, schedule a callback that raises, and assert that `error.log` in the data dir contains the traceback. A message containing `_|WARNING:-DO-NOT-SHARE-THIS` / `.ROBLOSECURITY=...` must be masked.
- **Fix:**
  - Install a rotating `error.log` (about 256 KB × 2) in the data dir from `main()`, with a root logging handler so the existing `logger.exception` calls are captured.
  - Hook `report_callback_exception`, `threading.excepthook` and `sys.excepthook`.
  - Mask cookies and passwords before writing.
  - Show one status-bar and Activity Log line, "Unexpected error — details in error.log".
  - If startup fails, show a messagebox that names the log path.

### 3. Removing accounts during a batch launch launches the wrong accounts (Med)
- **Where:** `launch.py:52` and `:58`, which pass **indices** to `_run_launch_thread`; the worker reads `self.accounts[idx]` at `:162-163`. `accounts.py:326` `_remove_selected` has no `is_launching` check. It is reachable from "⋯ More → 🗑 Remove Selected" and the row right-click menu (`accounts_view.py:65`, `:178`).
- **The bug:** while the worker waits between accounts (`delay` seconds), the user removes a row above the next index. Every later index then points one account further down, so the wrong account launches, or one is skipped when `idx >= len`.
- **Repro:** start a batch of three accounts with a stubbed `launch_single_account` that records usernames. Remove account 0 after the first launch and assert that the launched names are the originally selected accounts.
- **Fix:**
  - Capture the account dicts when the batch starts (`targets = [self.accounts[i] for i in indices]`). The worker then iterates them, skipping any that have since been removed: `id(acc) not in {id(a) for a in self.accounts}`. The presence controller already uses this pattern (`presence.py:144`).
  - Optionally, ask for confirmation, or refuse, when Remove is used during a launch.

### 4. Saving can fail at random, and failures are hidden (Med)
- **Where:**
  - `app/core/storage.py:57`: `{k: v for k, v in acc.items() if not k.startswith("_")}`, run on the Tk thread.
  - `app/ui/controllers/accounts.py:95-102`: `_on_setting_changed` wraps `_save_accounts()` in `except Exception: pass`.
- **The bug:**
  - The launch and Watcher workers add runtime keys to the same dicts while a save may be running on the Tk thread, for example `_status`, `_pids`, `_tracker_id`, `_was_launched` or `_last_launch_ts` the first time an account is launched.
  - Adding a key to a dict that is being iterated raises `RuntimeError: dictionary changed size during iteration`.
  - This is rare (the iteration is short), but it happens when a setting is changed during a launch.
  - In `_on_setting_changed` that error, and any other save failure such as a full disk, an access-denied error or the file locked by antivirus, is swallowed. The user believes the setting was saved.
- **Repro:**
  - Call `storage.save` while another thread keeps adding `_k{n}` keys to the account dict, and assert that no exception is raised and the file decrypts.
  - Patch `_save_accounts` to raise `OSError` and assert that `_on_setting_changed` reports it in the status bar or log.
- **Fix:**
  - Snapshot with `dict(acc)` (a single C-level copy, safe under the GIL) before filtering.
  - In `_on_setting_changed`, log "Could not save settings: …" with the error, once per error kind so it doesn't spam on every keystroke.

### 5. A damaged accounts file stops the app from opening (Med)
- **Where:** `app/core/storage.py:27` `read_raw()` (a bare `json.load`), called from `accounts.py:118` at startup.
- **The bug:**
  - An empty or truncated file, or one that isn't a JSON object (left by an old non-atomic write, a sync tool or manual editing), raises `JSONDecodeError` or `AttributeError` in `RobloxLauncherApp.__init__`. With finding 2, nothing appears on screen.
  - A password file with missing fields raises `KeyError`. It is reported as "Incorrect password" three times and then the app exits, with no hint that the file is damaged.
- **Repro:**
  - Write `"{"` to the accounts file and boot the app with the messagebox patched to choose "start fresh". Assert that the app opens with 0 accounts and that a `.corrupt-*.bak` copy holds the original bytes.
  - Write `{"encrypted": true}` and assert that the message says the file is damaged, not that the password is wrong.
- **Fix:**
  - Validate in `read_raw` (it must be a dict) and raise one `ValueError("damaged")`.
  - Handle it like `_handle_unreadable_windows_file` (`accounts.py:162`): keep the file as `.corrupt-<ts>.bak` and ask whether to start empty or exit.
  - Distinguish missing fields from a wrong password.

### 6. Two copies of the app can run at once (Med)
- **Where:** `app/__init__.py:main`. There is no single-instance guard.
- **The bug:** a double double-click, or a pinned shortcut plus the `.pyw` file, starts two copies on the same data dir. Each keeps its own `self.accounts` and saves the whole list on every change, so an account added in copy A disappears when copy B saves. Both copies also register the same global hotkeys (the second gets "hotkeys unavailable") and both may toggle the multi-Roblox mutex.
- **Repro:** this is unit level. Call the new `acquire_single_instance(data_dir)` twice and assert that the second call reports "already running". A different data dir must get its own lock.
- **Fix:**
  - In `main()`, create a named mutex: `Local\RobloxMultiLauncher-<hash of data dir>`, reusing the `kernel32.CreateMutexW` setup in `win_utils.py:171`.
  - On `ERROR_ALREADY_EXISTS`, bring the existing window to the front (`FindWindowW` by title) or show a short messagebox, then exit.
  - Tests that construct `RobloxLauncherApp()` directly are not affected.

### 7. One failing shutdown step stops the window from closing (Low)
- **Where:** `app/ui/main_window.py:841-863` `_on_close`.
- **The bug:** the steps run in sequence, and only `after_cancel` and `monitor_win.close()` are guarded. If `_shutdown_macros`, `hotkey_mgr.stop()`, `disable_773_fix()` or `disable_multi_roblox()` raises, `destroy()` is never reached. The X button then does nothing, and the 773 file lock or the multi-Roblox mutex may stay held until the process is killed.
- **Repro:** boot the app, patch `hotkey_mgr.stop` to raise, call `_on_close()`, and assert that the window is destroyed and `disable_multi_roblox` was still called.
- **Fix:** run each step in its own `try`, log failures through finding 2's logger, and always call `destroy()` last.

### 8. Silent `except Exception: pass` (Low)
There are 66 handlers whose body is only `pass`, `return` or `continue` (excluding `app/tools`).
- **61 are fine and stay as they are:**
  - best-effort cleanup: `after_cancel`, `destroy`, `close`, `CloseHandle`, `ReleaseMutex`, logger handler close;
  - restoring cursor, focus or DPI after input injection (`bg_input.py`, `win_utils.py`);
  - polling loops that retry anyway (`cdp_login.py:263`, `:279`, `:312`, `:319`, `:340`, `:354`);
  - fallbacks that already return a safe default (`win_utils.get_window_title`, `monitor._run_ps_one_liner`, `bg_input._map_vk_with_layout`);
  - `hotkeys.py:288`, which already calls `logger.exception` just before it.
- **5 should change:**

| Site | Problem | Change |
|---|---|---|
| `ui/controllers/accounts.py:101` | Hides settings-save failures | ✅ Done in Phase 3 (finding 4) |
| `ui/controllers/macros.py:205` | Hides a failed backup before "start fresh" | ✅ Done in Phase 4 (finding 10) |
| `core/cdp_login.py:381` | Swallows verify failures but never retries the same cookie | ✅ Done in Phase 4 (finding 11) |
| `ui/controllers/launch.py:101` | User-id lookup failure during Close Selected is invisible | ✅ Done in Phase 2: one Activity Log line per account |
| `ui/controllers/presence.py:102` | User-id lookup failure during refresh is invisible | ✅ Done in Phase 4: one Activity Log line per account per session |

### 9. Close Selected can freeze the UI (Med)
- **Where:** `app/ui/controllers/launch.py:64-127` `_close_highlighted`, which runs on the Tk thread.
- **The bug:** for an account with no saved `user_id` whose client isn't found by tracked PID, `:91` calls `RobloxAPI.get_authenticated_user` (15 s timeout, `roblox_api.py:31`) directly on the Tk thread. It also calls `_save_accounts()`. With several such accounts selected and the network slow or down, the window freezes for up to 15 s per account. This is the same class of problem as UI-audit finding 1.
- **Repro:** patch `get_authenticated_user` to block on an Event, call `_close_highlighted()` from an `after` callback, and assert that the Tk loop keeps processing events (a second `after` fires) before the Event is released.
- **Fix:** move the lookup and PID scan into a worker that follows the presence/account-dialog pattern. Apply the `user_id`, close the processes and save from an `after(0, …)` callback, and show `set_busy` on the button.

### 10. "Start fresh" macros message claims a backup exists (Low)
- **Where:** `app/ui/controllers/macros.py:202-214` `_guard_macro_writable`.
- **The bug:** if `_backup_corrupt_file()` raises (permission error, disk full), the error is swallowed. The code still resets to an empty list and sets the status "Started fresh macros.json (previous .bak backup preserved)", which is false. The next save overwrites the original file, which may have been recoverable.
- **Repro:** patch `_backup_corrupt_file` to raise, accept the reset dialog, and assert that the status does not claim a backup and that saving is still blocked (or the user is warned) until a backup exists.
- **Fix:** on backup failure, keep saving blocked and show "Could not back up macros.json: <error> — fix the file or free disk space, then try again".

### 11. Browser login can time out after a successful sign-in (Low)
- **Where:** `app/core/cdp_login.py:357-382`.
- **The bug:** `last_cookie_tried = val` is set **before** the cookie is verified. If the first `get_authenticated_user(val)` call fails for a transient reason (the cookie isn't active yet, as the comment at `:380` expects, or there's a network blip or HTTP 429), the same cookie value is never tried again. The status stays at "Login detected! Verifying Roblox account..." until `timeout_sec`, and then reports "Login timed out" even though the user is signed in.
- **Repro:** fake a CDP websocket that returns the same `.ROBLOSECURITY` cookie on each poll, and make `get_authenticated_user` fail once and then succeed. Assert that `login_and_get_cookie` returns the account.
- **Fix:** record the cookie as tried only after verification succeeds, or retry the same value with backoff (for example up to 5 attempts, 2 s apart) before giving up on it.

## Progress

### Phase 1 — done (2026-12-09)
- **New module `app/core/error_log.py`:** writes unexpected errors to `error.log` in the data dir (`app_config.ERROR_LOG`, which follows `--data-dir`).
  - Each write opens, appends and closes the file, so no handle stays open.
  - Files rotate at 256 KB, keeping `error.1.log` and `error.2.log`. Every name matches `*.log` in `.gitignore`, so no ignore change was needed.
  - Writing never raises; failing to log must not crash the app.
- **Secrets masked before writing:** the `_|WARNING:-DO-NOT-SHARE-THIS…` cookie value, `.ROBLOSECURITY=…`, and `cookie` / `password` values in dict or JSON text.
- **What gets logged:**
  - **Tk callbacks:** `RobloxLauncherApp.report_callback_exception`, which also covers dialogs because they share the Tk interpreter.
  - **Worker threads:** `threading.excepthook`.
  - **Uncaught errors on the main thread:** `sys.excepthook`.
  - **Existing `logger.warning` / `logger.exception` calls:** a root handler at WARNING picks up the calls that were already in `hotkeys.py` and `input_recorder.py` and used to be lost. The macro debug logger has `propagate=False`, so it is not affected.
- **What the user sees:**
  - The status bar shows "Unexpected error — details in error.log", and the Activity Log gets `[Error] <type>: <message> — details in <full path>`.
  - Worker-thread errors reach the UI through `after()`.
  - If the app crashes while starting, a message box gives the error and the log path, and `main()` returns 1. `SystemExit` (the user cancelling the unlock prompt) is not treated as a crash.
- **Real check:** the actual app started on a temp data dir whose `accounts.enc.json` contains only `{`. Before this change it closed with no trace. Now the dialog says "JSONDecodeError … Details were saved to: …\error.log", and the log holds the full traceback down to `storage.py:30 read_raw`. Fixing the damaged-file case itself is finding 5, in Phase 3.
- **Tests:** 12 new tests in `tests/test_error_log.py` cover masking, rotation, writing without holding the file, an unwritable path, module loggers, thread hooks with notification, hook restore, a Tk callback reaching the log, status and Activity Log, a startup crash, and a cancel exit. The full suite passes: 253 tests.

### Phase 2 — done (2026-12-09)
- **Batch launch always releases its state (#1):** the worker body is in `try/finally`, so `is_launching` is reset and the button goes back to "▶ Launch" whatever happens.
  - Auto-minimize between accounts and the post-launch tasks go through a new `_launch_step` helper. A failure is written to `error.log` (`logger.exception`) and to the Activity Log ("Post-launch tasks failed: … (details in error.log)"), counted in the summary, and the batch carries on.
  - Missing usernames use `acc.get("username", "Unknown")`.
  - Any other unexpected error still reaches `error.log` through the Phase 1 thread hook.
- **The batch launches the accounts that were picked (#3):** `_run_launch_thread` turns the indices into account dicts on the calling thread. The worker iterates those dicts, and skips (and logs) any account removed meanwhile. The signature is unchanged, so the Servers / Follow callers need no change. Remove during a launch is still allowed, because it is now safe.
- **Close Selected no longer blocks the UI (#9):** the PID scan, the user-id lookup (network) and closing the processes run in a `CloseSelected` worker that reads only a snapshot. Results are applied on the Tk thread (`_finish_close`): it sets `user_id` only if the account still exists, sets the statuses, saves if needed and shows the status message.
  - A second click while one is running is ignored.
  - A failed lookup is logged as "Could not look up user ID for <name>: <error>" (one of the five sites from #8).
- **Tests:** 6 new tests in `tests/test_launch_stability.py`, all failing before the fix:
  - a post-launch error, an auto-minimize error and a missing username each still reset the state;
  - removing accounts mid-batch;
  - the lookup runs off the Tk thread, a double click is ignored, and the result is applied;
  - a failed lookup is reported.
  - The helper drives a real `mainloop()`, because tkinter accepts `after()` from a worker only while the main thread is in mainloop, as in the app.
  - The full suite passes: 259 tests.

### Phase 3 — done (2026-12-09)
- **Saving no longer races with workers (#4):** `AccountStorage.save` filters a `dict(acc)` copy (one atomic C-level copy) of `list(accounts)`.
  - Before the fix, a scratch script that adds keys from another thread raised `RuntimeError: dictionary changed size during iteration` on the very first save. The new test reproduces the same scenario.
- **Settings-save failures are reported (#4):** `_on_setting_changed` no longer swallows errors.
  - Each distinct failure is shown once in the status bar and the Activity Log ("Could not save settings: [Errno 28] No space left on device (details in error.log)"), and its traceback goes to `error.log`.
  - The same error repeating on later setting changes is not repeated.
  - After a successful save, the next failure is reported again.
- **Damaged accounts file (#5):**
  - `read_raw` now checks the structure and raises a new `DamagedFileError` (a subclass of `ValueError`, so existing callers are unaffected) for:
    - an empty file, invalid JSON or non-UTF-8 bytes;
    - something other than a JSON object;
    - a password or DPAPI file with a missing field or invalid base64;
    - a plain file whose accounts or settings have the wrong type.
  - `_load_accounts` handles it like the existing unreadable-DPAPI case. The shared code is now `_start_fresh_with_backup`, and the "Cannot Unlock" text and behaviour are unchanged.
  - The user is asked "Accounts File Damaged … Start with an empty account list?". **Yes** keeps the original as `accounts.enc.json.corrupt-<time>.bak` and starts empty with Windows protection. **No** exits without touching the file.
  - A damaged password file no longer asks for the password three times and then says "Incorrect password".
  - A wrong password is still a plain `ValueError`.
- **Single instance (#6):** new `app/system/single_instance.py` creates a named mutex `Local\RobloxMultiLauncher-<hash of data dir>`, so `--data-dir` profiles can still run side by side.
  - A second copy brings the existing window forward (restoring it if minimized) or, if it can't find a visible window, explains that the app is already running. It then exits with code 2 without building a window.
  - The mutex is released on exit, on a startup crash and on a cancel.
  - If the mutex can't be created, startup carries on as usual.
  - Tests that construct `RobloxLauncherApp()` directly are not affected.
- **Real check:** one process held the mutex on a temp data dir; the real `app.main()` started in a second process showed the "already running" message and returned 2.
- **Tests:** 12 new tests in `tests/test_data_safety.py`, plus `test_storage_dpapi` and `test_core` still passing:
  - the save race;
  - six damaged-file shapes, missing or invalid password fields, a wrong password not counted as damaged;
  - start fresh with a backup, decline leaving the file untouched, no password prompt for a damaged file;
  - settings-save failure reported once and reported again after a success;
  - the mutex for the same / a different / a released data dir;
  - main() for a second copy, with and without an existing window.
  - The full suite passes: 271 tests.

### Phase 4 — done (2026-12-09)
- **The window always closes (#7):** `_on_close` runs each shutdown step on its own and logs any failure to `error.log` as "Shutdown step failed: <step>". The steps are:
  - stop macros;
  - cancel the timers;
  - hide the toast;
  - stop the global hotkeys;
  - release the 773 fix;
  - release multi-Roblox.

  After the steps, `destroy()` always runs. Before this change, one exception left the X button doing nothing and could keep the 773 lock or multi-Roblox mutex held.
- **Macros "start fresh" no longer claims a backup that failed (#10):** if the backup copy can't be made, the app keeps editing blocked and does not reset or save, so the original `macros.json` is never overwritten. It shows "Could not back up macros.json: <error> — fix the file or free disk space, then try again." in the Macros status, the Activity Log and an error dialog.
- **Browser login retries the cookie check (#11):** a `.ROBLOSECURITY` value that fails verification is retried up to 5 times, 2 s apart (`_VERIFY_MAX_ATTEMPTS`, `_VERIFY_RETRY_DELAY` in `cdp_login.py`), instead of being skipped until timeout. If the user signed in but verification never succeeds, the timeout message now names the error: "Login timed out: signed in, but the Roblox account could not be verified (…)".
- **Remaining silent excepts (#8):** the user-id lookup during a status refresh (`presence.py`) now writes "Could not look up user ID for <name>: <error>" to the Activity Log. This happens once per account per session, marked by the runtime key `_uid_lookup_logged`, which is never saved. All 5 sites from the table are now handled.
- **Tests:** 5 new tests in `tests/test_shutdown_and_recovery.py`:
  - three close steps raising on a real app window: the window is destroyed, multi-Roblox is still released, and each failure is logged;
  - a failed macros backup: start fresh is refused, nothing is saved, and the error is shown;
  - login: a cookie that fails once is retried and succeeds; retries are capped at 5 and the timeout names the error;
  - presence: two refreshes with a failing lookup produce one log line.
  - Full suite: 276 tests pass.

## Checked and fine (keep)
- **Atomic writes:** `storage.save`, `macro_storage`, `fflags._atomic_write` all use a temp file plus `os.replace`.
- **`fflags`:** read-modify-write is serialized with `_FILE_LOCK`.
- **Network calls have timeouts:** `roblox_api.py:31` (15 s) and `cdp_login.py:208`.
- **Tk access from workers:** every worker in `controllers/*` and `dialogs/monitor_window.py` updates Tk only through `after(0, …)`; checked with an AST scan of every `worker()` function. Global hotkey callbacks also go through `self.after`.
- **Multi-Roblox mutex:** held by a dedicated long-lived keeper thread (`win_utils.py:474`), so calling `prepare_launch_environment` from the Watcher thread is safe.
- **Concurrency guards:** Watcher, presence and monitor workers use busy flags that are reset in `finally`. Manual launch and Watcher relaunch are serialized by `_launch_lock`.
- **Unreadable DPAPI file:** handled with a `.bak` copy and a choice for the user (`accounts.py:162`).

## Proposed order
1. **Phase 1:** error log (finding 2). Doing this first makes every later fix and failure visible.
2. **Phase 2:** launch state and responsiveness (findings 1, 3, 9).
3. **Phase 3:** data safety (findings 4, 5, 6).
4. **Phase 4:** shutdown and swallowed errors (findings 7, 8, 10, 11).
