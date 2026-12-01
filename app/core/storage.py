"""Encrypted/plain storage helpers for accounts.enc.json (100% backward-compatible)."""

import json
import os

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

    def decrypt(self, raw: dict, password: str) -> dict:
        return decrypt_data(raw, password)

    def save(self, accounts: list, settings: dict, password: str):
        clean_accounts = [{k: v for k, v in acc.items() if not k.startswith("_")} for acc in accounts]
        payload = {"accounts": clean_accounts, "settings": settings}
        if password:
            out = encrypt_data(payload, password)
        else:
            out = {"encrypted": False, "accounts": clean_accounts, "settings": settings}
        with open(self.data_file, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2, ensure_ascii=False)
