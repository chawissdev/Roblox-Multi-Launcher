"""Storage for accounts.enc.json (accounts + settings).

File schemes (detected with AccountStorage.scheme):
- "dpapi":    {"encrypted": true, "scheme": "dpapi", "blob": "<base64>"}
              Protected by the current Windows account; used when no master password is set.
- "password": {"encrypted": true, "salt", "nonce", "ciphertext", "tag"}  (master password)
- "plain":    {"encrypted": false, "accounts": [...], "settings": {...}}
              Legacy files only (and non-Windows); converted to "dpapi" on the next save.
"""

import base64
import json
import os

from app.core import dpapi
from app.core.crypto import decrypt_data, encrypt_data


class AccountStorage:
    """Handles reading and writing accounts + settings JSON."""

    def __init__(self, data_file: str):
        self.data_file = data_file

    def exists(self) -> bool:
        return os.path.exists(self.data_file)

    def read_raw(self) -> dict:
        with open(self.data_file, "r", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def scheme(raw: dict) -> str:
        if raw.get("scheme") == "dpapi":
            return "dpapi"
        if raw.get("encrypted"):
            return "password"
        return "plain"

    def decrypt(self, raw: dict, password: str) -> dict:
        return decrypt_data(raw, password)

    def decrypt_windows(self, raw: dict) -> dict:
        """Decrypt a "dpapi" file. Raises ValueError if this Windows account cannot read it."""
        try:
            blob = base64.b64decode(raw["blob"], validate=True)
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Corrupted Windows-protected accounts file: {e}") from e
        plaintext = dpapi.unprotect(blob)
        try:
            return json.loads(plaintext.decode("utf-8"))
        except ValueError as e:
            raise ValueError(f"Corrupted Windows-protected accounts file: {e}") from e

    def save(self, accounts: list, settings: dict, password: str):
        """Save with the master password if set, otherwise with the Windows account (DPAPI)."""
        clean_accounts = [{k: v for k, v in acc.items() if not k.startswith("_")} for acc in accounts]
        payload = {"accounts": clean_accounts, "settings": settings}
        if password:
            out = encrypt_data(payload, password)
        elif dpapi.available():
            blob = dpapi.protect(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            out = {"encrypted": True, "scheme": "dpapi", "blob": base64.b64encode(blob).decode("ascii")}
        else:
            out = {"encrypted": False, "accounts": clean_accounts, "settings": settings}
        tmp = self.data_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.data_file)  # atomic: a crash never leaves a half-written accounts file
