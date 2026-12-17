#!/bin/bash
# macOS launcher for Roblox Multi-Launcher: double-click it in Finder (or run it in Terminal).
# Needs Python 3.10+ with Tk: the python.org installer is recommended (Homebrew: brew install python-tk).
# First run: if macOS says it cannot be opened, right-click > Open, or run: chmod +x "Roblox Multi-Launcher.command"
cd "$(dirname "$0")" || exit 1
pythons=(
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3
    /opt/homebrew/bin/python3
    /usr/local/bin/python3
)
# /usr/bin/python3 is only a stub until Apple's Command Line Tools are installed: running it then pops up
# an "install developer tools" dialog. Try it only when they are installed.
if /usr/bin/xcode-select -p >/dev/null 2>&1; then
    pythons+=(/usr/bin/python3)
fi
for py in "${pythons[@]}"; do
  if [ -x "$py" ] && "$py" -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
    exec "$py" roblox_multi_launcher.pyw "$@"
  fi
done
echo "Python 3.10+ with Tk was not found. Install Python from https://www.python.org/downloads/macos/ and try again."
/usr/bin/osascript -e 'display alert "Roblox Multi-Launcher" message "Python 3.10 or newer with Tk was not found. Install Python from python.org, then try again."' >/dev/null 2>&1
exit 1
