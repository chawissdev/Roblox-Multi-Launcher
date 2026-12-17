"""Lazy ctypes bindings to the macOS frameworks the Mac backends use (CoreGraphics, CoreFoundation, AX).

Nothing is loaded at import: each framework is opened by its full path on first use, so this module
imports on every OS and the Windows test suite replaces it with a fake. Only plain Python values cross
this module's boundary, except the AX window handles that `app_windows()` hands out and releases when
its `with` block ends.

Status: mock-tested only, not yet run on a real Mac (see docs/mac-port-plan.md).
"""

import contextlib
import ctypes
import ctypes.util
import logging
import sys
import threading

logger = logging.getLogger(__name__)

CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
APPLICATION_SERVICES = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"

kCFStringEncodingUTF8 = 0x08000100
kCFNumberSInt64Type = 4
kCGWindowListOptionAll = 0
kCGWindowListOptionOnScreenOnly = 1
kCGWindowListExcludeDesktopElements = 16
kCGNullWindowID = 0
kCGHIDEventTap = 0
kAXValueCGPointType = 1
kAXValueCGSizeType = 2
kAXErrorSuccess = 0

# CGEventType values
KEY_DOWN, KEY_UP, FLAGS_CHANGED = 10, 11, 12
LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP = 1, 2, 3, 4
MOUSE_MOVED, LEFT_DRAGGED, RIGHT_DRAGGED = 5, 6, 7
SCROLL_WHEEL = 22
OTHER_DOWN, OTHER_UP, OTHER_DRAGGED = 25, 26, 27
TAP_DISABLED_BY_TIMEOUT, TAP_DISABLED_BY_USER = 0xFFFFFFFE, 0xFFFFFFFF
KEY_EVENTS_MASK = (1 << KEY_DOWN) | (1 << KEY_UP) | (1 << FLAGS_CHANGED)
MOUSE_EVENTS_MASK = sum(
    1 << t
    for t in (
        LEFT_DOWN, LEFT_UP, RIGHT_DOWN, RIGHT_UP, MOUSE_MOVED, LEFT_DRAGGED, RIGHT_DRAGGED,
        SCROLL_WHEEL, OTHER_DOWN, OTHER_UP, OTHER_DRAGGED,
    )
)

# CGEventFlags modifier bits
FLAG_SHIFT = 0x00020000
FLAG_CONTROL = 0x00040000
FLAG_OPTION = 0x00080000
FLAG_COMMAND = 0x00100000

# CGEventField values
_FIELD_CLICK_STATE = 1
_FIELD_BUTTON_NUMBER = 3
_FIELD_AUTOREPEAT = 8
_FIELD_KEYCODE = 9
_FIELD_SCROLL_AXIS1 = 11
_FIELD_SOURCE_PID = 41

_kCGSessionEventTap = 1
_kCGHeadInsertEventTap = 0
_kCGEventTapOptionDefault = 0
_kCGEventTapOptionListenOnly = 1
_kCGScrollEventUnitLine = 1
_kCGEventSourceStateHIDSystemState = 1

_TAP_CALLBACK = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p)

_vp = ctypes.c_void_p


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


class ProcessSerialNumber(ctypes.Structure):
    _fields_ = [("highLongOfPSN", ctypes.c_uint32), ("lowLongOfPSN", ctypes.c_uint32)]


class _Libs:
    """The three loaded frameworks plus the CF constants this module needs."""

    def __init__(self, cf, cg, ax):
        self.cf = cf
        self.cg = cg
        self.ax = ax
        self.true = _vp.in_dll(cf, "kCFBooleanTrue").value
        self.false = _vp.in_dll(cf, "kCFBooleanFalse").value
        self.key_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.value_callbacks = ctypes.addressof(ctypes.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        self.common_modes = _vp.in_dll(cf, "kCFRunLoopCommonModes").value
        self.get_window = getattr(ax, "_AXUIElementGetWindow", None)  # private, used by most window managers
        if self.get_window is not None:
            _sig(self.get_window, ctypes.c_int32, [_vp, ctypes.POINTER(ctypes.c_uint32)])
        self.get_proc_psn = getattr(ax, "GetProcessForPID", None)
        self.set_front_psn = getattr(ax, "SetFrontProcessWithOptions", None)
        if self.get_proc_psn is not None and self.set_front_psn is not None:
            _sig(self.get_proc_psn, ctypes.c_int32, [ctypes.c_int32, ctypes.POINTER(ProcessSerialNumber)])
            _sig(self.set_front_psn, ctypes.c_int32, [ctypes.POINTER(ProcessSerialNumber), ctypes.c_uint32])
        # macOS 10.15+ only: Input Monitoring checks. Older systems have no such permission.
        self.listen_preflight = getattr(cg, "CGPreflightListenEventAccess", None)
        self.listen_request = getattr(cg, "CGRequestListenEventAccess", None)
        for fn in (self.listen_preflight, self.listen_request):
            if fn is not None:
                _sig(fn, ctypes.c_bool, [])


_lock = threading.Lock()
_loaded = None
_cfstrings = {}


def _sig(fn, restype, argtypes):
    fn.restype = restype
    fn.argtypes = argtypes


def _setup_cf(cf):
    _sig(cf.CFRelease, None, [_vp])
    _sig(cf.CFArrayGetCount, ctypes.c_long, [_vp])
    _sig(cf.CFArrayGetValueAtIndex, _vp, [_vp, ctypes.c_long])
    _sig(cf.CFDictionaryGetValue, _vp, [_vp, _vp])
    _sig(cf.CFDictionaryCreate, _vp, [_vp, ctypes.POINTER(_vp), ctypes.POINTER(_vp), ctypes.c_long, _vp, _vp])
    _sig(cf.CFStringCreateWithCString, _vp, [_vp, ctypes.c_char_p, ctypes.c_uint32])
    _sig(cf.CFStringGetLength, ctypes.c_long, [_vp])
    _sig(cf.CFStringGetMaximumSizeForEncoding, ctypes.c_long, [ctypes.c_long, ctypes.c_uint32])
    _sig(cf.CFStringGetCString, ctypes.c_bool, [_vp, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32])
    _sig(cf.CFNumberGetValue, ctypes.c_bool, [_vp, ctypes.c_long, _vp])
    _sig(cf.CFBooleanGetValue, ctypes.c_bool, [_vp])
    _sig(cf.CFMachPortCreateRunLoopSource, _vp, [_vp, _vp, ctypes.c_long])
    _sig(cf.CFMachPortInvalidate, None, [_vp])
    _sig(cf.CFRunLoopGetCurrent, _vp, [])
    _sig(cf.CFRunLoopAddSource, None, [_vp, _vp, _vp])
    _sig(cf.CFRunLoopRemoveSource, None, [_vp, _vp, _vp])
    _sig(cf.CFRunLoopRun, None, [])
    _sig(cf.CFRunLoopStop, None, [_vp])
    _sig(cf.CFGetTypeID, ctypes.c_ulong, [_vp])
    for name in ("CFStringGetTypeID", "CFNumberGetTypeID", "CFBooleanGetTypeID"):
        _sig(getattr(cf, name), ctypes.c_ulong, [])


def _setup_cg(cg):
    _sig(cg.CGWindowListCopyWindowInfo, _vp, [ctypes.c_uint32, ctypes.c_uint32])
    _sig(cg.CGRectMakeWithDictionaryRepresentation, ctypes.c_bool, [_vp, ctypes.POINTER(CGRect)])
    _sig(cg.CGEventCreate, _vp, [_vp])
    _sig(cg.CGEventGetLocation, CGPoint, [_vp])
    _sig(
        cg.CGGetDisplaysWithPoint,
        ctypes.c_int32,
        [CGPoint, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)],
    )
    _sig(cg.CGDisplayBounds, CGRect, [ctypes.c_uint32])
    _sig(cg.CGMainDisplayID, ctypes.c_uint32, [])
    _sig(cg.CGEventCreateKeyboardEvent, _vp, [_vp, ctypes.c_uint16, ctypes.c_bool])
    _sig(cg.CGEventSetFlags, None, [_vp, ctypes.c_uint64])
    _sig(cg.CGEventPost, None, [ctypes.c_uint32, _vp])
    _sig(cg.CGEventCreateMouseEvent, _vp, [_vp, ctypes.c_uint32, CGPoint, ctypes.c_uint32])
    _sig(
        cg.CGEventCreateScrollWheelEvent2,  # non-variadic form (10.13+): safe to call through ctypes
        _vp,
        [_vp, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32, ctypes.c_int32],
    )
    _sig(cg.CGEventKeyboardSetUnicodeString, None, [_vp, ctypes.c_ulong, ctypes.POINTER(ctypes.c_uint16)])
    _sig(cg.CGEventSetIntegerValueField, None, [_vp, ctypes.c_uint32, ctypes.c_int64])
    _sig(cg.CGEventGetIntegerValueField, ctypes.c_int64, [_vp, ctypes.c_uint32])
    _sig(cg.CGEventGetFlags, ctypes.c_uint64, [_vp])
    _sig(cg.CGWarpMouseCursorPosition, ctypes.c_int32, [CGPoint])
    _sig(cg.CGEventSourceKeyState, ctypes.c_bool, [ctypes.c_int32, ctypes.c_uint16])
    _sig(
        cg.CGEventTapCreate,
        _vp,
        [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint64, _TAP_CALLBACK, _vp],
    )
    _sig(cg.CGEventTapEnable, None, [_vp, ctypes.c_bool])


def _setup_ax(ax):
    _sig(ax.AXIsProcessTrusted, ctypes.c_bool, [])
    _sig(ax.AXIsProcessTrustedWithOptions, ctypes.c_bool, [_vp])
    _sig(ax.AXUIElementCreateApplication, _vp, [ctypes.c_int])
    _sig(ax.AXUIElementCopyAttributeValue, ctypes.c_int32, [_vp, _vp, ctypes.POINTER(_vp)])
    _sig(ax.AXUIElementSetAttributeValue, ctypes.c_int32, [_vp, _vp, _vp])
    _sig(ax.AXUIElementPerformAction, ctypes.c_int32, [_vp, _vp])
    _sig(ax.AXValueCreate, _vp, [ctypes.c_uint32, _vp])
    _sig(ax.AXValueGetValue, ctypes.c_bool, [_vp, ctypes.c_uint32, _vp])


def _load_framework(name: str, *fallbacks: str):
    """Load a macOS system framework via dyld (`find_library` first, then explicit bundle paths)."""
    candidates = []
    found = ctypes.util.find_library(name)
    if found:
        candidates.append(found)
    for path in fallbacks:
        if path and path not in candidates:
            candidates.append(path)
    last_err = None
    for path in candidates:
        try:
            return ctypes.CDLL(path)
        except OSError as exc:
            last_err = exc
    logger.error("Could not load macOS framework %s (%s): %s", name, candidates, last_err)
    raise last_err or OSError(f"Could not load macOS framework {name}")


def _libs() -> _Libs:
    """Load the frameworks once. Raises OSError off macOS or if a framework is missing."""
    global _loaded
    if _loaded is not None:
        return _loaded
    if sys.platform != "darwin":
        raise OSError("The macOS frameworks are only available on macOS.")
    with _lock:
        if _loaded is None:
            cf = _load_framework(
                "CoreFoundation",
                CORE_FOUNDATION,
                "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
            )
            cg = _load_framework(
                "CoreGraphics",
                CORE_GRAPHICS,
                "/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",
                "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/CoreGraphics.framework/CoreGraphics",
            )
            ax = _load_framework(
                "ApplicationServices",
                APPLICATION_SERVICES,
                "/System/Library/Frameworks/ApplicationServices.framework/Versions/A/ApplicationServices",
            )
            _setup_cf(cf)
            _setup_cg(cg)
            _setup_ax(ax)
            _loaded = _Libs(cf, cg, ax)
    return _loaded


def available() -> bool:
    return not load_error()


def load_error() -> str:
    """"" when the frameworks load; otherwise the reason, for messages (never a permission problem)."""
    try:
        _libs()
        return ""
    except (OSError, AttributeError, ValueError) as exc:
        return str(exc) or type(exc).__name__


def tap_problem(what: str, error: str, permission_message: str) -> str:
    """Status text for an event tap that did not start: the real error when there is one (frameworks
    missing, a ctypes failure), else the permission advice. Pure function: loads nothing."""
    if isinstance(error, str) and error:
        return f"{what} could not start: macOS Quartz could not load: {error}"
    return permission_message


def _cfstr(text: str):
    """A CFString for `text`, created once and kept for the life of the process (attribute names)."""
    ref = _cfstrings.get(text)
    if ref is None:
        ref = _libs().cf.CFStringCreateWithCString(None, text.encode("utf-8"), kCFStringEncodingUTF8)
        _cfstrings[text] = ref
    return ref


def _to_py(ref):
    """Convert a borrowed CFString / CFNumber / CFBoolean to str / int / bool; anything else -> None."""
    if not ref:
        return None
    cf = _libs().cf
    type_id = cf.CFGetTypeID(ref)
    if type_id == cf.CFStringGetTypeID():
        size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(ref), kCFStringEncodingUTF8) + 1
        buf = ctypes.create_string_buffer(size)
        if cf.CFStringGetCString(ref, buf, size, kCFStringEncodingUTF8):
            return buf.value.decode("utf-8", errors="replace")
        return ""
    if type_id == cf.CFBooleanGetTypeID():
        return bool(cf.CFBooleanGetValue(ref))
    if type_id == cf.CFNumberGetTypeID():
        out = ctypes.c_int64(0)
        cf.CFNumberGetValue(ref, kCFNumberSInt64Type, ctypes.byref(out))
        return int(out.value)
    return None


def _dict_value(d, key: str):
    return _to_py(_libs().cf.CFDictionaryGetValue(d, _cfstr(key)))


def _window_entry(d) -> dict:
    libs = _libs()
    rect = CGRect()
    bounds = libs.cf.CFDictionaryGetValue(d, _cfstr("kCGWindowBounds"))
    if bounds:
        libs.cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect))
    return {
        "id": int(_dict_value(d, "kCGWindowNumber") or 0),
        "pid": int(_dict_value(d, "kCGWindowOwnerPID") or 0),
        "layer": int(_dict_value(d, "kCGWindowLayer") or 0),
        "owner": str(_dict_value(d, "kCGWindowOwnerName") or ""),
        "title": str(_dict_value(d, "kCGWindowName") or ""),  # empty without Screen Recording permission
        "onscreen": bool(_dict_value(d, "kCGWindowIsOnscreen")),
        "x": int(rect.origin.x),
        "y": int(rect.origin.y),
        "w": int(rect.size.width),
        "h": int(rect.size.height),
    }


def window_list(onscreen_only: bool = False) -> list:
    """Every window as a dict, front to back. Needs no permission (titles may be empty)."""
    libs = _libs()
    opts = kCGWindowListExcludeDesktopElements | (kCGWindowListOptionOnScreenOnly if onscreen_only else 0)
    arr = libs.cg.CGWindowListCopyWindowInfo(opts, kCGNullWindowID)
    if not arr:
        return []
    try:
        return [
            _window_entry(libs.cf.CFArrayGetValueAtIndex(arr, i)) for i in range(libs.cf.CFArrayGetCount(arr))
        ]
    finally:
        libs.cf.CFRelease(arr)


def is_trusted() -> bool:
    """True when this process may use the Accessibility API (and post input events)."""
    return bool(_libs().ax.AXIsProcessTrusted())


def request_trust() -> bool:
    """Ask macOS to show its Accessibility prompt for this process; returns the current trust state."""
    libs = _libs()
    key = _vp.in_dll(libs.ax, "kAXTrustedCheckOptionPrompt").value
    keys = (_vp * 1)(key)
    values = (_vp * 1)(libs.true)
    options = libs.cf.CFDictionaryCreate(None, keys, values, 1, libs.key_callbacks, libs.value_callbacks)
    try:
        return bool(libs.ax.AXIsProcessTrustedWithOptions(options))
    finally:
        if options:
            libs.cf.CFRelease(options)


def cursor_location() -> tuple:
    """Mouse position in global top-left-origin points."""
    libs = _libs()
    event = libs.cg.CGEventCreate(None)
    if not event:
        return (0, 0)
    try:
        pt = libs.cg.CGEventGetLocation(event)
        return (int(pt.x), int(pt.y))
    finally:
        libs.cf.CFRelease(event)


def display_bounds_at(x: int, y: int) -> tuple:
    """(x, y, width, height) of the display under the point, else of the main display."""
    libs = _libs()
    displays = (ctypes.c_uint32 * 8)()
    count = ctypes.c_uint32(0)
    err = libs.cg.CGGetDisplaysWithPoint(CGPoint(float(x), float(y)), 8, displays, ctypes.byref(count))
    display = displays[0] if err == 0 and count.value else libs.cg.CGMainDisplayID()
    r = libs.cg.CGDisplayBounds(display)
    return (int(r.origin.x), int(r.origin.y), int(r.size.width), int(r.size.height))


class AXWindow:
    """A borrowed AX window element; valid only inside the `app_windows()` block that produced it."""

    __slots__ = ("ref", "pid")

    def __init__(self, ref, pid: int):
        self.ref = ref
        self.pid = int(pid)


@contextlib.contextmanager
def app_windows(pid: int):
    """Yield the AX windows of process `pid` (empty without Accessibility permission)."""
    libs = _libs()
    app = libs.ax.AXUIElementCreateApplication(int(pid))
    arr = None
    handles = []
    try:
        if app:
            out = _vp()
            if libs.ax.AXUIElementCopyAttributeValue(app, _cfstr("AXWindows"), ctypes.byref(out)) == 0 and out.value:
                arr = out.value
                for i in range(libs.cf.CFArrayGetCount(arr)):
                    handles.append(AXWindow(libs.cf.CFArrayGetValueAtIndex(arr, i), pid))
        yield handles
    finally:
        if arr:
            libs.cf.CFRelease(arr)
        if app:
            libs.cf.CFRelease(app)


def window_id(win: AXWindow) -> int:
    """The CGWindowID of an AX window (0 if the private lookup is unavailable)."""
    libs = _libs()
    if libs.get_window is None:
        return 0
    wid = ctypes.c_uint32(0)
    if libs.get_window(win.ref, ctypes.byref(wid)) != kAXErrorSuccess:
        return 0
    return int(wid.value)


def _copy_ax_value(win: AXWindow, attr: str, value_type: int, struct):
    libs = _libs()
    out = _vp()
    if libs.ax.AXUIElementCopyAttributeValue(win.ref, _cfstr(attr), ctypes.byref(out)) != 0 or not out.value:
        return False
    try:
        return bool(libs.ax.AXValueGetValue(out.value, value_type, ctypes.byref(struct)))
    finally:
        libs.cf.CFRelease(out.value)


def get_frame(win: AXWindow):
    """(x, y, width, height) of an AX window, or None."""
    pos, size = CGPoint(), CGSize()
    if not _copy_ax_value(win, "AXPosition", kAXValueCGPointType, pos):
        return None
    if not _copy_ax_value(win, "AXSize", kAXValueCGSizeType, size):
        return None
    return (int(pos.x), int(pos.y), int(size.width), int(size.height))


def _set_ax_value(win: AXWindow, attr: str, value_type: int, struct) -> bool:
    libs = _libs()
    value = libs.ax.AXValueCreate(value_type, ctypes.byref(struct))
    if not value:
        return False
    try:
        return libs.ax.AXUIElementSetAttributeValue(win.ref, _cfstr(attr), value) == kAXErrorSuccess
    finally:
        libs.cf.CFRelease(value)


def set_frame(win: AXWindow, x: int, y: int, width: int, height: int) -> bool:
    """Move and resize. Position is set again after the size, in case the resize pushed the window."""
    pos = CGPoint(float(x), float(y))
    moved = _set_ax_value(win, "AXPosition", kAXValueCGPointType, pos)
    sized = _set_ax_value(win, "AXSize", kAXValueCGSizeType, CGSize(float(width), float(height)))
    if sized:
        moved = _set_ax_value(win, "AXPosition", kAXValueCGPointType, pos) or moved
    return bool(moved and sized)


def is_minimized(win: AXWindow) -> bool:
    libs = _libs()
    out = _vp()
    if libs.ax.AXUIElementCopyAttributeValue(win.ref, _cfstr("AXMinimized"), ctypes.byref(out)) != 0:
        return False
    try:
        return bool(_to_py(out.value))
    finally:
        if out.value:
            libs.cf.CFRelease(out.value)


def set_minimized(win: AXWindow, minimized: bool) -> bool:
    libs = _libs()
    value = libs.true if minimized else libs.false
    return libs.ax.AXUIElementSetAttributeValue(win.ref, _cfstr("AXMinimized"), value) == kAXErrorSuccess


def raise_window(win: AXWindow) -> bool:
    """Make the window its app's main/focused window and raise it above the app's other windows."""
    libs = _libs()
    libs.ax.AXUIElementSetAttributeValue(win.ref, _cfstr("AXMain"), libs.true)
    libs.ax.AXUIElementSetAttributeValue(win.ref, _cfstr("AXFocused"), libs.true)
    return libs.ax.AXUIElementPerformAction(win.ref, _cfstr("AXRaise")) == kAXErrorSuccess


def is_frontmost(pid: int) -> bool:
    """True if `pid` is currently the frontmost active macOS application (works across Fullscreen Spaces)."""
    libs = _libs()
    app = libs.ax.AXUIElementCreateApplication(int(pid))
    if not app:
        return False
    out = _vp()
    try:
        if libs.ax.AXUIElementCopyAttributeValue(app, _cfstr("AXFrontmost"), ctypes.byref(out)) != 0:
            return False
        return bool(_to_py(out.value))
    finally:
        if out.value:
            libs.cf.CFRelease(out.value)
        libs.cf.CFRelease(app)


def set_frontmost(pid: int) -> bool:
    """Bring process `pid` to the front (HIServices process activation + AXFrontmost)."""
    libs = _libs()
    psn_ok = False
    if libs.get_proc_psn is not None and libs.set_front_psn is not None:
        psn = ProcessSerialNumber()
        if libs.get_proc_psn(int(pid), ctypes.byref(psn)) == 0:
            psn_ok = libs.set_front_psn(ctypes.byref(psn), 0) == 0
    app = libs.ax.AXUIElementCreateApplication(int(pid))
    if not app:
        return psn_ok
    try:
        ax_ok = libs.ax.AXUIElementSetAttributeValue(app, _cfstr("AXFrontmost"), libs.true) == kAXErrorSuccess
        return bool(ax_ok or psn_ok)
    finally:
        libs.cf.CFRelease(app)


def activate_process(pid: int) -> bool:
    """Bring process `pid` to the front through the Process Manager only, without Accessibility.

    The one safe way to re-activate the launcher itself from a worker thread: Accessibility calls
    aimed at our own process (AXFrontmost, AXMain, AXRaise on Tk's windows) are answered by AppKit on
    the Tk main thread behind Tk's back, and can bring the whole app down.
    """
    libs = _libs()
    if libs.get_proc_psn is None or libs.set_front_psn is None:
        return False
    psn = ProcessSerialNumber()
    if libs.get_proc_psn(int(pid), ctypes.byref(psn)) != 0:
        return False
    return libs.set_front_psn(ctypes.byref(psn), 0) == 0


def post_key(kvk: int, down: bool, flags: int = 0) -> bool:
    """Post one key event to the HID stream (it goes to the frontmost app)."""
    libs = _libs()
    event = libs.cg.CGEventCreateKeyboardEvent(None, int(kvk) & 0xFFFF, bool(down))
    if not event:
        return False
    try:
        # Always set the flags, so modifiers the user is physically holding never leak into the event.
        libs.cg.CGEventSetFlags(event, int(flags))
        libs.cg.CGEventPost(kCGHIDEventTap, event)
        return True
    finally:
        libs.cf.CFRelease(event)


# --- input posting (needs Accessibility) -------------------------------------------------------
def _post(event, flags: int = 0) -> bool:
    libs = _libs()
    if not event:
        return False
    try:
        # Always set the flags, so modifiers the user is physically holding never leak into the event.
        libs.cg.CGEventSetFlags(event, int(flags))
        libs.cg.CGEventPost(kCGHIDEventTap, event)
        return True
    finally:
        libs.cf.CFRelease(event)


def post_unicode(code_units, flags: int = 0) -> bool:
    """Type UTF-16 code units (a whole surrogate pair at once) as one key-down/key-up pair."""
    libs = _libs()
    units = (ctypes.c_uint16 * len(code_units))(*[int(u) & 0xFFFF for u in code_units])
    ok = True
    for down in (True, False):
        event = libs.cg.CGEventCreateKeyboardEvent(None, 0, down)
        if event:
            libs.cg.CGEventKeyboardSetUnicodeString(event, len(code_units), units)
        ok = _post(event, flags) and ok
    return ok


def post_mouse(event_type: int, x: int, y: int, button: int = 0, click_state: int = 1, flags: int = 0) -> bool:
    """Post a mouse event at global point (x, y)."""
    libs = _libs()
    event = libs.cg.CGEventCreateMouseEvent(None, int(event_type), CGPoint(float(x), float(y)), int(button))
    if event and event_type not in (MOUSE_MOVED, LEFT_DRAGGED, RIGHT_DRAGGED, OTHER_DRAGGED):
        libs.cg.CGEventSetIntegerValueField(event, _FIELD_CLICK_STATE, int(click_state))
    return _post(event, flags)


def post_scroll(lines: int, flags: int = 0) -> bool:
    """Scroll the wheel by `lines` (positive = away from the user, like a Windows +120 notch)."""
    libs = _libs()
    return _post(libs.cg.CGEventCreateScrollWheelEvent2(None, _kCGScrollEventUnitLine, 1, int(lines), 0, 0), flags)


def warp_cursor(x: int, y: int) -> bool:
    return _libs().cg.CGWarpMouseCursorPosition(CGPoint(float(x), float(y))) == 0


def key_pressed(kvk: int) -> bool:
    """Whether the physical key is down right now (HID state)."""
    return bool(_libs().cg.CGEventSourceKeyState(_kCGEventSourceStateHIDSystemState, int(kvk) & 0xFFFF))


# --- listening to input (needs Input Monitoring; an active tap needs Accessibility) -------------
def listen_allowed(prompt: bool = False) -> bool:
    """Input Monitoring permission (macOS 10.15+). `prompt` asks macOS to show its own dialog."""
    libs = _libs()
    fn = libs.listen_request if prompt else libs.listen_preflight
    return True if fn is None else bool(fn())


def _event_data(libs, event_type: int, event) -> dict:
    get = libs.cg.CGEventGetIntegerValueField
    pt = libs.cg.CGEventGetLocation(event)
    return {
        "type": int(event_type),
        "keycode": int(get(event, _FIELD_KEYCODE)),
        "autorepeat": bool(get(event, _FIELD_AUTOREPEAT)),
        "flags": int(libs.cg.CGEventGetFlags(event)),
        "button": int(get(event, _FIELD_BUTTON_NUMBER)),
        "scroll": int(get(event, _FIELD_SCROLL_AXIS1)),
        "pid": int(get(event, _FIELD_SOURCE_PID)),
        "x": int(pt.x),
        "y": int(pt.y),
    }


class EventTap:
    """A CGEventTap on its own CFRunLoop thread, calling `handler(data: dict) -> bool` per event.

    With `listen_only=False` the tap is active and a handler returning True swallows the event.
    """

    def __init__(self, mask: int, handler, listen_only: bool = True, name: str = "MacEventTap"):
        self.mask = int(mask)
        self.handler = handler
        self.listen_only = bool(listen_only)
        self.name = name
        self._thread = None
        self._loop = None
        self._ready = threading.Event()
        self._ok = False
        self._callback = None  # strong reference: the C side keeps only a raw pointer
        # Why start() failed when it was not the permission (frameworks missing, a ctypes error); "" otherwise.
        self.error = ""

    def start(self, timeout: float = 2.0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self._ok
        self._ready.clear()
        self._ok = False
        self.error = ""
        self._thread = threading.Thread(target=self._run, daemon=True, name=self.name)
        self._thread.start()
        self._ready.wait(timeout=timeout)
        return self._ok

    def _make_callback(self, libs, tap_box):
        def callback(_proxy, event_type, event, _refcon):
            if event_type in (TAP_DISABLED_BY_TIMEOUT, TAP_DISABLED_BY_USER):
                if tap_box[0]:
                    libs.cg.CGEventTapEnable(tap_box[0], True)  # macOS turns slow taps off: turn it back on
                return event
            try:
                swallow = bool(self.handler(_event_data(libs, event_type, event)))
            except Exception:
                logger.exception("Event tap handler failed")
                swallow = False
            return None if (swallow and not self.listen_only) else event

        return _TAP_CALLBACK(callback)

    def _run(self):
        try:
            libs = _libs()
            tap_box = [None]
            self._callback = self._make_callback(libs, tap_box)
            option = _kCGEventTapOptionListenOnly if self.listen_only else _kCGEventTapOptionDefault
            tap = libs.cg.CGEventTapCreate(
                _kCGSessionEventTap, _kCGHeadInsertEventTap, option, self.mask, self._callback, None
            )
            if not tap:
                return  # refused: missing Input Monitoring / Accessibility permission (error stays "")
            tap_box[0] = tap
            source = libs.cf.CFMachPortCreateRunLoopSource(None, tap, 0)
            self._loop = libs.cf.CFRunLoopGetCurrent()
            libs.cf.CFRunLoopAddSource(self._loop, source, libs.common_modes)
            libs.cg.CGEventTapEnable(tap, True)
            self._ok = True
        except (OSError, AttributeError, ValueError, TypeError, ctypes.ArgumentError) as exc:
            self.error = str(exc) or type(exc).__name__
            logger.error("Event tap %s could not start: %s", self.name, self.error)
            return
        finally:
            self._ready.set()  # start() never waits out its timeout, whatever happened above
        try:
            libs.cf.CFRunLoopRun()
        finally:
            libs.cg.CGEventTapEnable(tap, False)
            libs.cf.CFRunLoopRemoveSource(self._loop, source, libs.common_modes)
            libs.cf.CFMachPortInvalidate(tap)
            libs.cf.CFRelease(source)
            libs.cf.CFRelease(tap)
            self._loop = None

    def stop(self, timeout: float = 2.0) -> None:
        loop = self._loop
        if loop:
            _libs().cf.CFRunLoopStop(loop)
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=timeout)
        self._thread = None
        self._ok = False
