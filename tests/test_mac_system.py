"""macOS resource monitor and folder permissions (Phase 6), verified with mocks only.

No command runs and no real permission changes: stat results and chmod calls are faked.
"""

import os
import stat
import tempfile
import types
import unittest
from unittest import mock

from app.system.mac import folder_perms as fp
from app.system.mac import monitor as mon
from app.ui.controllers import tools as tools_mod
from app.ui.controllers.tools import WindowToolsMixin

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                            200000.
Pages inactive:                          150000.
Pages wired down:                         50000.
"Translation faults":                  99999999.
Pages occupied by compressor:             12144.
"""
GIB = 1024 ** 3


class _Commands:
    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def __call__(self, args, timeout=5.0):
        self.calls.append(list(args))
        return self.outputs.get(tuple(args[:2]), "")


class MacMonitorTests(unittest.TestCase):
    def setUp(self):
        self.cmds = _Commands(
            {
                (mon.SYSCTL, "-n"): f"{16 * GIB}\n",
                (mon.VM_STAT,): VM_STAT,
                (mon.PS, "-A"): " 50.0\n 30,0\n bad\n 20.0\n",
                (mon.PS, "-o"): "  80.0  204800\n",
            }
        )
        patcher = mock.patch.object(mon, "_run", self.cmds)
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(mon.os, "cpu_count", return_value=4):
            self.m = mon.MacSystemMonitor()

    def test_parse_vm_stat(self):
        stats = mon.parse_vm_stat(VM_STAT)
        self.assertEqual(stats["page_size"], 16384)
        self.assertEqual(stats["pages active"], 200000)
        self.assertEqual(stats["translation faults"], 99999999)

    def test_memory_is_active_plus_wired_plus_compressed(self):
        used, total, pct = self.m.get_system_memory()
        expected = (200000 + 50000 + 12144) * 16384
        self.assertAlmostEqual(used, expected / GIB)
        self.assertEqual(total, 16.0)
        self.assertEqual(pct, round(expected * 100 / (16 * GIB)))

    def test_cpu_is_spread_over_all_cores(self):
        self.assertAlmostEqual(self.m.get_system_cpu_percent(), 25.0)
        cpu, ram = self.m.get_process_stats(501)
        self.assertEqual((cpu, ram), (20.0, 200.0))
        self.assertEqual(self.m.get_process_stats(0), (0.0, 0.0))

    def test_commands_use_full_paths(self):
        self.m.get_system_memory()
        self.m.get_system_cpu_percent()
        self.m.get_process_stats(7)
        self.assertTrue(self.cmds.calls)
        self.assertTrue(all(c[0].startswith("/") for c in self.cmds.calls))
        self.assertIn([mon.PS, "-o", "%cpu=", "-o", "rss=", "-p", "7"], self.cmds.calls)

    def test_temperature_is_reported_unavailable(self):
        self.assertFalse(self.m.has_cpu_temperature)
        self.assertEqual(self.m.query_cpu_temperature(force_retry=True), (None, mon.TEMPERATURE_SOURCE))
        self.assertEqual(self.m._temp_provider, "unavailable")  # the window never polls it

    def test_missing_tools_give_zeros(self):
        with mock.patch.object(mon, "_run", return_value=""):
            m = mon.MacSystemMonitor()
            self.assertEqual(m.get_system_memory(), (0.0, 0.0, 0))
            self.assertEqual(m.get_system_cpu_percent(), 0.0)


def _st(mode, uid=501, gid=20):
    return types.SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)


class MacFolderPermissionTests(unittest.TestCase):
    """A fake tree under a real temp folder: only lstat/stat/chmod/getuid are replaced."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "launcher")
        os.mkdir(self.root)
        self.paths = {
            self.root: _st(stat.S_IFDIR | 0o775),
            os.path.join(self.root, "app.py"): _st(stat.S_IFREG | 0o666),
            os.path.join(self.root, "run.command"): _st(stat.S_IFREG | 0o755),
            os.path.join(self.root, "data"): _st(stat.S_IFDIR | 0o700),
        }
        self.chmods = []
        real_lstat = os.lstat

        def fake_lstat(p, *a, **k):
            return self.paths[p] if p in self.paths else real_lstat(p, *a, **k)

        def fake_chmod(p, mode):
            self.chmods.append((os.path.relpath(p, self.root), oct(mode)))
            old = self.paths[p]
            self.paths[p] = _st(stat.S_IFMT(old.st_mode) | mode, old.st_uid, old.st_gid)

        for patcher in (
            mock.patch.object(fp.os, "lstat", fake_lstat),
            mock.patch.object(fp.os, "stat", fake_lstat),
            mock.patch.object(fp.os, "chmod", fake_chmod),
            mock.patch.object(fp.os, "getuid", return_value=501, create=True),
            mock.patch.object(fp, "_tree_paths", lambda path: iter(list(self.paths))),
            mock.patch.object(fp, "_group_name", lambda gid: "group staff"),
            mock.patch.object(fp, "_user_name", lambda uid: f"user u{uid}"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_group_and_other_write_bits_and_foreign_owners_are_loose(self):
        found = fp.find_loose_write_access(self.root)
        self.assertEqual([a.name for a in found], ["group staff"])
        self.paths[self.root] = _st(stat.S_IFDIR | 0o757, uid=0)  # root-owned is fine; world write is not
        self.assertEqual([a.sid for a in fp.find_loose_write_access(self.root)], ["other"])
        self.paths[self.root] = _st(stat.S_IFDIR | 0o700, uid=502)
        self.assertEqual([a.name for a in fp.find_loose_write_access(self.root)], ["user u502"])

    def test_tree_scan_lists_every_item(self):
        loose, unreadable = fp.find_loose_write_access_tree(self.root)
        self.assertEqual(sorted(rel for rel, _a in loose), [".", "app.py", "app.py"])
        self.assertEqual(unreadable, [])

    def test_restrict_makes_folders_700_and_files_owner_only(self):
        ok, msg = fp.restrict_to_current_user(self.root)
        self.assertTrue(ok, msg)
        self.assertEqual(
            sorted(self.chmods), [(".", "0o700"), ("app.py", "0o600"), ("run.command", "0o700")]
        )  # data/ was already 700: untouched

    def test_items_owned_by_someone_else_are_reported(self):
        self.paths[os.path.join(self.root, "app.py")] = _st(stat.S_IFREG | 0o644, uid=502)
        ok, msg = fp.restrict_to_current_user(self.root)
        self.assertFalse(ok)
        self.assertIn("app.py (owned by user u502)", msg)

    def test_refuses_top_level_and_home_folders(self):
        with mock.patch.object(fp.os.path, "realpath", side_effect=lambda p: "/Users" if p == self.root else p):
            ok, msg = fp.restrict_to_current_user(self.root)
        self.assertFalse(ok)
        self.assertIn("Refusing", msg)
        self.assertEqual(self.chmods, [])

    def test_undo_command(self):
        self.assertEqual(fp.undo_command("/x y"), 'chmod -R u+rwX,go+rX "/x y"')


class FolderWarningWordingTests(unittest.TestCase):
    def _warning(self, backend):
        shown = {}
        app = types.SimpleNamespace(_folder_acl_ignore=False, _folder_access_targets=lambda: ["/data"])

        def ask(_parent, _title, message, _choices):
            shown["message"] = message
            return "later"

        with mock.patch.object(tools_mod, "folder_acl", backend), mock.patch.object(tools_mod, "ask_choice", ask):
            WindowToolsMixin._check_folder_access(app)
        return shown["message"]

    def test_mac_wording(self):
        backend = types.SimpleNamespace(
            TEXTS=fp.TEXTS, find_loose_write_access=lambda d: [fp.LooseAccess("other", "everyone (all users)", 2)]
        )
        message = self._warning(backend)
        self.assertIn("Other user accounts on this Mac (everyone (all users))", message)
        self.assertNotIn("Windows", message)

    def test_windows_wording_is_unchanged(self):
        backend = types.SimpleNamespace(find_loose_write_access=lambda d: [types.SimpleNamespace(name="Users")])
        message = self._warning(backend)
        self.assertIn("Other Windows accounts on this PC (Users) can change files in:", message)
        self.assertIn("only your account (plus SYSTEM and Administrators) can use it?", message)


if __name__ == "__main__":
    unittest.main()
