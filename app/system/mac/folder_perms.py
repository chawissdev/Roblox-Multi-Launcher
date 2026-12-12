"""Folder permissions on macOS: the POSIX counterpart of app/system/folder_acl.py (same API).

Write access by "other people" here means:
- the group or "everyone else" write bit (mode & 0o022), or
- the item belongs to another user account (its owner can change its mode at any time).

root plays the part of SYSTEM/Administrators: it can always get in and is not reported.
Nothing here runs on its own: the app calls restrict_to_current_user() only after the user clicked
and confirmed. Folders become 700 (only you), files lose every group/other bit (600 or 700).
Undo with:  chmod -R u+rwX,go+rX "<folder>"

Not covered: macOS ACL entries (`chmod +a`, shown by `ls -le`), which the standard library cannot read.
Mock-tested only.
"""

from __future__ import annotations

import os
import stat
from typing import NamedTuple

# Wording for the folder warning (tools.py keeps the Windows wording as its default).
TEXTS = {
    "others": "Other user accounts on this Mac",
    "restrict_who": "only your account",
    "only_me": "Only your macOS account (and root, which can open anything)",
    "lose_access": "Other accounts on this Mac lose access to it (including any second account of yours). ",
}
_LOOSE_BITS = stat.S_IWGRP | stat.S_IWOTH


class LooseAccess(NamedTuple):
    sid: str  # "group:<gid>", "other" or "owner:<uid>" (named sid to match folder_acl)
    name: str
    mask: int


def undo_command(path: str) -> str:
    return f'chmod -R u+rwX,go+rX "{path}"'


def _group_name(gid: int) -> str:
    try:
        import grp

        return f"group {grp.getgrgid(gid).gr_name}"
    except (ImportError, KeyError):
        return f"group {gid}"


def _user_name(uid: int) -> str:
    try:
        import pwd

        return f"user {pwd.getpwuid(uid).pw_name}"
    except (ImportError, KeyError):
        return f"user {uid}"


def _loose_from_stat(st, me: int) -> list:
    found = []
    if st.st_uid not in (me, 0):
        found.append(LooseAccess(f"owner:{st.st_uid}", _user_name(st.st_uid), stat.S_IMODE(st.st_mode)))
    if st.st_mode & stat.S_IWGRP:
        found.append(LooseAccess(f"group:{st.st_gid}", _group_name(st.st_gid), stat.S_IWGRP))
    if st.st_mode & stat.S_IWOTH:
        found.append(LooseAccess("other", "everyone (all users)", stat.S_IWOTH))
    return found


def find_loose_write_access(path: str) -> list:
    """Who else can change `path` itself. Raises OSError if it can't be read (missing, denied)."""
    return _loose_from_stat(os.stat(path), os.getuid())


def _tree_paths(path: str):
    """`path`, then every folder and file inside. Symlinks are not followed (or listed)."""
    yield path
    for root, dirs, files in os.walk(path):  # os.walk does not follow symlinked folders
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in dirs + files:
            p = os.path.join(root, name)
            if not os.path.islink(p):
                yield p


def find_loose_write_access_tree(path: str) -> tuple:
    """(loose, unreadable) for `path` and everything inside it, like folder_acl's version."""
    me = os.getuid()
    loose, unreadable = [], []
    for p in _tree_paths(path):
        rel = os.path.relpath(p, path)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        except OSError:
            if p == path:
                raise
            unreadable.append(rel)
            continue
        loose.extend((rel, a) for a in _loose_from_stat(st, me))
    return loose, unreadable


def _refused(path: str) -> str:
    home = os.path.realpath(os.path.expanduser("~"))
    real = os.path.realpath(path)
    if real in ("/", home) or os.path.dirname(real) == "/":
        return f"Refusing to change a whole disk, top-level or home folder: {path}"
    return ""


def _restrict_one(p: str, me: int) -> str:
    """chmod one item; returns an error text or ""."""
    st = os.lstat(p)
    if stat.S_ISLNK(st.st_mode):
        return ""
    if st.st_uid != me:
        return f"owned by {_user_name(st.st_uid)}"
    if stat.S_ISDIR(st.st_mode):
        new_mode = 0o700
    else:
        new_mode = stat.S_IMODE(st.st_mode) & 0o700 | stat.S_IRUSR | stat.S_IWUSR
    if stat.S_IMODE(st.st_mode) != new_mode:
        os.chmod(p, new_mode)
    return ""


def restrict_to_current_user(path: str) -> tuple:
    """Folders to 700 and files to owner-only, for `path` and everything inside (symlinks are not
    followed). Returns (ok, message); afterwards checks the whole tree again."""
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        return False, f"Not a folder: {path}"
    refused = _refused(path)
    if refused:
        return False, refused
    me = os.getuid()
    errors = []
    for p in _tree_paths(path):
        try:
            problem = _restrict_one(p, me)
        except FileNotFoundError:
            continue
        except OSError as e:
            problem = e.strerror or str(e)
        if problem:
            errors.append(f"{os.path.relpath(p, path)} ({problem})")
    try:
        left, unreadable = find_loose_write_access_tree(path)
    except OSError as e:
        return False, f"Permissions changed, but could not be checked: {e}"
    if errors or left:
        first = errors[0] if errors else f"{left[0][0]} ({left[0][1].name})"
        return False, f"{len(errors) or len(left)} item(s) could not be restricted, e.g. {first}"
    if unreadable:
        return False, f"Permissions changed, but {len(unreadable)} item(s) could not be checked, e.g. {unreadable[0]}"
    return True, f"Only your account can open or change {path} now."
