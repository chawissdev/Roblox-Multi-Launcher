"""Windows DPAPI (CryptProtectData) via ctypes: encrypt bytes with the current Windows user's key.

No password needed: only the same Windows user on the same PC can decrypt. Pure stdlib.
"""

import ctypes
import sys

# App-specific extra entropy so other programs calling plain CryptUnprotectData on the blob fail.
_ENTROPY = b"Roblox-Multi-Launcher/accounts/v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


def available() -> bool:
    return sys.platform == "win32"


if sys.platform == "win32":
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _call(func, data: bytes) -> bytes:
        in_blob, _keep_in = _blob(data)
        ent_blob, _keep_ent = _blob(_ENTROPY)
        out_blob = _DataBlob()
        ok = func(ctypes.byref(in_blob), None, ctypes.byref(ent_blob), None, None,
                  _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob))
        if not ok:
            raise ValueError(f"DPAPI call failed (Windows error {ctypes.get_last_error()}).")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            _kernel32.LocalFree(out_blob.pbData)


def protect(data: bytes) -> bytes:
    """Encrypt `data` for the current Windows user. Raises ValueError on failure."""
    if not available():
        raise ValueError("Windows account protection (DPAPI) is only available on Windows.")
    return _call(_crypt32.CryptProtectData, data)


def unprotect(blob: bytes) -> bytes:
    """Decrypt a blob made by protect(). Raises ValueError if it was made by another user/PC or is corrupt."""
    if not available():
        raise ValueError("Windows account protection (DPAPI) is only available on Windows.")
    return _call(_crypt32.CryptUnprotectData, blob)
