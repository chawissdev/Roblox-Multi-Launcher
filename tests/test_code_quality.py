"""Code-quality ratchet (docs/code-quality-audit.md, Q5). Stdlib only: reads app/ with ast.

The numbers below may only go down. When a refactor shortens a function or removes a silent
except, these tests fail until the allow-list / limit here is lowered to match, so the
improvement can't quietly come undone later.
"""

import ast
import pathlib
import unittest

APP_DIR = pathlib.Path(__file__).resolve().parent.parent / "app"

LONG_FUNCTION_LINES = 80

# "<file>::<Class.method[.nested]>": current length. A function longer than LONG_FUNCTION_LINES
# must be listed here and may not grow; remove an entry once the function is short enough.
ALLOWED_LONG_FUNCTIONS = {
    "app/core/fflags.py::ClientSettingsPatcher.apply_global_settings": 94,
    "app/core/macro_model.py::find_hotkey_step_collisions": 117,
    "app/services/macro_engine.py::MacroEngine.start_macro": 86,
    "app/services/macro_engine.py::MacroEngine._sleep_for_step": 81,
    "app/services/macro_engine.py::MacroEngine._run_foreground_group": 114,
    "app/services/macro_engine.py::MacroEngine._execute_for_hwnd": 88,
    "app/system/bg_input.py::ForegroundInput.ensure_focus": 82,
    "app/system/input_recorder.py::pick_point_once": 111,
    "app/system/input_recorder.py::pick_point_once._loop": 83,
    "app/system/win_utils.py::WindowsUtils._init_winapi": 147,
    "app/system/win_utils.py::WindowsUtils.enable_multi_roblox": 107,
    "app/tools/probe_input.py::main": 106,
    "app/ui/controllers/accounts.py::AccountsMixin._add_account": 81,
    "app/ui/controllers/launch.py::LaunchMixin._run_launch_thread": 103,
    "app/ui/controllers/macros.py::MacrosMixin._toggle_macro_record": 90,
    "app/ui/dialogs/monitor_window.py::MonitorWindow._poll_once": 139,
    "app/ui/dialogs/monitor_window.py::MonitorWindow._poll_once.worker": 112,
    "app/ui/main_window.py::RobloxLauncherApp.__init__": 136,
}

# `except Exception: pass` (or BaseException) with nothing else in the body.
SILENT_EXCEPT_COUNT = 56


def _sources():
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(APP_DIR.parent).as_posix()
        yield rel, ast.parse(path.read_text(encoding="utf-8"), filename=rel)


def _functions(node, prefix=""):
    """(qualified name, node) for every function, including methods and nested functions."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            qual = f"{prefix}.{child.name}" if prefix else child.name
            if not isinstance(child, ast.ClassDef):
                yield qual, child
            yield from _functions(child, qual)
        else:
            yield from _functions(child, prefix)


def _long_functions() -> dict:
    out = {}
    for rel, tree in _sources():
        for qual, fn in _functions(tree):
            length = fn.end_lineno - fn.lineno + 1
            if length > LONG_FUNCTION_LINES:
                out[f"{rel}::{qual}"] = length
    return out


def _handlers():
    for rel, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                yield rel, node


def _is_silent_broad(handler: ast.ExceptHandler) -> bool:
    return (
        isinstance(handler.type, ast.Name)
        and handler.type.id in ("Exception", "BaseException")
        and len(handler.body) == 1
        and isinstance(handler.body[0], ast.Pass)
    )


class CodeQualityRatchetTests(unittest.TestCase):
    def test_no_new_or_longer_long_functions(self):
        problems = []
        for name, length in sorted(_long_functions().items()):
            allowed = ALLOWED_LONG_FUNCTIONS.get(name)
            if allowed is None:
                problems.append(f"{name} is {length} lines (limit {LONG_FUNCTION_LINES}); split it")
            elif length > allowed:
                problems.append(f"{name} grew from {allowed} to {length} lines")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_allow_list_has_no_stale_entries(self):
        current = _long_functions()
        stale = []
        for name, allowed in sorted(ALLOWED_LONG_FUNCTIONS.items()):
            length = current.get(name)
            if length is None:
                stale.append(f"{name}: now {LONG_FUNCTION_LINES} lines or fewer (or renamed): remove it")
            elif length < allowed:
                stale.append(f"{name}: shrank to {length}: lower its entry from {allowed}")
        self.assertEqual(stale, [], "\n".join(stale))

    def test_silent_broad_excepts_do_not_increase(self):
        found = [f"{rel}:{h.lineno}" for rel, h in _handlers() if _is_silent_broad(h)]
        self.assertLessEqual(
            len(found), SILENT_EXCEPT_COUNT, "new `except Exception: pass`; log it or explain it:\n" + "\n".join(found)
        )
        self.assertEqual(len(found), SILENT_EXCEPT_COUNT, f"fewer silent excepts now: lower SILENT_EXCEPT_COUNT to {len(found)}")

    def test_silent_broad_excepts_say_why(self):
        unexplained = []
        for rel, h in _handlers():
            if _is_silent_broad(h):
                lines = (APP_DIR.parent / rel).read_text(encoding="utf-8").splitlines()
                if "#" not in lines[h.lineno - 1] and "#" not in lines[h.body[0].lineno - 1]:
                    unexplained.append(f"{rel}:{h.lineno}")
        self.assertEqual(unexplained, [], "say why the error can be ignored, e.g. `except Exception:  # already closed`")

    def test_no_bare_except(self):
        bare = [f"{rel}:{h.lineno}" for rel, h in _handlers() if h.type is None]
        self.assertEqual(bare, [], "bare `except:` also catches KeyboardInterrupt/SystemExit")


if __name__ == "__main__":
    unittest.main()
