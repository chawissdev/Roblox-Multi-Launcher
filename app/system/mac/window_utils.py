"""macOS counterpart of WindowsUtils: Roblox processes, windows and logs, and the Windows-only switches.

- Processes: `/bin/ps`. Closing sends SIGTERM only after re-reading that PID's executable (PID re-check).
- Windows: CGWindowListCopyWindowInfo for the list; the Accessibility (AX) API to move, resize, minimize
  and focus. AX needs the user to allow the app that runs Python (System Settings > Privacy & Security >
  Accessibility). Until then window actions do nothing and `window_control_problem()` says why.
- Logs: the client's open `.log` file under ~/Library/Logs/Roblox, found with `/usr/sbin/lsof`.
- Multi-Roblox, the Error 773 lock and Trim RAM have no macOS equivalent; they report a clear message
  and are listed in `unsupported_features` so the UI can grey them out.

Window "hwnd" values on macOS are CGWindowIDs. Mock-tested only (see docs/mac-port-plan.md).
"""

import contextlib
import logging
import math
import os
import re
import signal
import subprocess
import threading
import time

from app.system.mac import paths as mac_paths
from app.system.win_utils import WindowsUtils

logger = logging.getLogger(__name__)

PS = "/bin/ps"
LSOF = "/usr/sbin/lsof"
SIGKILL = getattr(signal, "SIGKILL", 9)
_TERM_WAIT_SEC = 0.5
_TERM_POLL_SEC = 0.05
TITLE_BAR_HEIGHT = 28  # standard macOS title bar, in points
MENU_BAR_HEIGHT = 25
MIN_WINDOW_SIZE = 50  # smaller layer-0 windows are helpers, not game windows
ESCAPE_KVK = 0x35

MULTI_INSTANCE_MESSAGE = (
    "Multi-Roblox is not available on macOS: Roblox for Mac runs one client per user, and no "
    "supported way around that was found. Run one account at a time on this Mac."
)
FIX_773_MESSAGE = "Error 773 File Lock is Windows-only (macOS has no exclusive file locks), so it is off on macOS."
TRIM_RAM_MESSAGE = (
    "Trim RAM is Windows-only: macOS manages app memory itself and has no way to trim another app's memory."
)
ACCESSIBILITY_MESSAGE = (
    "macOS needs Accessibility permission to move, resize, minimize and focus Roblox windows.\n\n"
    "Open System Settings > Privacy & Security > Accessibility, turn on the app that runs this "
    "launcher (Terminal, or Python), then try again."
)
BACKGROUND_INPUT_MESSAGE = (
    "Background mode is Windows-only: macOS can only send input to the frontmost window, "
    "so on this Mac every macro runs in Foreground."
)
FFLAGS_MESSAGE = (
    "FPS cap, graphics and FFlags settings are Windows-only here: on a Mac they would have to be written "
    "inside the signed Roblox app, which Roblox updates replace."
)
UNSUPPORTED_FEATURES = {
    "multi_instance": MULTI_INSTANCE_MESSAGE,
    "fix_773": FIX_773_MESSAGE,
    "trim_ram": TRIM_RAM_MESSAGE,
    "background_input": BACKGROUND_INPUT_MESSAGE,
    "fflags": FFLAGS_MESSAGE,
}


def _run(args, timeout: float = 10.0) -> str:
    """stdout of a command run by full path, or "" if it could not run (non-zero exits still count)."""
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout or ""


_PS_UCOMM_SUFFIX_RE = re.compile(r"\s+\([^()]+\)$")


def _clean_ps_comm(path: str) -> str:
    """Strip BSD `ps -o comm=`'s trailing ` (ucomm)` suffix or outer `(ucomm)` parentheses."""
    raw = (path or "").strip()
    if len(raw) > 2 and raw.startswith("(") and raw.endswith(")") and "/" not in raw and "\\" not in raw:
        return raw[1:-1].strip()
    return _PS_UCOMM_SUFFIX_RE.sub("", raw).strip()


def is_roblox_executable(path: str) -> bool:
    raw = _clean_ps_comm(path)
    base = os.path.basename(raw)
    if base == mac_paths.ROBLOX_PLAYER_EXE:
        return True
    return base == "Roblox" and "/Roblox.app/Contents/MacOS/" in raw.replace("\\", "/")


def _inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), folder]) == folder
    except ValueError:
        return False


def parse_lsof_logs(output: str, logs_dir: str) -> dict:
    """{pid: [.log paths inside logs_dir]} from `lsof -Fn` output."""
    folder = os.path.realpath(logs_dir)
    log_map = {}
    current = None
    for line in output.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            current = int(line[1:])
        elif line.startswith("n") and current is not None:
            path = line[1:]
            if path.lower().endswith(".log") and _inside(path, folder):
                paths = log_map.setdefault(current, [])
                if path not in paths:
                    paths.append(path)
    return log_map


def grid_positions(count: int, area: tuple, width: int, height: int) -> list:
    """[(x, y, w, h)] for `count` windows, the same grid maths as the Windows arrange."""
    left, top, right, bottom = area
    min_w, min_h = max(160, int(width)), max(120, int(height))
    tw, th = right - left, bottom - top
    if min_w <= 400:
        cols = max(1, min(count, tw // (min_w + 6)))
        h_gap = v_gap = 6.0
    else:
        cols = math.ceil(math.sqrt(count))
        rows = math.ceil(count / cols)
        h_gap = (tw - cols * min_w) / (cols - 1) if cols > 1 else 0.0
        v_gap = (th - rows * min_h) / (rows - 1) if rows > 1 else 0.0
    out = []
    for idx in range(count):
        row, col = divmod(idx, cols)
        out.append((int(left + col * min_w + col * h_gap), int(top + row * min_h + row * v_gap), min_w, min_h))
    return out


class MacUtils(WindowsUtils):
    """Same API as WindowsUtils. Reuses its log matching and three-layer account matching."""

    unsupported_features = UNSUPPORTED_FEATURES

    def __init__(self, quartz=None):
        # WindowsUtils.__init__ is not called on purpose: on a Windows host it loads the Win32 DLLs.
        self.mutex_handle = None
        self.event_mutex_handle = None
        self.cookies_lock_handle = None
        self.cookies_lock_path = ""
        self._maint_lock = threading.Lock()
        self._multi_lock = threading.Lock()
        self._multi_keeper_thread = None
        self._multi_keeper_stop = None
        self._tls = threading.local()
        self.is_windows = False
        self.is_mac = True
        self._quartz = quartz
        self._prompted_accessibility = False
        self._quartz_error = ""
        self.last_afk_note = ""

    @property
    def quartz(self):
        if self._quartz is None:
            from app.system.mac import quartz

            self._quartz = quartz
        return self._quartz

    # --- processes ---------------------------------------------------------------------------
    def _process_table(self) -> dict:
        """{pid: (ppid, executable path)} for every process, cached for one scan cycle."""
        cache = getattr(self._tls, "cache", None)
        if cache is not None and "ps_table" in cache:
            return cache["ps_table"]
        table = {}
        # BSD/macOS `ps` requires separate `-o` flags when suppressing headers (`-o pid=,ppid=,comm=`
        # treats `,ppid=,comm=` as `pid`'s custom header and prints only PIDs); `-ww` prevents 79-col pipe truncation.
        for line in _run([PS, "-axww", "-o", "pid=", "-o", "ppid=", "-o", "comm="]).splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                table[int(parts[0])] = (int(parts[1]), parts[2].strip())
        if cache is not None:
            cache["ps_table"] = table
        return table

    def _snapshot_roblox_and_crashhandlers(self):
        procs = {pid: ppid for pid, (ppid, exe) in self._process_table().items() if is_roblox_executable(exe)}
        return procs, []  # macOS has no crash-handler command lines; logs come from lsof

    def _enum_roblox_process_map(self) -> dict:
        return dict(self._snapshot_roblox_and_crashhandlers()[0])

    def get_process_cmdline(self, pid: int) -> str:
        cache = getattr(self._tls, "cache", None)
        if cache is not None and pid in cache["cmdlines"]:
            return cache["cmdlines"][pid]
        result = _run([PS, "-ww", "-o", "args=", "-p", str(int(pid))]).strip() if pid else ""
        if cache is not None:
            cache["cmdlines"][pid] = result
        return result

    @staticmethod
    def _executable_of(pid: int) -> str:
        """Fresh (never cached) executable path of `pid`, for the re-check right before a signal."""
        return _run([PS, "-ww", "-o", "comm=", "-p", str(int(pid))]).strip()

    def _force_kill_survivors(self, pids: list) -> None:
        """Wait briefly for SIGTERM to finish; SIGKILL any PID still running the Roblox executable."""
        pending = list(pids)
        deadline = time.time() + _TERM_WAIT_SEC
        while pending and time.time() < deadline:
            time.sleep(_TERM_POLL_SEC)
            pending = [pid for pid in pending if is_roblox_executable(self._executable_of(pid))]
        for pid in pending:
            if is_roblox_executable(self._executable_of(pid)):
                with contextlib.suppress(OSError):
                    os.kill(pid, SIGKILL)

    def terminate_roblox_pids(self, pids) -> list:
        """Terminate the given PIDs that are still Roblox clients (SIGTERM, then SIGKILL if stuck)."""
        if not pids:
            return []
        active = set(self._enum_roblox_pids())
        closed = []
        for pid in sorted({int(p) for p in pids}):
            if pid <= 1 or pid not in active:
                continue
            if not is_roblox_executable(self._executable_of(pid)):
                continue  # the PID ended or was reused since the list was read
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
            closed.append(pid)
        if closed:
            self._force_kill_survivors(closed)
        return closed

    def close_roblox_pids_graceful(self, pids, cleanup_tray: bool = True) -> list:
        return self.terminate_roblox_pids(pids) if pids else []

    def cleanup_idle_tray_roblox(self, exclude_pids=None) -> list:
        return []  # Roblox for Mac has no `--launch-to-tray` helper processes

    # --- logs --------------------------------------------------------------------------------
    def _enum_crashhandler_log_map(self) -> dict:
        """{roblox_pid: [open .log paths]} via lsof, cached for one scan cycle."""
        cache = getattr(self._tls, "cache", None)
        if cache is not None and "log_map" in cache:
            return cache["log_map"]
        pids = sorted(self._enum_roblox_process_map())
        log_map = {}
        if pids:
            out = _run([LSOF, "-nP", "-w", "-p", ",".join(str(p) for p in pids), "-Fn"], timeout=15.0)
            log_map = {
                pid: [p for p in paths if os.path.isfile(p)]
                for pid, paths in parse_lsof_logs(out, mac_paths.roblox_logs_dir()).items()
            }
        if cache is not None:
            cache["log_map"] = log_map
        return log_map

    def get_process_open_log_files(self, pid: int) -> list:
        if not pid:
            return []
        return self._enum_crashhandler_log_map().get(int(pid), [])

    def check_process_log_disconnected(self, pid: int):
        for log_path in self.get_process_open_log_files(pid):
            disc, reason = self.detect_disconnect_in_log_text(self._read_log_tail(log_path))
            if disc:
                return True, reason
        return False, ""

    # --- window list (no permission needed) --------------------------------------------------
    def _window_list(self, onscreen_only: bool = False) -> list:
        try:
            return self.quartz.window_list(onscreen_only=onscreen_only)
        except OSError:
            return []

    def _roblox_cg_windows(self) -> list:
        pids = set(self._enum_roblox_pids())
        if not pids:
            return []
        return [
            w
            for w in self._window_list()
            if w["pid"] in pids and w["layer"] == 0 and w["w"] >= MIN_WINDOW_SIZE and w["h"] >= MIN_WINDOW_SIZE
        ]

    def _enum_roblox_windows(self):
        return [(w["id"], w["pid"]) for w in self._roblox_cg_windows()]

    def _cg_window(self, wid: int):
        return next((w for w in self._window_list() if w["id"] == int(wid or 0)), None)

    def get_window_title(self, hwnd: int) -> str:
        win = self._cg_window(hwnd) if hwnd else None
        return win["title"] if win else ""

    def _content_size(self, win: dict) -> tuple:
        """Window size minus the title bar (none when the window fills its display, i.e. full screen)."""
        height = win["h"]
        try:
            _dx, dy, _dw, dh = self.quartz.display_bounds_at(win["x"] + 1, win["y"] + 1)
            fullscreen = win["y"] == dy and win["h"] == dh
        except OSError:
            fullscreen = False
        if not fullscreen:
            height -= TITLE_BAR_HEIGHT
        return (max(0, int(win["w"])), max(0, int(height)))

    def get_client_size(self, hwnd: int) -> tuple:
        win = self._cg_window(hwnd) if hwnd else None
        return self._content_size(win) if win else (0, 0)

    def get_roblox_window_info(self) -> list:
        out = []
        for win in self._roblox_cg_windows():
            width, height = self._content_size(win)
            out.append(
                {
                    "hwnd": int(win["id"]),
                    "pid": int(win["pid"]),
                    "title": win["title"],
                    "width": width,
                    "height": height,
                    "is_minimized": not win["onscreen"],
                }
            )
        return out

    def screen_to_client(self, hwnd: int, sx: int, sy: int):
        """(client x, client y, client width, client height) for a global point, or None if hidden."""
        win = self._cg_window(hwnd) if hwnd else None
        if not win or not win["onscreen"]:
            return None
        width, height = self._content_size(win)
        if width <= 0 or height <= 0:
            return None
        top = win["y"] + (win["h"] - height)
        return (int(sx - win["x"]), int(sy - top), width, height)

    def window_at_point(self, sx: int, sy: int) -> int:
        """CGWindowID of the topmost normal window under a global point (0 if none)."""
        for w in self._window_list(onscreen_only=True):
            if w["layer"] == 0 and w["x"] <= sx < w["x"] + w["w"] and w["y"] <= sy < w["y"] + w["h"]:
                return int(w["id"])
        return 0

    def foreground_window(self):
        """(window id, pid) of the frontmost normal window (>= MIN_WINDOW_SIZE), or (0, 0)."""
        front = next(
            (
                w
                for w in self._window_list(onscreen_only=True)
                if w["layer"] == 0 and w["w"] >= MIN_WINDOW_SIZE and w["h"] >= MIN_WINDOW_SIZE
            ),
            None,
        )
        return (int(front["id"]), int(front["pid"])) if front else (0, 0)

    def _app_frontmost(self, pid: int) -> bool:
        """Accessibility's AXFrontmost for `pid`; False if this quartz can't tell (never guesses)."""
        is_app_front = getattr(self.quartz, "is_frontmost", None)
        if not callable(is_app_front):
            return False
        try:
            return bool(is_app_front(int(pid)))
        except OSError:
            return False

    def _is_hwnd_focused(self, hwnd) -> bool:
        """True if this CGWindowID is the window keys go to: macros, the recorder and focus checks use it.

        Metal full-screen windows can sit above layer 0, so `foreground_window()` then names another app's
        window (or none). The window then counts as focused if it is on screen and its app is frontmost
        (AXFrontmost), the same rule as Anti-AFK. Another window of the same app in front never counts.
        """
        if not hwnd:
            return False
        front_id, front_pid = self.foreground_window()
        if front_id == int(hwnd):
            return True
        win = self._cg_window(hwnd)
        if not win or not win["onscreen"] or front_pid == int(win["pid"]):
            return False
        return self._app_frontmost(int(win["pid"]))

    # --- Accessibility (move / resize / minimize / focus) ------------------------------------
    def _ax_ready(self) -> bool:
        try:
            ok = bool(self.quartz.is_trusted())
            self._quartz_error = ""
            return ok
        except OSError as exc:
            self._quartz_error = str(exc)
            logger.warning("macOS Accessibility check failed: %s", exc)
            return False

    def window_control_problem(self) -> str:
        """Why window actions cannot work right now, or "" when they can."""
        if self._ax_ready():
            return ""
        if self._quartz_error:
            return f"macOS Quartz/Accessibility could not load: {self._quartz_error}"
        return ACCESSIBILITY_MESSAGE

    def request_window_control(self) -> bool:
        """Show macOS's own Accessibility prompt (once per session). Returns the current trust."""
        if self._prompted_accessibility:
            return self._ax_ready()
        self._prompted_accessibility = True
        try:
            return bool(self.quartz.request_trust())
        except OSError:
            return False

    def _ax_roblox_windows(self, stack) -> list:
        """AX handles of every Roblox game window, kept valid until `stack` closes."""
        wins = []
        for pid in sorted(set(self._enum_roblox_pids())):
            for win in stack.enter_context(self.quartz.app_windows(pid)):
                frame = self.quartz.get_frame(win)
                if frame is None or (frame[2] >= MIN_WINDOW_SIZE and frame[3] >= MIN_WINDOW_SIZE):
                    wins.append(win)
        return wins

    def _set_all_minimized(self, minimized: bool) -> int:
        if not self._ax_ready():
            return 0
        with contextlib.ExitStack() as stack:
            wins = self._ax_roblox_windows(stack)
            for win in wins:
                self.quartz.set_minimized(win, minimized)
            return len(wins)

    def minimize_all_roblox(self) -> int:
        return self._set_all_minimized(True)

    def restore_all_roblox(self) -> int:
        return self._set_all_minimized(False)

    def _work_area(self) -> tuple:
        """(left, top, right, bottom) of the display under the mouse, below the menu bar."""
        cx, cy = self.quartz.cursor_location()
        dx, dy, dw, dh = self.quartz.display_bounds_at(cx, cy)
        return (dx, dy + MENU_BAR_HEIGHT, dx + dw, dy + dh)

    def arrange_roblox_windows(self, width: int = 800, height: int = 600) -> int:
        """Tile every Roblox window on the display under the mouse (needs Accessibility)."""
        if not self._ax_ready():
            return 0
        with contextlib.ExitStack() as stack:
            wins = self._ax_roblox_windows(stack)
            if not wins:
                return 0
            for win in wins:
                if self.quartz.is_minimized(win):
                    self.quartz.set_minimized(win, False)
            for win, (x, y, w, h) in zip(wins, grid_positions(len(wins), self._work_area(), width, height)):
                self.quartz.set_frame(win, x, y, w, h)
            return len(wins)

    def _activate_app(self, pid: int) -> bool:
        """Bring app `pid` to the front. The launcher itself is activated without Accessibility:
        AX calls aimed at our own process from a worker thread crash the app (see quartz.activate_process)."""
        if int(pid) != os.getpid():
            return bool(self.quartz.set_frontmost(pid))
        activate = getattr(self.quartz, "activate_process", None)
        if not callable(activate):
            return False
        try:
            return bool(activate(int(pid)))
        except OSError:
            return False

    def focus_window(self, hwnd: int) -> bool:
        """Bring the Roblox window with this CGWindowID to the front.

        A window of the launcher itself (a macro restoring the window that was in front before it ran)
        only gets its app activated: never Accessibility on our own Tk windows.
        """
        win_info = self._cg_window(hwnd)
        if not win_info:
            return False
        pid = int(win_info["pid"])
        if pid == os.getpid():
            self._activate_app(pid)
            return self._is_hwnd_focused(hwnd)
        if not self._ax_ready():
            return False
        self.quartz.set_frontmost(pid)
        with self.quartz.app_windows(pid) as wins:
            match = next((w for w in wins if self.quartz.window_id(w) == int(hwnd)), None)
            if match is not None:
                self.quartz.raise_window(match)
        return self._is_hwnd_focused(hwnd)

    def _focus_window(self, hwnd):
        self.focus_window(hwnd)

    def set_window_minimized(self, hwnd: int, minimized: bool) -> bool:
        """Minimize or restore the one window with this CGWindowID (needs Accessibility)."""
        win_info = self._cg_window(hwnd)
        if not win_info or int(win_info["pid"]) == os.getpid() or not self._ax_ready():
            return False  # never Accessibility on the launcher's own windows
        with self.quartz.app_windows(int(win_info["pid"])) as wins:
            match = next((w for w in wins if self.quartz.window_id(w) == int(hwnd)), None)
            return bool(match is not None and self.quartz.set_minimized(match, minimized))

    # --- Anti-AFK ----------------------------------------------------------------------------
    def _is_window_frontmost(self, pid: int, wid: int, other_wids: set = frozenset()) -> bool:
        front_id, front_pid = self.foreground_window()
        if front_pid == pid:
            return not wid or front_id == wid or front_id not in other_wids
        # Borderless / Metal Fullscreen windows can sit above layer 0, leaving foreground_window() on another app/0.
        return self._app_frontmost(pid)

    def _send_esc_burst(self, pid: int, wid: int, esc_count: int, other_wids: set) -> bool:
        """Send `esc_count` Esc presses with a >2-frame hold so Roblox's 60 Hz poll registers each press."""
        q = self.quartz
        sent = False
        time.sleep(0.05)  # settle responder chain after activation
        for _ in range(esc_count):
            if not self._is_window_frontmost(pid, wid, other_wids):
                break  # never send Esc to another app
            q.post_key(ESCAPE_KVK, True)
            time.sleep(0.035)
            q.post_key(ESCAPE_KVK, False)
            sent = True
            time.sleep(0.10)
        return sent

    def _afk_one(self, win, wid: int, esc_count: int, other_wids: set = frozenset()) -> tuple:
        """Focus one AX window and send Esc presses; returns (focused, sent)."""
        q = self.quartz
        was_min = q.is_minimized(win)
        if was_min:
            q.set_minimized(win, False)
            for _ in range(12):  # Dock un-minimize animation takes ~350-500 ms; AXRaise is ignored while minimized
                time.sleep(0.05)
                if not q.is_minimized(win):
                    break
        q.set_frontmost(win.pid)
        q.raise_window(win)
        focused = False
        for i in range(16):  # allow up to 0.8 s for WindowServer / Fullscreen Space switch
            time.sleep(0.05)
            if self._is_window_frontmost(win.pid, wid, other_wids):
                focused = True
                break
            if i == 5:
                q.set_frontmost(win.pid)
                q.raise_window(win)
        sent = self._send_esc_burst(win.pid, wid, esc_count, other_wids) if focused else False
        if was_min:
            q.set_minimized(win, True)
        return focused, sent

    def _afk_other_space_pid(self, pid: int, wid: int, esc_count: int) -> tuple:
        """Activate a Roblox PID whose window lives on another Space (where AXWindows is initially empty)."""
        q = self.quartz
        q.set_frontmost(pid)
        focused = False
        for i in range(16):
            time.sleep(0.05)
            if self._is_window_frontmost(pid, wid):
                focused = True
                break
            if i == 5:
                with q.app_windows(pid) as wins:
                    for w in wins:
                        q.raise_window(w)
                q.set_frontmost(pid)
        sent = self._send_esc_burst(pid, wid, esc_count, frozenset()) if focused else False
        return focused, sent

    def _afk_fallback_pids(self, ax_pids: set, skip: set, esc_count: int) -> tuple:
        """Handle Roblox PIDs omitted from AXWindows (inactive / Fullscreen Space or hidden app)."""
        seen = set()
        focused_any = False
        handled = 0
        candidates = [(int(w["pid"]), int(w["id"])) for w in self._roblox_cg_windows()]
        if not skip:
            candidates.extend((int(p), 0) for p in sorted(set(self._enum_roblox_pids()) - ax_pids))
        for pid, wid in candidates:
            if pid in ax_pids or pid in seen or (wid and wid in skip):
                continue
            seen.add(pid)
            focused, sent = self._afk_other_space_pid(pid, wid, esc_count)
            focused_any = focused_any or focused
            handled += 1 if sent else 0
        return focused_any, handled

    def anti_afk_roblox(self, mode: str = "normal", skip_hwnds=None) -> int:
        """Same contract as on Windows: windows handled, or -1 if a previous run is still busy."""
        if not self._maint_lock.acquire(blocking=False):
            return -1
        prev_pid = 0
        focused_any = False
        self.last_afk_note = ""
        try:
            pids = sorted(set(self._enum_roblox_pids()))
            if not self._ax_ready():
                return 0
            skip = {int(h) for h in (skip_hwnds or ())}
            prev_pid = self.foreground_window()[1]
            esc_count = 2 if mode == "fast" else 4
            handled = 0
            ax_pids = set()
            with contextlib.ExitStack() as stack:
                wins = self._ax_roblox_windows(stack)
                wids = [self.quartz.window_id(w) for w in wins]
                all_wids = {w for w in wids if w}
                for win, wid in zip(wins, wids):
                    ax_pids.add(win.pid)
                    if skip and (not wid or wid in skip):
                        continue  # unknown id: never disturb a window a macro may be driving
                    focused, sent = self._afk_one(win, wid, esc_count, all_wids - {wid})
                    focused_any = focused_any or focused
                    handled += 1 if sent else 0
            fb_focused, fb_handled = self._afk_fallback_pids(ax_pids, skip, esc_count)
            focused_any = focused_any or fb_focused
            handled += fb_handled
            if pids and handled == 0 and not skip:
                self.last_afk_note = (
                    f"Roblox is running (PID {', '.join(map(str, pids))}), "
                    "but macOS refused window focus — check Privacy & Security > Accessibility."
                )
                logger.warning("Anti-AFK could not focus Roblox: pids=%s ax_pids=%s", pids, sorted(ax_pids))
            return handled
        finally:
            if focused_any and prev_pid:
                with contextlib.suppress(OSError):
                    self._activate_app(prev_pid)  # "Run now" from the launcher: no AX on ourselves
            self._maint_lock.release()

    # --- Windows-only features ---------------------------------------------------------------
    def close_roblox_singleton_handles(self) -> int:
        return 0

    def enable_multi_roblox(self):
        return False, MULTI_INSTANCE_MESSAGE

    def disable_multi_roblox(self):
        return None

    def trim_ram_roblox(self) -> int:
        return 0

    @staticmethod
    def get_roblox_cookies_path() -> str:
        return ""

    def is_773_fix_active(self) -> bool:
        return False

    def enable_773_fix(self, custom_path: str = None):
        return False, FIX_773_MESSAGE

    def disable_773_fix(self):
        return None
