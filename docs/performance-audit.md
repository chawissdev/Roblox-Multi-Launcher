# Performance audit — Roblox-Multi-Launcher

Date: 2026-12-09. Phase 0 of the performance plan: measurements only, no code changes.

## Summary

| # | Finding | Severity | Proposed phase |
|---|---|---|---|
| 1 | ✅ The status scan costs O(accounts × clients): 1.3 s of CPU per cycle with 20 clients, repeated every Watcher/Presence cycle | High | 1 |
| 2 | ✅ Building an account row costs about 11 ms: startup takes 3.1 s with 200 accounts, and adding or removing an account freezes the UI for up to 2.3 s | Med | 2 |
| 3 | ✅ The in-place table refresh reconfigures every widget even when nothing changed: 34 ms (50 accounts) to 140 ms (200 accounts) on the UI thread | Med | 2 |
| 4 | ✅ With a master password, every save takes 110 ms on the UI thread (PBKDF2 runs again on each save) | Med | 3 |
| 5 | ✅ The macro poll wakes the app 10 times a second even with no macro running, including while minimized | Low | 3 |
| 6 | Not changed (measured, see Phase 4) Fixed startup cost of about 1 s (window build and first layout) | Low | 4 (optional) |

Overall, the launcher costs little when idle (0.2–0.4 % of one core, 54–73 MB RAM). The real cost grows with the number of **Roblox clients** (finding 1) and the number of **accounts** (findings 2–3). Those are exactly what a multi-account launcher has many of.

## How it was measured

- **Benchmark script:** `bench.py` in the session scratchpad (`C:\Users\HP\AppData\Local\Temp\claude\s\803499356794\scratchpad\perf\`). If you want to keep it for before/after comparisons, it should be copied into the repo in Phase 1.
- **Run mode:** each scenario runs in its own process, and the numbers are medians.
- **Synthetic data only:**
  - fake accounts in a temporary data dir (`Demo000…`, fake cookies);
  - the Roblox API is mocked;
  - the app runs with a no-op `WindowsUtils`, so there is no 773 lock or multi-Roblox mutex on the real Roblox install.
- **Scan simulation:** fake Roblox processes, each with a 2 MB synthetic log that contains its account's `rbxuid=`. The code path is the real `WindowsUtils.find_roblox_pids_for_account`, called the way the presence refresh calls it.
- **Real-machine measurement:** only the process snapshot (Toolhelp, 285 processes, read-only).
- **Machine:** this PC, Windows 11, Python 3.13.

### Not measured
- No real Roblox clients were running, since real accounts aren't used. So the following weren't measured:
  - Layer 2 (reading the command line of real PIDs);
  - the size of real logs. Each log read is capped at 256 KB (`_read_log_snippet`), so file size beyond that doesn't matter.
- Network latency is not included: the API was mocked.
- Long-term RAM growth (10+ minutes) was not measured; runs were 30 s.

## Raw numbers

**Startup** (process start → window ready; 3 runs each)

| Accounts | Imports | `RobloxLauncherApp()` | First `update()` | Total | RAM (working set) |
|---|---|---|---|---|---|
| 10 | 0.13 s | 0.67–0.75 s | 0.03 s | 1.00–1.12 s | 54 MB |
| 50 | 0.13 s | 1.06–1.23 s | 0.03 s | 1.40–1.80 s | 58 MB |
| 200 | 0.13 s | 2.71–2.86 s | 0.05 s | 3.05–3.22 s | 73 MB |

A cold import (no `.pyc` cache) takes 0.23 s; tkinter accounts for 36 ms of that and app modules for about 60 ms.

**Status scan, one presence cycle** (number of clients + 10 accounts not running)

| Roblox clients | Accounts | CPU time per cycle |
|---|---|---|
| 5 | 15 | 72 ms |
| 10 | 20 | 314 ms |
| 20 | 30 | 1 341 ms |

- The real process snapshot of 285 processes takes 4.4 ms, so the cost is not in enumerating processes.
- The cycle runs in a worker thread and the UI doesn't freeze: the longest main-thread gap was 29 ms. But with 20 clients the main thread wakes up about 2× slower (median gap 13.8 ms instead of about 5 ms) for as long as the scan runs.

**Account table**

| Accounts | In-place refresh (status update) | Full rebuild (add/remove account, mini-mode switch) |
|---|---|---|
| 10 | 7 ms | 109 ms |
| 50 | 34 ms | 549 ms |
| 200 | 140 ms | 2 258 ms |

**Saving the accounts file**

| Accounts | DPAPI (no master password) | Master password | Unlock with master password |
|---|---|---|---|
| 10 | 1.0 ms | 110 ms | 109 ms |
| 50 | 1.3 ms | 109 ms | 106 ms |
| 200 | 3.1 ms | 112 ms | 109 ms |

**Idle, 30 s, 20 accounts**

| State | CPU (one core) | Python wakeups/s | RAM |
|---|---|---|---|
| All features off | 0.21 % | 10.1 | 55 MB |
| Minimized | 0.21 % | 10.1 | 55 MB |
| Macros tab open | 0.42 % | 10.1 | 55 MB |
| Auto Presence every 15 s | 0.21 % | 10.2 | 55 MB |
| Watcher every 10 s | 0.31 % | 10.3 | 55 MB |
| Monitor window open | 0.31 % | 10.1 | 56 MB |

The idle numbers don't include scan cost, because the fake `WindowsUtils` returns no processes. To combine the two: with 20 clients and the Watcher at 10 s, the scan alone uses about 13 % of a core (1.34 s every 10 s), and the Presence refresh adds its own scans on top.

## Findings

### 1. The status scan grows with accounts × clients (High)
- **Where:** `app/system/win_utils.py:1045-1058` (Layer 3 of `find_roblox_pids_for_account`) and `_log_matches_account` at `:948`.
- **The cost:**
  - The scan is called once per account in every Presence refresh and Watcher cycle.
  - For each account not matched yet, Layer 3 runs a user-ID regex over the 256 KB snippet of **every** remaining client's log. With M accounts and N clients, that is about M × N regex passes over 256 KB per cycle; with 30 × 20, about 150 MB of text is scanned.
  - `scan_cache` already makes sure each file is read only once per cycle, but the matching itself is repeated for every account.
- **The measured effect:**
  - 72 ms → 314 ms → 1 341 ms per cycle for 5 → 10 → 20 clients.
  - The Watcher repeats this every 10–30 s, and the Presence refresh every 15 s or more.
  - With many clients, the launcher steadily takes CPU from the Roblox clients it manages, and the UI feels slower while each scan runs.
- **Fix:**
  - In each cycle, extract the IDs from each log **once**: one `finditer` collects the set of `rbxuid` / `userid` values and checks for tracker IDs. Cache that per path in `scan_cache`, so that matching an account becomes a set lookup.
  - Optionally, keep the extracted IDs from a log's head between cycles, keyed by (path, file size, mtime), so unchanged logs aren't parsed again.
  - Must keep: the existing rules (never match by bare username; head + tail read for large logs) and the existing tests for log matching.
- **Expected:** 20 clients from about 1.3 s to under 0.1 s per cycle. This is the check for Phase 1.

### 2. Building account rows is slow (Med)
- **Where:** `app/ui/views/accounts_view.py:475-489` (any change in account count rebuilds all rows) and `:505-690` (building a row).
- **The cost:**
  - Each row creates 6–8 widgets, 4 tooltips and about 21 `bind` calls (3 events × 5–7 widgets), plus a `<Configure>` handler. That is about 100 Tk calls per row.
  - It is followed by a layout pass over all rows, which takes about as long as creating them.
  - The total is about 11 ms per row, all on the UI thread.
- **The measured effect:**
  - Startup grows by about 11 ms per account (3.1 s with 200 accounts).
  - Adding or removing **one** account rebuilds every row: the UI freezes for 0.55 s with 50 accounts and 2.3 s with 200.
  - Switching to Ultra-Mini rebuilds every row too.
- **Fix:**
  - When accounts are added or removed, create or destroy only those rows. Rows should look up their account index when clicked instead of capturing `i=idx` in lambdas, so remaining rows don't need rebinding.
  - Bind the three mouse events once through a shared bindtag instead of on every widget.
  - Create tooltips on first hover.

### 3. The in-place refresh does work even when nothing changed (Med)
- **Where:** `accounts_view.py:419` `_apply_row_data`. It is reached from 15 `_refresh_table()` call sites, including every Presence refresh, every launch step and Close Selected.
- **The cost:** every row's widgets are reconfigured (`bg`, `text`, `fg`) on every refresh, even when the values are the same. Each configure triggers a new layout pass.
- **The measured effect:** 7 ms (10 accounts), 34 ms (50), 140 ms (200) on the UI thread for each refresh. During a batch launch the refresh runs once per account.
- **Fix:** remember the values last applied to each row and skip `configure` calls when nothing changed.

### 4. Every save with a master password runs PBKDF2 again (Med, only for users with a master password)
- **Where:** `app/core/crypto.py:11`: `pbkdf2_hmac(..., 200_000)` runs on every `encrypt_data` call, with a new salt each time. It is called from `storage.save` ← `_save_accounts` / `_on_setting_changed` on the Tk thread.
- **The cost:** 110 ms per save, whatever the number of accounts. Saves happen on every checkbox toggle, every settings field when you press Enter **and** again when it loses focus (`settings_view.py:96-97`, `:168-169`), and after every account change.
- **For comparison:** a DPAPI save (the default, no master password) takes only 1–3 ms.
- **Fix:**
  - Derive the key once when the file is unlocked (or the password is set). Then reuse the salt and key for the session, with a **new nonce** on every save, which keeps the encryption safe. Saving drops to about 2 ms.
  - Changing the password derives a new key and salt.
  - The file format doesn't change.
  - Also skip a save when the settings haven't changed since the last save, which handles Enter followed by focus-out.

### 5. Ten wakeups a second when nothing is running (Low)
- **Where:**
  - `app/ui/controllers/macros.py:1272/1334`: `_poll_macro_events` runs every 100 ms, always.
  - `:1338`: `_tick_macro_scheduler` runs every 1 s, always.
- **The cost:** 10 Python callbacks per second in every state, minimized included, even with no macro, recording or schedule. CPU is tiny (about 0.2 %), but it keeps the process waking up, which matters on laptops on battery.
- **Fix:**
  - Run the 100 ms poll only while a macro is running or a recording is in progress; starting a macro or recording turns it on.
  - Run the scheduler tick only when at least one enabled macro has a schedule, or when the Macros tab is showing "next run".

### 6. Fixed startup cost (Low)
- **Where:** `main_window.py:87` `__init__`, measured with 10 accounts. Of the 0.69 s:
  - `_build_ui` takes 0.29 s: 61 `make_btn` calls take 0.23 s, Settings view 0.12 s, Macros view 0.07 s;
  - `_sync_normal_minsize` takes 0.30 s at `:596`: one `update_idletasks` that lays out every tab.
- **Fix (optional):** build the Settings, Macros and Servers views the first time their tab is opened, and lazily import `cdp_login` and `macro_engine`. Expected saving is about 0.2–0.3 s. That's noticeable but small next to findings 1–2, so this phase can be skipped.

## Progress

### Phase 1 — done (2026-12-09): status scan (#1)
- **What changed:** in `WindowsUtils.find_roblox_pids_for_account`, Layer 3 now calls `_log_snippet_matches`. It indexes each log snippet **once per scan cycle**, cached in `scan_cache["log_index"]`, and then matches accounts with set lookups:
  - **User IDs:** `_extract_log_user_ids` finds the words "rbxuid" / "userid" (case-insensitive) and tries the original pattern only where they start. So the IDs it collects are exactly those `_log_matches_account` would match.
  - **Tracker IDs:** an all-digit tracker ID can only occur inside a run of digits, so it is checked against the log's long digit runs (8+ digits). Other tracker IDs keep the plain substring check.
  - **Fallback:** user IDs that aren't plain digits go through the original `_log_matches_account`, which stays as it was.
- **The matching rules are the same:** never by bare username, `` boundaries, `"userid": …`, case-insensitive, head + tail read. A randomized test compares the new path with `_log_matches_account` across more than 10,000 combinations of text, tracker ID and user ID, including edge cases: neighbouring letters or digits, leading zeros, Unicode digits, `ſ`, newlines.
- **Before → after** (`bench.py scan`, synthetic 2 MB logs, CPU per cycle):

| Roblox clients | Accounts | Before | After |
|---|---|---|---|
| 5 | 15 | 72 ms | 13 ms |
| 10 | 20 | 314 ms | 29 ms |
| 20 | 30 | 1 341 ms | 60 ms |

  - The cost now grows **linearly** with the number of clients (about 3 ms per log) instead of accounts × clients.
  - While a 20-client scan runs, the main thread's median wake gap dropped from 13.8 ms to 6.2 ms (the requested sleep was 5 ms), and the longest gap from 29 ms to 9 ms.
  - With 20 clients and the Watcher every 10 s, the scan now takes about 0.6 % of a core instead of about 13 %.
- **Tests:** 5 new tests in `tests/test_scan_performance.py`. All 281 tests pass.
  - each running account still gets its own process (identity line at the head or the tail of a log);
  - tracker ID matching, including a substring of several IDs;
  - each log is parsed at most once per cycle;
  - 20 clients scan in under 0.35 s (it was 1.37 s before the change);
  - the randomized comparison against the old matcher.

### Phase 2 — done (2026-12-09): account table (#2, #3)
- **Where the time actually goes:** profiling the rebuild showed that bindings and tooltips are negligible (about 16 ms for 50 rows), so the audit's proposed shared bindtag and lazy tooltips were **not** done. The time is spent inside Tk:
  - destroying the old rows: 182 ms for 50 rows;
  - laying out the new ones: 326 ms;
  - creating them: about 40 ms.

  On Windows every Tk widget is a native window, so the cost follows how many widgets are created, shown or destroyed.
- **Add/remove without rebuilding (#2):** `AccountsView.refresh` treats rows as positional (row i shows `accounts[i]`).
  - When the account count changes, it reuses the existing rows and only creates or destroys rows at the end.
  - Each row now owns the separator above it (`ref["sep"]`), so a row can be removed together with its separator.
  - A full rebuild happens only on the first build, on a Minimal ↔ Ultra-Mini switch, or when the list goes from empty to non-empty.
  - Click bindings are positional too, so they stay correct for reused rows.
- **Skip unchanged updates (#3):** every option write to a row widget goes through `AccountsView._cfg`, which records the last values set on each widget (`ref["applied"]`) and skips `configure` when nothing changed. That includes the highlight changes in `_update_row_highlights`, so the record stays accurate.
- **Before → after** (shown window, synthetic accounts, median):

| Accounts | Unchanged refresh | One status change | Remove one account | Add one account |
|---|---|---|---|---|
| 10 | 7 → 0.3 ms | 7 → 0.7 ms | 109 → 8 ms | 109 → 10 ms |
| 50 | 34 → 1.4 ms | 34 → 1.5 ms | 549 → 10 ms | 549 → 11 ms |
| 200 | 140 → 4.3 ms | 140 → 4.6 ms | 2 258 → 22 ms | 2 258 → 16 ms |

  "Before" for add/remove is the full rebuild that every count change used to trigger.
- **Startup cost:** handled in Phase 4 (rows built in batches).
- **Tests:** 8 new tests in `tests/test_accounts_table.py`. All 289 tests pass.
  - adding keeps the existing row widgets;
  - removing reuses rows and every row shows the right account;
  - separators and the empty-list message are correct;
  - an unchanged refresh makes zero `configure` calls;
  - a status change touches only that row;
  - highlights stay correct with the record;
  - hide usernames still updates every row;
  - switching to mini mode still rebuilds with the right columns.

### Phase 3 — done (2026-12-09): master-password saves and idle wakeups (#4, #5)
- **Reuse the derived key (#4):**
  - `AccountStorage` remembers the master password, salt and derived key from the last successful unlock or save. PBKDF2 now runs once per password per session instead of on every save.
  - Every save still uses a **new random nonce**, so a keystream is never reused.
  - A new password derives a new key with a new salt.
  - A wrong password never replaces the remembered key.
  - The file format is unchanged: `decrypt_data(blob, password)` still reads files written by the new code, and the other way round.
  - The password was already kept in memory (`master_password`), so the remembered key exposes nothing new.
- **Faster encryption:** `crypto.py` XORs the keystream as one big integer instead of byte by byte. The output bytes are identical.
- **Duplicate saves (Enter followed by FocusOut) were not removed:** a save now costs 1–2 ms, so skipping the second one is not worth the extra code.
- **Save time with a master password:** 110 → 1.0 ms (10 accounts), 109 → 1.4 ms (50), 112 → 2.1 ms (200).
  - The first unlock at startup still takes about 110 ms once. That is PBKDF2 itself.
  - The bench's `load_master_password_ms` now reads about 1 ms only because it reuses the same storage object.
- **Idle wakeups (#5):**
  - The macro event poll runs every 100 ms only while a macro runs, a recording is on, or events just arrived. Otherwise it runs every 1 s.
  - Every macro start goes through `_start_macro`, which brings the poll back to 100 ms right away. Recording start does the same.
  - The macro scheduler ticks every 1 s only while an enabled schedule exists. Otherwise it ticks every 5 s, so a newly enabled schedule is picked up within 5 s.
- **Idle cost** (30 s, 20 accounts):

| Mode | Python callbacks/s | CPU (one core) |
|---|---|---|
| Normal window | 10.1 → 1.2 | 0.21 % → ~0 % |
| Minimized | 10.1 → 1.2 | 0.21 % → ~0 % |
| Macros tab open | 10.1 → 1.2 | 0.42 % → ~0 % |

- **Tests:** 16 new tests in `tests/test_idle_and_save_cost.py`. All 305 tests pass.
  - the key is derived once across saves and across unlock-then-save;
  - each save gets a new nonce;
  - changing the password changes the salt;
  - a wrong password leaves the remembered key alone;
  - switching back to Windows protection still works;
  - a save takes under 30 ms;
  - the poll delays for idle, running, recording and just-had-events;
  - starting a macro switches to the fast poll, but does not re-arm it when it is already fast;
  - every start goes through the helper;
  - the scheduler delays with and without a schedule.

### Phase 4 — done (2026-12-10): startup with many accounts (rest of #2; #6 measured)
- **Where startup time went:** at 200 accounts, creating the row widgets took 0.23 s, but their first layout took 2.9 s (`_sync_normal_minsize` → `update_idletasks`). That is about 13 ms per row, because Tk creates and maps about 10 native windows per row. Only about 11 rows fit on screen.
- **Rows in batches:** `AccountsView.refresh` builds the first `ROWS_FIRST_PASS` = 20 rows right away, which fills even a tall window.
  - The rest are built `ROWS_PER_PASS` = 2 at a time in `after(1)` passes (`_build_more_rows`), so input and painting run between passes.
  - Small growth, such as adding one account, still appears immediately.
  - Each pass goes through `refresh`, so accounts removed, a mini-mode switch or a selection made while rows are still being filled are handled the same way as always.
  - A pending pass is cancelled when the view is destroyed.
  - Batch size was chosen by measurement at 200 accounts:

| Rows per pass | Longest UI stall | Time to fill the rest |
|---|---|---|
| 1 | 28 ms | 2.8 s |
| 2 (chosen) | 58–64 ms | 2.3 s |
| 4 | 104 ms | 2.2 s |

- **Before → after**, constructor time (window built and laid out, ready to show):

| Accounts | Before | After | Rest of the rows filled in the background |
|---|---|---|---|
| 10 | 0.69 s | 0.69 s | — |
| 50 | 1.06 s | 0.80 s | 0.3 s (UI stalls ≤ 42 ms) |
| 200 | 2.84 s | 0.82 s | 2.3 s (UI stalls ≤ 64 ms) |

  Under a real `mainloop`, the window is ready and taking input about 1.1 s after the import, whatever the account count (it was 3.1 s at 200).
- **#6 (fixed ~1 s) not changed:**
  - It is split roughly into: imports 0.15 s, creating Tk 0.06 s, building all tabs about 0.3 s, and the first layout of the window about 0.3 s.
  - Building the hidden tabs (Settings, Macros, Watcher, Servers) only when first opened could save about 0.2 s. It was not done: the controllers read and update those tabs' widgets at startup (macro hotkey labels, settings variables, watcher state), so it would be a wide, risky change for a small gain.
  - Right after the code is edited, Python recompiles about 80 modules once (about 0.2 s). Later starts use the `.pyc` cache.
- **Tests:** 8 new tests (`LargeListStartupTests` in `tests/test_accounts_table.py`, 60 accounts). All 313 tests pass.
  - startup builds only the first 20 rows;
  - the rest arrive in the background with the right accounts, separators and indices;
  - each pass adds 2 rows;
  - a new account appears at once once the list is complete;
  - the selection shows on rows built later;
  - accounts removed and a mini-mode switch during the build;
  - closing cancels a pending pass.

## Checked and fine (keep)
- **Settings saves:** they don't run on every keystroke, only on focus-out or Enter (see finding 4 for the double save).
- **DPAPI:** saving takes 1–3 ms even with 200 accounts.
- **The real process snapshot:** 4.4 ms for 285 processes, a single Toolhelp snapshot per cycle, cached through `scan_cache`.
- **Log reads:** each file is read once per cycle (`scan_cache`) and capped at 256 KB, head + tail.
- **Worker threads:** Presence and Watcher scans run in workers and apply results through `after(0)`. The UI thread is never blocked for more than about 30 ms by a scan.
- **Monitor window:**
  - it polls every 2 s and stops completely while minimized (`monitor_window.py:257`);
  - the PowerShell temperature query runs at most every 60 s (`TEMP_POLL_SEC`), never during a launch, and not at all once no sensor is found.
- **RAM:** 54 MB (10 accounts) to 73 MB (200), with no growth over a 30 s idle period.
- **Table status updates:** they already update rows in place and only rebuild when the count changes (finding 2 is about that rebuild).

## Proposed order
1. **Phase 1 — status scan (finding 1).** The biggest gain, and it scales with the number of clients. Add a benchmark test as the check: 20 synthetic clients must take under 0.15 s per cycle.
2. **Phase 2 — account table (findings 2, 3).** Add or remove a row without rebuilding the rest, and skip unchanged configures.
3. **Phase 3 — master-password save and idle wakeups (findings 4, 5).**
4. **Phase 4 — startup (finding 6).** Optional, only if you want it after Phases 1–3.
