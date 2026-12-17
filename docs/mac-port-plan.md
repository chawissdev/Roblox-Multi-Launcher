# macOS port plan — Roblox-Multi-Launcher

Date: 2026-12-11. Goal: run the app natively on macOS (Apple Silicon and Intel) while Windows keeps
working exactly as it does today. Stdlib only: `ctypes` for the Apple frameworks, plus the
`security`, `ps`, `kill`, `open`, `sysctl` and `vm_stat` command-line tools that ship with macOS.

There is **no Mac in this environment** (Windows 11 x64). Every macOS backend is checked with unit
tests that mock `ctypes` and `subprocess`. Items marked **(mock only)** below have never run on a
real Mac; the [manual checklist](#manual-test-checklist-real-mac) at the end covers them.

## Summary

| # | Area | Windows today | macOS plan | Result on Mac | Phase |
|---|---|---|---|---|---|
| M1 | Imports | `ctypes.windll`/`winreg` guarded by `sys.platform` | Keep guards; test imports every module as "darwin" | same | 1 |
| M2 | Platform seam | Win32 calls spread over 7 modules | `app/platform/` picks a backend per OS; Windows modules stay where they are, unchanged | — | 1 |
| M3 | Data dir | Folder next to the code | `~/Library/Application Support/Roblox Multi-Launcher` (overrides unchanged) | reimplemented | 2 |
| M4 | Account protection without password | DPAPI | Random 256-bit key in the login Keychain (`security`), file scheme `"keychain"` | reimplemented | 2 |
| M5 | Master password (v2) | PBKDF2 + HMAC stream | Unchanged, same file format | same | 2 |
| M6 | Single instance | Named mutex | `fcntl.flock` on a lock file in the data dir; the second copy shows the "already running" message (no cross-process window focus) | reimplemented (focus degraded) | 2 |
| M7 | Browser login (CDP) | Edge/Chrome/Brave via paths + registry | Chrome/Edge/Brave in `/Applications`, `~/Applications`; CDP flow unchanged | reimplemented | 2 |
| M8 | Launch Roblox | `os.startfile(roblox-player:…)` | `/usr/bin/open roblox-player:…` | reimplemented | 2 |
| M9 | FFlags | `%LOCALAPPDATA%\Roblox\Versions\…\ClientSettings` | `Roblox.app/Contents/MacOS/ClientSettings/ClientAppSettings.json` (path found, but writing inside the signed app is fragile) | **hidden on Mac** (user decision) | 2 |
| M10 | Fonts, shortcuts | Segoe UI, Ctrl, Win32 VK keycodes | System font (`.AppleSystemUIFont`/Helvetica Neue), Menlo, Cmd, Mac virtual keycodes | reimplemented | 3 |
| M11 | Mouse wheel, right-click | delta ±120, Button-3 | small deltas, Button-2/Button-3/Ctrl-click | reimplemented | 3 |
| M12 | Dark title bar | DWM attribute | no-op (already) | degraded (Aqua follows system appearance) | 3 |
| M13 | Launcher | `.pyw` double-click | `Roblox Multi-Launcher.command` | reimplemented | 3 |
| M14 | Roblox processes | Toolhelp32, NtQueryInformationProcess, TerminateProcess | `ps -axo`, `kill` with PID + command re-check | reimplemented | 4 |
| M15 | Roblox windows | EnumWindows, SetWindowPos, ShowWindow | `CGWindowListCopyWindowInfo` + Accessibility (AX) API | reimplemented (needs Accessibility permission) | 4 |
| M16 | Multi-instance | Hold `ROBLOX_singleton*` mutexes | No known safe, verified method; feature disabled with a message | **not possible (for now)** | 4 |
| M17 | Error 773 fix | Exclusive Win32 lock on `RobloxCookies.dat` | macOS locks are advisory; Roblox would ignore them | **not possible — hidden on Mac** (user decision) | 4 |
| M18 | Trim RAM | `EmptyWorkingSet` | No user-space equivalent on macOS | **not possible — hidden on Mac** (user decision) | 4 |
| M19 | Log-based account match / disconnect detection | CrashHandler command line → log path | The `.log` file each client holds open under `~/Library/Logs/Roblox`, found with `/usr/sbin/lsof` | reimplemented (unverified) | 4 |
| M20 | Foreground macros | `SendInput` | Quartz `CGEventPost` after focusing via AX | reimplemented (needs Accessibility) | 5 |
| M21 | Background macros | `PostMessageW` | No equivalent; mode hidden on Mac | not possible (pre-approved: hide) | 5 |
| M22 | Global hotkeys | `RegisterHotKey` | `CGEventTap` (listen-only) on a CFRunLoop thread | reimplemented (needs Input Monitoring) | 5 |
| M23 | Macro recorder / point picker | `WH_KEYBOARD_LL`/`WH_MOUSE_LL` | `CGEventTap`: listen-only to record, active to pick (swallows the pick click) | reimplemented (needs Input Monitoring; picking needs Accessibility) | 5 |
| M24 | Resource monitor | GetSystemTimes, GlobalMemoryStatusEx, psapi | `sysctl`, `vm_stat`, `ps` | reimplemented (CPU smoothed by `ps`: degraded) | 6 |
| M25 | CPU temperature | WMI via PowerShell | Hidden on Mac (needs root/SMC) | not possible (pre-approved: hide) | 6 |
| M26 | Folder permissions | icacls ACL check + fix | POSIX mode bits; `chmod 700` only after the user confirms | reimplemented (macOS ACL entries not checked) | 6 |

## Inventory — every Windows-only dependency

Line numbers are from commit `e97505b`.

### Win32 modules (`app/system/`)
- `win_utils.py` — the core Win32 layer.
  - Structs under `if sys.platform == "win32"` at `:13-102`; `WinDLL` kernel32/user32/psapi/ntdll at `:165-170`.
  - Process snapshot (Toolhelp32) `:325-356`; singleton handle closing (NtQueryInformationProcess, DuplicateHandle) `:372-434`; multi-Roblox mutex keeper `:436-563`.
  - Windows: EnumWindows `:565-585`, title `:587`, client rect `:600`, info `:609`, minimize/restore `:641-655`, arrange via SetWindowPos `:674-737`, focus via AttachThreadInput `:739-760`.
  - Anti-AFK (SendInput Esc) `:762-861`; RAM trim (`EmptyWorkingSet`) `:657-672`.
  - Command line via NtQueryInformationProcess `:863-897`; CrashHandler log map `:900-945`; account matching `:1053-1110`.
  - TerminateProcess with PID re-check `:1112-1132`; idle tray cleanup `:1134-1178`.
  - Error 773 lock (CreateFileW share mode 0) and `%LOCALAPPDATA%\Roblox\LocalStorage\RobloxCookies.dat` `:1180-1231`.
  - Dark title bar via `ctypes.windll.dwmapi` `:1307-1328` (already a no-op off Windows).
- `bg_input.py` — `PostMessageW` background input `:279-436` and `SendInput` foreground input `:469-1072`. DPI awareness `:101-133`; `timeBeginPeriod` waits `:135-159`; keyboard-layout VK mapping `:161-184`. Platform guards at `:86, :103, :334, :344, :517…:1058`.
- `hotkeys.py` — `RegisterHotKey` + `GetMessageW` loop `:37-326` (`:207`, `:235`, `:275`). Keys are Win32 VK codes plus `MOD_*` bits.
- `input_recorder.py` — `WH_KEYBOARD_LL`/`WH_MOUSE_LL` hooks `:37-38`, `:392-431`, `:577-587`, `:732-739`; `WINFUNCTYPE` `:82`. The `RawEventConverter` (`:111-390`) is platform-free and takes Win32 message ids.
- `monitor.py` — GetSystemTimes, GlobalMemoryStatusEx, GetProcessTimes, GetProcessMemoryInfo `:51-188`. PowerShell + WMI CPU temperature `:44-48`, `:199-305`.
- `single_instance.py` — named mutex `:35-63`; FindWindowW/SetForegroundWindow `:66-86`.
- `folder_acl.py` — GetNamedSecurityInfoW ACL reading `:75-216`; `icacls.exe` by full path `:52-55`, `:260-314`.

### Core (`app/core/`)
- `dpapi.py` — CryptProtectData/CryptUnprotectData `:18-67`; `available()` is `win32` only.
- `storage.py` — the `"dpapi"` scheme `:3-12`, `:113-139`; non-Windows falls back to a **plain** file `:138-139`.
- `cdp_login.py` — `import winreg` `:19-20`; browser finder (Program Files, `%LOCALAPPDATA%`, `App Paths` registry) `:201-237`; returns nothing off Windows `:204`.
- `roblox_api.py` — launch via `os.startfile` `:467-473`; raises `RuntimeError` off Windows `:475`.
- `fflags.py` — `import winreg` `:11-12`; `HKCR\roblox-player` lookup `:88-98`; `%LOCALAPPDATA%\Roblox\Versions` `:101-118`; `GlobalBasicSettings_13.xml` `:236-248`.
- `error_log.py` — only mentions `pythonw` (`:3`, `:151`); the code is portable.

### App and UI
- `app/config.py:7-26` — data dir defaults to the code folder; `:90-91` Segoe UI / Consolas.
- `app/__init__.py:15` — `pythonw` comment only. `roblox_multi_launcher.pyw` — Windows launcher.
- Win32 virtual keycodes in Tk handlers:
  - `ui/clipboard.py:16, :48` (C=67, V=86, X=88, A=65);
  - `ui/theme.py:409-410`; `ui/views/accounts_selection.py:13-16`;
  - `ui/main_window.py:217-225` (0x31-0x35); `ui/main_layout.py:101-102`;
  - `ui/dialogs/macro_step_dialog.py:86-115` (VK from `event.keycode`, state bit 0x20000 = Alt).
- Ctrl bindings: `<Control-KeyPress>` at `ui/clipboard.py:39, :66`, `ui/views/accounts_view.py:184`, `ui/main_layout.py:102`.
- Right-click `<Button-3>`: `ui/clipboard.py:138`, `ui/theme.py:456`, `ui/views/accounts_view.py:499`, `ui/views/servers_view.py:241`.
- Mouse wheel: `ui/scrolling.py:18` (`wheel_steps` assumes ±120 notches).
- Hard-coded font: `ui/views/accounts_view.py:32` (`"Segoe UI"`).
- Direct `user32` use from UI/services:
  - `ui/main_window.py:197-201` (bring to front);
  - `ui/controllers/macros.py:1196` (foreground window);
  - `services/macro_engine.py:503-520, :786-790` (foreground Roblox window).
- `tools/probe_input.py` — Windows-only diagnostic tool; stays Windows-only.

## Architecture

### Platform seam
- `app/platform/__init__.py` exposes `IS_WINDOWS`, `IS_MAC` and resolves each backend:
  - `WindowsUtils` (window/process layer);
  - `GlobalHotkeyManager`;
  - `SystemMonitor`;
  - `InputRecorder` / `pick_point_once`;
  - foreground input;
  - user-key protection (`dpapi` or Keychain);
  - folder permissions.
- **Windows backends stay where they are and are not edited** (`app/system/win_utils.py`, …). They already import cleanly on other platforms, and many tests patch them by module path (`app.ui.main_window.WindowsUtils`, `app.system.monitor.subprocess.run`, …). Moving them would break those patch targets, and editing tests is not allowed. They *are* the Windows backend.
- macOS backends live in `app/system/mac/`:
  - `quartz.py` — ctypes bindings for CoreFoundation, CoreGraphics and ApplicationServices, loaded lazily on first use;
  - `window_utils.py` — `MacUtils`, the same public API as `WindowsUtils`;
  - `fg_input.py` — `MacForegroundInput`, the same API as `ForegroundInput`;
  - `hotkeys.py` — `MacHotkeyManager`, the same API as `GlobalHotkeyManager`;
  - `input_recorder.py` — `MacInputRecorder` and `pick_point_once`;
  - `monitor.py` — `MacSystemMonitor`;
  - `keychain.py` — protect/unprotect with a Keychain key;
  - `folder_perms.py` — POSIX mode-bit check and `chmod 700`;
  - `keycodes.py` — the Win32 VK ↔ macOS `kVK_*` tables.
- Consumers keep their imported names. For example, `main_window.py` still calls `WindowsUtils()`, but that name now comes from the seam, so test patches keep working. On Windows the seam returns the very same class objects as before, so behaviour cannot change.
- The internal key language stays **Win32 VK codes + `MOD_*` bits** on every platform. Macros, hotkeys and `macros.json` are therefore portable between Windows and Mac. The Mac backends translate VK ↔ `kVK_*` at the edge.

### Rules for macOS backends
- No Apple framework is loaded at import time. Frameworks load on first use through `ctypes.util.find_library` with full `/System/Library/Frameworks/...` paths.
- External tools are called by full path (`/usr/bin/security`, `/bin/ps`, `/bin/kill`, `/usr/bin/open`, `/usr/sbin/sysctl`, `/usr/bin/vm_stat`, `/bin/chmod`), with `shell=False` and an argument list. This is the same rule as S8 in `security-audit.md`.
- Every security property in `security-audit.md` must still hold:
  - secrets masked in logs and errors;
  - the cookie sent only to `https://*.roblox.com`;
  - DevTools URL must be loopback on our port;
  - kill only after re-checking that the PID is still Roblox.
- Secrets never go into a command line: the Keychain key is written through `security -i` on stdin.

## Feature table

| Feature | Windows | macOS | Why |
|---|---|---|---|
| Accounts, encryption, master password | ✔ | same | Pure Python |
| Protection without password | DPAPI | reimplemented (Keychain) | DPAPI is Windows-only; the Keychain is the macOS per-user secret store |
| Add account via browser (CDP) | ✔ | reimplemented finder | Only the browser paths differ |
| Launch / join server / follow user | ✔ | reimplemented | `open` handles the `roblox-player:` URL scheme |
| Presence, server browser | ✔ | same | Web API only |
| Watcher (process + log + presence) | ✔ | degraded | No CrashHandler command line to map PID → log; uses newest log per process start time |
| FFlags / FPS cap / low graphics / profiles | ✔ | hidden (user decision) | Would be written inside the signed Roblox.app; Roblox updates replace it |
| Multi-Roblox | ✔ | not possible (now) | See Phase 4 research |
| Error 773 fix | ✔ | hidden (user decision) | Advisory locks only on macOS |
| Arrange / minimize / restore windows | ✔ | reimplemented | AX API; needs Accessibility permission |
| Tiny window 320×240 | ✔ | degraded | Roblox may enforce a minimum window size |
| Trim RAM (button, F4, auto-trim) | ✔ | hidden (user decision) | No `EmptyWorkingSet` on macOS |
| Anti-AFK | ✔ | reimplemented | Focus + Esc via CGEvent |
| Close Roblox / duplicates | ✔ | reimplemented | `ps` + `kill` with re-check |
| Foreground macros | ✔ | reimplemented | CGEvent; needs Accessibility |
| Background macros | ✔ | not possible | No per-window message posting on macOS |
| Global hotkeys | ✔ | reimplemented | CGEventTap; needs Input Monitoring |
| Macro recorder, point picker | ✔ | reimplemented | CGEventTap |
| Resource monitor | ✔ | reimplemented | `sysctl`/`vm_stat`/`ps` |
| CPU temperature | ✔ (with LHM/OHM or admin) | hidden | Needs root/SMC access |
| Folder permission check | ✔ | reimplemented | POSIX mode bits |
| Dark title bar | ✔ | n/a | Aqua follows the system appearance |

## Risks

1. **Nothing here ran on a real Mac.** Wrong ctypes signatures crash the interpreter instead of raising. Mitigations:
   - every framework call gets explicit `argtypes`/`restype`;
   - all Mac code sits behind `try/except` with a logged reason;
   - the checklist below asks the user to try each feature.
2. **Tk keycodes on macOS.** Tk ≥ 8.6.11 packs the macOS virtual keycode in bits 24-31 of `event.keycode`. Older Tk used bits 16-23. The decoder reads bits 24-31 and falls back to the keysym, so English layouts always work.
3. **Permissions.** Accessibility (window move, CGEvent posting) and Input Monitoring (event taps) must be granted to the program that runs Python: Terminal, or the Python launcher. Without them the calls fail silently, so the UI must say so and offer to open System Settings.
4. **Roblox on Mac** is single-instance and its log/process layout differs from Windows. Account ↔ process matching is weaker; the watcher relies more on presence.
5. **Keychain prompts.** The first read after a Python upgrade may show "python wants to use your confidential information". That is expected; "Always Allow" stops it.
6. **Windows regressions.** The full suite (all goldens included) runs after every phase. The seam returns the same objects on Windows. UI changes are guarded by `IS_MAC`, and PrintWindow screenshots are compared when UI code changes.

## Per-phase plan

1. **Seam (no Windows change).** Add `app/platform/` and `app/system/mac/__init__.py`. Route `WindowsUtils`, `GlobalHotkeyManager`, `SystemMonitor`, `InputRecorder`, `pick_point_once`, folder permissions and key protection through the seam. Add `tests/test_platform_imports.py`, which imports every `app.*` module as "darwin" with no `ctypes.windll`/`winreg`. Full suite plus goldens.
2. **Core.** Data dir, Keychain protection (`"keychain"` scheme), `fcntl.flock` single instance, browser finder, `open` launch, FFlags paths. Mock tests.
3. **UI.** Fonts, Cmd shortcuts, Mac keycodes, wheel deltas, right-click, `.command` launcher. Off-screen PrintWindow screenshots before/after on Windows.
4. **Processes and windows.** `MacUtils` (`ps`/`kill`, CGWindowList, AX), permission prompt, multi-instance research → disabled on Mac.
5. **Input.** `MacForegroundInput` (CGEvent), `MacHotkeyManager` and `MacInputRecorder` (CGEventTap); background mode hidden on Mac.
6. **Monitor, folder permissions, docs.** `MacSystemMonitor`, POSIX folder check, README section.

## Manual test checklist (real Mac)

Filled in per phase below; the consolidated list is at the end of this file.

## Progress

### Phase 1 — done (2026-12-11): platform seam, no Windows change

- **Finding:** every `app.*` module *already* imported with `sys.platform == "darwin"` and no
  `ctypes.windll`/`winreg`. All Win32 code sits behind `sys.platform` guards or inside functions.
  So nothing had to move; the seam is about choosing backends, not hiding imports.
- **`app/platform/__init__.py` (new).**
  - `IS_WINDOWS`, `IS_MAC`, plus lazily resolved backend names (PEP 562 `__getattr__`):
    `WindowsUtils`, `GlobalHotkeyManager`, `SystemMonitor`, `InputRecorder`, `pick_point_once`,
    `DEFAULT_IGNORED_HOTKEYS`, `ForegroundInput`, `folder_acl`, `user_protect`, `single_instance`.
  - On Windows each name *is* the original object (`app.system.win_utils.WindowsUtils`, …).
- **Consumers switched to the seam, keeping their local names**, so every test patch target still works
  (e.g. `app.ui.main_window.WindowsUtils`, `app.ui.dialogs.monitor_window.SystemMonitor`,
  `app.ui.controllers.macros.pick_point_once`):
  - `ui/main_window.py`, `ui/dialogs/monitor_window.py`;
  - `ui/controllers/macros.py`, `ui/controllers/tools.py`, `ui/controllers/accounts.py`;
  - `core/storage.py`, `services/macro_engine.py`, `app/__init__.py`.
- **Windows modules not edited:** `win_utils.py`, `bg_input.py`, `hotkeys.py`, `input_recorder.py`,
  `monitor.py`, `single_instance.py`, `folder_acl.py`, `dpapi.py`.
- **Test `tests/test_platform_imports.py` (new).**
  - Imports every `app.*` module and every seam name in a fresh interpreter as `darwin` and as `linux`,
    with `ctypes.windll`/`WinDLL`/`WINFUNCTYPE` deleted and `winreg`/`msvcrt` blocked.
  - Checks that on Windows the seam returns the original objects.
- **Result:** full suite green (430 tests, 425 before). One run showed a flaky failure in
  `test_step_dialog_flows_golden` (`capture_twice`, dialog closed early while other tools were busy).
  It passed alone and in every later full run.

### Phase 2 — done (2026-12-11): core on macOS

- **Data dir.**
  - `config.default_data_dir()`: `BASE_DIR` on Windows (unchanged); on macOS
    `~/Library/Application Support/Roblox Multi-Launcher`.
  - `--data-dir` and `RML_DATA_DIR` still win.
  - The macro Import/Export dialog compares against `default_data_dir()`, so on macOS it opens in
    Documents, not in the folder that holds `accounts.enc.json` (L5); Windows is unchanged.
- **Accounts file without a master password.**
  - **New:** `app/core/keychain.py` (the macOS `user_protect`).
  - **Key:** a random 256-bit key stored as a generic password (service `Roblox-Multi-Launcher`,
    account `accounts-key-v1`) via `/usr/bin/security`.
  - **Writing:** the key is written through `security -i` on stdin, so it is never in a command line.
    An existing key is never overwritten.
  - **Cipher:** the same SHA-256-CTR + HMAC as the password format. The enc/mac keys are split off
    the Keychain key, and the blob is MAGIC|nonce|ciphertext|tag.
  - **File:** `{"encrypted": true, "scheme": "keychain", "blob": …}`.
  - **`storage.py`:**
    - knows both `dpapi` and `keychain`, and writes the one for this OS (`user_scheme()`);
    - a file protected on the other OS gets the "can't unlock, start fresh with a .bak copy" path
      instead of "damaged".
  - **Unchanged:** the master-password v2 format.
- **UI wording.** `app.platform.USER_PROTECTION_NAME` puts "macOS Keychain" where Windows shows
  "Windows account" (`controllers/accounts.py`, `controllers/tools.py`, `views/settings_view.py`).
  The Windows strings are byte-identical.
- **Single instance.**
  - **New:** `app/system/mac/single_instance.py` (`fcntl.flock` on `<data dir>/.instance.lock`;
    the kernel drops it on exit or crash).
  - **Second copy:** shows the "already running" message; macOS can't raise another process's window
    without Automation permission.
- **Browser finder.** `app/system/mac/paths.py` looks for Chrome, then Edge, then Brave in
  `/Applications` and `~/Applications`. `cdp_login.find_browser` uses it on darwin. The CDP flow
  (loopback DevTools check, private window, temp profile) is unchanged and cross-platform.
- **Launch.**
  - `RobloxAPI.launch_account` runs `/usr/bin/open roblox-player:…` on darwin.
  - Errors are rebuilt outside the `except` block, so the auth ticket is in neither the message nor
    `__context__`.
  - The new test found that `raise … from None` still kept the original error, with the ticket, as
    `__context__`.
- **FFlags.**
  - The "version dirs" are each `Roblox.app/Contents/MacOS`, so ClientAppSettings.json goes in
    `…/Contents/MacOS/ClientSettings/` ([DevForum: fast flag locations](https://devforum.roblox.com/t/fast-flags-clientappsettingsjson-folder-locations-for-most-os-eg-windows-macos-android-and-ios/3180597)).
  - GlobalBasicSettings_13.xml: `~/Library/Roblox/` (first choice) or `~/Library/Application Support/Roblox/`.
  - **Unverified.**
- **Tests (mock only): `tests/test_mac_core.py`, 22 tests.**
  - Keychain: create/reuse/refuse/timeout, key never in argv, never overwritten.
  - Storage with the `keychain` scheme.
  - The data dir; flock with a fake `fcntl`; browser and Roblox paths in a temp home.
  - Core modules choosing the macOS paths on darwin; `open` errors without the ticket.
- **Result:** full suite green, 452 tests.

**Manual checks on a Mac (Phase 2):**
1. Start the app, leave the master password blank, add a test account, quit, start again.
   - Expect: no password prompt.
   - Keychain Access shows an item "Roblox-Multi-Launcher".
   - `accounts.enc.json` in `~/Library/Application Support/Roblox Multi-Launcher/` has `"scheme": "keychain"`.
2. Start a second copy. Expect the "already running" message, and the first copy keeps working.
3. Add an account via the browser. Expect Chrome (or Edge/Brave) to open a private window.
4. Launch an account. Expect Roblox to open and join; nothing secret appears in the Activity Log.
5. ~~Settings → FPS cap / Low graphics~~. Dropped: these settings are hidden on Mac (see "Decisions").

### Phase 3 — done (2026-12-11): UI on macOS

- **Fonts.**
  - `config.py`: Helvetica Neue / Menlo on darwin, Segoe UI / Consolas elsewhere.
  - Tk on macOS assumes 72 dpi, so point sizes are scaled ×1.3 through `font_size()`. That keeps the
    layout tuned on Windows legible.
  - Windows sizes are unchanged (factor 1.0).
- **Shortcuts — new `app/ui/keys.py`.**
  - `SHORTCUT_MOD` ("Command"/"Control"), `SHORTCUT_LABEL` ("Cmd"/"Ctrl") and `SHORTCUT_STATE`.
  - `shortcut_key(event)` returns the layout-independent letter or digit.
    - Windows: the VK code. Tk on Windows reports the VK code as `keycode`, so this is the old
      behaviour, which also works under a Thai layout.
    - macOS: the hardware key code, decoded by `app/system/mac/keycodes.py`.
  - `shortcut_sequence()` builds the binding.
  - Copy/paste/cut/select-all (`clipboard.py`, `theme.py`, `accounts_selection.py`), Cmd/Ctrl+1..5
    tab switching (`main_window.py`, `main_layout.py`) and the menu/tooltip labels use these helpers.
- **Mac key codes — `app/system/mac/keycodes.py`.**
  - Full Win32 VK ↔ macOS kVK tables. Win maps to Command and Alt to Option.
  - Decoders for both Tk Aqua keycode layouts: Tk ≥ 8.6.11 `virt<<24|…`, older Tk `virt<<16|char`.
  - The macro step dialog's key capture keeps storing Windows VK names (the macro file format is
    unchanged): a Thai-layout "ไ" press is still captured as "W".
  - Option = Alt in hotkey capture; Command is not Alt.
- **Right-click.** `bind_right_click()` binds Button-2, Button-3 and Control-Button-1 on macOS (Tk
  8.6 reports the right button as 2; Tk 9 reports 3; Ctrl-click is the trackpad habit). Windows still
  binds only Button-3.
- **Scrolling.** `scrolling.wheel_steps()` uses Aqua's line-based deltas (small values, sign as-is)
  when they are below 120. Larger values keep the 120-unit maths (Tk 9).
- **Dark title bar.** Already a no-op off Windows (`apply_dark_titlebar` returns early when `sys.platform != "win32"`); Aqua
  follows the system appearance.
- **Launcher.**
  - New `Roblox Multi-Launcher.command` (LF; `.gitattributes` keeps it LF).
  - It looks for a Python ≥ 3.10 with tkinter: python.org framework, Homebrew (Apple Silicon, then
    Intel), then `/usr/bin/python3` only when Apple's Command Line Tools are installed
    (`xcode-select -p`), so the stub never pops up the install dialog.
  - If none is found, it shows an alert pointing to python.org.
  - **Commit note:** git must record it as executable: `git update-index --chmod=+x "Roblox Multi-Launcher.command"`.
- **Windows unchanged — screenshots.**
  - Method: off-screen `PrintWindow` captures of all 5 tabs, 4 runs each, before (a `git archive`
    export of `e97505b`) and after.
  - Comparison: by hash frequency, because the nav-button hover/highlight timing makes single shots
    noisy.
  - Result: the most common hash of every tab is identical before and after. The rare variants show up
    in both trees.
- **Tests (mock only): `tests/test_mac_ui.py`, 15 tests.**
  - Keycode tables and both Tk layouts.
  - `shortcut_key` on Windows and on Mac; the right-click sequences; tab switching on Mac.
  - Thai-layout capture; wheel deltas.
  - Mac fonts and labels, checked in a subprocess with `sys.platform="darwin"`; Windows fonts unchanged.
  - The launcher's shebang and LF.
- **Result:** full suite green, 467 tests.

**Manual checks on a Mac (Phase 3):**
1. Double-click `Roblox Multi-Launcher.command`. Expect the app to start. If macOS blocks it, use
   right-click → Open once.
2. Fonts look normal size, nothing clipped in the account table, the tabs or the Settings page.
3. With the Thai input source active: Cmd+C / Cmd+V / Cmd+X / Cmd+A in the search box and the log, and
   Cmd+C on selected account rows. Each should work.
4. Cmd+1 … Cmd+5 switch tabs.
5. Right-click and Ctrl-click on account rows and on the server list open the context menu.
6. Two-finger trackpad scroll and mouse wheel scroll at a sensible speed in the account table and Settings.
7. Macro step dialog: capture a key with the Thai layout active. Expect the English letter (e.g. "W").

### Phase 4 — done (2026-12-11): Roblox processes and windows on macOS

- **New `app/system/mac/quartz.py`.**
  - Lazy ctypes bindings to CoreFoundation, CoreGraphics and ApplicationServices, loaded by full path
    on first use; nothing loads at import.
  - It returns plain Python values: window dicts, tuples and booleans. AX window handles live only
    inside `with app_windows(pid)` and are released when the block ends.
  - `_AXUIElementGetWindow` (private, used by most Mac window managers) maps an AX window to its
    CGWindowID. If it is missing, Anti-AFK skips windows a macro may be driving rather than guess.
- **New `app/system/mac/window_utils.py`: `MacUtils`.**
  - The seam returns it for `WindowsUtils` on darwin.
  - It subclasses `WindowsUtils` to reuse log matching, disconnect detection and the three-layer
    account search. Its own `__init__` never loads Win32.
  - **Processes:** `/bin/ps -axww -o pid= -o ppid= -o comm=` (separate `-o` flags: see "Second round");
    the Roblox client is the executable named `RobloxPlayer`.
    - Closing sends SIGTERM, but only after a fresh `ps -o comm= -p PID` confirms the PID is still
      `RobloxPlayer`. That is the PID re-check: it is never cached, so a PID that exited or was reused is
      left alone.
  - **Logs:** `/usr/sbin/lsof -Fn -p <roblox pids>`. Only `.log` files inside `~/Library/Logs/Roblox` are
    kept (realpath check, so `..` tricks are refused).
  - **Windows:**
    - The list comes from `CGWindowListCopyWindowInfo`: layer-0 windows of Roblox PIDs, at least 50×50.
    - "hwnd" is the CGWindowID.
    - Client height = window height − 28 pt title bar, except for full-screen windows.
    - Minimized = not on screen.
    - Titles need Screen Recording permission and may be empty; nothing depends on them.
  - **Move, resize, minimize and restore** go through AX.
  - **Arrange** uses the same grid maths as Windows, on the display under the mouse, 25 pt below the
    menu bar.
  - **Anti-AFK:**
    - Focus through AX, then Esc (kVK 0x35) via `CGEventPost`.
    - The frontmost window is re-checked before every press; Esc is never sent if focus was refused.
    - Re-minimizes afterwards and hands focus back.
    - Same `-1` busy contract and `skip_hwnds` as on Windows.
- **Permission prompt.**
  - Without Accessibility trust, window actions do nothing and `window_control_problem()` returns an
    explanation.
  - When a window action finds Roblox windows but can't touch them, the UI shows that explanation
    once per session, then calls `AXIsProcessTrustedWithOptions(prompt)` so macOS shows its own dialog.
    The status bar then shows the first line instead of "No Roblox clients found".
- **Multi-instance research (nothing was run).**
  - No supported or verified way to run two Roblox clients under one macOS user was found.
  - Roblox for Mac is single-instance per user. Community workarounds (separate macOS user accounts,
    copied/renamed app bundles, `open -n`) are unofficial, break on updates, and some modify the signed
    app. Sources: [DevForum: Roblox Player cannot be used across multiple user accounts on macOS](https://devforum.roblox.com/t/roblox-player-and-studio-cannot-be-used-across-multiple-user-accounts-on-macos-without-reinstalling/1185941),
    [How to run multiple Roblox instances (overview article)](https://alvarotrigo.com/blog/multiple-roblox-instances/).
  - Result, as the task allows: the feature is disabled on Mac. `enable_multi_roblox()` returns
    `(False, clear message)`, the Settings checkbox is greyed out with that message as its tooltip,
    and a saved "on" value is switched off at startup.
- **Error 773 File Lock and Trim RAM.** macOS has no exclusive file lock that Roblox would respect and
  no way to trim another app's memory. For now both are disabled the same way (greyed out, with the
  reason as a tooltip; F4 shows the reason). **This was a placeholder; the user then chose to hide both**
  (see "Decisions").
- **Windows unchanged.**
  - `WindowsUtils.find_roblox_pids_for_account` now also runs when the instance says `is_mac`;
    `WindowsUtils` never sets it.
  - The startup block that takes the Multi-Roblox/773 locks moved from `RobloxLauncherApp.__init__` into
    `_start_background_protections()`, with the same calls and order. `__init__` ratchet: 136 → 130.
  - `feature_unavailable()` returns "" for `WindowsUtils` and for test mocks, so no Windows widget is
    disabled.
- **Tests (mock only): `tests/test_mac_windows.py`, 33 tests with a fake Quartz layer, fake `ps`/`lsof`
  and a mocked `os.kill`.**
  - The PID re-check, including inside a scan cycle; full command paths.
  - lsof parsing restricted to the logs folder; account matching and disconnect detection on Mac.
  - Window filtering, title-bar maths, AX minimize/restore/arrange.
  - The permission path; Anti-AFK focus checks, skip list and busy flag.
  - The disabled features; the UI helpers.
  - `quartz.py` itself is **not executed** by any test (it needs macOS). Only its import is checked.

**Manual checks on a Mac (Phase 4):**
1. With Roblox running and the launcher **not** yet allowed under Accessibility, click Arrange Grid.
   Expect the explanation dialog once, then macOS's own Accessibility prompt.
2. Allow the app that runs the launcher (Terminal or Python) under System Settings > Privacy & Security >
   Accessibility. Restart the launcher.
3. Arrange Grid, Tiny, Minimize All and Restore All each act on the Roblox window. Arrange uses the
   display under the mouse and keeps the window below the menu bar. Note whether Roblox refuses
   320×240 (minimum window size).
4. Watcher > Every 10 minutes > Anti-AFK, then "Run now" while another app is in front. Expect Roblox to
   come forward, the menu to open/close (Esc ×4), and focus to return. No Esc lands in the other app.
5. Account status shows the running account as "Running", and Close stops only that client.
   `ps -axo pid,comm | grep RobloxPlayer` confirms it is gone.
6. The Watcher detects a disconnect: leave a game from the Roblox menu and check the Activity Log.
   This depends on `lsof` seeing the client's open `.log` file in `~/Library/Logs/Roblox`.
7. Settings: "Multi-Roblox Mutex" is greyed out, and its tooltip explains why. The 773 and Trim
   controls are hidden (see "Decisions").

Phase 4 screenshots: the same off-screen PrintWindow check, 4 runs. The most common hash of all 5 tabs
equals the before-tree hash. The odd variants come from half-painted tabs during tab switching (the
previous tab's nav button still highlighted), as in earlier phases.

### Phase 5 — done (2026-12-11): input on macOS

- **Posting (`quartz.py`):**
  - `post_key`, `post_unicode` (a whole UTF-16 surrogate pair in one event), `post_mouse` (with click
    state) and `post_scroll`. The scroll uses the non-variadic `CGEventCreateScrollWheelEvent2`; ctypes
    cannot call variadic C functions reliably on Apple Silicon.
  - Also `warp_cursor` and `key_pressed`.
  - Every event gets explicit flags, so a modifier the user is physically holding never leaks into a
    macro's keys.
- **`MacForegroundInput` (`app/system/mac/input.py`).**
  - It subclasses `ForegroundInput`, keeping the typing loop, the hover glide before clicks and the
    focus-skip notifications. Only the OS calls are replaced.
  - **Before each key, character or click:** the target CGWindowID must be frontmost.
  - **Refocusing:** same backoff as Windows; it never fights the launcher's own window.
  - **Releases:** key-ups and button-ups are always sent.
  - **Coordinates:** client points sit below the 28 pt title bar.
  - **Held keys and buttons:** held modifiers become event flags; moves while a button is held are
    sent as "dragged" events.
  - **Sessions:** batch and single sessions restore the front window, the cursor and minimized
    windows, like Windows.
- **Background mode:**
  - On Mac the Mode box offers only Foreground, and its tooltip says why.
  - A macro saved as Background (e.g. made on Windows) still runs, in Foreground. The engine converts
    only its per-run copy, so the saved macro and the macro file are untouched.
- **Engine and UI:**
  - Target lookup works with `MacUtils`; "Active Roblox" uses the frontmost window and never falls
    back to another one.
  - Recording targets the frontmost Roblox window.
  - Starting a macro without Accessibility permission is refused with the reason, shown once in full
    together with macOS's prompt.
- **Hotkeys (`app/system/mac/hotkeys.py`).**
  - A listen-only `CGEventTap` for key-down, matched with the same rules as Windows: exact modifiers;
    the relaxed Emergency-Stop aliases (+Alt/Ctrl/Shift, never +Command); `MOD_NOREPEAT` ignores
    auto-repeat.
  - Command = Win key, Option = Alt.
  - Without Input Monitoring permission nothing registers. The status bar shows how to grant it
    instead of "keys in use", and macOS's prompt is requested once.
  - **Difference:** a listen-only tap does not consume the key, so the hotkey also reaches the
    frontmost app.
- **Recorder and point picker (`app/system/mac/input_recorder.py`).**
  - Tap events are translated to the Win32 message and VK codes that the shared `RawEventConverter`
    already handles, so filters, timing and coordinates follow the tested Windows rules, and recorded
    macros are the same format.
  - **Events marked injected:** this process's own posted events (sender PID = ours).
  - **Recording:** listen-only tap (Input Monitoring).
  - **Pick point:** active tap, so the pick click and Esc never reach Roblox (Accessibility).
- **Degraded:**
  - Waiting for hotkey keys to be released before step 1 is skipped on Mac.
  - Flags are explicit, so held hotkey modifiers cannot leak anyway.
- **Tests (mock only): `tests/test_mac_input.py`, 21 tests.**
  - Focus gating, launcher protection, modifier flags, always-release.
  - Click mapping and drag events, Unicode/surrogates, session restore.
  - Hotkey matching rules and the permission path.
  - Event translation, recording through the converter, picking and Esc.
  - Background → Foreground per run, "Active Roblox" on Mac, the macro permission refusal.
  - **Not executed:** the ctypes tap and post functions (they need macOS).

**Manual checks on a Mac (Phase 5):**
1. Grant Accessibility and Input Monitoring to the app that runs the launcher; restart it.
2. Global hotkeys on: F6/F7/F9/F10 act on Roblox. On laptops press fn+F-key, or turn on "Use F1, F2, etc.
   keys as standard function keys". Emergency Stop works while a macro holds Shift.
3. Revoke Input Monitoring and toggle hotkeys. Expect the permission message, not "keys in use".
4. Record a macro (F11) with keys, a click and the mouse wheel. Replay it: Roblox receives the keys and
   clicks at the same spots, and focus and cursor return afterwards.
5. Type text with Thai characters and an emoji in a Text step. Expect exact text in Roblox chat.
6. Pick Point: the click is captured and does not click in-game; Esc cancels.
7. Open a macro saved as "Background (Experimental)": it runs in Foreground, and the macro file still
   says background.

Phase 5 tests: full suite 516 OK (`test_mac_input.py` adds 21).

### Phase 6 — done (2026-12-11): monitor, folder permissions, docs

- **`MacSystemMonitor` (`app/system/mac/monitor.py`).** Same API as `SystemMonitor`.
  - Total memory: `/usr/sbin/sysctl -n hw.memsize`.
  - Used memory: active + wired + compressed pages from `/usr/bin/vm_stat`, close to Activity Monitor's
    "Memory Used".
  - CPU: `/bin/ps -A -o %cpu=` (whole machine) and `ps -o %cpu=,rss= -p PID` (one client). Both are
    divided by the core count, as on Windows. `ps` values are smoothed by macOS over recent seconds,
    not an exact 2 s interval: **degraded**.
  - CPU temperature: no public macOS API (it needs SMC access as root). The monitor reports
    `has_cpu_temperature = False` and the provider "unavailable", so the window hides the CPU TEMP card
    and never polls it.
  - The window's Trim button is hidden (see "Decisions").
- **Folder permissions (`app/system/mac/folder_perms.py`).** Same API as `folder_acl`.
  - **What counts as write access by others:** the group or other write bit, or an item owned by
    another user (who could change its mode). root is not reported (it is the macOS equivalent of
    SYSTEM/Administrators).
  - **"Restrict now":** still offered only after the startup warning, then a confirmation dialog.
    Folders become `700`, files keep only their owner bits (`600`, or `700` for executables).
  - **Symlinks:** never followed.
  - **Refused:** `/`, top-level folders and the home folder itself.
  - **After the change:** the whole tree is checked again.
  - **Undo:** `chmod -R u+rwX,go+rX "<folder>"`, shown in the dialog.
  - **Not covered:** macOS ACL entries (`chmod +a`, visible with `ls -le`); the standard library cannot
    read them.
  - The warning wording comes from the backend (`TEXTS`). The Windows strings moved unchanged into
    `_WINDOWS_FOLDER_TEXTS` in `tools.py`.
- **README section.** The repo has no README, and the task limits edits to `app/`, `tests/`, `docs/` and
  launcher files. The macOS section is therefore [`docs/macos.md`](macos.md): install, start,
  permissions, data location and the differences table. Link it from a README if one is added.
- **Tests (mock only): `tests/test_mac_system.py`, 14 tests.**
  - vm_stat parsing, memory, CPU per core, full command paths, temperature hidden, missing tools.
  - Loose-bit and foreign-owner detection, the tree scan, chmod results, foreign-owned items reported,
    top-level/home refused, the undo command.
  - Mac wording vs. unchanged Windows wording of the folder warning.

**Manual checks on a Mac (Phase 6):**
1. Window > Resource Monitor with Roblox running: system CPU/RAM look like Activity Monitor (RAM within
   ~1 GB); the Roblox row shows CPU % and RAM; there is no CPU TEMP card and no Trim button.
2. Copy the project to a test folder, run `chmod 775` on it, and start the launcher from there.
   Expect the folder warning ("Other user accounts on this Mac (group staff)").
   - Choose "Restrict now" and confirm.
   - `ls -la` shows `drwx------` for folders and `-rw-------` / `-rwx------` for files.
   - The undo command from the dialog restores read access.

## Decisions (from the user)

The task says to stop and ask before dropping a feature that is impossible on Mac. Multi-Roblox
(pre-authorized: greyed out with the reason) and Background macros (the brief said to hide them) were
decided in the brief.

**Decided 2026-12-11: hide all three on macOS** (the user: "ซ่อนทั้ง 3 อย่าง", "hide all 3").

1. **Trim RAM.** macOS has no API to trim another app's memory; the kernel manages it with
   compression and swap.
2. **Error 773 fix.** The Windows fix holds an exclusive lock on Roblox's cookie file. macOS file locks
   are advisory, so Roblox would ignore it, and the cookie store has a different layout.
3. **FPS cap / graphics / FFlags.** On Mac these would be written inside the signed `Roblox.app`
   bundle. That may be refused, and Roblox updates replace the files.

### Decision applied — hidden on macOS, Windows unchanged

- **Hidden controls:**
  - **Settings:** the whole "Performance Profile" section (its profiles only set FPS/graphics/mute and
    the 10-minute Trim), the whole "FPS Cap, Low-Graphics & FFlags" section, and the "Error 773 File
    Lock" checkbox, Retry Lock button and status.
  - **Watcher:** the "Trim RAM (F4)" button (the other five tool buttons close the gap), "Auto-Trim on
    Launch", and the 10-minute "Trim RAM". The section is titled "Window Manager", and the hotkeys
    label leaves out F4.
  - **Header:** the FPS pill, also after leaving Mini mode.
  - **Resource Monitor:** the Trim button.
  - **Hotkeys:** F4 is not registered, and the status text says "F6–F10".
- **Never run on Mac**, even with a settings file made on Windows that has these options on:
  - At startup `_apply_platform_limits()` switches off `fix_773`, `auto_trim`, `auto_trim_10m`,
    `fps_enabled`, `low_gfx` and `mute_volume`, and clears `custom_fflags`.
  - `prepare_launch_environment()` skips the 773 lock and returns before any `ClientSettingsPatcher`
    call. `run_post_launch_tasks()` never trims.
  - The handlers `_toggle_773_fix`, `_retry_773_lock`, `_apply_profile`, `_apply_fflags_now`,
    `_reset_fflags_now` and `_rescan_roblox_version` return at once. `_trim_ram` returns the reason
    (Phase 4).
- **How it works.**
  - `MacUtils.unsupported_features` gains `"fflags"`. A new `theme.hide_unavailable(widget, reason)`
    removes a packed or gridded control; for an empty reason it changes nothing.
  - The F4 filter is a module function, `launcher_hotkeys(win_utils)`.
  - On Windows `feature_unavailable()` returns "" everywhere, so every widget, string, hotkey and launch
    step is unchanged.
- **Tests:** `tests/test_mac_hidden_features.py` (10 tests). It builds the real app with `MacUtils` (fake
  window server) and a Windows-made settings file with every option on. It checks:
  - the settings are switched off;
  - none of the controls are shown (Settings, Watcher, header pill after Mini mode, Resource Monitor);
  - the handlers never call `ClientSettingsPatcher` or the 773 lock;
  - F4 is not bound;
  - launch skips the 773 lock and FFlags, and post-launch never trims.

## Consolidated manual checklist (real Mac)

Do this once, in order. Every item comes from the per-phase lists above; each list says what to expect.

1. **Setup.** Install Python from python.org, run `chmod +x "Roblox Multi-Launcher.command"`, then
   double-click it (Phase 3 #1).
2. **Phase 2 list:** Keychain protection, single instance, add account via browser, launch.
   Then the hidden-features check at the end of this list.
3. **Phase 3 list:** fonts, Cmd shortcuts with the Thai layout, Cmd+1…5, right-click, scrolling, key
   capture.
4. **Phase 4 list:** Accessibility prompt, arrange/minimize/restore, Anti-AFK, status and Close,
   disconnect detection, greyed-out settings.
5. **Phase 5 list:** Input Monitoring, hotkeys, recording and replay, Unicode text, Pick Point, a
   Background macro running in Foreground.
6. **Phase 6 list:** Resource Monitor, folder warning and restrict/undo.
6a. **Hidden features.** Copy a Windows `accounts.enc.json` with "Error 773 File Lock", FPS Cap and
    Auto-Trim on into the data folder (an unencrypted test file only). Start the app and expect:
    - no Performance Profile, FFlags or 773 controls in Settings;
    - no Trim controls in Watcher or the Resource Monitor, and no FPS pill in the header;
    - F4 does nothing;
    - launching writes nothing into `Roblox.app`.
7. **Report back:** any crash (with `error.log` from the data folder, after checking it holds no
   secrets), and every item that behaved differently.

**Commit note:** the `.command` file must be executable in git. At commit time run
`git update-index --chmod=+x "Roblox Multi-Launcher.command"`. `.gitattributes` keeps it LF.

**Final check (2026-12-11):**
- Full suite: 530 tests OK. That includes the goldens, `test_mac_input.py` (21 tests) and
  `test_mac_system.py` (14 tests).
- Off-screen PrintWindow screenshots, 3 runs. Macros, Accounts and Servers equal the before-tree hash
  in every run; Watcher and Settings in 2 of 3. The two odd images differ only in the nav button row,
  the half-painted tab-switch frame seen in every phase.
- Line endings of all changed files match the base.

**Check after hiding the three features (2026-12-11):**
- Full suite: 540 tests OK (English layout), goldens included.
- Off-screen PrintWindow screenshots, 3 runs: every tab equals the before-tree hash in runs 1–2. Run 3
  has one Watcher variant that differs only in the nav button row (the usual tab-switch frame).
- Line endings: all match the base.

## Fixes after the first run on a real Mac (2026-12-11)

The user reported: buttons all white/grey, and adding an account did not work.

1. **Button colors.**
   - **Cause:** Aqua draws `tk.Button` natively and ignores `bg`/`activebackground`.
   - **Fix:** `theme.FlatButton(tk.Label)` replaces it on macOS only (`USE_FLAT_BUTTONS`).
     `ButtonWidget(...)` is `tk.Button` on Windows and `FlatButton` on macOS. It is used by `make_btn`,
     the nav tabs, the Mini button and the account rows' ▶ button, which were all the `tk.Button` sites.
   - **FlatButton behaviour:**
     - **Options:** takes the same options, `command` included (`configure`/`config`/`cget`/`[]`), and
       has `invoke()`.
     - **Clicks:** pressed look = `activebackground`; fires on release over the button; dragging off
       cancels; disabled ignores clicks; Space/Return fire it when it has focus.
     - **Bindings:** on its own bindtag, so `disable_unavailable()` (which unbinds `<Enter>`) can't break
       clicks. `set_btn_colors`, `set_busy` and the hover shading work unchanged.
   - **Checkboxes** (`tk.Checkbutton`) stay native: their indicator is Aqua's. The user reported only
     buttons. Manual check below.
   - ttk widgets already use the "clam" theme, which honours colors.
2. **Add account.**
   - **Most likely cause:** Python from the python.org installer has no root certificates until
     "Install Certificates.command" is run. Every HTTPS call to Roblox then fails with
     `CERTIFICATE_VERIFY_FAILED`. The browser login gets the cookie but can never verify it, so after
     5 minutes it ends with "could not be verified". The same failure empties presence and the server
     list, and breaks the manual cookie dialog.
   - **Fix (`app/system/mac/certs.py`, stdlib only):**
     - when Python's default context has no CA certificates, the roots are read from Apple's system
       root store with `/usr/bin/security find-certificate -a -p …/SystemRootCertificates.keychain`;
     - verification stays on: `CERT_REQUIRED` and hostname checks;
     - `roblox_api._build_opener()` adds that context on darwin only; on Windows the opener is built
       exactly as before.
   - **Reviewed and correct already:**
     - the browser finder's `Contents/MacOS/<binary>` paths;
     - `--inprivate` for Edge, `--incognito` for Chrome/Brave;
     - the browser starts via `Popen` of the binary itself (not `open -a`, which would hand off to a
       running browser and lose `--user-data-dir` and the debug port);
     - DevTools requests bypass proxies and are checked to be loopback on our port;
     - cleanup ends the process and deletes the temporary profile;
     - the Keychain save (full path, key read back after it is created).
   - **Follow-up report.** Edge on a real Mac: sign-in works, but the account is not added, and the
     button still says "✕ Cancel". So DevTools connected and the wait never saw a verified cookie.
     Three causes, each fixed:
     1. **Certificates** (above). Verification fails, and the wait retries until the 5-minute timeout.
     2. **Wrong tab.**
        - Edge/Chrome with a fresh profile can list a new-tab/welcome page before the
          roblox.com/login tab, and the login attached to that page. A page socket only sees its own
          tab's cookies, and InPrivate is a separate context. The browser socket doesn't help either:
          `Target.getBrowserContexts` may not list the InPrivate context.
        - **Fix (macOS only, `_PREFER_ROBLOX_TAB`):** on each poll, while not on a roblox.com tab, the
          login re-reads `/json/list` and moves to the roblox.com tab once it exists. It uses the
          existing loopback-and-our-port check, and a real host check (`*.roblox.com`, so
          `roblox.com.evil.example` doesn't count).
        - **Why not Windows too:** the Windows flow is pinned by `tests/golden/browser_login.json`, whose
          random cases include `about:blank` picks. Turning this on there changes those recorded
          calls, so it needs the user's OK and a golden regeneration.
     3. **A failed save after sign-in.**
        - `_save_accounts()` raising (e.g. the Keychain refusing) escaped into Tk: the account was in
          memory but the table wasn't refreshed and nothing was said.
        - **Fix:** the success path moved into `_finish_browser_login()`. A failed save now shows
          "Signed in as X, but the accounts file could not be saved: …", logs a WARNING, and keeps
          the account listed.
        - `_add_account` dropped under 80 lines, so its ratchet entry was removed.
   - **Trace in `error.log`:** a WARNING when the browser login stops (with the reason), and on each
     failed account check after sign-in. Text goes through `error_log.mask_secrets`, and cookie
     values are never logged. These go only to the logger, so the golden is unchanged.
   - **Reviewed, no change needed:**
     - the "stuck Cancel" state: every worker path resets it via `on_error` or the success method;
     - `on_status` from the worker thread: its errors are caught and logged, and `after()` would be the
       same cross-thread Tk call;
     - Edge on Mac gets `--inprivate` (Chromium's `--incognito` also works there; not changed without
       a report).
- **Tests:** `tests/test_mac_first_run.py` (21 tests).
  - FlatButton: options, click/press/drag-off, disabled, a command that disables its button, the
    bindtag surviving `unbind("<Enter>")`, `make_btn` + `set_btn_colors` + `set_busy`; Windows keeps
    `tk.Button`.
  - Certificates: Apple roots loaded only when Python has none, verification still required, full
    path to `security`, the opener on darwin only.
  - Browser command flags and direct binary launch.
  - The bug as reported: the new-tab page is listed first and the roblox.com tab later. The login is
    still found on Mac. On the unchanged Windows flow it times out, with a WARNING. Foreign hosts are
    never used.
  - A new account is added and saved; a failed save is reported and the account stays listed.
  - `test_browser_login_golden` still matches, so the Windows login flow is identical.
  - Also checked once with real Tk events on an off-screen window: press, release, disabled, Space.

**Manual checks on a Mac (first-run fixes):**
1. Every button shows its color: blue "+ Add", green "Launch", red "Close All", purple and teal tools,
   and the tabs (the active tab is highlighted). Hover lightens a button, pressing darkens it, and
   greyed-out buttons don't react.
2. Checkboxes: the labels are readable on the dark background.
3. With Edge (and once with Chrome), without having run "Install Certificates.command": click
   "+ Add" and sign in. Expect:
   - the login window closes and the account is added within a few seconds;
   - presence shows in the list.

   If not, send the last "Browser login" lines from `error.log`. They say where it stopped, without
   cookie values.

## Second round of real-Mac fixes (2026-12-11, recorded 2026-12-12)

These were made after the first-run fixes above but were not written down at the time. Some reached
the Mac in `mac-port.zip` (17:12); the ones marked **after the zip** did not.

1. **Roblox processes not found (BSD `ps`).**
   - `ps -o pid=,ppid=,comm=` on macOS treats everything after the first `=` as `pid`'s header, so only
     PIDs came back. Each column now has its own `-o` flag, and `-ww` stops long `Roblox.app` paths
     being cut at 79 columns when the output is a pipe. Same rule in `MacSystemMonitor`.
   - **After the zip:** some macOS versions print `comm` as `<path> (RobloxPlayer)` or `(RobloxPlayer)`.
     `_clean_ps_comm()` strips that before the name check; `/tmp/evil/NotRobloxPlayer (Roblox)` is still
     refused.
2. **Close on a row whose client wasn't matched (single-instance fallback).** On Mac the account ↔
   process match can miss (no CrashHandler command line). If a row was launched from here and
   nothing matched, `LaunchMixin._mac_unowned_pids()` picks the Roblox PIDs that no *other* account
   owns (by PID, log or user id), children of owned PIDs included. Windows never takes this path
   (`is_mac` only).
3. **Anti-AFK.**
   - Roblox on another Space or in full screen is missing from `AXWindows` until it is activated.
     Such PIDs are activated through `set_frontmost` first, then Esc is sent (`_afk_other_space_pid`).
   - Esc is held 35 ms (more than two frames at 60 FPS) so Roblox's input poll registers it.
   - A 28 pt AppKit title-bar helper window in front of the game no longer hides the game window
     from `foreground_window()`.
   - **After the zip:** Metal full-screen windows can sit above layer 0, so the window server reports
     another app in front. `_is_window_frontmost()` then asks Accessibility (`AXFrontmost`, new
     `quartz.is_frontmost`). A quartz without it never guesses.
   - **After the zip:** a running Roblox PID that neither CGWindowList nor AXWindows lists (hidden app)
     is also activated, but only when no macro is running (`_afk_fallback_pids`; a PID without a
     window id is never disturbed during a macro).
   - **After the zip:** if Roblox runs but no window got Esc, `last_afk_note` says so with the PIDs
     and points to Accessibility; "Every 10 min" shows it instead of a silent 0. It is reset on every run.
4. **After the zip: frameworks.** `quartz._load_framework()` tries `ctypes.util.find_library` first, then
   the `Versions/A` paths (and CoreGraphics inside ApplicationServices for older macOS). If none load,
   `window_control_problem()` shows "macOS Quartz/Accessibility could not load: …" instead of the
   Accessibility advice, and logs the reason.
5. **Windows unchanged (2026-12-12 review).** `_no_window_clients_msg()` had started scanning Roblox
   processes before checking the (always empty on Windows) permission problem. The order is restored,
   so Windows does no extra scan; a test pins it. The periodic note is read only when it is a string,
   so a mocked backend can't produce "Every 10 min: <MagicMock …>".

**Tests (mock only):** `tests/test_mac_windows.py` gains the full-screen `AXFrontmost` fallback,
hidden-PID Anti-AFK (with and without a running macro), the refusal note, the framework-load message,
`_load_framework` order and failure, and the Windows no-scan check. The `ps` suffix cases were already
there. `tests/test_mac_first_run.py`: the certificate test borrowed the first Windows root, which can
be a legacy certificate OpenSSL doesn't count as a CA; it now picks one that is.

**Manual checks on a Mac (second round):**
1. Roblox in full screen (green button) on its own Space, the launcher on the desktop: Watcher > Anti-AFK
   > "Run now". Expect a switch to Roblox, Esc presses, and a switch back.
2. Hide Roblox (Cmd+H), then "Run now" again. Expect the same.
3. Remove Accessibility for Terminal/Python, restart, "Run now" with Roblox running. Expect the
   Accessibility explanation, not "Anti-AFK 0".
4. Launch an account, then Close on that row. Expect only that client to close.

## Code review fixes (2026-12-12)

From the review of commit `03ce10b`. Windows paths are unchanged; the goldens still pass.

1. **Macros and the recorder in Metal full screen.** `MacUtils._is_hwnd_focused()` (used by
   `MacForegroundInput` and the recorder) only compared with `foreground_window()`, which can name
   another app when the game sits above layer 0, so macros would skip every step as "focus refused".
   It now also accepts the window when it is on screen and its app is frontmost (`AXFrontmost`), the
   same rule Anti-AFK uses (`_app_frontmost()`, shared). Another window of the same app in front, an
   off-screen window, a quartz without `is_frontmost` or an AX error still count as not focused.
2. **Real error instead of "grant Input Monitoring".** `quartz.EventTap._run()` raised before setting
   `_ready` when the frameworks failed to load, so `start()` waited out its timeout and the hotkeys and
   recorder blamed the permission. Setup is now in `try/finally`: `_ready` is always set and the reason
   is kept in `tap.error` (and logged). The `OSError` from `listen_allowed()` is kept too.
   `quartz.tap_problem()` turns either into "Global hotkeys / Recording could not start: macOS Quartz
   could not load: …"; a refused tap with no error still shows the permission advice. New
   `quartz.load_error()`; `available()` uses it.
3. **No Xcode dialog from the launcher.** `/usr/bin/python3` is a stub until the Command Line Tools are
   installed, and running it pops up an install dialog. `Roblox Multi-Launcher.command` now tries it
   only when `/usr/bin/xcode-select -p` succeeds. Still LF and executable (100755).
4. **Startup not held up by certificates.** `roblox_api` built its opener at import, and on macOS that
   can run `/usr/bin/security` (up to 15 s). On macOS `_OPENER` now starts as `None` and `_opener()`
   builds it once, under a lock, on the first request (normally a background thread). Windows still
   builds it at import, as before.

**Tests (mock only):** `tests/test_mac_windows.py` (full-screen focus rules, `EventTap` load failure
returns at once with `error`, `tap_problem`/`load_error`), `tests/test_mac_input.py` (keys reach a
full-screen window; hotkeys and recorder report a load failure or `tap.error`, then the permission
advice again once it is only the permission), `tests/test_mac_ui.py` (the stub is tried only after the
`xcode-select` check), `tests/test_mac_first_run.py` (Windows builds the opener at import; as darwin
nothing is built at import and racing first requests build it once).

**Manual checks on a Mac:**
1. Roblox in full screen (green button): run a macro with "Active Roblox". Expect the steps to run,
   not "focus refused".
2. On a Mac without Command Line Tools and without python.org/Homebrew Python, open the `.command`.
   Expect the python.org alert, no "install developer tools" dialog.
3. Start the app: the window should appear at once, also on a first run.

## Launcher closed when a macro stopped (2026-12-12)

**Report from the Mac:** stopping a macro, with the Stop button or a hotkey, closed the launcher.

**Cause:** when a macro run ends, `MacForegroundInput` gives focus back to the window that was in front
before it started, which is usually the launcher itself. `MacUtils.focus_window()` did this with
Accessibility (`AXFrontmost`, then `AXMain` / `AXFocused` / `AXRaise` on the launcher's own Tk window)
from the macro's worker thread. AppKit answers AX requests aimed at our own process on the Tk main
thread, behind Tk's back, and that can kill the process with no Python error (nothing in error.log).
Anti-AFK "Run now" handed focus back to the launcher the same way (`AXFrontmost` only).

**Fix:**
- New `quartz.activate_process(pid)`: Process Manager activation only (`GetProcessForPID` +
  `SetFrontProcessWithOptions`), no Accessibility.
- `MacUtils._activate_app(pid)`: our own PID uses only `activate_process`; any other app keeps
  `set_frontmost`. `focus_window()` on a launcher window only activates the app;
  `set_window_minimized()` refuses the launcher's windows; Anti-AFK hands focus back through `_activate_app`.
- **crash.log (macOS only):** `error_log.enable_native_crash_log()` turns on `faulthandler`, so a crash
  in native code writes every thread's Python stack to `crash.log` next to error.log (stacks only, no
  values; restarted once over 256 KB). Windows does not turn it on.

**Tests (mock only):** `tests/test_mac_windows.py` (launcher refocus without AX, with and without
`activate_process`; Anti-AFK hand-back), `tests/test_mac_input.py` (a macro session ending gives focus
back to the launcher without AX), `tests/test_error_log.py` (a forced segfault in a child process
leaves its stack in crash.log; size limit; only `darwin` turns it on).

**Manual checks on a Mac:**
1. Run a macro from the launcher, then press Stop. Expect the launcher to stay open and come to the front.
2. Run it again and stop it with the Play/Stop hotkey while Roblox is in front. Expect the same.
3. If it still closes: send `crash.log` from the data folder (it holds Python stacks only).
