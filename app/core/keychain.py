"""macOS replacement for DPAPI: encrypt bytes with a random key kept in the user's login Keychain.

Same API as `app.core.dpapi` (available / protect / unprotect), chosen by `app.platform` on macOS.
No password needed: only this macOS user, with the Keychain unlocked, can read the key.

- The 256-bit key is created on first use and stored as a generic password (service SERVICE,
  account ACCOUNT) with `/usr/bin/security`. It is written through `security -i` on stdin, so the
  key never appears in a process command line (visible to other users with `ps`).
- An existing key is never overwritten: losing it would make every file protected with it unreadable.
- Blob layout: MAGIC | nonce (16) | ciphertext | HMAC-SHA256 tag (32). The cipher is the same
  SHA-256 CTR + HMAC construction as the master-password format (`app.core.crypto`), with the enc
  and mac keys split off the Keychain key by HMAC.
"""

import hashlib
import hmac
import os
import secrets
import subprocess
import sys

from app.core.crypto import _keystream, _xor

SCHEME = "keychain"
LABEL = "macOS Keychain"
SECURITY = "/usr/bin/security"  # full path: never a planted `security` from the current folder
SERVICE = "Roblox-Multi-Launcher"
ACCOUNT = "accounts-key-v1"
MAGIC = b"RMLK1"
_NONCE_LEN = 16
_TAG_LEN = 32
_KEY_LEN = 32
_ITEM_NOT_FOUND = 44  # `security` exit status for errSecItemNotFound
_TIMEOUT = 60  # seconds; the first read may wait for the user to answer a Keychain prompt


def available() -> bool:
    return sys.platform == "darwin" and os.path.isfile(SECURITY)


def _run(args, stdin_text=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [SECURITY, *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
    )


def _read_key():
    """The stored key, or None if there is none yet. ValueError if the Keychain refuses or it is malformed."""
    proc = _run(["find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"])
    if proc.returncode == _ITEM_NOT_FOUND:
        return None
    if proc.returncode != 0:
        raise ValueError(f"Could not read the key from the macOS Keychain (security exit {proc.returncode}).")
    try:
        key = bytes.fromhex((proc.stdout or "").strip())
    except ValueError:
        raise ValueError("The Keychain entry for this app is not a valid key.") from None
    if len(key) != _KEY_LEN:
        raise ValueError("The Keychain entry for this app is not a valid key.")
    return key


def _create_key() -> bytes:
    key = secrets.token_bytes(_KEY_LEN)
    # No -U: if an entry appeared meanwhile, `add` fails and the read-back below returns that one.
    command = f"add-generic-password -s {SERVICE} -a {ACCOUNT} -w {key.hex()}\n"
    _run(["-i"], stdin_text=command)
    stored = _read_key()
    if stored is None:
        raise ValueError("Could not save a key in the macOS Keychain.")
    return stored


def _get_key(create: bool) -> bytes:
    if not available():
        raise ValueError("macOS Keychain protection is only available on macOS.")
    try:
        key = _read_key()
        if key is None:
            if not create:
                raise ValueError("No key for this app in the macOS Keychain (another Mac or user?).")
            key = _create_key()
    except (OSError, subprocess.SubprocessError) as e:
        raise ValueError(f"Could not use the macOS Keychain: {type(e).__name__}") from None
    return key


def _split(key: bytes) -> tuple:
    enc_key = hmac.new(key, b"rml-keychain-enc", hashlib.sha256).digest()
    mac_key = hmac.new(key, b"rml-keychain-mac", hashlib.sha256).digest()
    return enc_key, mac_key


def seal(data: bytes, key: bytes) -> bytes:
    """Encrypt `data` with `key` (exposed for tests; protect() supplies the Keychain key)."""
    enc_key, mac_key = _split(key)
    nonce = secrets.token_bytes(_NONCE_LEN)
    ciphertext = _xor(data, _keystream(enc_key, nonce, len(data))) if data else b""
    tag = hmac.new(mac_key, MAGIC + nonce + ciphertext, hashlib.sha256).digest()
    return MAGIC + nonce + ciphertext + tag


def open_sealed(blob: bytes, key: bytes) -> bytes:
    """Decrypt a seal() blob. ValueError if it was made with another key or was changed."""
    head = len(MAGIC) + _NONCE_LEN
    if len(blob) < head + _TAG_LEN or not blob.startswith(MAGIC):
        raise ValueError("Not a Keychain-protected blob.")
    nonce = blob[len(MAGIC):head]
    ciphertext, tag = blob[head:-_TAG_LEN], blob[-_TAG_LEN:]
    enc_key, mac_key = _split(key)
    expected = hmac.new(mac_key, MAGIC + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("This file was protected by a different Mac user or Keychain, or it is damaged.")
    return _xor(ciphertext, _keystream(enc_key, nonce, len(ciphertext))) if ciphertext else b""


def protect(data: bytes) -> bytes:
    """Encrypt `data` for the current macOS user. Raises ValueError on failure."""
    return seal(data, _get_key(create=True))


def unprotect(blob: bytes) -> bytes:
    """Decrypt a blob made by protect(). Raises ValueError if this user's Keychain cannot open it."""
    return open_sealed(blob, _get_key(create=False))
