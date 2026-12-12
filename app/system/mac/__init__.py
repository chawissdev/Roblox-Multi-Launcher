"""macOS backends, picked by `app.platform` when running on macOS.

Rules (see docs/mac-port-plan.md):
- Nothing here loads an Apple framework or runs a tool at import time; every module imports on any OS.
- External tools are run by full path with an argument list (never a shell).
- Each module mirrors the public API of its Windows counterpart in `app.system` / `app.core`.
"""
