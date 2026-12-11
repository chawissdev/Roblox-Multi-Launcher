# Security audit — Roblox-Multi-Launcher

Date: 2026-12-10. Phase 0 of the security plan: code review only, no code changes.

## Summary

| # | Finding | Severity | Proposed phase |
|---|---|---|---|
| S1 | ✅ The right-click "Copy" menu copies the real value of hidden fields (cookie, master password) | Med | 1 |
| S2 | ✅ A failed Roblox launch writes the auth ticket into the Activity Log | Med-Low | 1 |
| S3 | ✅ Secret masking only covers `error.log`, and misses tickets, CSRF tokens and some cookie forms | Med-Low | 1 |
| S4 | ✅ `.gitignore` does not cover `accounts.enc.json.tmp` or the recovery `.bak` files | Low | 1 |
| S5 | ✅ A redirect would carry the `.ROBLOSECURITY` cookie to whatever host it points at | Med | 2 |
| S6 | ✅ The login browser's debug port allows any origin; the port and debug URL are not checked | Med | 2 |
| S7 | ✅ Place, server and job IDs are not strictly checked (non-ASCII digits, unchecked API values) | Low | 2 |
| S8 | ✅ PowerShell is started by bare name; RAM trim falls back to full process access | Low | 2 |
| S9 | ✅ Changing the master password: no current-password check, no confirmation, no minimum length; one typo locks you out | Med | 3 |
| S10 | ✅ PBKDF2 has 200k rounds and a 64-byte output, so the attacker does half the app's work per guess; the file has no version field | Low-Med | 3 |
| S11 | ✅ Code and data share a folder that every signed-in user of this PC can modify | Med (single-user PC: Low) | 4 |

**Overall:** I found no High-severity issue.
- **Data at rest:** cookies are always encrypted, with DPAPI or with the master password.
- **Network:** every API call goes to a hardcoded `https://*.roblox.com` address with certificate checks on, and every call has a timeout.
- **Code execution:** nothing runs through a shell, `eval` or `pickle`.

The weak spots are where secrets leave the app (S1–S4), a few network and process edge cases (S5–S8), master-password handling (S9–S10), and folder permissions (S11).

## How it was reviewed

- I read the code under `app/` and traced every place a cookie, master password, derived key, auth ticket or CSRF token goes. I also covered every outbound HTTP call, every external process and every Win32 process-access call.
- I checked the key points by hand in the code.
- I checked the folder's permissions with `icacls` (read only).
- I did not open `accounts.enc.json`, `macros.json` or any other real data file, and I did not log in to any account or launch Roblox.

## Findings

### S1 — "Copy" reveals hidden fields (Med)
- **Where:** `app/ui/clipboard.py:81-88`. The menu's copy action calls `entry.get()`, which returns the real text even when the field shows `*`:
  ```python
  if entry.selection_present(): text = entry.selection_get()
  else: text = entry.get()
  entry.clipboard_append(text)
  ```
- **Affected fields:** the hidden cookie field (`app/ui/dialogs/account_dialog.py:153-156`) and every `make_entry` field, including the master-password prompt (`app/ui/dialogs/input_dialog.py:41-43`, `app/ui/theme.py:373`).
- **Why it matters:** Tk's own Ctrl+C on a hidden field copies only asterisks; this menu bypasses that. The clipboard is never cleared afterwards, and Windows clipboard history (Win+V) or cloud clipboard sync can keep the secret.
- **Fix:** leave out (or disable) Copy and Cut when the field is hidden. Paste and Select All stay.

### S2 — The auth ticket can reach the Activity Log (Med-Low)
- **Where:** `app/core/roblox_api.py:407-419` builds `roblox-player:1+launchmode:play+gameinfo:{ticket}+…` and calls `os.startfile(uri)`. If that fails (for example, Roblox is not installed), Python's error message contains the whole URI.
- **Logged by:** `app/ui/controllers/launch.py:227` (`self._set_status(f"Error on {uname}: {e}", log=True)`) and `app/ui/controllers/watcher.py:282`.
- **Why it matters:** the Activity Log has "Copy all". The ticket is short-lived and single-use, but it is a login credential.
- **Fix:** catch the `OSError` and raise a new one without the URI.

### S3 — Masking covers too little (Med-Low)
- **Where:** `app/core/error_log.py:23-38` `mask_secrets` is only applied to `error.log`. `_append_log` (`app/ui/main_window.py:781`), `_set_status` (`:856`) and toasts show text as is.
- **Patterns covered today:** the `_|WARNING:-DO-NOT-SHARE…` cookie prefix, `.ROBLOSECURITY=…`, and quoted `'cookie': '…'` / `'password': '…'`.
- **Missing patterns:** `gameinfo:` tickets, `X-CSRF-TOKEN` values, the `cookie=…` / `password=…` keyword form, and a cookie pasted without its warning prefix.
- **Fix:** add these patterns, and mask once inside `_append_log` / `_set_status` / the toast path so every caller is covered.

### S4 — Recovery files are not ignored by git (Low)
- **Where:** `.gitignore` has `accounts.enc.json` and `*.enc.json`. Neither matches `accounts.enc.json.tmp` (`app/core/storage.py`, atomic save) or `accounts.enc.json.<corrupt|unreadable>-<time>.bak` (`app/ui/controllers/accounts.py:205-206`).
- **Why it matters:** a backup is only as protected as the file it was made from. A damaged legacy plain-text file would be kept with plain-text cookies, and `git add -A` would pick it up. Neither file has ever been committed.
- **Fix:** add `accounts.enc.json.*`.

### S5 — Redirects can carry the cookie elsewhere (Med)
- **Where:** `app/core/roblox_api.py:25-31` sets the `Cookie` header by hand and calls `urllib.request.urlopen`.
- **Why it matters:** urllib's default redirect handling copies all headers except Content-Length and Content-Type to the new address. That includes another host, or a downgrade from https to http. No Roblox endpoint does this today, but nothing would stop it.
- **Fix:** use one opener whose redirect handler follows only `https` redirects to `roblox.com` / `*.roblox.com`.

### S6 — Login browser debug port (Med)
- **Where:** `app/core/cdp_login.py:221-279`. The login browser runs with `--remote-debugging-port` plus `--remote-allow-origins=*` (`:242`).
- **What is fine:** the port is bound to localhost only, and the temporary profile is deleted afterwards (`:424-430`).
- **Problems:**
  - `*` turns off the browser's origin check on the debug websocket. Our own client sends no Origin header, so it does not need the flag.
  - The port is found by binding and then releasing it. Another local program could take it in between, and the `webSocketDebuggerUrl` it returns (`:264-279`) is used without checking that the host is `127.0.0.1`.
  - If the app is killed during login, `%TEMP%\rbx_login_*` stays behind. Nothing cleans old ones up.
- **Inherent part:** while the login window is open (up to 300 s), any program running as you could connect and read the cookie. That is how this login method works.
- **Fix:**
  - remove the flag;
  - accept only a localhost debug URL on our port;
  - at startup, delete stale `rbx_login_*` folders.

### S7 — Loose ID checks (Low)
- **Where:** `app/core/roblox_api.py:163,180,238,282`. `isdigit()` and `\d` accept non-ASCII digits (for example `"١٢٣"` or `"²"`). `place_id` read from API responses (`:89`, `:121-123`) is used without a check. Job IDs are not checked against the UUID format.
- **Impact:** every value is percent-encoded before it goes into the `roblox-player:` URI, so nothing can break out of a field. The worst case is a malformed launch URL.
- **Fix:** check IDs with ASCII-only `[0-9]{1,20}` and job IDs with a UUID pattern; show a clear error otherwise.

### S8 — Process launching and process access (Low)
- **PowerShell:** `app/system/monitor.py:192` starts `"powershell"` by bare name. It uses a list and fixed scripts, but Windows searches the app's folder and the current folder before System32. **Fix:** use the full path under `%SystemRoot%\System32\WindowsPowerShell\v1.0\`.
- **RAM trim:** `app/system/win_utils.py:667`. If opening Roblox with limited rights fails, RAM trim retries with `OpenProcess(0x1F0FFF)` (all access). **Fix:** drop the fallback; the limited rights are enough.

### S9 — Changing the master password (Med)
- **Where:** `app/ui/controllers/tools.py:283-300`.
- **Problems:**
  - It does not ask for the current password.
  - It does not ask for the new password twice.
  - There is no minimum length.
  - It sets `self.master_password = pw` before the save succeeds.
  - Creating the first password (`app/ui/controllers/accounts.py:117-125`) has the same gaps.
- **Why it matters:** one typo means the file is encrypted with a password nobody knows. Anyone at an unlocked PC can change the password.
- **Fix:**
  - ask for the current password (compared with `hmac.compare_digest`) and for the new one twice;
  - require at least 8 characters for a new password;
  - switch to the new password only after the save succeeds.

### S10 — Key derivation and file format (Low-Med)
- **Where:** `app/core/crypto.py`. PBKDF2-SHA256 with 200,000 rounds; OWASP currently recommends 600,000.
- **Imbalance:** `dklen=64` with SHA-256 makes the app run PBKDF2 twice (~110 ms). An attacker only needs the first 32 bytes to test a guess, so the second run costs them nothing.
- **No version:** the file has no version field, so the settings cannot be changed later without guessing.
- **What is fine:** the cipher (SHA-256 counter-mode keystream plus HMAC) uses encrypt-then-MAC, `compare_digest` and a fresh random nonce on every save.
- **Fix:**
  - write format v2 with `v`, `kdf` and `iter` fields: 600k rounds, a 32-byte master key, and enc/mac keys split off it with HMAC;
  - cap the round count when reading, so a tampered file can't hang the app;
  - keep reading old files, and rewrite them as v2 on the next save.

### S11 — Folder permissions (Med; Low on a PC only you use)
- **Where:** `app/config.py:7,26`: `DATA_DIR` defaults to `BASE_DIR`, the project folder. `accounts.enc.json`, `macros.json` and `error.log` sit next to `app/*.py`.
- **Permissions:** `icacls` shows `NT AUTHORITY\Authenticated Users:(I)(M)`, inherited from `C:\`.
- **Why it matters:**
  - Other people who sign in to this PC can't decrypt the DPAPI file.
  - They can change `app/*.py`. That code then runs as you on your next launch, after the accounts are unlocked.
  - They can also copy a password-protected file to guess the password offline.
- **Chosen fix:** keep the folder where it is. At startup, check its permissions by SID, so the check does not depend on the Windows display language. If other users can write to it, offer to restrict it to you, SYSTEM and Administrators. Nothing changes until you click and confirm.

## Documented only (no code change planned)

- **Ticket on Roblox's command line** (`roblox_api.py:407`): any program running as you can read it. The official launcher works the same way.
- **Secrets stay in memory for the session** (`master_password`, the cached key, cookies in `self.accounts`): Python strings can't be wiped reliably, and there is no lock feature to clear them for.
- **Cookie sent to public lookups** (servers, presence, username → id; `_get_any_cookie()` in `launch.py:24-29`): these all go to roblox.com over HTTPS. Changing this can't be tested against the real API without real accounts, and S5 removes the leak path.
- **Single-instance lock name** (`app/system/single_instance.py`): another program running as you could take the mutex name first and stop the app from starting. This is a nuisance, not a leak.
- **Crash-handler log paths** (`win_utils.py:900-939`): log folders are taken from any process named `robloxcrashhandler.exe`. Only a short disconnect reason is ever shown.
- **Plain legacy files are accepted silently** (`storage.py`, `accounts.py:161-169`): someone who can write the folder could swap in a plain file. S11 closes the write access.

## Progress

### Phase 1 — done (2026-12-10): stop secrets leaking out (S1–S4)
- **S1 Clipboard:** in the right-click menu (`app/ui/clipboard.py`), Copy and Cut are disabled while a field is hidden (`show` is set), and both actions do nothing even if invoked.
  - When the cookie field's Show button is on, Copy works as before.
  - Tk's own Ctrl+C on a hidden field was checked: it copies only `******`.
- **S2 Launch errors:** `RobloxAPI.launch_account` catches the `OSError` from `os.startfile` and raises `OSError("Could not open Roblox (roblox-player protocol): <reason>")` instead.
  - The URI with the ticket is no longer in the message.
  - It uses `from None`, so the original message isn't chained into tracebacks either.
- **S3 Masking:** `mask_secrets` now also hides:
  - `gameinfo:<ticket>`;
  - `X-CSRF-TOKEN` values (header line or dict entry);
  - the `cookie=` / `password=` / `ticket=` keyword form;
  - a cookie body pasted without its warning banner (any hex run of 100+ characters).

  `_append_log`, `_set_status` (`main_window.py`) and `_show_toast` (`tools.py`) mask every message, so all callers are covered. Ordinary messages (place/job IDs, tracker IDs, counts) stay readable.
- **S4 Git:** `.gitignore` has `accounts.enc.json.*`, which covers the `.tmp` save file and the `.bak` recovery backups.
- **Tests:** 10 new tests in `tests/test_secret_leaks.py`. All 323 tests pass.
  - Copy and Cut on a hidden field do nothing, and both are disabled in the menu (the right-click is actually delivered to an off-screen window);
  - Copy works once the field is shown;
  - each new mask pattern, and that ordinary messages are unchanged;
  - the status bar, Activity Log and toast are masked;
  - a failed launch error has no ticket and no chained original;
  - `git check-ignore` covers the new file names.

### Phase 2 — done (2026-12-10): network and process hardening (S5–S8)
- **S5 Redirects (`app/core/roblox_api.py`):**
  - Every request goes through one opener (`_OPENER`) whose `_RobloxOnlyRedirectHandler` follows a redirect only to `https://roblox.com` or `https://*.roblox.com`.
  - Anything else is refused with `URLError`: plain http, `roblox.com.evil.example`, `user@host` tricks, other schemes.
  - `_request` also refuses to attach the cookie to any URL that is not `https://*.roblox.com`.
- **S6 Login browser (`app/core/cdp_login.py`):**
  - `--remote-allow-origins=*` is gone. The command is built in `_browser_command`.
  - DevTools socket URLs (from `/json/version` and `/json/list`, including reconnects) are used only if they are `ws://127.0.0.1` or `ws://localhost` on our own port (`_local_ws_url`, `_page_ws_urls`).
  - `rbx_login_*` folders older than 10 minutes are deleted (`cleanup_stale_login_profiles`). This runs at the start of each login rather than at app startup, so normal startup does no extra disk work.
  - **Manual check** with the real Microsoft Edge (headless, about:blank, temp profile, no account):
    - our client still connects and runs a command without the flag;
    - a handshake carrying `Origin: https://evil.example` gets `HTTP/1.1 403 Forbidden`;
    - the temp profile was removed.
- **S7 IDs:**
  - Place, universe and user IDs must be 1–20 ASCII digits (`_check_id`). This applies to user input (`parse_target`, follow user) and to values read from Roblox responses (share-link `placeId`/`universeId`, universe `rootPlaceId`).
  - A server Job ID must be a UUID (`_check_job_id`).
  - Presence and server-list lookups use the same ASCII check.
  - Invalid values raise a clear `ValueError`, which the launcher shows as the launch error.
- **S8 Processes:**
  - PowerShell is started by its full path (`monitor.powershell_exe()`, under `%SystemRoot%\System32\WindowsPowerShell\v1.0\`).
  - `trim_ram_roblox` no longer retries with `PROCESS_ALL_ACCESS`; `EmptyWorkingSet` only needs the limited rights.
- **Tests:** 16 new tests in `tests/test_network_hardening.py`. They use no network and no real browser. All 339 tests pass.
  - allowed and refused redirects;
  - requests use the guarded opener;
  - the cookie is never sent off Roblox;
  - non-ASCII, too-long and injected IDs are refused, both in input and in API responses;
  - only our local DevTools URL is accepted, and a login never connects to a foreign one;
  - the browser command has no allow-origins flag;
  - stale-profile cleanup only removes old `rbx_login_*` folders;
  - the PowerShell path;
  - RAM trim never asks for full access.

### Phase 3 — done (2026-12-10): master password and file format (S9, S10)
- **S9 Change password (`app/ui/controllers/tools.py` `_change_password`):**
  - If a password is set, it asks for the current one first and compares it with `hmac.compare_digest`. A wrong one changes nothing.
  - The new password is typed twice (`AccountsMixin._ask_new_master_password`). A mismatch or a password under 8 characters (`MIN_MASTER_PASSWORD_LEN`) shows an error and asks again; Cancel changes nothing.
  - Blank still means "use the Windows account instead".
  - The new password becomes active only after the file was saved with it. If the save fails, the old password stays in use and an error says so.
  - Creating the first password (`_load_accounts`, new file) uses the same confirm-twice and minimum-length rules. An existing shorter password still unlocks.
- **S10 File format v2 (`app/core/crypto.py`, `app/core/storage.py`):**
  - Password files are now written as `{"encrypted": true, "v": 2, "kdf": "pbkdf2-sha256", "iter": 600000, salt, nonce, ciphertext, tag}`.
  - PBKDF2-SHA256 produces one 32-byte master key; the encryption and MAC keys are split off it with HMAC (`derive_key_v2`). v1 asked PBKDF2 for 64 bytes, which made the app do two runs while an attacker testing a guess needed only one.
  - Files without `"v"` (v1: 200k rounds, 64 bytes) still open. Right after a successful unlock the file is rewritten as v2 (`needs_upgrade`), and the Activity Log says so.
  - The header is checked before any key work (`kdf_params`): an unknown version or KDF, a non-integer `iter`, or `iter` outside 100 000–5 000 000 makes the file count as damaged, so a tampered file can't make unlocking hang. Changing `iter` within range only makes the MAC check fail.
  - The per-session key cache from the performance round now remembers the format too, so saves still derive the key once per session.
  - **Measured:** key derivation takes 169 ms for v2, against 114 ms for v1. Each password guess now costs an attacker 600k rounds instead of 200k (3× more work).
  - **Compatibility:** once a file is v2, an older build of the app can't open it.
- **Tests:** 16 new tests in `tests/test_master_password.py`, with synthetic passwords in temp folders. All 355 tests pass.
  - v2 header written, a single 32-byte derivation, round trip;
  - a v1 file opens and is rewritten as v2, both in storage and through the unlock flow;
  - a wrong password still raises `ValueError`;
  - a tampered `iter`/`v`/`kdf` is rejected;
  - a wrong current password, a mismatched confirmation, a short password or a failed save changes nothing;
  - a successful change, and switching to Windows protection;
  - no current password is asked for when none is set;
  - first-run confirmation and minimum length.

### Phase 4 — done (2026-12-11): folder permissions (S11)
- **Detection (`app/system/folder_acl.py`, new):**
  - `find_loose_write_access(path)` reads the folder's DACL with `GetNamedSecurityInfoW` and matches by SID, so it works in any Windows language.
  - **Reported:** allow entries that give write rights to broad groups (Everyone, Authenticated Users, Users, Interactive, Guests, Power Users, Anonymous) or to any other user account (`S-1-5-21-*` other than yours).
  - **Write rights:** write data, add subfolder, delete child, delete, change permissions or owner, generic write/all. Inherit-only entries count too, because they reach every file.
  - **Not reported:** you, SYSTEM, Administrators, CREATOR OWNER, services (`S-1-5-80-*`) and app capabilities (`S-1-15-*`).
  - It takes about 1 ms.
- **Restricting (`restrict_to_current_user`):**
  - runs `%SystemRoot%\System32\icacls.exe` (full path, list arguments, no shell): `/inheritance:r /grant:r` full control for you, SYSTEM and Administrators;
  - then `/remove:g … /T` for each broad group and each other account it found, one SID per call, because a group that doesn't exist on this PC (Power Users on Windows 11) makes icacls skip the whole command;
  - **(updated 2026-12-11, review follow-up)** "each other account it found" now means found anywhere in the folder, not only on the folder itself. Before, a grant made directly on one file or subfolder survived, and the check afterwards (which also looked only at the folder) still reported success. Both the scan and the check now walk the whole tree with `find_loose_write_access_tree`, without following symlinks or junctions. A message names where access is left, and items whose permissions can't be read make the result "not fully checked". The start-up warning still checks only the folders themselves, so starting the app stays cheap;
  - then checks again and reports anything still writable;
  - refuses a drive root or a path that isn't a folder.
- **Startup warning (`WindowToolsMixin._check_folder_access`):**
  - 2 seconds after the window opens, the app checks `BASE_DIR`, plus `DATA_DIR` if it is somewhere else.
  - If either is loose, a dark dialog (`ask_choice`) names who can write and where, with three buttons: **Restrict now**, **Not now** and **Don't ask again** (saved as `folder_acl_ignore` in settings).
  - "Restrict now" opens a second confirmation that lists the folders and the undo command. The change runs in a background thread, and the result goes to the Activity Log, or to an error dialog if it fails.
  - Nothing changes without both clicks.
- **The real folder (read-only check, 2026-12-11):** `Authenticated Users` have Modify on the project folder, matching S11, so the warning will appear on the next start. **Claude did not restrict it;** that is the user's choice.
- **Undo:** in a terminal, `icacls "<folder>" /reset /T` puts the inherited permissions back.
- **Tests:** 24 new tests in `tests/test_folder_acl.py`. All 379 tests pass.
  - **Permission changes on temp folders only:** each test asserts it isn't under the project folder and resets afterwards. They cover finding a Modify grant and an inherit-only grant; ignoring read-only grants; restrict cleaning the folder and an existing file with an explicit entry while the current user can still create, read and delete files; and refusing a drive root or a missing folder without running icacls.
  - **The warning flow with mocks:** clean → nothing; "Don't ask again" → saved and skipped next time; "Not now" or close → nothing; "Restrict" → needs confirmation, then restricts; a failure is shown; a detection error is only logged; the settings key round-trips; the dialog returns the clicked key.
  - `tests/__init__.py` turns the startup check off for the test package, so tests that build the real app never open the dialog about the real folder.

## Checked and fine (keep)

- **Storage:**
  - with a master password, the file is encrypted with a PBKDF2 key; otherwise it uses DPAPI, tied to your Windows account, with app-specific entropy and `UI_FORBIDDEN` (`app/core/dpapi.py`);
  - on Windows there is no plain-text fallback: if DPAPI fails, the save fails;
  - legacy plain files are re-saved protected right away;
  - saves are atomic (`.tmp` then `os.replace`), and runtime `_` keys are stripped before saving;
  - a wrong password never replaces the cached key.
- **UI:**
  - the cookie field is hidden by default and has Show/Hide;
  - password prompts use `show="*"`;
  - no copy action on the accounts list copies a cookie;
  - there is no cookie export or import at all.
- **Logs:**
  - `error.log` masks cookie and password values and rotates at 256 KB;
  - tracebacks don't include local variables;
  - API errors keep only the start of Roblox's response, never request headers;
  - CSRF tokens stay in memory only.
- **Network:**
  - every API address is a hardcoded `https://*.roblox.com`;
  - nothing turns off certificate checks;
  - every call has a timeout (15 s for the API);
  - a cookie from browser login is accepted only for `roblox.com` and after a `users.roblox.com/v1/users/authenticated` check.
- **Processes:**
  - no `shell=True`, `os.system`, `eval`/`exec`, `pickle`, `yaml` or dynamic imports;
  - the login browser is started from a list, with a path from Program Files or the registry's App Paths;
  - `terminate_roblox_pids` re-checks that each PID is still `RobloxPlayerBeta.exe` right before killing it;
  - command lines are read with `PROCESS_QUERY_LIMITED_INFORMATION`;
  - closing Roblox's single-instance handles touches only Roblox processes and only the two named objects.
- **Macros:**
  - macro and settings files are plain JSON with type checks;
  - step types come from a fixed allow-list with no command or URL step;
  - foreground playback checks focus first.
- **Recorder:**
  - global hooks run only while recording;
  - keys are kept only while the Roblox target window is in front;
  - injected input is ignored;
  - the hooks are removed when recording stops;
  - global hotkeys use `RegisterHotKey`, not a hook.
- **Git:** `accounts.enc.json` and `macros.json` have never been committed.

## Proposed order

1. **Phase 1 — stop secrets leaking out (S1–S4).** Small changes, the most direct exposure.
2. **Phase 2 — network and process hardening (S5–S8).** Includes one manual check: the login browser on about:blank, without the origin flag, with no account.
3. **Phase 3 — master password and file format (S9, S10).** Changes the file format, so old files must keep reading.
4. **Phase 4 — folder permissions (S11).** The fix only runs when you click; tests use temporary folders only.
