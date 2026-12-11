"""Pure-stdlib PBKDF2-HMAC-SHA256 + SHA-256 CTR + HMAC encryption helpers."""

import base64
import hashlib
import hmac
import json
import secrets


# File format versions (the cipher and MAC are the same; only key derivation differs):
# - v1 (no "v" field): PBKDF2-SHA256, 200 000 rounds, 64 bytes out (enc key + mac key). With SHA-256
#   that is two PBKDF2 runs, but checking a password guess only needs the first, so half the work
#   protected nothing.
# - v2 ("v": 2, "kdf": "pbkdf2-sha256", "iter": N): PBKDF2-SHA256 with N rounds (600 000 by default)
#   into one 32-byte master key; the enc and mac keys are split off it with HMAC.
V1_ITERATIONS = 200_000
V2_ITERATIONS = 600_000
KDF_NAME = "pbkdf2-sha256"
# Accepted range when reading: a tampered "iter" must not make unlocking take minutes.
MIN_ITERATIONS = 100_000
MAX_ITERATIONS = 5_000_000
V1_PARAMS = ("v1",)
CURRENT_PARAMS = ("v2", V2_ITERATIONS)


def derive_key(password: str, salt: bytes) -> bytes:
    """v1 key material (PBKDF2 200 000 rounds, 64 bytes). Kept to read old files."""
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, V1_ITERATIONS, dklen=64)


_derive_key = derive_key  # old name


def derive_key_v2(password: str, salt: bytes, iterations: int = V2_ITERATIONS) -> bytes:
    """v2 key material: one 32-byte PBKDF2 master key, split into enc + mac keys with HMAC."""
    master = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    enc_key = hmac.new(master, b"rml-v2-enc", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"rml-v2-mac", hashlib.sha256).digest()
    return enc_key + mac_key


def kdf_params(blob: dict) -> tuple:
    """("v1",) or ("v2", iterations) for a password-protected file; ValueError for an unknown or
    out-of-range header (never trust "iter" blindly: it decides how long unlocking takes)."""
    version = blob.get("v")
    if version is None:
        return V1_PARAMS
    iterations = blob.get("iter")
    if (
        type(version) is int
        and version == 2
        and blob.get("kdf") == KDF_NAME
        and type(iterations) is int
        and MIN_ITERATIONS <= iterations <= MAX_ITERATIONS
    ):
        return ("v2", iterations)
    raise ValueError("Unsupported or damaged encryption header in the accounts file.")


def key_for(params: tuple, password: str, salt: bytes) -> bytes:
    if params[0] == "v2":
        return derive_key_v2(password, salt, params[1])
    return derive_key(password, salt)


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _xor(data: bytes, ks: bytes) -> bytes:
    """Byte-wise XOR of equal-length inputs, done as one big-integer XOR (same bytes, far faster)."""
    n = len(data)
    return (int.from_bytes(data, "little") ^ int.from_bytes(ks[:n], "little")).to_bytes(n, "little")


def encrypt_with_key(data: dict, salt: bytes, key_material: bytes, params: tuple = V1_PARAMS) -> dict:
    """Encrypt with an already-derived key. A new random nonce is used every call, so reusing the
    same salt and key across saves never reuses a keystream. `params` must match how the key was
    derived; it is written to the header so the file can be read back."""
    plaintext = json.dumps(data, ensure_ascii=False).encode("utf-8")
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = key_material[:32], key_material[32:]
    ciphertext = _xor(plaintext, _keystream(enc_key, nonce, len(plaintext)))
    tag = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
    header = {"v": 2, "kdf": KDF_NAME, "iter": params[1]} if params[0] == "v2" else {}
    return {
        "encrypted": True,
        **header,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "tag": base64.b64encode(tag).decode("ascii"),
    }


def decrypt_with_key(blob: dict, key_material: bytes) -> dict:
    salt = base64.b64decode(blob["salt"])
    nonce = base64.b64decode(blob["nonce"])
    ciphertext = base64.b64decode(blob["ciphertext"])
    tag = base64.b64decode(blob["tag"])
    enc_key, mac_key = key_material[:32], key_material[32:]
    expected_tag = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Invalid password or corrupted file.")
    plaintext = _xor(ciphertext, _keystream(enc_key, nonce, len(ciphertext)))
    return json.loads(plaintext.decode("utf-8"))


def encrypt_data(data: dict, password: str) -> dict:
    """Always writes the current format (v2)."""
    salt = secrets.token_bytes(16)
    return encrypt_with_key(data, salt, key_for(CURRENT_PARAMS, password, salt), CURRENT_PARAMS)


def decrypt_data(blob: dict, password: str) -> dict:
    """Reads v1 and v2 files. ValueError on a wrong password, a damaged file or a bad header."""
    params = kdf_params(blob)
    return decrypt_with_key(blob, key_for(params, password, base64.b64decode(blob["salt"])))

