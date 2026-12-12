"""One running copy of the app per data dir, on macOS (same API as app.system.single_instance).

An exclusive `fcntl.flock` on `<data dir>/.instance.lock` replaces the Windows named mutex. The
kernel drops the lock when the process exits, even after a crash, so a stale lock file never
blocks the next start. The file holds no data.
"""

import os

from app.system.single_instance import _show_already_running  # noqa: F401  (plain Tk message, portable)

LOCK_FILE_NAME = ".instance.lock"


class InstanceLock:
    """Holds the locked file descriptor for the life of the app. `acquired` is False for a second copy."""

    def __init__(self, fd, acquired: bool):
        self._fd = fd
        self.acquired = acquired

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            import fcntl

            fcntl.flock(self._fd, fcntl.LOCK_UN)
        except (ImportError, OSError):  # closing the descriptor below releases the lock anyway
            pass
        try:
            os.close(self._fd)
        except OSError:  # already closed
            pass
        self._fd = None


def lock_path(data_dir: str) -> str:
    return os.path.join(os.path.abspath(data_dir), LOCK_FILE_NAME)


def acquire(data_dir: str) -> InstanceLock:
    """Claim the data dir. Never blocks startup: if the lock can't be set up, act as the only copy."""
    try:
        import fcntl
    except ImportError:  # not a POSIX system
        return InstanceLock(None, True)
    try:
        fd = os.open(lock_path(data_dir), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return InstanceLock(None, True)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return InstanceLock(None, False)
    except OSError:
        os.close(fd)
        return InstanceLock(None, True)
    return InstanceLock(fd, True)


def focus_existing_window(title: str) -> bool:
    """macOS has no stdlib way to raise another process's Tk window (that needs Automation/AppleScript
    permission), so the second copy always explains instead. Returns False."""
    return False
