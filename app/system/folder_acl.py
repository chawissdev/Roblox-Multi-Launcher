"""Folder permissions: find write access that other local users have, and restrict a folder to
the current Windows account (plus SYSTEM and Administrators) with icacls.

Everything is matched by SID, so it works the same on any Windows display language. Nothing here
runs on its own: the app only calls restrict_to_current_user() after the user clicked and
confirmed. Undo with:  icacls "<folder>" /reset /T
"""

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from typing import NamedTuple

# Well-known groups that mean "other people who can sign in to this PC".
BROAD_SIDS = {
    "S-1-1-0": "Everyone",
    "S-1-5-11": "Authenticated Users",
    "S-1-5-32-545": "Users",
    "S-1-5-4": "Interactive",
    "S-1-5-32-546": "Guests",
    "S-1-5-32-547": "Power Users",
    "S-1-5-7": "Anonymous",
}
SYSTEM_SID = "S-1-5-18"
ADMINS_SID = "S-1-5-32-544"

# Rights that let someone change, add or remove files (or the permissions themselves).
_WRITE_RIGHTS = (
    0x0002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x0004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY (a new folder next to the code can shadow a module)
    | 0x0040  # FILE_DELETE_CHILD
    | 0x10000  # DELETE
    | 0x40000  # WRITE_DAC
    | 0x80000  # WRITE_OWNER
    | 0x10000000  # GENERIC_ALL
    | 0x40000000  # GENERIC_WRITE
)
_ACCESS_ALLOWED_ACE_TYPE = 0
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x4
_CREATE_NO_WINDOW = 0x08000000


class LooseAccess(NamedTuple):
    sid: str
    name: str
    mask: int


def icacls_exe() -> str:
    """Full path, so a planted icacls.exe in the app or current folder is never run."""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    return os.path.join(root, "System32", "icacls.exe")


def grants_write(mask: int) -> bool:
    return bool(mask & _WRITE_RIGHTS)


def is_loose_principal(sid: str, current_sid: str) -> bool:
    """True for broad groups and for any other user account. Not for the current user, SYSTEM,
    Administrators, CREATOR OWNER, services (S-1-5-80-*) or app capabilities (S-1-15-*)."""
    if sid == current_sid:
        return False
    if sid in BROAD_SIDS:
        return True
    return sid.startswith("S-1-5-21-")  # a local or domain user/group other than us


# --- Win32 ---------------------------------------------------------------------------------


class _ACL(ctypes.Structure):
    _fields_ = [
        ("AclRevision", wintypes.BYTE),
        ("Sbz1", wintypes.BYTE),
        ("AclSize", wintypes.WORD),
        ("AceCount", wintypes.WORD),
        ("Sbz2", wintypes.WORD),
    ]


class _ACE_HEADER(ctypes.Structure):
    _fields_ = [("AceType", wintypes.BYTE), ("AceFlags", wintypes.BYTE), ("AceSize", wintypes.WORD)]


class _ACCESS_ALLOWED_ACE(ctypes.Structure):
    _fields_ = [("Header", _ACE_HEADER), ("Mask", wintypes.DWORD), ("SidStart", wintypes.DWORD)]


def _api():
    if sys.platform != "win32":
        raise OSError("Folder permissions can only be checked on Windows.")
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.LookupAccountSidW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.c_int),
    ]
    advapi32.LookupAccountSidW.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return advapi32, kernel32


def _sid_to_str(advapi32, kernel32, psid) -> str:
    out = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return out.value
    finally:
        kernel32.LocalFree(out)


def _account_name(advapi32, psid, sid: str) -> str:
    if sid in BROAD_SIDS:
        return BROAD_SIDS[sid]
    name = ctypes.create_unicode_buffer(256)
    domain = ctypes.create_unicode_buffer(256)
    n_name, n_domain, use = wintypes.DWORD(256), wintypes.DWORD(256), ctypes.c_int()
    if advapi32.LookupAccountSidW(None, psid, name, ctypes.byref(n_name), domain, ctypes.byref(n_domain), ctypes.byref(use)):
        return f"{domain.value}\\{name.value}" if domain.value else name.value
    return sid  # deleted account or unknown domain


def current_user_sid() -> str:
    advapi32, kernel32 = _api()
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        psid = ctypes.c_void_p.from_buffer(buf).value  # TOKEN_USER.User.Sid
        return _sid_to_str(advapi32, kernel32, psid)
    finally:
        kernel32.CloseHandle(token)


def _loose_entries(advapi32, kernel32, me: str, path: str, names: dict) -> dict:
    """{sid: LooseAccess} for one path. `names` caches account names across calls."""
    dacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    err = advapi32.GetNamedSecurityInfoW(
        path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None, ctypes.byref(dacl), None, ctypes.byref(sd)
    )
    if err:
        raise ctypes.WinError(err)
    try:
        if not dacl.value:  # a NULL DACL gives everyone full access
            return {"S-1-1-0": LooseAccess("S-1-1-0", BROAD_SIDS["S-1-1-0"], 0x10000000)}
        found = {}
        acl = _ACL.from_address(dacl.value)
        for i in range(acl.AceCount):
            pace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, i, ctypes.byref(pace)):
                continue
            ace = _ACCESS_ALLOWED_ACE.from_address(pace.value)
            if ace.Header.AceType != _ACCESS_ALLOWED_ACE_TYPE or not grants_write(ace.Mask):
                continue
            psid = pace.value + _ACCESS_ALLOWED_ACE.SidStart.offset
            sid = _sid_to_str(advapi32, kernel32, psid)
            if is_loose_principal(sid, me):
                if sid not in names:
                    names[sid] = _account_name(advapi32, psid, sid)
                prev = found.get(sid)
                found[sid] = LooseAccess(sid, names[sid], ace.Mask | (prev.mask if prev else 0))
        return found
    finally:
        kernel32.LocalFree(sd)


def find_loose_write_access(path: str) -> list:
    """Allow entries on `path` that give write rights to another local user or a broad group.
    Inherit-only entries count too: they apply to every file created inside. Raises OSError if
    the permissions can't be read (missing path, access denied, not Windows)."""
    advapi32, kernel32 = _api()
    return list(_loose_entries(advapi32, kernel32, current_user_sid(), path, {}).values())


def _is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _tree_paths(path: str):
    """`path`, then every folder and file inside. Symlinks and junctions are not followed (or
    listed): what they point to is outside this folder."""
    yield path
    for root, dirs, files in os.walk(path):  # os.walk doesn't follow symlinks; junctions are dropped below
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(root, d))]
        for name in dirs + files:
            p = os.path.join(root, name)
            if name in dirs or not _is_link(p):
                yield p


def find_loose_write_access_tree(path: str) -> tuple:
    """(loose, unreadable) for `path` and everything inside it.

    loose: [(relative path, LooseAccess)]; unreadable: relative paths whose permissions could not
    be read. Items deleted meanwhile are skipped. Raises OSError if `path` itself can't be read.
    """
    advapi32, kernel32 = _api()
    me = current_user_sid()
    names: dict = {}
    loose, unreadable = [], []
    for p in _tree_paths(path):
        rel = os.path.relpath(p, path)
        try:
            entries = _loose_entries(advapi32, kernel32, me, p, names)
        except FileNotFoundError:
            continue
        except OSError:
            if p == path:
                raise
            unreadable.append(rel)
            continue
        loose.extend((rel, a) for a in entries.values())
    return loose, unreadable


def _run_icacls(args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [icacls_exe(), *args],
        capture_output=True,
        text=True,
        timeout=300,
        creationflags=_CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _icacls_error(proc) -> str:
    text = (proc.stderr or proc.stdout or "").strip().splitlines()
    return text[0] if text else f"icacls exit code {proc.returncode}"


def restrict_to_current_user(path: str) -> tuple:
    """Give full control of `path` (and everything inside) to the current user, SYSTEM and
    Administrators only: inherited entries are removed, other users' and broad groups' explicit
    entries are removed throughout. Returns (ok, message); afterwards checks the folder and
    everything inside it (symlinks and junctions are not followed)."""
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return False, f"Not a folder: {path}"
    if os.path.dirname(path.rstrip("\\/")) in ("", path.rstrip("\\/")) or os.path.splitdrive(path)[1] in ("\\", "/", ""):
        return False, f"Refusing to change a whole drive: {path}"
    try:
        me = current_user_sid()
        # Every SID with write access anywhere inside, not only on the folder itself: a grant made
        # directly on one file or subfolder would survive otherwise.
        loose_before, _unreadable = find_loose_write_access_tree(path)
    except OSError as e:
        return False, f"Could not read the folder's permissions: {e}"
    to_remove = set(BROAD_SIDS) | {a.sid for _rel, a in loose_before}
    # 1) Only us, SYSTEM and Administrators on the folder; inherited entries go (this also
    #    updates what existing files and subfolders inherit).
    proc = _run_icacls([path, "/inheritance:r", "/grant:r", f"*{me}:(OI)(CI)F", f"*{SYSTEM_SID}:(OI)(CI)F", f"*{ADMINS_SID}:(OI)(CI)F"])
    if proc.returncode != 0:
        return False, _icacls_error(proc)
    # 2) Explicit entries for other users/groups, on the folder and anything inside. One SID per
    #    call: a group that doesn't exist on this PC (e.g. Power Users on newer Windows) makes
    #    icacls skip the whole command.
    for sid in sorted(to_remove):
        _run_icacls([path, "/remove:g", f"*{sid}", "/T", "/C", "/Q"])
    try:
        left, unreadable = find_loose_write_access_tree(path)
    except OSError as e:
        return False, f"Permissions changed, but could not be checked: {e}"
    if left:
        first = {}
        for rel, a in left:
            first.setdefault(a.name, rel)
        return False, "Still writable by: " + ", ".join(f"{name} ({rel})" for name, rel in first.items())
    if unreadable:
        return False, f"Permissions changed, but {len(unreadable)} item(s) could not be checked, e.g. {unreadable[0]}"
    return True, f"Only your account, SYSTEM and Administrators can change {path} now."
