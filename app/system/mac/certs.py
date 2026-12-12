"""HTTPS trust on macOS for Python builds that ship without root certificates.

Python from the python.org installer uses its own OpenSSL and has no root certificates until
"Install Certificates.command" is run. Every HTTPS call to Roblox then fails with
CERTIFICATE_VERIFY_FAILED: an added account can't be verified, and presence and server lists are empty.

When that is the case, the roots are read from Apple's system root store with `/usr/bin/security`
(no third-party package). Verification stays fully on: CERT_REQUIRED and hostname checks, as in
ssl.create_default_context(). Builds that already have roots (Homebrew, or after Install
Certificates) are left alone.
Mock-tested only.
"""

from __future__ import annotations

import logging
import ssl
import subprocess

logger = logging.getLogger(__name__)

SECURITY = "/usr/bin/security"
SYSTEM_ROOTS = "/System/Library/Keychains/SystemRootCertificates.keychain"
PEM_BEGIN = "-----BEGIN CERTIFICATE-----"


def system_roots_pem() -> str:
    """Every certificate in Apple's system root store, as PEM text ("" if it can't be read)."""
    try:
        proc = subprocess.run(
            [SECURITY, "find-certificate", "-a", "-p", SYSTEM_ROOTS],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Could not read the macOS root certificates: %s", exc)
        return ""
    out = proc.stdout or ""
    return out if proc.returncode == 0 and PEM_BEGIN in out else ""


def https_context() -> ssl.SSLContext | None:
    """A verifying context with Apple's roots when Python has none of its own; None to keep the default."""
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0):
        return None
    pem = system_roots_pem()
    if not pem:
        logger.warning(
            "Python has no root certificates and the macOS ones could not be read: HTTPS to Roblox will fail. "
            "Run 'Install Certificates.command' from your Python folder in Applications."
        )
        return None
    try:
        ctx.load_verify_locations(cadata=pem)
    except (ssl.SSLError, ValueError) as exc:
        logger.warning("Could not load the macOS root certificates: %s", exc)
        return None
    return ctx
