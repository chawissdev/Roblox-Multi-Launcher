"""Local error log (`error.log` in the data dir) for unexpected exceptions.

The app runs under pythonw, which has no console: without this, an exception in a Tk
callback, a worker thread or during startup is printed to a stderr nobody sees.

Every write opens, appends and closes the file (errors are rare), so no handle stays open,
and secrets (Roblox cookies, passwords) are masked before anything reaches the disk.
Rotated files are named error.1.log / error.2.log so `*.log` in .gitignore covers them.
"""

import logging
import os
import re
import sys
import threading
import time
import traceback

MAX_BYTES = 256 * 1024
BACKUPS = 2
_WRITE_LOCK = threading.Lock()

_SECRET_PATTERNS = [
    # The .ROBLOSECURITY cookie value itself starts with this warning banner.
    (re.compile(r"_\|WARNING:-DO-NOT-SHARE-THIS[^\s'\";,]*"), "[cookie hidden]"),
    (re.compile(r"(\.ROBLOSECURITY\s*[=:]\s*)[^\s'\";,]+", re.IGNORECASE), r"\1[hidden]"),
    # dict/JSON reprs: 'cookie': '...', "password": "..."
    (
        re.compile(
            r"""((['"])(?:cookie|password|master_password|roblosecurity)\2\s*:\s*)(['"])(?:(?!\3).)*\3""",
            re.IGNORECASE,
        ),
        r"\1\3[hidden]\3",
    ),
    # Auth ticket inside a roblox-player: launch URI (e.g. in an os.startfile error).
    (re.compile(r"""(gameinfo:)[^+\s'"]+""", re.IGNORECASE), r"\1[hidden]"),
    # CSRF token as a header line or a dict/JSON entry.
    (re.compile(r"""(x-csrf-token['"]?\s*[:=]\s*['"]?)[^\s'",;}]+""", re.IGNORECASE), r"\1[hidden]"),
    # Keyword form: cookie=..., password = ...
    (
        re.compile(
            r"""(\b(?:cookie|password|master_password|roblosecurity|ticket)\s*=\s*['"]?)[^\s'",;)&]+""",
            re.IGNORECASE,
        ),
        r"\1[hidden]",
    ),
    # A cookie body pasted without its warning banner: one long run of hex.
    (re.compile(r"\b[0-9A-Fa-f]{100,}\b"), "[cookie hidden]"),
    # Discord webhook URL: the part after the webhook id is its password.
    (re.compile(r"(discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/)[A-Za-z0-9_\-]+", re.IGNORECASE), r"\1[hidden]"),
    # Discord bot token (three base64url parts), alone or after "Bot ".
    (re.compile(r"\b[A-Za-z\d_\-]{23,30}\.[A-Za-z\d_\-]{5,8}\.[A-Za-z\d_\-]{25,}\b"), "[bot token hidden]"),
]


def mask_secrets(text: str) -> str:
    """Hide Roblox cookies and password values in `text`."""
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def summary(exc: BaseException) -> str:
    """One short, masked line for the status bar / Activity Log, e.g. "KeyError: 'username'"."""
    return mask_secrets(f"{type(exc).__name__}: {exc}")[:200]


def current_path() -> str:
    """error.log in the current data dir (follows app.config.configure_data_dir)."""
    from app import config as app_config

    return app_config.ERROR_LOG


def _backup_path(path: str, n: int) -> str:
    root, ext = os.path.splitext(path)
    return f"{root}.{n}{ext}"


def _rotate(path: str, backups: int) -> None:
    if backups <= 0:
        os.remove(path)
        return
    for n in range(backups - 1, 0, -1):
        src = _backup_path(path, n)
        if os.path.exists(src):
            os.replace(src, _backup_path(path, n + 1))
    os.replace(path, _backup_path(path, 1))


def append(path: str, text: str, max_bytes: int = MAX_BYTES, backups: int = BACKUPS) -> None:
    """Append masked `text` to `path`, rotating first if it would grow past `max_bytes`.

    Never raises: failing to log must not crash the app.
    """
    text = mask_secrets(text)
    if not text.endswith("\n"):
        text += "\n"
    data = text.encode("utf-8")[:max_bytes]
    with _WRITE_LOCK:
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) + len(data) > max_bytes:
                _rotate(path, backups)
            with open(path, "ab") as f:
                f.write(data)
        except OSError:
            pass


def log_exception(path: str, where: str, exc_type, exc, tb) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    details = "".join(traceback.format_exception(exc_type, exc, tb))
    append(path, f"{stamp} [{where}] {details}")


class ErrorFileHandler(logging.Handler):
    """Root logging handler: WARNING and above from any module logger go to error.log."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s %(message)s"))

    def emit(self, record):
        try:
            append(current_path(), self.format(record))
        except Exception:  # a failed log write must never raise into the caller
            pass


_state = {"installed": False, "handler": None, "notify": None, "prev_sys": None, "prev_thread": None}


def _prev_thread_hook(args) -> None:
    hook = _state["prev_thread"] or threading.__excepthook__
    hook(args)


def _notify(exc: BaseException) -> None:
    fn = _state["notify"]
    if fn is None:
        return
    try:
        fn(summary(exc))
    except Exception:  # inside the error handler: must neither raise nor log
        pass


def _thread_hook(args) -> None:
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else "?"
    log_exception(current_path(), f"thread {name}", args.exc_type, args.exc_value, args.exc_traceback)
    _notify(args.exc_value)
    _prev_thread_hook(args)  # still printed when run from a console (python, not pythonw)


def _sys_hook(exc_type, exc, tb) -> None:
    if not issubclass(exc_type, KeyboardInterrupt):
        log_exception(current_path(), "uncaught", exc_type, exc, tb)
    (_state["prev_sys"] or sys.__excepthook__)(exc_type, exc, tb)


def install(notify=None) -> None:
    """Send uncaught exceptions (main + worker threads) and WARNING+ log records to error.log.

    `notify(text)` is called with a one-line summary after a worker-thread exception; it runs on
    that worker thread, so it must hand off to Tk itself (e.g. with `after`).
    """
    _state["notify"] = notify
    if _state["installed"]:
        return
    handler = ErrorFileHandler()
    logging.getLogger().addHandler(handler)
    _state.update(
        installed=True,
        handler=handler,
        prev_sys=sys.excepthook,
        prev_thread=threading.excepthook,
    )
    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


def crash_log_path() -> str:
    """crash.log next to error.log: Python tracebacks written when the process dies in native code."""
    return os.path.join(os.path.dirname(current_path()), "crash.log")


def enable_native_crash_log(path: str | None = None) -> bool:
    """Record a crash inside native code (ctypes, Tk) that kills the process before any hook runs.

    faulthandler writes every thread's Python stack to crash.log on SIGSEGV/SIGBUS/SIGABRT/SIGFPE/SIGILL.
    The file holds stacks only (no variables), so no secret can reach it. Called on macOS only.
    """
    import faulthandler

    path = path or crash_log_path()
    try:
        if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
            os.remove(path)
        f = open(path, "a", encoding="utf-8")  # noqa: SIM115 - must stay open for the life of the process
        f.write(f"--- launcher started {time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} ---\n")
        f.flush()
        faulthandler.enable(file=f, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        return False
    old = _state.get("crash_file")
    _state["crash_file"] = f
    if old is not None and old is not f:
        try:
            old.close()
        except OSError:
            pass
    return True


def set_notifier(notify) -> None:
    _state["notify"] = notify


def uninstall() -> None:
    """Undo install() (used by tests)."""
    if not _state["installed"]:
        return
    logging.getLogger().removeHandler(_state["handler"])
    sys.excepthook = _state["prev_sys"] or sys.__excepthook__
    threading.excepthook = _state["prev_thread"] or threading.__excepthook__
    _state.update(installed=False, handler=None, notify=None, prev_sys=None, prev_thread=None)


def _show_startup_dialog(title: str, text: str) -> None:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showerror(title, text, parent=root)
    finally:
        root.destroy()


def report_startup_failure(exc_type, exc, tb) -> str:
    """Log a crash during startup and tell the user where the details are. Returns the log path."""
    from app.config import APP_TITLE

    path = current_path()
    log_exception(path, "startup", exc_type, exc, tb)
    try:
        _show_startup_dialog(
            f"{APP_TITLE} could not start",
            f"{summary(exc)}\n\nDetails were saved to:\n{path}",
        )
    except Exception:  # no GUI available: the error is already in the log file
        pass
    return path
