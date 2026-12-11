# UI/UX Audit — Roblox Multi Launcher

**Date:** 2026-12-09
**Scope:** `app/ui/**`, `app/config.py`
**Method:** a code survey plus screenshots of every tab at normal size (660x520), at minimum size (583x360; the header forces the window wider than `WINDOW_NORMAL_MIN`'s 560), in Ultra-Mini mode (380x320), with the log drawer open, and of the Add Account dialog. The screenshots used synthetic demo accounts. Baseline images are in [`ui-audit/before/`](ui-audit/before/).

Severity: **High** = the UI freezes or breaks; **Med** = clipped, inconsistent or hard to discover; **Low** = cosmetic.

## Summary

| # | Finding | Severity | Phase |
|---|---|---|---|
| 1 | ✅ Add Account dialog freezes during network calls | High | 1 |
| 2 | ✅ No loading feedback on Servers fetch / presence refresh | Med | 1 |
| 3 | ✅ Macros "Coords" combobox clipped at minimum width | Med | 4 |
| 4 | ✅ 38 hardcoded hex colors in 11 UI files | Med | 2 |
| 5 | ✅ 83 inline font tuples in 12 UI files | Med | 2 |
| 6 | ✅ Add Account dialog uses raw `tk.Button` | Med | 2 |
| 7 | ✅ No keyboard tab switching; tab buttons have no tooltips | Med | 3 |
| 8 | ✅ Settings and Watcher controls barely have tooltips | Med | 3 |
| 9 | ◐ Global hotkey failure message is vague and stays in the status bar (keys now named; still stays) | Low | 3 |
| 10 | ✅ Watcher number entries accept any text | Low | 4 |
| 11 | ✅ Dialogs are fixed size | Low | 4 |
| 12 | ⏭ Scrollbar troughs show even when content fits (skipped) | Low | 4 |
| 13 | ✅ Ultra-Mini status text cut mid-word | Low | 4 |
| 14 | ⏭ Servers view has no scroll area (skipped) | Low | 4 |

## Findings

### 1. Add Account dialog freezes during network calls (High)
- **Where:** `dialogs/account_dialog.py:293` (`_fetch_username`) and `:321` (`_save`, when the username is empty) call `RobloxAPI.get_authenticated_user` on the Tk thread.
- **Effect:** while the request runs, the dialog and the main window stop drawing and stop responding (Windows marks them "Not Responding" on a slow network).
- **Fix:** move the call into a worker thread, following `controllers/accounts.py:240-296`. Disable Verify and Save and show "Verifying…" while it runs. Apply the result and close the dialog in an `after(0)` callback guarded by `winfo_exists()`.

### 2. No loading feedback on fetch / refresh (Med)
- **Where:** the Servers fetch (`controllers/servers.py:~60-92`) only disables its button. The presence refresh (`controllers/presence.py:~150-174`) only disables the refresh button.
- **Fix:** add a `set_busy(btn, busy, text)` helper in `theme.py` that swaps the button's text to "Loading…" and restores it in both the success and the error path.

### 3. Macros "Coords" combobox clipped at minimum width (Med)
- **Where:** `views/macros_view.py`, the Execution row (Mode / Target / Coords). See `before/min_macros.png`, where it shows "Relativ".
- **Cause:** the row's combobox widths add up to more than about 560px. The existing overflow test (`test_ui_ux_regressions.py:204`) checks only 660x520.
- **Fix:** shrink the combobox widths or wrap Coords onto a second line below about 600px wide. Extend the test to the minimum width.

### 4. Hardcoded hex colors (Med)
- **Where:** 38 literals in 11 files outside `theme.py`/`icons.py`. For example: `main_window.py:300,317-323,501,644,657-690`, `watcher_view.py:164`, `macros_view.py:450`, `account_dialog.py:296` (`#4ade80` duplicates `THEME["green_fg"]`), `controllers/tools.py:39,43`, `controllers/macros.py:1375`.
- **Fix:** add the missing tokens to `THEME` (`white`, pill on-colors, `info`, `slate_light`, `green_soft`, `ink`) with the same values, so nothing looks different. Add a test that fails on new literals.

### 5. Inline font tuples (Med)
- **Where:** 83 `("Segoe UI", n…)` / `("Consolas", n)` tuples in 12 files.
- **Fix:** add a `FONTS` dict next to `THEME` (`xs`, `sm`, `base`, `title`, `mono`) and replace the tuples file by file.

### 6. Raw `tk.Button` in the Add Account dialog (Med)
- **Where:** `dialogs/account_dialog.py:124,161,174`.
- **Effect:** these buttons have no hover shading, unlike every other button built with `make_btn`.
- **Fix:** use `make_btn`.

### 7. Tab navigation (Med)
- **Where:** `main_window.py:286-309`.
- **Effect:** the 5 tabs are mouse-only and have no tooltips. The only window shortcut is F5.
- **Fix:** bind Ctrl+1 to Ctrl+5 to `_switch_tab`, and add a tooltip to each tab that shows its shortcut. (The header status pills already have tooltips, at `main_window.py:394-422`.)

### 8. Few tooltips on settings-heavy views (Med)
- **Where:** `settings_view.py` has 1 `attach_tooltip` and `watcher_view.py` has 2, compared with 19 in `macros_view.py`.
- **Effect:** options such as "Error 773 File Lock", "Auto-Close Duplicate Instance", Watcher "Mode"/"Scope" and Performance profiles are not explained.
- **Fix:** add short tooltips to those controls.

### 9. Vague global hotkey failure message (Low)
- **Where:** status bar and log.
- **Effect:** "Could not register Global Hotkeys (keys may be in use by another app)." does not say which keys failed, and it stays in the status bar (it showed in every screenshot because another launcher instance held the keys).
- **Fix:** name the keys that failed, and let the message clear after a while or after the next status update.

### 10. Watcher number entries not validated (Low)
- **Where:** the Check (s), Cooldown (s) and Launch Delay entries.
- **Fix:** add a `validatecommand` that allows digits only, at most 4 characters.

### 11. Fixed-size dialogs (Low)
- **Where:** `account_dialog.py:21` and `macro_step_dialog.py:138,471` use `resizable(False, False)`.
- **Fix:** allow resizing, with a `minsize` equal to the current size.

### 12. Scrollbar troughs always visible (Low)
- **Where:** Accounts, Watcher and Settings show an empty scroll trough even when everything fits (`before/normal_accounts.png`, `before/normal_watcher.png`).
- **Fix (optional):** hide the scrollbar when the content fits, inside `make_scroll_area`.

### 13. Ultra-Mini status text cut mid-word (Low)
- **Where:** `before/mini_accounts.png`, which shows "…in use by ar".
- **Fix:** shorten the text with "…" to fit the label width; the full text already shows in the tooltip.

### 14. Servers view has no scroll area (Low)
- **Note:** at the minimum size the footer is still visible (`before/min_servers.png`, and the test at `:171`), so this matters only if more controls are added later.
- **Fix:** wrap the view with `make_scroll_area`, or leave it as is.

## Progress

### Phase 1 — done (2026-12-09)
- **`account_dialog.py`:** Verify and the username lookup on Save now run in a worker thread. The Tk thread polls the result with `after()`, so the worker never makes a Tk call. While a request runs, the Verify and Save buttons show "Verifying…" / "Saving…". Enter and a second click are ignored while busy. A result that arrives after the dialog closes is dropped, and `destroy()` cancels the pending poll.
- **`theme.py`:** new `set_busy(btn, busy, busy_text)` helper. It is used by the Servers fetch ("Fetching…") and the header refresh button ("…").
- **Tests:** 4 new tests in `AccountDialogResponsivenessTests` (`tests/test_ui_ux_regressions.py`). The full suite passes: 227 tests.
- **Phase 2 follow-up:** disabled text on colored buttons (for example "Save Account" on blue) has low contrast, so busy buttons are hard to read. Fixed in Phase 2.

### Phase 2 — done (2026-12-09)
- **`app/config.py`:**
  - 15 new `THEME` keys (`white`, `fg_bright`, `slate_light`, `ink`, `*_deep`, `*_soft`), each set to the same value as the literal it replaces.
  - `FONTS` (`xs`, `xs_bold`, `sm`, `sm_bold`, `base`, `md`, `lg_bold`, `title`, `mono`) and `ui_font(size, weight)` for fonts whose size or weight is computed at runtime.
- **Literals replaced:** 47 hex literals and 84 font tuples across 14 files in `app/ui`. `icons.py` keeps the app-logo pixel palette as literals.
- **`account_dialog.py`:** the Advanced toggle, Show and Verify buttons now use `make_btn`.
- **`set_busy` has two looks:**
  - **Working** (the label changes, e.g. "Fetching…"): darker fill and a light label.
  - **Unavailable** (the label stays, e.g. Save while Verify runs): a neutral grey button.
- **Guard tests** (`UiTokenGuardTests`) fail on any hex literal or inline font tuple in `app/ui`, and check that the font tokens keep their values.
- **Screenshot check:** all normal-size tabs are pixel-identical to `before/`. The other differences are the window corner, the log timestamps, and the Add Account dialog, which is 5px shorter because `make_btn` has no border padding.

### Phase 3 — done (2026-12-09)
- **Tab shortcuts:** Ctrl+1 to Ctrl+5 switch tabs in header order (`TAB_ORDER` in `main_window.py`).
  - Matching uses the Windows virtual keycode, as `clipboard.py` does, so the shortcuts also work with a Thai keyboard layout.
  - Ctrl+Shift+digit is ignored.
  - From Ultra-Mini, the shortcut leaves mini mode, the same as clicking a tab.
- **Tab tooltips:** each tab button describes the tab and shows its shortcut.
- **Watcher tooltips:** Check Now, Check (s), Cooldown, Mode, Scope, the 10-minute Trim RAM and Run Now, all 6 window/RAM tool buttons (the grid is now built from one table), Auto-Minimize and Auto-Trim on Launch.
- **Settings tooltips:** Multi-Roblox Mutex, Error 773 File Lock, Retry Lock, Auto-Close Duplicate, Launch Delay, Auto-Refresh Presence, Rescan, FPS Cap, Custom JSON, Apply Now, Reset Default, Hide Usernames, Change Password. Every tooltip was checked against what its controller actually does.
- **Hotkey failure message** now names the busy keys, for example "Global Hotkeys unavailable: F4 (Trim), F7 (Grid) already in use…". The message still stays in the status bar until the next status update.
- **Tests:** 4 new tests in `TabShortcutAndTooltipTests`. Tooltips are tested by hovering the widget and reading the text that appears. The full suite passes: 235 tests.
- **Screenshot check:** every tab at normal and minimum size is pixel-identical to Phase 2.

### Phase 4 — done (2026-12-09)
- **Macros (#3):** when the Mode + Target + Coords row is wider than the section, Coords moves onto its own line below. This happens at the minimum window width; at 660px and wider the row looks the same as before. The check measures the row without Coords, so the layout doesn't flip back and forth while resizing.
- **Number entries (#10):** characters that can't be part of a number are refused as you type. This covers Watcher Check (s) and Cooldown, and Settings Launch Delay, Presence interval and FPS Cap.
  - Each field takes at most 4 characters and can be empty while editing.
  - FPS takes whole numbers only, because it is parsed with `int()`. The other fields accept a decimal point.
  - Only ASCII digits count. `str.isdigit()` also accepts Thai digits, which the settings parsers don't handle.
  - Values loaded from settings are not checked, so an old saved value still loads.
  - New helpers in `theme.py`: `restrict_number_entry` and `is_valid_number_text`.
- **Dialogs (#11):** Add/Edit Account and Add/Edit Macro Step can now be made wider, for long links, cookies and typed text. Their height always fits the content.
  - New helper in `theme.py`: `fit_dialog_height`.
  - The minimum size is the content's natural size, so the default look is unchanged.
  - Opening Advanced, or switching the step's Action, refits the height and keeps a width the user chose.
  - `ask_hotkey` stays fixed: it has no long fields.
- **Status bar (#13):** text that doesn't fit ends in "…" instead of being cut mid-word (new helper `elide_text`). `status_var`, the tooltip and the Activity Log still hold the full text.
- **Skipped:**
  - **#12:** hiding the scrollbar would change the content width whenever a list grows past the window, making rows jump. The always-visible trough is the safer trade-off.
  - **#14:** the Servers footer already fits at the minimum size (existing test), so a scroll area adds nothing yet.
- **Tests:** 6 new tests in `LayoutPolishTests`, covering Coords at minimum width with no clipping, entry validation, both dialogs' resizing, and status elision. The full suite passes: 241 tests.
- **Screenshot check against Phase 3:**
  - Every tab at normal size and the Add Account dialog are unchanged; the dialog differs only in one row of window-edge pixels.
  - The minimum-width Macros tab shows Coords on its own line.
  - The Ultra-Mini status ends with "…".
  - The log drawer differs only in timestamps.

## Already good (keep)
- Empty states on Accounts, Macros and Servers.
- Header pills and many Accounts/Macros controls have tooltips.
- Ctrl+A/C/V/X work under a Thai keyboard layout, and Entry fields have a right-click menu.
- Network work in the controllers (launch, servers, presence, browser login) already runs on worker threads.
