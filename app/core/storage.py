"""Storage for accounts.enc.json (accounts + settings).

File schemes (detected with AccountStorage.scheme):
- "dpapi":    {"encrypted": true, "scheme": "dpapi", "blob": "<base64>"}
              Protected by the current Windows account; used when no master password is set.
- "keychain": {"encrypted": true, "scheme": "keychain", "blob": "<base64>"}
              macOS equivalent of "dpapi": a random key kept in the login Keychain (app.core.keychain).
              Which of the two is written depends on the OS (app.platform.user_protect).
- "password": {"encrypted": true, "v": 2, "kdf": "pbkdf2-sha256", "iter": 600000,
               "salt", "nonce", "ciphertext", "tag"}  (master password)
              Files without "v" are the older v1 format (see app.core.crypto); they are still
              read, and rewritten as v2 right after they are unlocked.
- "plain":    {"encrypted": false, "accounts": [...], "settings": {...}}
              Legacy files only (and non-Windows); converted to "dpapi" on the next save.
"""

import base64
import binascii
import json
import os
import secrets

from app.core.crypto import CURRENT_PARAMS, decrypt_with_key, encrypt_with_key, kdf_params, key_for
from app.platform import user_protect  # per-user key protection: DPAPI on Windows, Keychain on macOS

_REQUIRED_B64_FIELDS = {
    "dpapi": ("blob",),
    "keychain": ("blob",),
    "password": ("salt", "nonce", "ciphertext", "tag"),
}
USER_SCHEMES = ("dpapi", "keychain")  # protected by the OS user account, no password


def user_scheme() -> str:
    """The no-password scheme this OS writes ("dpapi" on Windows, "keychain" on macOS)."""
    return getattr(user_protect, "SCHEME", "dpapi")


class DamagedFileError(ValueError):
    """The accounts file exists but is not a readable accounts file (truncated, not JSON, missing fields).

    Distinct from a wrong master password or a file protected by another Windows account.
    """


class AccountStorage:
    """Handles reading and writing accounts + settings JSON."""

    def __init__(self, data_file: str):
        self.data_file = data_file
        # (master password, kdf params, salt, derived key) from the last unlock or save. The password itself
        # is already kept in memory by the app (master_password), so this exposes nothing new.
        self._pw_key: tuple | None = None

    def exists(self) -> bool:
        return os.path.exists(self.data_file)

    def read_raw(self) -> dict:
        """Load the file and check its structure. Raises DamagedFileError if it can't be an accounts file."""
        try:
            with open(self.data_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (ValueError, UnicodeDecodeError) as e:  # JSONDecodeError is a ValueError
            raise DamagedFileError(f"not valid JSON ({e})") from e
        self._validate(raw)
        return raw

    @classmethod
    def _validate(cls, raw) -> None:
        if not isinstance(raw, dict):
            raise DamagedFileError("not a JSON object")
        fields = _REQUIRED_B64_FIELDS.get(cls.scheme(raw))
        if fields is None:  # plain
            if not isinstance(raw.get("accounts", []), list) or not isinstance(raw.get("settings") or {}, dict):
                raise DamagedFileError("accounts or settings have the wrong type")
            return
        for key in fields:
            value = raw.get(key)
            if not isinstance(value, str) or not value:
                raise DamagedFileError(f"missing field '{key}'")
            try:
                base64.b64decode(value, validate=True)
            except (ValueError, binascii.Error) as e:
                raise DamagedFileError(f"field '{key}' is not valid base64") from e
        if cls.scheme(raw) == "password":
            try:
                kdf_params(raw)  # unknown version or out-of-range round count
            except ValueError as e:
                raise DamagedFileError(str(e)) from e

    @staticmethod
    def scheme(raw: dict) -> str:
        if raw.get("scheme") in USER_SCHEMES:
            return raw["scheme"]
        if raw.get("encrypted"):
            return "password"
        return "plain"

    def decrypt(self, raw: dict, password: str) -> dict:
        params = kdf_params(raw)  # v1 (old files) or v2
        salt = base64.b64decode(raw["salt"])
        key = self._cached_key(password, params, salt) or key_for(params, password, salt)
        data = decrypt_with_key(raw, key)  # ValueError on a wrong password: nothing is remembered
        self._pw_key = (password, params, salt, key)
        return data

    def needs_upgrade(self, raw: dict) -> bool:
        """True for a password-protected file in an older format (rewritten as v2 on the next save)."""
        if self.scheme(raw) != "password":
            return False
        try:
            return kdf_params(raw) != CURRENT_PARAMS
        except ValueError:
            return False

    def _cached_key(self, password: str, params: tuple, salt: bytes | None = None):
        cached = self._pw_key
        if cached and cached[0] == password and cached[1] == params and (salt is None or cached[2] == salt):
            return cached[3]
        return None

    def _password_key(self, password: str) -> tuple:
        """(salt, key) for saving in the current format. PBKDF2 runs once per password per session
        instead of on every save; each save still gets a fresh random nonce. A key remembered from
        unlocking an old-format file is not reused: the first save derives a v2 key (new salt)."""
        if self._cached_key(password, CURRENT_PARAMS) is None:
            salt = secrets.token_bytes(16)
            self._pw_key = (password, CURRENT_PARAMS, salt, key_for(CURRENT_PARAMS, password, salt))
        return self._pw_key[2], self._pw_key[3]

    def decrypt_windows(self, raw: dict) -> dict:
        """Decrypt a "dpapi" (Windows) or "keychain" (macOS) file. Raises ValueError if this OS
        user cannot read it, including a file protected on the other OS."""
        if self.scheme(raw) != user_scheme():
            raise ValueError("This accounts file was protected by a user account on another operating system.")
        try:
            blob = base64.b64decode(raw["blob"], validate=True)
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Corrupted Windows-protected accounts file: {e}") from e
        plaintext = user_protect.unprotect(blob)
        try:
            return json.loads(plaintext.decode("utf-8"))
        except ValueError as e:
            raise ValueError(f"Corrupted Windows-protected accounts file: {e}") from e

    def save(self, accounts: list, settings: dict, password: str):
        """Save with the master password if set, otherwise with the Windows account (DPAPI)."""
        # dict(acc) copies in one step, so a worker thread adding runtime keys (_status, _pids…)
        # while we filter can't raise "dictionary changed size during iteration".
        clean_accounts = [{k: v for k, v in dict(acc).items() if not k.startswith("_")} for acc in list(accounts)]
        payload = {"accounts": clean_accounts, "settings": settings}
        if password:
            salt, key = self._password_key(password)
            out = encrypt_with_key(payload, salt, key, CURRENT_PARAMS)
        elif user_protect.available():
            blob = user_protect.protect(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            out = {"encrypted": True, "scheme": user_scheme(), "blob": base64.b64encode(blob).decode("ascii")}
        else:
            out = {"encrypted": False, "accounts": clean_accounts, "settings": settings}
        tmp = self.data_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.data_file)  # atomic: a crash never leaves a half-written accounts file
