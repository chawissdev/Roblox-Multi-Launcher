"""Controller mixin for the Macros tab: CRUD, Record & Replay, Step Editor, Hotkeys & Schedule."""

from __future__ import annotations

import contextlib
import copy
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import app.config as app_config
from app.core.macro_model import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    Macro,
    MacroSchedule,
    MacroStep,
    find_hotkey_step_collisions,
    is_safe_global_hotkey,
    parse_hotkey,
    validate_steps,
)
from app.core.macro_scheduler import MacroScheduler
from app.core.macro_storage import (
    CorruptMacroFileError,
    DEFAULT_MACRO_SETTINGS,
    MacroStorage,
    SchemaVersionError,
)
from app.services.macro_engine import MacroEngine
from app.platform import DEFAULT_IGNORED_HOTKEYS, InputRecorder, feature_unavailable, pick_point_once
from app.ui.dialogs.input_dialog import ask_string
from app.ui.dialogs.macro_step_dialog import ask_hotkey, ask_macro_step
from app.ui.views.macros_view import (
    COORD_FROM_LABEL,
    COORD_LABELS,
    DELIVERY_FROM_LABEL,
    DELIVERY_LABELS,
    LOOP_FROM_LABEL,
    LOOP_LABELS,
    SCHED_FROM_LABEL,
    SCHED_LABELS,
    SCOPE_FROM_LABEL,
    SCOPE_LABELS,
)

# The launcher's own global hotkeys: (hotkey id, virtual-key code, key name, action label).
# The one place they are defined; the actions are in MacrosMixin._launcher_hotkey_bindings.
LAUNCHER_HOTKEYS = (
    (1, 0x73, "F4", "Trim"),
    (2, 0x75, "F6", "Tiny"),
    (3, 0x76, "F7", "Grid"),
    (4, 0x77, "F8", "Show/Hide"),
    (5, 0x78, "F9", "Min"),
    (6, 0x79, "F10", "Restore"),
)


def launcher_hotkeys(win_utils) -> tuple:
    """LAUNCHER_HOTKEYS this OS can use: on macOS F4 (Trim RAM) is left out, as Trim RAM is hidden there."""
    if feature_unavailable(win_utils, "trim_ram"):
        return tuple(hk for hk in LAUNCHER_HOTKEYS if hk[3] != "Trim")
    return LAUNCHER_HOTKEYS


# Reserved launcher hotkeys (F4, F6-F10) that per-macro hotkeys must not overwrite
LAUNCHER_HOTKEY_NAMES = frozenset(name for _id, _vk, name, _label in LAUNCHER_HOTKEYS)

# Event poll: fast while a macro runs / a recording is on / events just arrived, slow otherwise.
MACRO_POLL_ACTIVE_MS = 100
MACRO_POLL_IDLE_MS = 1000
# Scheduler tick: every second while an enabled schedule exists, otherwise every 5 s.
SCHED_TICK_ACTIVE_MS = 1000
SCHED_TICK_IDLE_MS = 5000


def _format_speed(val: float) -> str:
    """Format macro speed with at least 1 decimal while preserving values like 1.25."""
    s = f"{float(val):.4f}".rstrip("0")
    if s.endswith("."):
        s += "0"
    return s


def _hotkey_release_vks(mods: int, vk: int) -> tuple[int, ...]:
    """Return Win32 VKs to wait for release after a start hotkey fires so modifiers don't bleed into step 1."""
    vks: list[int] = []
    if mods & MOD_CONTROL:
        vks.append(0x11)  # VK_CONTROL
    if mods & MOD_SHIFT:
        vks.append(0x10)  # VK_SHIFT
    if mods & MOD_ALT:
        vks.append(0x12)  # VK_MENU
    if mods & MOD_WIN:
        vks.extend((0x5B, 0x5C))  # VK_LWIN, VK_RWIN
    if vk:
        vks.append(int(vk))
    return tuple(vks)


class MacrosMixin:
    """Mixin for RobloxLauncherApp managing all Macro System features."""

    def _init_macro_vars(self):
        self.macro_select_var = tk.StringVar(value="")
        self.macro_status_var = tk.StringVar(value="Idle · Ready")
        self.macro_mode_var = tk.StringVar(value=DELIVERY_LABELS["foreground"])
        self.macro_scope_var = tk.StringVar(value=SCOPE_LABELS["all"])
        self.macro_coord_var = tk.StringVar(value=COORD_LABELS["relative"])
        self.macro_accounts_var = tk.StringVar(value="")
        self.macro_loop_mode_var = tk.StringVar(value=LOOP_LABELS["once"])
        self.macro_loop_count_var = tk.StringVar(value="1")
        self.macro_loop_delay_var = tk.StringVar(value="0")
        self.macro_loop_jitter_var = tk.StringVar(value="0")
        self.macro_speed_var = tk.StringVar(value="1.0")
        self.macro_hotkey_var = tk.StringVar(value="(None)")
        self.macro_sched_enabled_var = tk.BooleanVar(value=False)
        self.macro_sched_mode_var = tk.StringVar(value=SCHED_LABELS["interval"])
        self.macro_sched_value_var = tk.StringVar(value="300")
        self.macro_next_run_var = tk.StringVar(value="Off")
        self.macro_rec_move_var = tk.BooleanVar(value=False)
        self.macro_debug_log_var = tk.BooleanVar(value=False)
        self.macro_global_hk_var = tk.StringVar(value="Rec: F11 · Play/Stop: Ctrl+Shift+P")

        self.macros: list[Macro] = []
        self.macro_settings: dict = dict(DEFAULT_MACRO_SETTINGS)
        self._selected_macro_id: str | None = None
        self._macro_ui_loading = False
        self._macro_save_blocked = False
        self._macro_corrupt_backup: str | None = None
        self._capture_dialog_open = False
        self._pick_in_progress = False
        self._fg_relaxed_active = False
        self._macro_poll_id = None
        self._macro_sched_id = None
        self._recorder_queue: queue.Queue[MacroStep] = queue.Queue()
        self._recording_target_macro_id: str | None = None
        self._recorded_live_count = 0

        self.macro_storage = MacroStorage(app_config.MACROS_FILE)
        self.macro_scheduler = MacroScheduler()
        self.macro_engine = MacroEngine(
            win_utils=self.win_utils,
            debug_log_path=app_config.MACRO_DEBUG_LOG,
            debug_enabled=False,
        )
        self.input_recorder = InputRecorder(
            win_utils=self.win_utils,
            on_step=self._on_recorder_step_threadsafe,
        )

    def _start_macro_subsystem(self):
        """Load macros.json, sync UI, reload global hotkeys, and start poll/scheduler timers."""
        self._load_macros_from_disk()
        self._sync_macro_ui()
        self._reload_all_hotkeys()
        self._schedule_macro_poll()
        self._schedule_macro_scheduler_tick()

    def _load_macros_from_disk(self):
        self._macro_save_blocked = False
        try:
            loaded, settings = self.macro_storage.load()
            self.macros = loaded
            self.macro_settings = settings
            self.macro_rec_move_var.set(bool(settings.get("record_mouse_move", False)))
            self.macro_debug_log_var.set(bool(settings.get("debug_log", False)))
            self.macro_engine.configure_debug_log(
                app_config.MACRO_DEBUG_LOG, bool(settings.get("debug_log", False))
            )
            self._update_global_hk_label()
            self.macro_scheduler.arm(self.macros, time.time())
            if self.macros:
                self._selected_macro_id = self.macros[0].id
            else:
                self._selected_macro_id = None
        except (CorruptMacroFileError, SchemaVersionError) as exc:
            self._macro_save_blocked = True
            self._macro_corrupt_backup = getattr(exc, "backup_path", None)
            self.macros = []
            self._selected_macro_id = None
            msg = f"Macros load blocked (original preserved): {exc}"
            self.macro_status_var.set(msg)
            self._append_log(f"[Macros] {msg}")
        except Exception as exc:
            self._macro_save_blocked = True
            self._macro_corrupt_backup = None
            self.macros = []
            self._selected_macro_id = None
            msg = f"Failed to load macros.json: {exc}"
            self.macro_status_var.set(msg)
            self._append_log(f"[Macros] {msg}")

    def _guard_macro_writable(self) -> bool:
        """Prevent silent unpersisted edits when macros.json is protected after a load error (L1)."""
        if not self._macro_save_blocked:
            return True
        if self.macro_storage._blocked_newer_version is not None:
            messagebox.showwarning(
                "Macros File Protected",
                "macros.json was written by a newer version of this app and is read-only here.\n"
                "Edits are disabled to avoid losing data.",
                parent=self,
            )
            return False
        bak_note = (
            f"\nBackup copy: {os.path.basename(self._macro_corrupt_backup)}"
            if self._macro_corrupt_backup
            else ""
        )
        reset = messagebox.askyesno(
            "Corrupt Macros File",
            f"macros.json could not be loaded (original file kept untouched).{bak_note}\n\n"
            "Start fresh with a clean macros.json so your edits can be saved?",
            parent=self,
        )
        if not reset:
            self.macro_status_var.set("Edits disabled: macros.json is corrupt (original preserved).")
            return False
        # User explicitly chose to start fresh — guarantee a .bak exists first even on non-corrupt load errors
        if not self._macro_corrupt_backup and self.macro_storage.exists():
            try:
                self._macro_corrupt_backup = self.macro_storage._backup_corrupt_file()
            except Exception as e:
                # Without a backup, starting fresh would overwrite the only copy: stay blocked.
                msg = f"Could not back up macros.json: {e} — fix the file or free disk space, then try again."
                self.macro_status_var.set(msg)
                self._append_log(f"[Macros] {msg}")
                messagebox.showerror("Macros Backup Failed", msg, parent=self)
                return False
        self.macro_storage._blocked_corrupt_reason = None
        self.macro_storage._loaded_ok = True
        self._macro_save_blocked = False
        self._macro_corrupt_backup = None
        self.macros = []
        self._selected_macro_id = None
        self._save_macros_to_disk()
        self.macro_status_var.set("Started fresh macros.json (previous .bak backup preserved).")
        return True

    @contextlib.contextmanager
    def _pause_hotkeys_for_capture(self, *, keep_emergency: bool = False):
        """Temporarily pause global hotkeys and scheduler while capturing keys/hotkeys (M2, L2).

        When `keep_emergency=True` (used for Step Editor dialogs), Emergency Stop (ID 101)
        stays registered so a running macro can still be halted immediately.
        """
        self._capture_dialog_open = True
        was_running = bool(self.hotkey_mgr._thread and self.hotkey_mgr._thread.is_alive())
        if was_running:
            if keep_emergency:
                em_bindings, _ = self._build_all_hotkey_bindings(include_launcher=False)
                self.hotkey_mgr.reload(em_bindings, relaxed_modifier_ids=self._desired_relaxed_hotkey_ids())
            else:
                self.hotkey_mgr.stop()
        try:
            yield
        finally:
            self._capture_dialog_open = False
            self._reload_all_hotkeys()

    def _save_macros_to_disk(self) -> bool:
        if self._macro_save_blocked:
            self._set_status("Macros saving is blocked to protect macros.json (fix or replace file first).", log=True)
            return False
        try:
            self.macro_storage.save(self.macros, self.macro_settings)
            return True
        except (CorruptMacroFileError, SchemaVersionError, OSError, ValueError) as exc:
            self._set_status(f"Failed to save macros: {exc}", log=True)
            return False

    def _get_play_stop_hotkey(self) -> str:
        if "play_stop_hotkey" in self.macro_settings:
            return str(self.macro_settings.get("play_stop_hotkey") or "")
        if "emergency_stop_hotkey" in self.macro_settings:
            return str(self.macro_settings.get("emergency_stop_hotkey") or "")
        return "Ctrl+Shift+P"

    def _update_global_hk_label(self):
        rec = self.macro_settings.get("record_hotkey") or "None"
        play_stop = self._get_play_stop_hotkey() or "None"
        self.macro_global_hk_var.set(f"Rec: {rec} · Play/Stop: {play_stop}")
        if hasattr(self, "macros_view"):
            rec_lbl = f"● Record ({rec})" if rec != "None" else "● Record"
            if not self.input_recorder.is_recording:
                self.macros_view.rec_btn.configure(text=rec_lbl)

    def _get_selected_macro(self) -> Macro | None:
        if not self._selected_macro_id:
            return None
        for m in self.macros:
            if m.id == self._selected_macro_id:
                return m
        return None

    def _macro_display_names(self) -> list[str]:
        return [f"{m.name} ({len(m.steps)} steps)" for m in self.macros]

    def _sync_macro_ui(self, select_step: int | None = None):
        if not hasattr(self, "macros_view"):
            return
        self._macro_ui_loading = True
        try:
            names = self._macro_display_names()
            self.macros_view.macro_cb.configure(values=names)
            m = self._get_selected_macro()
            if m is None and self.macros:
                m = self.macros[0]
                self._selected_macro_id = m.id
            if m is None:
                self.macro_select_var.set("")
                self.macros_view.refresh_steps([])
                self.macros_view.set_accounts_row_visible(False)
                self.macro_hotkey_var.set("(None)")
                self.macro_next_run_var.set("Off")
                if hasattr(self.macros_view, "sync_control_states"):
                    self.macros_view.sync_control_states(has_macro=False, loop_mode="once", sched_enabled=False)
                return

            idx = next((i for i, x in enumerate(self.macros) if x.id == m.id), 0)
            self.macro_select_var.set(names[idx])
            self.macro_mode_var.set(DELIVERY_LABELS.get(m.delivery_mode, DELIVERY_LABELS["foreground"]))
            self.macro_scope_var.set(SCOPE_LABELS.get(m.target_scope, SCOPE_LABELS["all"]))
            self.macro_coord_var.set(COORD_LABELS.get(m.coord_mode, COORD_LABELS["relative"]))
            self.macro_accounts_var.set(", ".join(m.target_accounts))
            self.macros_view.set_accounts_row_visible(m.target_scope == "accounts")

            self.macro_loop_mode_var.set(LOOP_LABELS.get(m.loop_mode, LOOP_LABELS["once"]))
            self.macro_loop_count_var.set(str(m.loop_count))
            self.macro_loop_delay_var.set(str(m.loop_delay_ms))
            self.macro_loop_jitter_var.set(str(m.loop_jitter_ms))
            self.macro_speed_var.set(_format_speed(m.speed))
            self.macro_hotkey_var.set(m.hotkey or "(None)")

            self.macro_sched_enabled_var.set(m.schedule.enabled)
            self.macro_sched_mode_var.set(SCHED_LABELS.get(m.schedule.mode, SCHED_LABELS["interval"]))
            if m.schedule.mode == "daily":
                self.macro_sched_value_var.set(m.schedule.daily_time)
            else:
                self.macro_sched_value_var.set(str(m.schedule.interval_sec))
            self.macro_next_run_var.set(self.macro_scheduler.format_next_run(m, time.time()))
            if hasattr(self.macros_view, "sync_control_states"):
                self.macros_view.sync_control_states(
                    has_macro=True,
                    loop_mode=m.loop_mode,
                    sched_enabled=bool(m.schedule.enabled),
                )

            self.macros_view.refresh_steps(m.steps, select_index=select_step)
        finally:
            self._macro_ui_loading = False
            self._update_macro_pill_and_buttons()

    def _on_macro_selected(self):
        if self._macro_ui_loading:
            return
        idx = self.macros_view.macro_cb.current()
        if 0 <= idx < len(self.macros):
            self._selected_macro_id = self.macros[idx].id
            self._sync_macro_ui()

    def _is_macro_config_dirty(self, m: Macro) -> bool:
        """Return True if any Execution/Schedule UI field has uncommitted edits compared to `m`."""
        mode = DELIVERY_FROM_LABEL.get(self.macro_mode_var.get(), "foreground")
        scope = SCOPE_FROM_LABEL.get(self.macro_scope_var.get(), "all")
        coord = COORD_FROM_LABEL.get(self.macro_coord_var.get(), "relative")
        loop_mode = LOOP_FROM_LABEL.get(self.macro_loop_mode_var.get(), "once")
        accs = [a.strip() for a in self.macro_accounts_var.get().split(",") if a.strip()]
        sched_enabled = bool(self.macro_sched_enabled_var.get())
        sched_mode = SCHED_FROM_LABEL.get(self.macro_sched_mode_var.get(), "interval")
        expected_sched = m.schedule.daily_time if m.schedule.mode == "daily" else str(m.schedule.interval_sec)
        if (
            mode != m.delivery_mode
            or scope != m.target_scope
            or coord != m.coord_mode
            or loop_mode != m.loop_mode
            or accs != list(m.target_accounts)
            or self.macro_loop_count_var.get().strip() != str(m.loop_count)
            or self.macro_loop_delay_var.get().strip() != str(m.loop_delay_ms)
            or self.macro_loop_jitter_var.get().strip() != str(m.loop_jitter_ms)
            or self.macro_speed_var.get().strip() != _format_speed(m.speed)
            or sched_enabled != m.schedule.enabled
            or sched_mode != m.schedule.mode
            or self.macro_sched_value_var.get().strip() != expected_sched
        ):
            return True
        return False

    def _flush_macro_config_if_dirty(self) -> bool:
        """Commit any pending Entry edits before Run/Test/Duplicate/Export (Tk buttons don't fire FocusOut)."""
        m = self._get_selected_macro()
        if m is None or self._macro_ui_loading or self._macro_save_blocked:
            return True
        if not self._is_macro_config_dirty(m):
            return True
        return self._on_macro_config_changed()

    def _on_macro_config_changed(self) -> bool:
        if self._macro_ui_loading:
            return True
        m = self._get_selected_macro()
        if m is None:
            return False
        if not self._guard_macro_writable():
            self._sync_macro_ui()
            return False
        try:
            mode = DELIVERY_FROM_LABEL.get(self.macro_mode_var.get(), "foreground")
            scope = SCOPE_FROM_LABEL.get(self.macro_scope_var.get(), "all")
            coord = COORD_FROM_LABEL.get(self.macro_coord_var.get(), "relative")
            loop_mode = LOOP_FROM_LABEL.get(self.macro_loop_mode_var.get(), "once")
            loop_count = int(self.macro_loop_count_var.get().strip() or "1")
            loop_delay = int(self.macro_loop_delay_var.get().strip() or "0")
            loop_jitter = int(self.macro_loop_jitter_var.get().strip() or "0")
            speed = float(self.macro_speed_var.get().strip() or "1.0")
            accs = [a.strip() for a in self.macro_accounts_var.get().split(",") if a.strip()]

            sched_enabled = bool(self.macro_sched_enabled_var.get())
            sched_mode = SCHED_FROM_LABEL.get(self.macro_sched_mode_var.get(), "interval")
            mode_switched = sched_mode != m.schedule.mode
            raw_sched = self.macro_sched_value_var.get().strip()
            if sched_mode == "daily":
                daily_t = m.schedule.daily_time if (mode_switched and ":" not in raw_sched) else raw_sched
                sched = MacroSchedule(
                    enabled=sched_enabled,
                    mode="daily",
                    interval_sec=m.schedule.interval_sec,
                    daily_time=daily_t,
                )
            else:
                if mode_switched and not raw_sched.isdigit():
                    interval_s = m.schedule.interval_sec
                else:
                    interval_s = int(raw_sched)
                sched = MacroSchedule(
                    enabled=sched_enabled,
                    mode="interval",
                    interval_sec=interval_s,
                    daily_time=m.schedule.daily_time,
                )

            updated = Macro(
                id=m.id,
                name=m.name,
                enabled=m.enabled,
                delivery_mode=mode,
                target_scope=scope,
                target_accounts=accs,
                coord_mode=coord,
                loop_mode=loop_mode,
                loop_count=loop_count,
                loop_delay_ms=loop_delay,
                loop_jitter_ms=loop_jitter,
                speed=speed,
                hotkey=m.hotkey,
                schedule=sched,
                steps=list(m.steps),
            )
        except ValueError as exc:
            self.macro_status_var.set(f"Invalid setting: {exc}")
            self._sync_macro_ui()
            return False

        # Replace macro in list
        for i, existing in enumerate(self.macros):
            if existing.id == m.id:
                self.macros[i] = updated
                break
        if updated.schedule != m.schedule:
            self.macro_scheduler.reset(updated.id)
            self.macro_scheduler.arm([updated], time.time())
        self._save_macros_to_disk()
        self._sync_macro_ui()
        return True

    def _on_macro_global_setting_changed(self):
        if self._macro_ui_loading:
            return
        if not self._guard_macro_writable():
            self._macro_ui_loading = True
            try:
                self.macro_rec_move_var.set(bool(self.macro_settings.get("record_mouse_move", False)))
                self.macro_debug_log_var.set(bool(self.macro_settings.get("debug_log", False)))
            finally:
                self._macro_ui_loading = False
            return
        prev_move = bool(self.macro_settings.get("record_mouse_move", False))
        prev_dbg = bool(self.macro_settings.get("debug_log", False))
        rec_move = bool(self.macro_rec_move_var.get())
        dbg = bool(self.macro_debug_log_var.get())
        self.macro_settings["record_mouse_move"] = rec_move
        self.macro_settings["debug_log"] = dbg
        if dbg != prev_dbg:
            self.macro_engine.configure_debug_log(app_config.MACRO_DEBUG_LOG, dbg)
        self._save_macros_to_disk()
        if rec_move != prev_move and dbg == prev_dbg:
            self._set_status(f"Record mouse move {'enabled' if rec_move else 'disabled'}.", log=False)
        else:
            self._set_status(f"Macro debug log {'enabled' if dbg else 'disabled'}.", log=False)

    # -----------------------------
    # Macro Profile CRUD & Import/Export
    # -----------------------------
    def _macro_new(self):
        if not self._guard_macro_writable():
            return
        name = ask_string(self, "New Macro", "Macro name:", initialvalue=f"Macro {len(self.macros) + 1}")
        if not name or not name.strip():
            return
        m = Macro(name=name.strip(), delivery_mode="foreground", steps=[])
        self.macros.append(m)
        self._selected_macro_id = m.id
        if self._save_macros_to_disk():
            self._sync_macro_ui()
            self._set_status(f"Created macro '{m.name}'.", log=True)

    def _macro_duplicate(self):
        if not self._guard_macro_writable():
            return
        if not self._flush_macro_config_if_dirty():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        cloned_dict = copy.deepcopy(m.to_dict())
        cloned_dict["id"] = ""
        cloned_dict["name"] = f"{m.name} (Copy)"
        cloned_dict["hotkey"] = ""  # Avoid duplicate hotkey conflict
        cloned = Macro.from_dict(cloned_dict)
        self.macros.append(cloned)
        self._selected_macro_id = cloned.id
        if self._save_macros_to_disk():
            self._sync_macro_ui()
            self._set_status(f"Duplicated macro '{m.name}'.", log=True)

    def _macro_rename(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        name = ask_string(self, "Rename Macro", "New macro name:", initialvalue=m.name)
        if not name or not name.strip():
            return
        m.name = name.strip()
        self._save_macros_to_disk()
        self._sync_macro_ui()

    def _macro_delete(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        if not messagebox.askyesno("Delete Macro", f"Delete macro '{m.name}'?", parent=self):
            return
        self.macro_engine.stop_macro(m.id)
        self.macros = [x for x in self.macros if x.id != m.id]
        self.macro_scheduler.reset(m.id)
        self._selected_macro_id = self.macros[0].id if self.macros else None
        self._save_macros_to_disk()
        self._reload_all_hotkeys()
        self._sync_macro_ui()
        self._set_status(f"Deleted macro '{m.name}'.", log=True)

    @staticmethod
    def _default_macro_dialog_dir() -> str:
        """Keep Import/Export dialogs away from the project folder containing accounts.enc.json (L5)."""
        if os.path.abspath(app_config.DATA_DIR) != os.path.abspath(app_config.default_data_dir()):
            return app_config.DATA_DIR
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        return docs if os.path.isdir(docs) else os.path.expanduser("~")

    def _unique_import_name(self, base_name: str) -> str:
        existing = {x.name.lower() for x in self.macros}
        if base_name.lower() not in existing:
            return base_name
        cand = f"{base_name} (imported)"
        n = 2
        while cand.lower() in existing:
            cand = f"{base_name} (imported {n})"
            n += 1
        return cand

    def _macro_import(self):
        if not self._guard_macro_writable():
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Import Macro JSON",
            initialdir=self._default_macro_dialog_dir(),
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            imported = MacroStorage.import_macro(path, new_id=True)
            imported.name = self._unique_import_name(imported.name)
            # Clear colliding hotkeys on import
            existing_hks = self._collect_reserved_hotkeys()
            if imported.hotkey and imported.hotkey.lower() in {h.lower() for h in existing_hks}:
                imported.hotkey = ""
            self.macros.append(imported)
            self._selected_macro_id = imported.id
            self._save_macros_to_disk()
            self._reload_all_hotkeys()
            self._sync_macro_ui()
            self._set_status(f"Imported macro '{imported.name}' ({len(imported.steps)} steps).", log=True)
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc), parent=self)

    def _macro_export(self):
        if not self._flush_macro_config_if_dirty():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in m.name) or "macro"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Macro JSON",
            initialdir=self._default_macro_dialog_dir(),
            initialfile=f"{safe_name}.json",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")],
        )
        if not path:
            return
        try:
            MacroStorage.export_macro(m, path)
            self._set_status(f"Exported '{m.name}' to {path}.", log=True)
        except Exception as exc:
            messagebox.showerror("Export Failed", str(exc), parent=self)

    # -----------------------------
    # Step Editor CRUD + Point Picker
    # -----------------------------
    def _pick_roblox_point(self):
        hwnds = {info["hwnd"] for info in self.win_utils.get_roblox_window_info()}
        if not hwnds:
            return None
        return pick_point_once(allowed_hwnds=hwnds, timeout_sec=15.0)

    def _commit_steps_change(self, macro: Macro, new_steps: list[MacroStep], select_idx: int | None = None) -> bool:
        if not self._guard_macro_writable():
            return False
        try:
            validate_steps(new_steps)
        except ValueError as exc:
            messagebox.showwarning("Invalid Steps", str(exc), parent=self)
            return False
        macro.steps = new_steps
        self._save_macros_to_disk()
        self._sync_macro_ui(select_step=select_idx)
        return True

    def _macro_step_add(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            self._macro_new()
            m = self._get_selected_macro()
            if m is None:
                return
        target_macro_id = m.id
        with self._pause_hotkeys_for_capture(keep_emergency=True):
            step = ask_macro_step(
                self,
                initial_step=None,
                on_pick_point=self._pick_roblox_point,
                has_target_window=lambda: bool(self.win_utils.get_roblox_window_info()),
            )
        if step is None:
            return
        m = next((x for x in self.macros if x.id == target_macro_id), None)
        if m is None:
            return
        sel = self.macros_view.get_selected_step_index() if self._selected_macro_id == m.id else None
        insert_at = (sel + 1) if sel is not None else len(m.steps)
        new_steps = list(m.steps)
        if step.type == "loop_start":
            # Auto-insert matching loop_end so step list stays valid immediately
            new_steps.insert(insert_at, step)
            new_steps.insert(insert_at + 1, MacroStep("loop_end", {}))
        else:
            new_steps.insert(insert_at, step)
        self._commit_steps_change(m, new_steps, select_idx=insert_at)

    def _macro_step_edit(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        idx = self.macros_view.get_selected_step_index()
        if idx is None or not (0 <= idx < len(m.steps)):
            return
        target_macro_id = m.id
        with self._pause_hotkeys_for_capture(keep_emergency=True):
            edited = ask_macro_step(
                self,
                initial_step=m.steps[idx],
                on_pick_point=self._pick_roblox_point,
                has_target_window=lambda: bool(self.win_utils.get_roblox_window_info()),
            )
        if edited is None:
            return
        m = next((x for x in self.macros if x.id == target_macro_id), None)
        if m is None or not (0 <= idx < len(m.steps)):
            return
        new_steps = list(m.steps)
        new_steps[idx] = edited
        self._commit_steps_change(m, new_steps, select_idx=idx)

    def _macro_step_duplicate(self):
        m = self._get_selected_macro()
        if m is None:
            return
        idx = self.macros_view.get_selected_step_index()
        if idx is None or not (0 <= idx < len(m.steps)):
            return
        step = m.steps[idx]
        if step.type in ("loop_start", "loop_end"):
            messagebox.showinfo("Duplicate Step", "Duplicate non-loop steps or add a new loop_start block.", parent=self)
            return
        new_steps = list(m.steps)
        new_steps.insert(idx + 1, MacroStep.from_dict(step.to_dict()))
        self._commit_steps_change(m, new_steps, select_idx=idx + 1)

    def _macro_step_move(self, delta: int):
        m = self._get_selected_macro()
        if m is None:
            return
        idx = self.macros_view.get_selected_step_index()
        if idx is None:
            return
        target = idx + delta
        if not (0 <= target < len(m.steps)):
            return
        new_steps = list(m.steps)
        new_steps[idx], new_steps[target] = new_steps[target], new_steps[idx]
        self._commit_steps_change(m, new_steps, select_idx=target)

    def _macro_step_delete(self):
        m = self._get_selected_macro()
        if m is None:
            return
        idx = self.macros_view.get_selected_step_index()
        if idx is None or not (0 <= idx < len(m.steps)):
            return
        new_steps = list(m.steps)
        removed = new_steps[idx]
        if removed.type in ("loop_start", "loop_end"):
            # Delete matching pair together so loops stay balanced
            from app.core.macro_model import build_loop_jump_map

            jmap = build_loop_jump_map(m.steps)
            partner = jmap.get(idx)
            indices = sorted({idx, partner} if partner is not None else {idx}, reverse=True)
            for i in indices:
                new_steps.pop(i)
        else:
            new_steps.pop(idx)
        next_sel = min(idx, len(new_steps) - 1) if new_steps else None
        self._commit_steps_change(m, new_steps, select_idx=next_sel)

    def _macro_steps_clear(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None or not m.steps:
            return
        if not messagebox.askyesno("Clear Steps", f"Clear all {len(m.steps)} steps from '{m.name}'?", parent=self):
            return
        self._commit_steps_change(m, [], select_idx=None)

    def _macro_pick_click_step(self):
        """Quickly pick a point on Roblox and append a mouse_click step."""
        if self._pick_in_progress:
            return
        if not self._guard_macro_writable():
            return
        if not self.win_utils.get_roblox_window_info():
            msg = "No visible Roblox window found to pick a point."
            self.macro_status_var.set(msg)
            self._set_status(msg, log=True)
            return
        m = self._get_selected_macro()
        if m is None:
            self._macro_new()
            m = self._get_selected_macro()
            if m is None:
                return
        target_macro_id = m.id
        self._pick_in_progress = True
        if hasattr(self, "macros_view") and hasattr(self.macros_view, "pick_click_btn"):
            try:
                self.macros_view.pick_click_btn.configure(state="disabled", text="Click Roblox…")
            except tk.TclError:
                pass
        self.macro_status_var.set("Click inside a Roblox window to capture point (Esc cancels)…")

        def worker():
            picked = None
            try:
                picked = self._pick_roblox_point()
            finally:
                def finish():
                    self._pick_in_progress = False
                    if hasattr(self, "macros_view") and hasattr(self.macros_view, "pick_click_btn"):
                        try:
                            self.macros_view.pick_click_btn.configure(state="normal", text="+ Pick Click")
                        except tk.TclError:
                            pass
                    if not picked:
                        self.macro_status_var.set("Pick Point cancelled or timed out.")
                        return
                    target_m = next((x for x in self.macros if x.id == target_macro_id), None)
                    if target_m is None:
                        self.macro_status_var.set("Pick Point ignored: macro was removed.")
                        return
                    step = MacroStep(
                        "mouse_click",
                        {
                            "button": "left",
                            "x": picked["x"],
                            "y": picked["y"],
                            "rx": picked["rx"],
                            "ry": picked["ry"],
                            "clicks": 1,
                            "hold_ms": 40,
                        },
                    )
                    sel = self.macros_view.get_selected_step_index() if self._selected_macro_id == target_m.id else None
                    insert_at = (sel + 1) if sel is not None else len(target_m.steps)
                    new_steps = list(target_m.steps)
                    new_steps.insert(insert_at, step)
                    self._commit_steps_change(target_m, new_steps, select_idx=insert_at)
                    self.macro_status_var.set(
                        f"Added click ({picked['x']}, {picked['y']}) [{picked['rx']:.2f}, {picked['ry']:.2f}]"
                    )

                try:
                    self.after(0, finish)
                except tk.TclError:
                    self._pick_in_progress = False

        threading.Thread(target=worker, daemon=True, name="MacroQuickPick").start()

    # -----------------------------
    # Hotkeys Integration
    # -----------------------------
    def _collect_reserved_hotkeys(self, exclude_macro_id: str | None = None) -> set[str]:
        res = set(LAUNCHER_HOTKEY_NAMES)
        rec = self.macro_settings.get("record_hotkey")
        if rec:
            res.add(rec)
        play_stop = self._get_play_stop_hotkey()
        if play_stop:
            res.add(play_stop)
        for m in self.macros:
            if m.id != exclude_macro_id and m.hotkey:
                res.add(m.hotkey)
        return res

    def _macro_set_hotkey(self):
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            return
        reserved = self._collect_reserved_hotkeys(exclude_macro_id=m.id)
        # Pause live global hotkeys while capturing so pressing an existing hotkey triggers
        # the conflict warning instead of firing the other macro or launcher action (M2).
        with self._pause_hotkeys_for_capture():
            chosen = ask_hotkey(
                self,
                title=f"Hotkey for {m.name}",
                initial_hotkey=m.hotkey,
                reserved_hotkeys=reserved,
            )
        if chosen is None:
            return
        m.hotkey = chosen
        self._save_macros_to_disk()
        self._reload_all_hotkeys()
        self._sync_macro_ui()

    def _launcher_hotkey_bindings(self) -> dict:
        """`{hotkey id: (virtual-key code, callback)}` for LAUNCHER_HOTKEYS; each callback runs on the Tk thread."""
        actions = {
            1: lambda: self._trim_ram(show_toast=True),
            2: lambda: self._arrange_tiny_windows(show_toast=True),
            3: lambda: self._arrange_windows(show_toast=True),
            4: lambda: self._toggle_launcher_window(),
            5: lambda: self._minimize_all(show_toast=True),
            6: lambda: self._restore_all(show_toast=True),
        }
        return {
            hk_id: (vk, lambda action=actions[hk_id]: self.after(0, action))
            for hk_id, vk, _name, _label in launcher_hotkeys(getattr(self, "win_utils", None))
        }

    def _build_all_hotkey_bindings(self, include_launcher: bool | None = None) -> tuple[dict, dict[int, str]]:
        """Combine launcher/macro hotkeys; Emergency Stop (ID 101) stays active even when Global Hotkeys is off (M3)."""
        all_on = bool(self.hotkeys_var.get()) if include_launcher is None else bool(include_launcher)
        bindings: dict = {}
        labels: dict[int, str] = {}

        if all_on:
            bindings.update(self._launcher_hotkey_bindings())
            launcher = launcher_hotkeys(getattr(self, "win_utils", None))
            labels.update({hk_id: f"{name} ({label})" for hk_id, _vk, name, label in launcher})

            rec_hk = self.macro_settings.get("record_hotkey", "F11")
            if rec_hk:
                try:
                    mods, vk = parse_hotkey(rec_hk)
                    bindings[100] = (mods | MOD_NOREPEAT, vk, lambda: self.after(0, self._toggle_macro_record))
                    labels[100] = f"{rec_hk} (Record)"
                except ValueError:
                    pass

            for idx, m in enumerate(self.macros):
                if not m.hotkey:
                    continue
                safe, reason = is_safe_global_hotkey(m.hotkey)
                if not safe:
                    self._append_log(f"[Hotkeys] Skipped unsafe bare hotkey '{m.hotkey}' on '{m.name}': {reason}")
                    continue
                try:
                    mods, vk = parse_hotkey(m.hotkey)
                    hk_id = 200 + idx
                    bindings[hk_id] = (
                        mods | MOD_NOREPEAT,
                        vk,
                        lambda mid=m.id: self.after(0, lambda: self._toggle_macro_by_id(mid)),
                    )
                    labels[hk_id] = f"{m.hotkey} ({m.name})"
                except ValueError:
                    pass

        # Unified Play/Stop hotkey (ID 101): toggles Run/Stop for the selected macro when Global Hotkeys
        # is ON, and ALWAYS stops all running macros / recording immediately even when Global Hotkeys is OFF.
        play_stop_hk = self._get_play_stop_hotkey()
        if play_stop_hk:
            try:
                mods, vk = parse_hotkey(play_stop_hk)

                def _play_stop_cb(m_mods=mods, m_vk=vk):
                    count = self.macro_engine.stop_all(wait_timeout=0.0)
                    if count > 0:
                        self.after(0, lambda c=count: self._on_emergency_hotkey_ui(c))
                    else:
                        self.after(0, lambda: self._on_play_stop_hotkey_idle(m_mods, m_vk))

                bindings[101] = (mods | MOD_NOREPEAT, vk, _play_stop_cb)
                labels[101] = f"{play_stop_hk} (Play/Stop)"
            except ValueError:
                pass

        return bindings, labels

    def _desired_relaxed_hotkey_ids(self) -> set[int]:
        """Register relaxed Emergency Stop aliases ONLY while a foreground macro is running."""
        eng = getattr(self, "macro_engine", None)
        if eng is not None and eng.has_running_foreground_macro():
            return {101}
        return set()

    def _sync_emergency_hotkey_aliases(self) -> None:
        """Toggle relaxed Emergency Stop aliases without touching primary hotkey registrations."""
        if getattr(self, "_capture_dialog_open", False):
            return
        relaxed_ids = self._desired_relaxed_hotkey_ids()
        want_relaxed = bool(relaxed_ids)
        if want_relaxed != getattr(self, "_fg_relaxed_active", False):
            self._fg_relaxed_active = want_relaxed
            if self.hotkey_mgr._thread and self.hotkey_mgr._thread.is_alive():
                self.hotkey_mgr.set_relaxed_modifier_ids(relaxed_ids)
            else:
                self._reload_all_hotkeys()

    def _reload_all_hotkeys(self):
        bindings, labels = self._build_all_hotkey_bindings()
        relaxed_ids = self._desired_relaxed_hotkey_ids()
        self._fg_relaxed_active = bool(relaxed_ids)
        self._hotkey_labels = labels
        if self.hotkey_mgr._thread and self.hotkey_mgr._thread.is_alive():
            _, failed = self.hotkey_mgr.reload(bindings, relaxed_modifier_ids=relaxed_ids)
        else:
            self.hotkey_mgr.reload(bindings, relaxed_modifier_ids=relaxed_ids)
            if bindings:
                self.hotkey_mgr.start()
            failed = list(self.hotkey_mgr.failed_ids)
        if failed:
            failed_names = ", ".join(labels.get(i, str(i)) for i in failed)
            self._append_log(f"[Hotkeys] Could not register: {failed_names}")

    # -----------------------------
    # Execution, Recording & Test Input
    # -----------------------------
    def _warn_step_hotkey_collisions(self, m: Macro) -> str:
        """Warn if a foreground macro sends keystrokes that match an active global hotkey."""
        if m.delivery_mode != "foreground" or not m.steps:
            return ""
        active_hks: list[str] = []
        if bool(self.hotkeys_var.get()):
            active_hks.extend(LAUNCHER_HOTKEY_NAMES)
            rec_hk = self.macro_settings.get("record_hotkey")
            if rec_hk:
                active_hks.append(rec_hk)
            for other in self.macros:
                if other.hotkey and is_safe_global_hotkey(other.hotkey)[0]:
                    active_hks.append(other.hotkey)
        play_stop_hk = self._get_play_stop_hotkey()
        relaxed_hks = [play_stop_hk] if play_stop_hk else []
        hits = find_hotkey_step_collisions(m.steps, active_hks, relaxed_hotkeys=relaxed_hks)
        if not hits:
            return ""
        warn = f"Warning: steps press registered hotkey(s): {', '.join(hits)}."
        self._append_log(f"[Macros] {warn}")
        return warn

    def _macro_run_selected(self):
        if not self._flush_macro_config_if_dirty():
            return
        m = self._get_selected_macro()
        if m is None:
            self.macro_status_var.set("Create or select a macro first.")
            return
        warn = self._warn_step_hotkey_collisions(m)
        ok, msg = self._start_macro(m, accounts=self.accounts)
        if ok and warn:
            msg = f"{msg} ({warn})"
        self.macro_status_var.set(msg)
        self._set_status(msg, log=True)
        self._update_macro_pill_and_buttons()

    def _macro_stop_selected(self):
        m = self._get_selected_macro()
        if m is None:
            return
        if self.macro_engine.stop_macro(m.id):
            msg = f"Stopped '{m.name}'."
            self.macro_status_var.set(msg)
            self._set_status(msg, log=True)
        else:
            self.macro_status_var.set(f"'{m.name}' is not running.")
        self._update_macro_pill_and_buttons()

    def _toggle_macro_by_id(self, macro_id: str):
        if self.macro_engine.is_running(macro_id):
            m = next((x for x in self.macros if x.id == macro_id), None)
            self.macro_engine.stop_macro(macro_id)
            name = m.name if m else macro_id
            self._show_toast(f"Macro stopped: {name}", duration_ms=1100)
            self._set_status(f"Hotkey stopped macro '{name}'.", log=True)
        else:
            if self._selected_macro_id == macro_id:
                if not self._flush_macro_config_if_dirty():
                    return
            m = next((x for x in self.macros if x.id == macro_id), None)
            if m is None:
                return
            self._warn_step_hotkey_collisions(m)
            release_vks: tuple[int, ...] = ()
            if m.hotkey:
                try:
                    hk_mods, hk_vk = parse_hotkey(m.hotkey)
                    release_vks = _hotkey_release_vks(hk_mods, hk_vk)
                except ValueError:
                    pass
            ok, msg = self._start_macro(
                m,
                accounts=self.accounts,
                wait_release_vks=release_vks,
            )
            self._show_toast(msg, duration_ms=1200)
            self._set_status(msg, log=True)
        self._update_macro_pill_and_buttons()

    def _on_play_stop_hotkey_idle(self, mods: int = 0, vk: int = 0):
        """Handle Play/Stop hotkey on the UI thread when no macro was stopped on the hotkey thread."""
        # Rapid double-tap guard: if a macro started before this callback ran, toggle it OFF.
        if self.macro_engine.running_macro_ids():
            count = self.macro_engine.stop_all(wait_timeout=0.0)
            self._on_emergency_hotkey_ui(count)
            return
        if self.input_recorder.is_recording:
            self._on_emergency_hotkey_ui(0)
            return
        if getattr(self, "_capture_dialog_open", False):
            return
        if not bool(self.hotkeys_var.get()):
            return
        if not self._flush_macro_config_if_dirty():
            return
        m = self._get_selected_macro()
        if m is None:
            msg = "Create or select a macro first."
            self.macro_status_var.set(msg)
            self._show_toast(msg, duration_ms=1200)
            return
        warn = self._warn_step_hotkey_collisions(m)
        ok, msg = self._start_macro(
            m,
            accounts=self.accounts,
            wait_release_vks=_hotkey_release_vks(mods, vk),
        )
        if ok and warn:
            msg = f"{msg} ({warn})"
        self.macro_status_var.set(msg)
        self._set_status(msg, log=True)
        self._show_toast(msg, duration_ms=1200)
        self._update_macro_pill_and_buttons()

    def _macro_emergency_stop(self):
        count = self.macro_engine.stop_all(wait_timeout=0.0)
        self._on_emergency_hotkey_ui(count)

    def _on_emergency_hotkey_ui(self, count: int):
        stopped_rec = False
        if self.input_recorder.is_recording:
            self._toggle_macro_record()
            stopped_rec = True
        self._on_emergency_stop_ui(count, stopped_recording=stopped_rec)

    def _on_emergency_stop_ui(self, count: int, stopped_recording: bool = False):
        if count and stopped_recording:
            msg = f"Emergency Stop: halted {count} macro(s), stopped recording & released held keys."
        elif count:
            msg = f"Emergency Stop: halted {count} macro(s) & released held keys."
        elif stopped_recording:
            msg = "Emergency Stop: stopped recording."
        else:
            msg = "Emergency Stop: no macros running."
        self.macro_status_var.set(msg)
        self._set_status(msg, log=True)
        self._show_toast("All macros stopped" if (count or stopped_recording) else "No macros running", duration_ms=1200)
        self._update_macro_pill_and_buttons()

    def _on_recorder_step_threadsafe(self, step: MacroStep):
        # Never touch Tk from recorder worker thread — push to queue polled by Tk
        self._recorder_queue.put(step)

    def _toggle_macro_record(self):
        if self.input_recorder.is_recording:
            steps = self.input_recorder.stop()
            # Drain any live-counter queue entries
            while not self._recorder_queue.empty():
                try:
                    self._recorder_queue.get_nowait()
                except queue.Empty:
                    break
            target_id = self._recording_target_macro_id
            self._recording_target_macro_id = None
            if target_id is not None:
                m = next((x for x in self.macros if x.id == target_id), None)
            else:
                m = self._get_selected_macro()
            if m is not None and steps:
                m.steps.extend(steps)
                self._save_macros_to_disk()
                self._sync_macro_ui(select_step=len(m.steps) - 1)
                msg = f"Recording stopped: captured {len(steps)} step(s)."
            elif target_id is not None and m is None and steps:
                msg = "Recording stopped (target macro was deleted; steps discarded)."
            else:
                msg = f"Recording stopped: captured {len(steps)} step(s)."
            self.macro_status_var.set(msg)
            self._set_status(msg, log=True)
            self._show_toast(msg, duration_ms=1200)
            self._update_global_hk_label()
            self._update_macro_pill_and_buttons()
            return

        # Start recording
        if not self._guard_macro_writable():
            return
        m = self._get_selected_macro()
        if m is None:
            m = Macro(name="Recorded Macro", delivery_mode="foreground", steps=[])
            self.macros.append(m)
            self._selected_macro_id = m.id
            self._save_macros_to_disk()
            self._sync_macro_ui()

        windows = self.win_utils.get_roblox_window_info()
        if not windows:
            msg = "No visible Roblox window found to record against."
            self.macro_status_var.set(msg)
            self._set_status(msg, log=True)
            return

        # Prefer currently foreground Roblox window, else first non-minimized, else first visible
        fg = self._foreground_hwnd()
        target_info = (
            next((w for w in windows if w["hwnd"] == fg), None)
            or next((w for w in windows if not w.get("is_minimized")), None)
            or windows[0]
        )
        ignored = set(DEFAULT_IGNORED_HOTKEYS) | self._collect_reserved_hotkeys()
        rec_hk = self.macro_settings.get("record_hotkey", "F11")
        self._recorded_live_count = 0
        self._recording_target_macro_id = m.id

        ok = self.input_recorder.start(
            target_info["hwnd"],
            record_hotkey=rec_hk,
            ignored_hotkeys=ignored,
            record_mouse_move=bool(self.macro_settings.get("record_mouse_move", False)),
        )
        if ok:
            self._ensure_fast_macro_poll()  # show the live step counter at full speed
        if not ok:
            self._recording_target_macro_id = None
            msg = self.input_recorder._start_error or "Could not start input recorder."
            self.macro_status_var.set(msg)
            self._set_status(msg, log=True)
            return

        # Describe target clearly with account name or window title (L4)
        acc_label = ""
        for acc in self.accounts:
            if target_info["pid"] in (acc.get("_pids") or []):
                acc_label = acc.get("alias") or acc.get("username") or ""
                break
        target_desc = acc_label or target_info.get("title") or f"hwnd={target_info['hwnd']}"
        msg = f"Recording on {target_desc} (hwnd={target_info['hwnd']})… Press {rec_hk or 'Stop'} to finish."
        self.macro_status_var.set(msg)
        self._set_status(msg, log=True)
        self._show_toast(f"Recording started ({rec_hk})", duration_ms=1200)
        if hasattr(self, "macros_view"):
            self.macros_view.rec_btn.configure(text=f"■ Stop Rec ({rec_hk})")
        self._update_macro_pill_and_buttons()

    def _macro_test_input(self):
        """Run selected step once (or safe 2x Esc probe) on target Roblox window."""
        if not self._flush_macro_config_if_dirty():
            return
        m = self._get_selected_macro()
        mode = m.delivery_mode if m else DELIVERY_FROM_LABEL.get(self.macro_mode_var.get(), "foreground")
        coord_mode = m.coord_mode if m else "relative"
        scope = m.target_scope if m else "all"
        target_accs = list(m.target_accounts) if m else []

        sel_idx = self.macros_view.get_selected_step_index() if hasattr(self, "macros_view") else None
        if m and sel_idx is not None and 0 <= sel_idx < len(m.steps) and m.steps[sel_idx].type not in ("loop_start", "loop_end"):
            chosen = MacroStep.from_dict(m.steps[sel_idx].to_dict())
            test_steps = [chosen]
            # Give bare *_down steps a brief hold so Roblox registers the press before Stuck-Key Guard releases it
            if chosen.type == "key_down":
                test_steps.append(MacroStep("wait", {"ms": 80, "jitter_ms": 0}))
            elif chosen.type == "mouse_down":
                test_steps.append(MacroStep("wait", {"ms": 60, "jitter_ms": 0}))
            label = f"step #{sel_idx + 1} ({chosen.type})"
        else:
            # Safe 2x Esc probe so Roblox menu opens & closes cleanly
            test_steps = [
                MacroStep("key_tap", {"key": "Esc", "hold_ms": 40}),
                MacroStep("wait", {"ms": 120}),
                MacroStep("key_tap", {"key": "Esc", "hold_ms": 40}),
            ]
            label = "2x Esc probe"

        probe_macro = Macro(
            id=f"__probe_{int(time.time() * 1000)}",
            name=f"Test ({label})",
            delivery_mode=mode,
            target_scope=scope,
            target_accounts=target_accs,
            coord_mode=coord_mode,
            loop_mode="once",
            steps=test_steps,
        )
        ok, msg = self._start_macro(probe_macro, accounts=self.accounts)
        if ok and mode == "background" and getattr(self.win_utils, "is_mac", False) is True:
            msg += " (macOS runs it in Foreground.)"
        elif ok and mode == "background":
            msg += " (Note: Roblox ignores PostMessageW in background; switch to Foreground if no effect.)"
        self.macro_status_var.set(msg)
        self._set_status(msg, log=True)
        self._sync_emergency_hotkey_aliases()

    # -----------------------------
    # Timers & Shutdown (Tk main thread only)
    # -----------------------------
    def _foreground_hwnd(self) -> int:
        """The frontmost window handle (a CGWindowID on macOS), or 0."""
        if self.win_utils.is_windows:
            return int(self.win_utils.user32.GetForegroundWindow() or 0)
        if getattr(self.win_utils, "is_mac", False) is True:
            return int(self.win_utils.foreground_window()[0])
        return 0

    def _start_macro(self, macro, **kwargs):
        """Start a macro on the engine and poll its events at full speed while it runs."""
        permission_fn = getattr(self, "_window_permission_problem", None)
        problem = permission_fn() if callable(permission_fn) else ""  # macOS Accessibility; "" on Windows
        if problem:
            return False, problem
        ok, msg = self.macro_engine.start_macro(macro, **kwargs)
        if ok:
            self._ensure_fast_macro_poll()
        return ok, msg

    def _ensure_fast_macro_poll(self):
        """If the pending poll is the slow idle one, bring it forward. A poll already on the fast
        delay is left alone, so starting things doesn't keep re-arming the timer."""
        if getattr(self, "_macro_poll_delay", None) != MACRO_POLL_ACTIVE_MS:
            self._schedule_macro_poll()

    def _macro_poll_delay_ms(self, had_events: bool = False) -> int:
        """Poll fast only while something can produce events; otherwise the loop would wake the
        app 10 times a second for nothing (also while minimized)."""
        try:
            active = had_events or self.input_recorder.is_recording or bool(self.macro_engine.running_macro_ids())
        except Exception:
            active = True
        return MACRO_POLL_ACTIVE_MS if active else MACRO_POLL_IDLE_MS

    def _has_active_schedule(self) -> bool:
        return any(
            getattr(m, "enabled", False) and getattr(getattr(m, "schedule", None), "enabled", False)
            for m in self.macros
        )

    def _schedule_macro_poll(self):
        self._cancel_macro_poll()
        self._macro_poll_delay = MACRO_POLL_ACTIVE_MS
        self._macro_poll_id = self.after(MACRO_POLL_ACTIVE_MS, self._poll_macro_events)

    def _cancel_macro_poll(self):
        if self._macro_poll_id:
            try:
                self.after_cancel(self._macro_poll_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._macro_poll_id = None

    def _poll_macro_events(self):
        self._macro_poll_id = None
        events, rec_added = [], 0
        try:
            # 1) Live recorder step counter updates
            rec_added = 0
            while True:
                try:
                    self._recorder_queue.get_nowait()
                    rec_added += 1
                except queue.Empty:
                    break
            if rec_added and self.input_recorder.is_recording:
                self._recorded_live_count += rec_added
                self.macro_status_var.set(f"Recording… {self._recorded_live_count} step(s) captured")

            # 2) Engine status events
            events = self.macro_engine.drain_events()
            for ev in events:
                kind = ev.get("event")
                if kind == "progress":
                    m = next((x for x in self.macros if x.id == ev.get("macro_id")), None)
                    if m:
                        self.macro_status_var.set(
                            f"Running '{m.name}' · loop #{ev.get('loop', 1)} · hwnd={ev.get('hwnd')}"
                        )
                elif kind == "warning":
                    self._append_log(f"[Macros] Warning (hwnd={ev.get('hwnd')}): {ev.get('message')}")
                elif kind == "focus_lost":
                    reason = ev.get("reason", "")
                    if reason == "launcher_focused":
                        msg = "Paused input (Launcher focused) — switch to Roblox or click Stop."
                    else:
                        msg = f"Focus lost on hwnd={ev.get('hwnd')} — Roblox refused focus (input skipped)."
                    self.macro_status_var.set(msg)
                    self._append_log(f"[Macros] {msg}")
                elif kind == "error":
                    msg = f"Macro error (hwnd={ev.get('hwnd')}): {ev.get('error')}"
                    self.macro_status_var.set(msg)
                    self._append_log(f"[Macros] {msg}")
                elif kind == "finished":
                    name = ev.get("name", "")
                    reason = ev.get("reason", "completed")
                    if name and not str(ev.get("macro_id", "")).startswith("__probe_"):
                        if reason == "window_closed":
                            self.macro_status_var.set(f"Stopped '{name}' (target window closed).")
                            self._append_log(f"[Macros] Stopped '{name}' (target window closed).")
                        elif reason not in ("stopped", "error"):
                            self.macro_status_var.set(f"Finished '{name}'.")
                            self._append_log(f"[Macros] Finished '{name}'.")
            if events or rec_added:
                self._update_macro_pill_and_buttons()
        finally:
            self._macro_poll_delay = self._macro_poll_delay_ms(bool(events or rec_added))
            self._macro_poll_id = self.after(self._macro_poll_delay, self._poll_macro_events)

    def _schedule_macro_scheduler_tick(self):
        self._cancel_macro_scheduler_tick()
        self._macro_sched_id = self.after(1000, self._tick_macro_scheduler)

    def _cancel_macro_scheduler_tick(self):
        if self._macro_sched_id:
            try:
                self.after_cancel(self._macro_sched_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._macro_sched_id = None

    def _tick_macro_scheduler(self):
        self._macro_sched_id = None
        try:
            now = time.time()
            # Pause scheduled triggers while user is actively recording or inside a capture dialog (L2)
            if not self.input_recorder.is_recording and not self._capture_dialog_open:
                running = self.macro_engine.running_macro_ids()
                due_macros = self.macro_scheduler.due(self.macros, now, running_ids=running)
                for m in due_macros:
                    ok, msg = self._start_macro(m, accounts=self.accounts)
                    if not ok and "already running" in msg.lower():
                        self._append_log(f"[Macro Schedule] Skipped '{m.name}' (another foreground macro is running).")
                    else:
                        self._append_log(f"[Macro Schedule] {msg}")
                if due_macros:
                    self._sync_emergency_hotkey_aliases()
            sel = self._get_selected_macro()
            if sel is not None:
                self.macro_next_run_var.set(self.macro_scheduler.format_next_run(sel, now))
        finally:
            # Every second while a schedule exists; otherwise just often enough to notice a new one.
            delay = SCHED_TICK_ACTIVE_MS if self._has_active_schedule() else SCHED_TICK_IDLE_MS
            self._macro_sched_id = self.after(delay, self._tick_macro_scheduler)

    def _update_macro_pill_and_buttons(self):
        self._sync_emergency_hotkey_aliases()
        running = self.macro_engine.running_macro_ids()
        rec = self.input_recorder.is_recording
        active = bool(running) or rec
        if hasattr(self, "pill_macro") and hasattr(self, "_icons"):
            try:
                if active:
                    self.pill_macro.configure(
                        image=self._icons["macro_on"],
                        bg=app_config.THEME["amber_deep"] if rec else app_config.THEME["teal"],
                        highlightbackground=app_config.THEME["amber_deep"] if rec else app_config.THEME["teal"],
                    )
                else:
                    self.pill_macro.configure(
                        image=self._icons["macro_off"],
                        bg=app_config.THEME["surface"],
                        highlightbackground=app_config.THEME["border"],
                    )
            except tk.TclError:
                pass

        view = getattr(self, "macros_view", None)
        if view is not None and hasattr(view, "update_execution_states"):
            try:
                sel_running = bool(self._selected_macro_id and self._selected_macro_id in running)
                rec_hk = self.macro_settings.get("record_hotkey") or "None"
                view.update_execution_states(
                    selected_running=sel_running,
                    any_running=bool(running),
                    recording=rec,
                    rec_hotkey=rec_hk,
                )
                st_low = (self.macro_status_var.get() or "").lower()
                if rec:
                    tone = app_config.THEME["amber_fg"]
                elif any(k in st_low for k in ("error", "invalid", "blocked", "failed")):
                    tone = app_config.THEME["red_fg"]
                elif any(k in st_low for k in ("paused", "focus lost", "warning")):
                    tone = app_config.THEME["amber_fg"]
                elif running:
                    tone = app_config.THEME["green_fg"]
                else:
                    tone = app_config.THEME["fg_dim"]
                view.set_status_tone(tone)
            except tk.TclError:
                pass

    def _shutdown_macros(self):
        self._cancel_macro_poll()
        self._cancel_macro_scheduler_tick()
        try:
            if self.input_recorder.is_recording:
                self.input_recorder.stop()
        except Exception:  # app is closing: shut down the rest anyway
            pass
        try:
            self.macro_engine.close()
        except Exception:  # app is closing: shut down the rest anyway
            pass
