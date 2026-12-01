"""
Roblox Multi-Account Launcher (Minimal & Modular Edition)
---------------------------------------------------------
Pure Python standard library (tkinter, urllib, ctypes) — zero pip install required.
Double-click this file to launch the app. All modules live under `app/`.
"""

import os
import sys

# Ensure project root is on sys.path when launched via shortcut or pythonw
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from app import main


if __name__ == "__main__":
    main()
