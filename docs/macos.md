# Running Roblox Multi-Launcher on macOS

The same code runs on Windows and macOS. Python's standard library is the only requirement: no
packages to install. The macOS version has **not been tested on a real Mac yet**; see the checklist in
[mac-port-plan.md](mac-port-plan.md).

## Install and start

1. Install Python 3.10 or newer with Tk. The [python.org installer](https://www.python.org/downloads/macos/)
   is recommended. With Homebrew: `brew install python python-tk`.
2. Copy the project folder anywhere in your home folder.
3. Double-click **`Roblox Multi-Launcher.command`**.
   - If macOS says it cannot be opened: right-click it, choose **Open**, then confirm once.
   - If it is not executable (e.g. after unzipping), run `chmod +x "Roblox Multi-Launcher.command"` in
     Terminal.
   - Or run `python3 roblox_multi_launcher.pyw` in Terminal.
4. HTTPS: if your Python has no root certificates (python.org installer without "Install
   Certificates.command"), the app uses the macOS system certificates automatically.

## Where things are kept

- **Your data:** accounts, settings, macros and logs live in `~/Library/Application Support/Roblox Multi-Launcher/`.
- **Without a master password:** the encryption key sits in your login Keychain, under the item
  "Roblox-Multi-Launcher". The accounts file has the same format as on Windows; only how its key is
  protected differs.
- **First Keychain read:** after a Python update, macOS may ask "python3 wants to use your confidential
  information". Choose **Always Allow**.

## Permissions

macOS asks you to allow these for the app that runs the launcher: **Terminal**, or **Python** when
started another way. Open System Settings > Privacy & Security.

| Permission | Needed for |
|---|---|
| **Accessibility** | Arranging / minimizing / restoring Roblox windows, Anti-AFK, running macros, Pick Point |
| **Input Monitoring** | Global hotkeys (F6, F7, F9, F10, F11), recording macros |

The launcher explains what is missing the first time a feature needs it. Restart the launcher after
granting a permission.

## Differences from Windows

| Feature | macOS |
|---|---|
| Multi-Roblox (several clients at once) | **Not available.** Roblox for Mac runs one client per user; the setting is greyed out. |
| Error 773 file lock | Not available (hidden) |
| Trim RAM (button, F4, auto-trim) | Not available (hidden) |
| FPS cap, graphics, FFlags and performance profiles | Not available (hidden): on a Mac they would have to be written inside the signed Roblox app, which Roblox updates replace |
| Background macros | Not available: macros always run in Foreground (macOS sends input only to the frontmost window). Macros saved as Background still run, in Foreground. |
| CPU temperature in Resource Monitor | Hidden (macOS has no public API for it) |
| Shortcuts | Cmd instead of Ctrl (Cmd+C/V/X/A, Cmd+1…5). Command = "Win" and Option = "Alt" in hotkeys. |
| Function keys | On laptops, press fn+F-key, or turn on "Use F1, F2, etc. keys as standard function keys". |
| Global hotkeys | F6–F10 (no F4). The key also reaches the frontmost app (macOS's listen-only taps don't consume keys). |
| Folder permission check | Uses Unix permissions: "Restrict now" makes folders `700` and files owner-only. Undo: `chmod -R u+rwX,go+rX "<folder>"`. |
| Dark title bar | Follows the system appearance |
