"""Roblox Multi-Account Launcher package entry point."""

import os
import sys

from app.config import APP_TITLE, configure_data_dir, resolve_data_dir


def main(argv=None):
    data_dir = resolve_data_dir(argv=sys.argv[1:] if argv is None else argv)
    os.makedirs(data_dir, exist_ok=True)
    configure_data_dir(data_dir)
    from app.core import error_log

    # Under pythonw there is no console: send unexpected errors to error.log in the data dir.
    error_log.install()
    if sys.platform == "darwin":
        # A crash in native code (ctypes / Tk) closes the app with nothing in error.log: keep its stack.
        error_log.enable_native_crash_log()

    # A second copy on the same data dir would overwrite the first one's accounts on save.
    from app.platform import single_instance  # named mutex on Windows, flock on macOS

    instance = single_instance.acquire(data_dir)
    if not instance.acquired:
        instance.release()
        if not single_instance.focus_existing_window(APP_TITLE):
            single_instance._show_already_running(
                f"{APP_TITLE} is already running for this data folder:\n{data_dir}\n\n"
                "Use the window that is already open (press F8 if it is minimized)."
            )
        return 2
    try:
        from app.ui import main_window

        app = main_window.RobloxLauncherApp()
    except SystemExit:  # the user cancelled the unlock prompt: not a crash
        instance.release()
        raise
    except Exception:
        error_log.report_startup_failure(*sys.exc_info())
        instance.release()
        return 1

    def _notify_from_worker(text: str):
        try:
            app.after(0, lambda: app._notify_unexpected_error(text))
        except Exception:  # app already closed
            pass

    error_log.set_notifier(_notify_from_worker)
    try:
        app.mainloop()
    finally:
        instance.release()
    return 0
