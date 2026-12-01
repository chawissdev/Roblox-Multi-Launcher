"""Roblox Multi-Account Launcher package entry point."""

from app.ui.main_window import RobloxLauncherApp


def main():
    app = RobloxLauncherApp()
    app.mainloop()
