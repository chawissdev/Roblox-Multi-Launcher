# Code quality audit — Roblox-Multi-Launcher

Date: 2026-12-11. Phase 0 of the code-quality plan: measurements only, no code changes.

The goal of this round is code that is easier to read and change, **with no change in behaviour**. Every later phase must keep all existing tests passing without editing them; new tests may be added.

## Summary

| # | Finding | Severity | Proposed phase |
|---|---|---|---|
| Q1 | ✅ 38 functions are longer than 80 lines (76 are longer than 50). The longest are UI builders of 164–380 lines | Med | 4 |
| Q2 | ✅ The core logic functions are long and mix several jobs: the macro step runner (335 lines, a 13-way `if` chain), the Watcher cycle (216), browser login (196), launching one account (141), the status refresh (132) | Med | 3 |
| Q3 | ✅ Repeated code: the F4–F10 hotkey table is written twice, `resolve_point` three times, plus five smaller repeats | Low | 2 |
| Q4 | ✅ 62 `except Exception: pass` blocks swallow errors without a trace. Most are best-effort cleanup, but some can hide real bugs | Low-Med | 5 |
| Q5 | ✅ No lint or quality check exists in the project, so the numbers can silently get worse | Low | 1 |
| Q6 | Two files are very large: `ui/controllers/macros.py` (1471 lines) and `services/macro_engine.py` (1394) | Low | Documented only |

Overall the code is in reasonable shape:
- no bare `except`;
- no mutable default arguments;
- no TODO/FIXME left behind;
- little copy-paste (19 repeated 6-line windows across 18 600 lines);
- type hints on 90 % of `core` and 88 % of `services` functions.

The main cost is **length**: a few very long functions hold most of the logic, which makes them hard to read and risky to change.

## How it was measured

- **Script:** `quality_scan.py` and inline AST checks in the session scratchpad (`C:\Users\HP\AppData\Local\Temp\claude\s\803499356794\scratchpad\`). They use only the standard library, read files without changing them, and scan `app/` only. No lint tool (ruff, pyflakes, mypy, radon, coverage) is installed, and none was installed for this audit.
- **Function length:** from the `def` line to the function's last line, including nested functions, docstrings and comments.
- **"Type hints":** a function counts as hinted if it has a return annotation, or if all its arguments other than `self`/`cls` are annotated.
- **Repeated code:** windows of 6 normalised non-trivial lines that appear more than once.
- **False positives removed:**
  - the 10 "unused imports" were all `from __future__ import annotations`;
  - `report_callback_exception` is a Tk override, not dead code;
  - the 16 `print()` calls are in the developer tool `app/tools/probe_input.py`.

## Raw numbers

| Measure | Value |
|---|---|
| Python files in `app/` | 55 |
| Lines in `app/` | 18 598 |
| Functions and methods | 775 |
| Longer than 50 lines | 76 |
| Longer than 80 lines | 38 |
| `except Exception: pass` (body is only `pass`) | 62 |
| All `except Exception` handlers | 138 |
| Bare `except:` | 0 |
| Repeated 6-line windows | 19 |
| Tests | 379 in 33 files, all passing |

**Type hints by package**

| Package | Functions | Hinted |
|---|---|---|
| `app/core` | 143 | 90 % |
| `app/services` | 50 | 88 % |
| `app/system` | 183 | 80 % |
| `app/ui` | 391 | 33 % |
| total | 775 | 59 % |

**Largest files:** `ui/controllers/macros.py` 1471 lines, `services/macro_engine.py` 1394, `system/win_utils.py` 1328, `system/bg_input.py` 1198, `ui/main_window.py` 903, `core/macro_model.py` 802.

**All functions longer than 80 lines**

| Lines | Function | Kind |
|---|---|---|
| 380 | `app/ui/views/macros_view.py:52` `_build_ui` | UI builder |
| 335 | `app/services/macro_engine.py:1060` `_run_steps_once` | logic |
| 329 | `app/ui/dialogs/macro_step_dialog.py:128` `ask_macro_step` | UI builder |
| 309 | `app/ui/main_window.py:263` `_build_ui` | UI builder |
| 242 | `app/ui/views/accounts_view.py:506` `refresh` | UI logic |
| 216 | `app/ui/controllers/watcher.py:87` `_run_watcher_cycle` (its nested `worker` is 192) | logic |
| 212 | `app/ui/views/watcher_view.py:20` `_build_ui` | UI builder |
| 196 | `app/core/cdp_login.py:291` `login_and_get_cookie` | logic |
| 188 | `app/ui/views/servers_view.py:42` `_build_ui` | UI builder |
| 173 | `app/ui/views/settings_view.py:35` `_build_ui` | UI builder |
| 167 | `app/ui/dialogs/account_dialog.py:16` `__init__` | UI builder |
| 164 | `app/ui/views/accounts_view.py:35` `_build_ui` | UI builder |
| 147 | `app/system/win_utils.py:165` `_init_winapi` | Win32 declarations |
| 143 | `app/ui/main_window.py:87` `__init__` | setup |
| 141 | `app/services/launcher_service.py:98` `launch_single_account` | logic |
| 139 | `app/ui/dialogs/monitor_window.py:253` `_poll_once` (its nested `worker` is 112) | logic |
| 132 | `app/ui/controllers/presence.py:51` `_refresh_statuses` (its nested `worker` is 99) | logic |
| 117 | `app/core/macro_model.py:302` `find_hotkey_step_collisions` | logic |
| 114 | `app/services/macro_engine.py:823` `_run_foreground_group` | logic |
| 113 | `app/ui/dialogs/macro_step_dialog.py:459` `ask_hotkey` | UI builder |
| 111 | `app/ui/theme.py:30` `setup_minimal_styles` | style table |
| 111 | `app/system/input_recorder.py:668` `pick_point_once` | logic |
| 107 | `app/system/win_utils.py:436` `enable_multi_roblox` | logic |
| 106 | `app/tools/probe_input.py:66` `main` | dev tool |
| 103 | `app/ui/controllers/launch.py:159` `_run_launch_thread` | logic |
| 94 | `app/core/fflags.py:313` `apply_global_settings` | logic |
| 93 | `app/ui/dialogs/monitor_window.py:75` `_build_ui` | UI builder |
| 90 | `app/ui/controllers/macros.py:1139` `_toggle_macro_record` | logic |
| 88 | `app/services/macro_engine.py:971` `_execute_for_hwnd` | logic |
| 86 | `app/services/macro_engine.py:525` `start_macro` | logic |
| 85 | `app/ui/dialogs/macro_step_dialog.py:285` `_rebuild_fields` | UI builder |
| 83 | `app/system/input_recorder.py:687` `_loop` | logic |
| 82 | `app/system/bg_input.py:731` `ensure_focus` | logic |
| 81 | `app/ui/controllers/accounts.py:281` `_add_account` | logic |
| 81 | `app/services/macro_engine.py:734` `_sleep_for_step` | logic |

(Nested `worker` functions are counted inside their parent above, so they are not listed again.)

**`except Exception: pass` by file:** `core/cdp_login.py` 12, `system/bg_input.py` 9, `ui/main_window.py` 7, `system/win_utils.py` 6, `services/macro_engine.py` 4, `ui/controllers/macros.py` 4, `ui/dialogs/monitor_window.py` 4, `core/error_log.py` 3, `ui/controllers/tools.py` 3, `system/hotkeys.py` 2, `ui/theme.py` 2, and 1 each in `app/__init__.py`, `system/input_recorder.py`, `system/monitor.py`, `system/single_instance.py`, `ui/controllers/presence.py`, `ui/controllers/watcher.py`.

## Findings

### Q1. Very long functions, mostly UI builders (Med)
Eleven of the 38 are UI builders (`_build_ui`, dialog constructors and field builders), and two more are UI-side (`accounts_view.refresh`, the `setup_minimal_styles` style table). Each builds a whole tab or dialog top to bottom in one function, so finding the code for one box on screen means scrolling through 85–380 lines. These are low-risk to split: each visible section (a card or a row of controls) becomes its own `_build_<section>()` method, and the widgets and their order stay the same.

**Fix (Phase 4):**
- Split by visible section.
- Split `ask_macro_step` per step type.
- Split `accounts_view.refresh` into "work out which rows changed", "build a row" and "update a row".
- **Checked by:** the existing UI tests, plus before/after screenshots of every tab and main dialog with the same synthetic data, which must match pixel for pixel.

### Q2. Long logic functions (Med)
These hold the app's behaviour, so they are the most valuable and the riskiest to split:
- **`macro_engine._run_steps_once` (335 lines):** one loop with a 13-way `if t == ...` chain (`loop_start`, `wait`, `key_down`, `key_tap`, `type_text`, `mouse_click`, …). Its state is shared through `nonlocal` variables and two inner functions (`expected_ts`, loop counters, `slept_any`).
- **`watcher._run_watcher_cycle` (216 lines; nested `worker` 192):** gathers state, decides which accounts need a relaunch, and launches them, all in one closure.
- **The others:**
  - `cdp_login.login_and_get_cookie` (196);
  - `launcher_service.launch_single_account` (141);
  - `presence._refresh_statuses` (132);
  - `macro_engine._run_foreground_group` (114).

**Fix (Phase 3):**
- **Step runner:** a dispatch table `{"key_down": self._step_key_down, ...}` with a small `_RunContext` object instead of `nonlocal`.
- **Watcher:** split into "collect", "decide" and "act".
- **Login and launch:** named stages.
- **Tests:** characterization tests written first (Phase 1) record the exact sequence of backend calls and the timing per step type, so any change in behaviour fails a test.
- Tests already call these through their public entry points: `launch_single_account`, `_run_watcher_cycle`, `login_and_get_cookie` and the engine's start/stop. Splitting the insides doesn't break any patch target.

### Q3. Repeated code (Low)
- **Hotkey table:** the launcher hotkey table (F4 Trim, F6 Tiny, F7 Grid, F8 Show/Hide, F9 Min, F10 Restore) appears in both `ui/main_window.py:185` and `ui/controllers/macros.py:887`. If someone changes one, the other silently keeps the old binding until the hotkeys reload.
- **`resolve_point`:** the same method in three classes, `system/bg_input.py:398`, `:665` and `:1114`.
- **Smaller repeats:**
  - reading the Watcher options in `ui/controllers/watcher.py:31` and `:57`;
  - the "select a server first" guard in `ui/controllers/servers.py:117` and `:136`;
  - polling DevTools `/json/list` in `core/cdp_login.py:397` and `:411`;
  - the `_POINT` structure in `system/input_recorder.py:98` and `system/win_utils.py:46`;
  - `PROCESS_QUERY_LIMITED_INFORMATION` in `system/monitor.py:54` and `system/win_utils.py:113`.

**Fix (Phase 2):** one helper or one definition each.

### Q4. Errors swallowed without a trace (Low-Med)
Most of the 62 are fine as they are: closing handles, restoring focus, best-effort cleanup during shutdown, Win32 calls that may not exist on older Windows. A few can hide real bugs. Examples:
- `core/cdp_login.py:379` drops any error while reading browser contexts from DevTools;
- `core/cdp_login.py:307` drops errors raised by the `on_status` callback.

When those go wrong, `error.log` has nothing to show.

**Fix (Phase 5):**
- **Cleanup blocks:** become `contextlib.suppress(Exception)` or keep `pass` with a one-line reason.
- **Blocks that can hide bugs:** get `logger.debug(..., exc_info=True)`. Behaviour stays the same; only a trace is added.
- **No logging in tight polling loops.**

### Q5. No guard against getting worse (Low)
Nothing in the project checks function length, silent excepts or bare excepts, so the clean-ups above could slowly come undone.

**Fix (Phase 1):**
- `tests/test_code_quality.py`, a stdlib-only "ratchet" test:
  - a function longer than 80 lines must be on an allow-list, and may not grow;
  - the number of `except Exception: pass` blocks may not go up;
  - bare `except:` is not allowed.
- Each later phase lowers the allow-list.

### Q6. Very large files (Low, documented only)
`ui/controllers/macros.py` (1471 lines) and `services/macro_engine.py` (1394) are large, but each holds one subject. Splitting them would change module paths that many tests patch (`app.ui.controllers.macros…`, `app.services.macro_engine…`), so it is not part of this round. Revisit after Phase 3–4, which will already make them easier to read.

## Progress

### Phase 1 — done (2026-12-11): safety net (Q5)
No app code changed. Five new test files (12 tests), plus golden files in `tests/golden/`:
- **`tests/test_code_quality.py` (ratchet, stdlib `ast` only):**
  - a function over 80 lines must be in `ALLOWED_LONG_FUNCTIONS` and may not grow. Entries are keyed by `file::Class.method[.nested]`, so moving lines doesn't break them;
  - an entry that is now shorter or gone fails until the list is lowered (`test_allow_list_has_no_stale_entries`), so improvements lock in;
  - `except Exception: pass` must stay at exactly `SILENT_EXCEPT_COUNT` (62): more fails, fewer asks you to lower it;
  - no bare `except:`.
- **`tests/test_macro_runner_golden.py` → `golden/macro_runner.json`:**
  - 16 scenarios × 2 delivery modes (foreground, background), covering all 13 step types, nested loops, macro loops with delay and jitter, speed 0.5×/2×, pixel and relative coordinates, and two windows.
  - It runs `MacroEngine` on `FakeInput` with a fake clock and a seeded RNG, and records every input event, every wait the engine asks for, window sessions and engine events.
  - 30 runs gave identical results. With two background windows, each window has its own thread, so only the per-window order is compared.
  - **Recorded behaviour worth knowing:** in foreground mode, a wait while a key is held is split into 0.08 s pieces (`[0.08, 0.08, 0.08, 0.01]` for 250 ms). The refactor must keep this.
- **`tests/test_launch_golden.py` → `golden/launch_single_account.json`:** 13 paths of `launch_single_account`:
  - no map set, a new PID, a tracker-ID match preferred, other accounts' PIDs excluded, timeout, stop flag, warm-start handoff;
  - auto-close of a duplicate;
  - shuffle (picked, skipped because a job ID is set, lookup error logged), following a user, the smallest server with capacity tracking.
  - It uses a fake `win_utils`, a mocked `RobloxAPI` (no launch, no network) and fake time. Results, account fields, the log and every outside call are compared.
- **`tests/test_step_dialog_golden.py` → `golden/step_dialog.json`:** `ask_macro_step` for each of the 13 types, both editing and adding (picking the type in the combobox), with and without the point picker, plus invalid input. It records the visible widgets in order and the step returned by "Save Step".
- **`tests/test_ui_tree_golden.py` → `golden/ui_tree.json`:**
  - **What it records:** the whole widget tree of the main window, all five tabs with 3 synthetic accounts (305 widgets), and of `AccountDialog` in add and edit mode: class, static options (text, colours, fonts, sizes, relief…), pack/grid/place options and pack order.
  - **Stable across runs:** per-process names (images, `PY_VAR…`, numbered fonts) are replaced by what they mean, so the result doesn't depend on test order.
  - **Phase 4:** this is the main check that splitting the UI builders keeps the UI the same.
- **Screenshots (visual aid only, not in the repo):**
  - **Where:** a capture of the five tabs is in the session scratchpad (`scratchpad\ui_baseline\`, script `shoot.py`). It uses `PrintWindow` on an off-screen window, so other windows on screen can't appear in it.
  - **Why `PrintWindow`:** a first try grabbed a region of the screen and caught another app's window. Those images were deleted at once.
  - **Limits:** with `PrintWindow`, Tk leaves frame backgrounds white, so the images aren't what you see on screen. Two captures are identical pixel for pixel, so before/after comparisons still work, but only in this session.
- **Found in passing (not changed, behaviour kept):**
  - The step dialog shows Python's raw message for a bad number: `invalid literal for int() with base 10: 'abc'`.
  - `test_ui_ux_regressions.TabShortcutAndTooltipTests.test_ctrl_digit_switches_tabs_by_keycode` fails while the **Thai keyboard layout** is active. Tk derives the keycode of a generated Ctrl+2 from the layout: 98 instead of 50. It passes on the English layout. The test's own comment already notes this limit; it is an environment issue, not a code change.
- **Result:** 391 tests. All pass on the English layout; with the Thai layout active, only the test above fails.

### Phase 2 — done (2026-12-11): repeated code (Q3)
Behaviour is unchanged. Each repeat now has one definition:

| Repeat | Now |
|---|---|
| Launcher hotkey table (F4, F6–F10), written twice, plus the key-name set a third time | `LAUNCHER_HOTKEYS` in `ui/controllers/macros.py` holds id, key code, key name and label. `LAUNCHER_HOTKEY_NAMES` is derived from it. `MacrosMixin._launcher_hotkey_bindings()` builds the callbacks for both `main_window.py` (start-up) and `_build_all_hotkey_bindings` (reload) |
| `resolve_point` in three input backends | `_ClientPointMixin` in `system/bg_input.py`; `BackgroundInput`, `ForegroundInput` and `FakeInput` inherit it, and each still supplies its own `get_client_size` |
| Watcher options text (`watcher.py`) | `WatcherMixin._watcher_options_summary()` returns (interval, mode, server note) |
| "Select a server / accounts first" guard (`servers.py`) | `ServersMixin._server_and_accounts_or_warn()`; same messages, same order |
| DevTools `/json/list` reconnect (`cdp_login.py`, two places) | `BrowserLoginHelper._switch_to_page_ws(ws, port)`. It keeps the original order: close the old socket only once a page target exists, then connect. Errors still reach the callers' existing handlers |
| `_POINT` / `_RECT` structures (`input_recorder.py` and `win_utils.py`) | `input_recorder.py` imports them from `win_utils.py`, as `bg_input.py` already did |
| Modifier-key table, **found by the re-scan:** `_MOD_VK_MAP` in `input_recorder.py` was an exact copy of `_VK_TO_MOD_BIT` in `core/macro_model.py` (11 entries) | `input_recorder.py` refers to the `macro_model.py` table; its four `MOD_*` imports, used only by the copy, were removed |

**Kept on purpose:**
- `PROCESS_QUERY_LIMITED_INFORMATION` stays defined in both `system/monitor.py` and `system/win_utils.py`. It is a fixed Win32 constant (`0x1000`), not logic that can drift. Sharing it would make the standalone, stdlib-only `monitor.py` import `win_utils.py` for one number.

**Tests:**
- New `tests/test_shared_helpers.py`, 10 tests. With stubs only, it pins:
  - each launcher hotkey's ID, key and action, and that the action goes through `after(0, …)` first;
  - the labels;
  - the guard's messages and return value;
  - the reconnect's close/connect order, including no target and an error;
  - the Watcher summary.
- The four Phase 1 goldens pass unchanged; they were not regenerated.
- The ratchet asked for two entries to be lowered, and they were:
  - `BrowserLoginHelper.login_and_get_cookie` 196 → 192;
  - `RobloxLauncherApp.__init__` 143 → 136.
- **Result:** 401 tests, all pass (English keyboard layout).

**Repeats the re-scan still shows, left for later phases.** They sit inside long functions, so they go away when those functions are split:
- `ui/dialogs/monitor_window.py:291` / `:324`: per-account CPU/RAM summing. Q2 refresh loop, Phase 3.
- `services/macro_engine.py:706` / `:738` and `:905` / `:1051`: inside `_run_steps_once`. Phase 3.
- `ui/dialogs/input_dialog.py:13` / `:66`: shared dialog set-up between `ask_string` and `ask_choice`. Small; Phase 4 together with the UI builders.
- The `type_text` heads in `bg_input.py` (background and foreground) look alike but send input differently, so they stay apart.

### Phase 3 — done (2026-12-11): long logic functions (Q2)
Behaviour is unchanged. Each function is now a short outline that calls named steps; the longest piece is 64 lines.

| Function (lines before) | Now |
|---|---|
| `MacroEngine._run_steps_once` (335, a 13-way `if` chain) | 31 lines. **`_StepRun`** holds the per-pass state the nested closures used to share: schedule time, "slept" flags, loop counters, and pause-aware `dispatch`/`sleep`/`hold`. `_step_handlers()` maps each step type to one method: `_step_wait`, `_step_key_tap`, `_step_mouse`, and so on. Foreground typing and clicking have their own helpers |
| `WatcherMixin._run_watcher_cycle` (216, with a 192-line nested `worker`) | It reads the settings on the Tk thread into **`_WatcherCycle`**, then the worker calls `_watcher_candidates` → `_watcher_presences` → `_watcher_scan` (with `_watcher_health_reason` per account) → `_watcher_relaunch` (with `_watcher_recheck_before_relaunch` and `_watcher_relaunch_one` per account) |
| `BrowserLoginHelper.login_and_get_cookie` (192) | 15 lines. **`_LoginSession`** holds the process, socket and verify retries, with `open_browser`, `connect`, `wait_for_login`, `_read_cookies`, `_try_cookies`, `_close_browser_window` and `cleanup` (the old `finally`) |
| `launch_single_account` (141) | 64 lines. `_close_duplicate_instance`, `_pick_smallest_server`, `_pick_shuffle_server` and `_wait_for_new_pids`. The server pickers take the current job ID and return `(job_id, note)`, with their own error handling, so a failure part-way keeps what was already set, as before |
| `PresenceMixin._refresh_statuses` (132, with a nested `worker` and `finish`) | `_watcher_presence_is_fresh`, `_presence_refresh_worker`, `_scan_local_clients`, `_fetch_presence_for_scan` and `_apply_presence_refresh` (the old `finish`). They share the results through **`_PresenceScan`** |

**How "behaviour unchanged" was checked.**
- **Differential test per function.** The old function, taken from the file before the split (for the step runner, from git HEAD, which was identical), ran side by side with the new one.
- **Inputs:** thousands of seeded random cases with fakes that fail in every way the code handles:
  - skipped inputs, focus loss and maintenance pauses;
  - processes gone, logs disconnected, Presence and API errors;
  - foreign DevTools addresses and socket errors;
  - accounts changed or removed while a worker runs.
- **What was compared:** every call made, every log and status line, every wait, the final account fields and the result.
- **Result:** all identical (macro 300, Watcher 3000, login 3000, launch 4000, refresh 3000 cases).
- **Mutation check of the harness.** Each harness was checked against small deliberate changes to the new code. When one slipped through, the inputs were widened until it was caught, for example launch times right at the cooldown edge. The few that are never caught are equivalent: they cannot change behaviour (see the finding below).

**New permanent tests,** all recorded from the **old** code, so they pin the original behaviour for later phases:

| Test | Golden | Covers |
|---|---|---|
| `tests/test_macro_runner_chaos_golden.py` | `golden/macro_runner_chaos.json` (67 KB) | 80 random macros on a backend that skips inputs, loses focus and hits maintenance pauses (pause-and-retry, held-input suspend/resume). The Phase 1 golden never fails an input, so it did not reach these paths |
| `tests/test_watcher_cycle_golden.py` | `golden/watcher_cycle.json` (hash per case) | 2000 Watcher checks |
| `tests/test_browser_login_golden.py` | `golden/browser_login.json` (hash per case) | 1500 sign-in flows; nothing real is started |
| `tests/test_launch_random_golden.py` | `golden/launch_random.json` (hash per case) | 3000 launches (the Phase 1 golden has 13 named ones) |
| `tests/test_presence_refresh_golden.py` | `golden/presence_refresh.json` (hash per case) | 3000 status refreshes |

The four larger ones keep a 16-character hash per case. On a failure they name the changed case, and `python -m tests.<module> --show N` prints what that case does now. Each test also checks that its cases still reach every branch, so a change to the fakes can't quietly stop covering one. Regenerate with `--regenerate`, and only after an intended behaviour change.

**Ratchet:**
- Seven allow-list entries were removed (the five functions and their nested workers): 38 → 31.
- `SILENT_EXCEPT_COUNT` 62 → 61. Browser login's two copies of the page-socket reconnect now share `_LoginSession._switch_to_page_socket`, so one copy of its `except Exception: pass` is gone.

**Finding (not changed):**
- **Dead code in browser login:** the "browser socket" cookie read can never raise to `_read_cookies`' outer handlers, because each call on it has its own `try`.
- **What can never happen as a result:** the reconnect in its generic `except Exception` branch, and the flag change after reconnecting. Mutation runs confirm that changing either changes nothing.
- **Why it was kept:** removing it would change no behaviour, but it is part of the error handling that Phase 5 reviews, so it is left for then.

**Result:** 411 tests, all pass (English keyboard layout). The suite takes about 75 s; the new goldens add about 6 s.

### Phase 4 — done (2026-12-11): long UI builders (Q1)
Behaviour and look are unchanged. Every UI builder over 80 lines is now a short outline that calls one method per visible section or row.

| Function (lines before) | Now |
|---|---|
| `MacrosView._build_ui` (380) | 7 lines. Profiles (selector row, action row), Execution (mode, coords, target accounts, loop, hotkey and schedule, recorder options), Step Editor (toolbar, list). Longest piece: 46 |
| `RobloxLauncherApp._build_ui` (309) | Header (nav tabs, right bar, status pills, header tooltips), status bar, log drawer, content. Longest: 52 |
| `AccountsView.refresh` (242) | 49 lines that decide which rows to keep, update or remove. New rows come from `_build_row`, which calls `_build_name_cell`, `_build_map_cell`, `_build_status_cell` and `_build_action_button`. Longest: 70 |
| `WatcherView._build_ui` (212), `ServersView._build_ui` (188), `SettingsView._build_ui` (173), `AccountsView._build_ui` (164) | One method per card, plus one per row inside the long cards. Longest: 59 |
| `AccountDialog.__init__` (167) | 31 lines. Login card, details form, manual cookie, buttons |
| `ask_macro_step` (329, with an 85-line nested `_rebuild_fields`) | **`_MacroStepDialog`** class. The closure variables became attributes, and each step type has its own fields method (`_key_fields`, `_mouse_fields`, `_wait_fields`, and so on). `ask_macro_step` keeps its signature and runs the class. Longest: 50 (Pick Point) |
| `ask_hotkey` (113) | **`_HotkeyDialog`** class, same pattern |
| `MonitorWindow._build_ui` (93) | Metric cards, controls bar, process table |
| `setup_minimal_styles` (111) | `_style_treeview`, `_style_combobox` and `_style_scrollbar` |

The combo-box wheel guard was written out twice, once in Macros and once in Watcher. It is now `scrolling.guard_combo_wheel(cb, canvas, body)`.

**How "unchanged" was checked.**

- **Goldens.** The tree golden (`test_ui_tree_golden`) checks look and layout, but not what widgets are connected to. Three new golden tests (4 test methods), all recorded from the code before any split, close that gap:

  | Test | Golden | Covers |
  |---|---|---|
  | `tests/test_ui_wiring_golden.py` | `golden/ui_wiring.json` | The main window, the account dialog, the resource monitor, every step-dialog scenario, and the hotkey dialog. Per widget: bindings, `command`-style options, shared variables and their traces, menus, Treeview columns and tags. Also `wm protocol`, and which widgets each window or view keeps as `self.*` attributes. Callbacks are recorded by name. For the hotkey dialog it also records what each key press shows and what the dialog returns |
  | `tests/test_account_rows_golden.py` | `golden/account_rows.json` (hash per step) | 120 seeded steps of account changes, Minimal / Ultra-Mini switches, hidden usernames and selections, including lists long enough to fill in background passes. After each step: rows, wiring, cached row data, tooltip texts |
  | `tests/test_step_dialog_flows_golden.py` | `golden/step_dialog_flows.json` | Key capture (letters, Esc, Enter, modifiers, Add Key, switching type mid-capture, cancel or close while capturing) and every Pick Point outcome |

- **Moved-code check.** Wiring records a lambda only as `<lambda>`, so it can't tell which method a lambda calls. For each split, a script compared the statements of the old function with those of the new methods. Only the glue may differ: the calls to the new methods and their returns.
  - For the two dialog classes, the closure names were mapped to `self.<name>` before comparing.
  - What was left is intended: `result[0]` became `self.result`, and two tuples of step types got names.

- **Unresolved-name check.** A closure variable that stays behind when code moves fails only when that code runs. A script lists global-name loads inside functions that the module can't resolve. It found 0 across `app/`, before and after the phase.

- **Screenshots.** The app was captured with `PrintWindow` on an off-screen window with synthetic data: five tabs, Ultra-Mini, add and edit account, the monitor, three step dialogs and the hotkey dialog. All 13 images are pixel-identical before and after.
  - Off-screen capture paints only part of each window, but it is the same pixels on every run, so it still works as a regression check.

- **Styles.** The ttk configure, map and layout of all four Minimal styles, the combobox list colours and the class bindings are the same before and after.

- **Mutation checks.** The goldens caught a dropped `self.coord_cb`, a binding that replaced instead of added, a swapped row order, wrong Ultra-Mini columns and changed tooltip text. The name check caught a leftover local.

**Test fix along the way.** Run alone, the flows test passed; after other tests it didn't, because generated key presses go to the window with keyboard focus. The test now focuses the dialog before each key, as `test_ui_ux_regressions` does. The golden was checked again against the old dialog code with other tests run first, and it passes.

**Ratchet:** 13 allow-list entries were removed, from 31 to 18. `SILENT_EXCEPT_COUNT` stays at 61. What is left is mostly logic (window management, the macro engine, monitor polling, hotkey collisions) plus `RobloxLauncherApp.__init__`.

**Result:** 415 tests, all pass (English keyboard layout).

### Phase 5 — done (2026-12-11): errors swallowed without a trace (Q4)
All 61 `except Exception: pass` blocks were reviewed one by one.

**Five could hide a real bug. They now log a WARNING with the traceback, and otherwise do what they did before.**

The audit proposed `logger.debug`. But `error.log` only takes WARNING and above, so a debug record would leave no trace at all. Each of these five can fire at most once per action, or is throttled, so WARNING can't flood the log.

| Where | What was hidden |
|---|---|
| `MacroEngine.resolve_target_hwnds` | The live process lookup failed for one target account. Its windows quietly got no input |
| `GlobalHotkeyManager._loop` | The UI's hotkey error handler itself failed (the hotkey's own error was already logged) |
| `MonitorWindow.close` | The close callback failed, so the main window's monitor state could go stale |
| `_LoginSession.notify` | The login dialog's status callback failed, so the dialog stopped updating |
| `ForegroundInput._notify_focus_skip` | The macro focus-skip callback failed. Already throttled to once per window every 3 s |

**Dead code removed in browser login.** This was found in Phase 3. `_read_cookies` had a broad `except` that switched to a page socket, but nothing in the browser-socket branch can raise there, so that path could never run.
- The function is now two parts: a page-socket read that keeps the lost-socket handling, and `_read_cookies_from_browser_socket`.
- The Phase 3 login differential (3000 seeded cases, run against the code saved before Phase 3) still shows 0 differences. `test_browser_login_golden` passes.

**The other 56 stay silent, with the reason on the `except` line.** For example `# timer already fired, or Tk is gone`, `# already closed`, or `# older Windows has no dark title bar: keep the default`. What they cover:

| Kind | Count |
|---|---|
| Cancelling Tk timers, destroying windows that may already be gone | 16 |
| Closing handles and sockets, ending processes, shutdown | 15 |
| Best-effort restores: focus, cursor, DPI context, minimised state | 10 |
| Polled checks: DevTools start-up, PowerShell readings, browser contexts | 5 |
| Code inside the error handlers themselves, which must neither raise nor log | 4 |
| Fallbacks: keyboard layout, dark title bar, window position, F8 toggle, page socket, hotkey queue | 6 |

The polled checks are not logged on purpose, because they repeat every second or so. They were not converted to `contextlib.suppress`: that would change 56 lines only to hide them from the counter.

**How it was checked.**
- **Comments only.** The 16 files that only got comments have the same token stream as before once comments are left out.
- **New `tests/test_error_traces.py`** (5 tests). Each one makes one of the five fail and checks two things: exactly one WARNING with a traceback, and the same outcome as before (other targets still found, hotkey loop still running, monitor still closes, login goes on, throttle still applies). All five fail against the code before this phase.

**Ratchet.**
- `SILENT_EXCEPT_COUNT` went from 61 to 56.
- New `test_silent_broad_excepts_say_why`: a new silent `except` without a reason comment fails the suite.

**Type hints, the optional part: not done.** No type checker runs in this project, so new hints could not be verified. `core` and `services` are already at 88–90 %.

**Result:** 421 tests, all pass (English keyboard layout).

### Review follow-up (2026-12-11)
A local review of all uncommitted work (every round so far) found nothing Critical or High. Four small items were fixed:

| Item | Fix |
|---|---|
| Browser login on a PC with a proxy: urllib sends even `http://127.0.0.1` requests through a system or `HTTP_PROXY` proxy (it has no automatic localhost bypass), so the login never found DevTools and timed out. This was already the case before this round | `cdp_login._http_get_json` uses its own opener with `ProxyHandler({})`. New test `test_devtools_requests_skip_any_proxy` (in `test_network_hardening`) runs a fake DevTools server behind a proxy nobody listens on. It fails against the old code |
| A comment on `AccountStorage._pw_key` described a 3-tuple; it holds 4 values | Comment corrected |
| Unused imports (both older than this round): `MacroStep` in `macro_engine.py`, `format_hotkey` in `controllers/macros.py` | Removed |
| `bg_input` created its logger at the call site | Module-level `_log`, named so it doesn't clash with the `logger` argument the input classes take |

Then the two larger items:

| Item | Fix |
|---|---|
| `main_window.py` (916 lines) and `accounts_view.py` (802) were over 800 lines | Methods moved, unchanged, into mixins. The layout builders (`_build_ui` … `_build_content`) and the `TAB_*` constants went to **`app/ui/main_layout.py`** (`MainLayoutMixin`); `main_window` imports `TAB_ORDER` back. Row selection, keyboard navigation and inline row actions went to **`app/ui/views/accounts_selection.py`** (`AccountsSelectionMixin`). The row-cell builders stay in `accounts_view.py` because `test_account_rows_golden` patches `accounts_view.attach_tooltip`. Now: `main_window.py` 546, `main_layout.py` 383, `accounts_view.py` 687, `accounts_selection.py` 125 |
| `folder_acl.restrict_to_current_user` removed only the SIDs found on the top folder and checked only the top folder | Scans and checks the whole tree (see `docs/security-audit.md`, Phase 4). New tests: a grant on a deep file only is removed; the check names where access is left; junctions are not followed. Checked against the old code on a temp folder: it reported success while the built-in Guest account could still change the file |

How the moves were checked:
- every moved method has the same AST as before;
- imports were worked out from the code each module uses (no unresolved names across `app/`);
- the wiring, tree and rows goldens pass (they record callbacks by name, not by class);
- the 13 screenshots are pixel-identical to the Phase 4 baseline.

The files still over 800 lines (`macro_engine`, `controllers/macros`, `win_utils`, `bg_input`, `macro_model`) were already over 800 before this round.

**Result:** 425 tests, all pass.

## Not in scope this round
- **Installing ruff or mypy:** it adds tools to your machine. A config can be added later if you want them.
- **Reworking the `main_window` mixin structure:** eight mixins share attributes set in `__init__`. That is a design choice, and changing it is high risk for little gain.
- **More type hints in `ui/` (33 %):** without a type checker to verify them, hints in UI code can't be trusted. `core` and `services` are already at 88–90 %, so the type-hint part of Phase 5 is optional.

## Checked and fine (keep)
- No bare `except:`, no mutable default arguments, no TODO/FIXME/HACK comments.
- Very little copy-paste: 19 repeated 6-line windows in 18 600 lines.
- Clear package layout:
  - `core`: data, crypto, API;
  - `services`: launching, macro engine;
  - `system`: Win32;
  - `ui`: views, controllers, dialogs.
- Logging goes through `logging` and `error_log`, with secrets masked (security round).
- Tests use public entry points, so internals can be split without breaking patch targets.

## Proposed order
1. **Phase 1:** quality ratchet test, characterization tests for the step runner, `launch_single_account` and `ask_macro_step`, and baseline screenshots (Q5).
2. **Phase 2:** remove the repeats (Q3).
3. **Phase 3:** split the long logic functions (Q2).
4. **Phase 4:** split the long UI builders (Q1), checked by before/after screenshots.
5. **Phase 5:** silent excepts (Q4), and optionally the remaining `core`/`services` hints.

Each phase ends with the full test suite passing, existing tests unchanged, and a "Phase N — done" section here.
