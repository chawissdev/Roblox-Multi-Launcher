"""Roblox Multi-Account Launcher package entry point."""

import os
import sys

from app.config import configure_data_dir, resolve_data_dir


def main(argv=None):
    data_dir = resolve_data_dir(argv=sys.argv[1:] if argv is None else argv)
    os.makedirs(data_dir, exist_ok=True)
    configure_data_dir(data_dir)
    from app.ui.main_window import RobloxLauncherApp

    app = RobloxLauncherApp()
    app.mainloop()
