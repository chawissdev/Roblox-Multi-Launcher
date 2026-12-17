"""Minimal & Ultra-Mini Main Window for Roblox Multi-Account Launcher."""

import logging
import sys
import threading
import time
import tkinter as tk

import app.config as app_config
from app.config import (
    APP_TITLE,
    THEME,
    WINDOW_MINI_MIN,
    WINDOW_MINI_SIZE,
    WINDOW_NORMAL_MIN,
    WINDOW_NORMAL_SIZE,
)
from app.core import error_log
from app.core.storage import AccountStorage
from app.platform import GlobalHotkeyManager, WindowsUtils  # OS backends (same classes on Windows)
from app.platform import feature_unavailable
from app.system.win_utils import apply_dark_titlebar
from app.ui.controllers.accounts import AccountsMixin
from app.ui.controllers.discord import DiscordMixin
from app.ui.controllers.fflags import FFlagsMixin
from app.ui.controllers.launch import LaunchMixin
from app.ui.controllers.macros import MacrosMixin
from app.ui.controllers.presence import PresenceMixin
from app.ui.controllers.servers import ServersMixin
from app.ui.controllers.tools import WindowToolsMixin
from app.ui.controllers.watcher import WatcherMixin
from app.ui.dialogs.monitor_window import MonitorWindow
from app.ui.icons import make_app_icon
from app.ui.keys import shortcut_key
from app.ui.main_layout import TAB_ORDER, MainLayoutMixin
from app.ui.theme import elide_text, setup_minimal_styles

logger = logging.getLogger(__name__)


class RobloxLauncherApp(
    AccountsMixin,
    LaunchMixin,
    WatcherMixin,
    MacrosMixin,
    PresenceMixin,
    ServersMixin,
    FFlagsMixin,
    WindowToolsMixin,
    DiscordMixin,
    MainLayoutMixin,
    tk.Tk,
):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry(f"{WINDOW_NORMAL_SIZE[0]}x{WINDOW_NORMAL_SIZE[1]}")
        self.minsize(*WINDOW_NORMAL_MIN)
        self.configure(bg=THEME["bg"])
        apply_dark_titlebar(self)
        try:
            self._app_icon = make_app_icon(self)
            self.iconphoto(True, self._app_icon)
        except tk.TclError:
            self._app_icon = None

        self.storage = AccountStorage(app_config.DATA_FILE)
        self.win_utils = WindowsUtils()
        self.accounts = []
        self.master_password = None
        self.is_launching = False
        self.stop_flag = False
        self._launch_lock = threading.Lock()
        self._watcher_busy = False
        self._presence_busy = False
        self._presence_stale = False
        self._last_presence_ts = 0.0
        self._last_watcher_checked_all = False
        self._watcher_timer_id = None
        self._presence_timer_id = None
        self._periodic_timer_id = None
        self._startup_refresh_id = None
        self._folder_access_check_id = None
        self._folder_acl_ignore = False  # "Don't ask again" for the folder-permission warning
        self._periodic_next_ts = None
        self._toast_win = None
        self._toast_after_id = None
        self._monitor_win = None
        self._add_login_running = False
        self._add_login_cancel = threading.Event()
        self._tiny_mode_active = False
        self._settings_loaded = False
        self._server_list_cache = []
        self._log_visible = False
        self._log_expanded = False
        self._mini_mode = False
        self._pre_mini_geometry = None
        self._active_tab = "accounts"
        self._pre_mini_tab = "accounts"

        # Core settings variables (keys match accounts.enc.json 100%)
        self.delay_var = tk.StringVar(value="5")
        self.hide_user_var = tk.BooleanVar(value=False)
        self.auto_min_var = tk.BooleanVar(value=True)
        self.auto_trim_var = tk.BooleanVar(value=False)
        self.multi_var = tk.BooleanVar(value=True)
        self.fix_773_var = tk.BooleanVar(value=True)
        self.auto_close_dup_var = tk.BooleanVar(value=True)
        self.auto_trim_10m_var = tk.BooleanVar(value=False)
        self.anti_afk_10m_var = tk.BooleanVar(value=False)
        self.periodic_status_var = tk.StringVar(value="Off")
        self.protection_var = tk.StringVar(value="")
        self.hotkeys_var = tk.BooleanVar(value=True)

        # Watcher settings
        self.auto_relaunch_var = tk.BooleanVar(value=False)
        self.watcher_interval_var = tk.StringVar(value="30")
        self.relaunch_cooldown_var = tk.StringVar(value="90")
        self.watcher_mode_var = tk.StringVar(value="Process + Log + Presence")
        self.watcher_scope_var = tk.StringVar(value="Checked Accounts")
        self.watcher_server_var = tk.StringVar(value="Account Default")
        self.watcher_status_var = tk.StringVar(value="Watcher is OFF.")

        # Live Presence settings
        self.auto_presence_var = tk.BooleanVar(value=True)
        self.presence_interval_var = tk.StringVar(value="60")

        # FPS Cap, Low-Graphics & FFlags settings
        self.fps_enabled_var = tk.BooleanVar(value=False)
        self.fps_value_var = tk.StringVar(value="60")
        self.low_gfx_var = tk.BooleanVar(value=False)
        self.mute_vol_var = tk.BooleanVar(value=False)
        self.custom_fflags_var = tk.StringVar(value="")
        self.profile_var = tk.StringVar(value="Profile: Custom")
        self.roblox_ver_var = tk.StringVar(value="Scanning Roblox settings...")
        self.status_773_var = tk.StringVar(value="")

        # Server Browser & Follow User variables
        self.shuffle_server_var = tk.BooleanVar(value=False)
        self.prefer_smallest_var = tk.BooleanVar(value=True)
        self.server_place_var = tk.StringVar(value="")
        self.server_sort_var = tk.StringVar(value="Smallest First")
        self.server_count_var = tk.StringVar(value="")
        self.follow_user_var = tk.StringVar(value="")
        self.follow_info_var = tk.StringVar(value="Enter a username to check presence or follow.")

        self._init_macro_vars()
        self._init_discord_vars()

        # Global Hotkey Manager (launcher F4, F6-F10 + Macro hotkeys reloaded dynamically)
        self.hotkey_mgr = GlobalHotkeyManager(
            self.win_utils,
            self._launcher_hotkey_bindings(),
            relaxed_modifier_ids=set(),
        )

        setup_minimal_styles(self)
        self._build_ui()
        self._load_accounts()
        self._load_macros_from_disk()
        self._sync_macro_ui()
        self._settings_loaded = True

        self._start_background_protections()
        self._update_773_status_label()
        self._rescan_roblox_version(silent=True)

        if self.hotkeys_var.get():
            self._toggle_hotkeys(save=False)
        else:
            self._reload_all_hotkeys()
        self._schedule_macro_poll()
        self._schedule_macro_scheduler_tick()
        self._schedule_next_periodic()
        if self.auto_relaunch_var.get():
            self._toggle_auto_relaunch(save=False)
        self._update_header_pills()
        self._update_profile_indicator()
        self._sync_normal_minsize(ensure_geometry=True)

        self._schedule_startup_checks()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Map>", self._on_main_map, add="+")

    def _schedule_startup_checks(self):
        """Startup work once settings are loaded: Discord, first status refresh, the saved-cookie
        sign-in check (after the window is up) and the folder-permission check."""
        self._sync_discord()
        self._startup_refresh_id = self.after(600, lambda: self._refresh_statuses(silent=True))
        self._signin_check_id = self.after(5000, self._check_signed_out_accounts)
        self._schedule_folder_access_check()

    # -----------------------------
    # Window Focus & Visibility
    # -----------------------------
    def _bring_to_front(self):
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.after(150, lambda: self.attributes("-topmost", False))
            self.focus_force()
            if sys.platform == "win32":
                hwnd = self.winfo_id()
                if hwnd:
                    self.win_utils.user32.ShowWindow(hwnd, 9)
                    self.win_utils.user32.SetForegroundWindow(hwnd)
        except Exception:  # window is closing, or Windows refused the focus change
            pass

    def _toggle_launcher_window(self):
        try:
            if self.state() == "iconic" or not self.winfo_viewable():
                self._bring_to_front()
                self._show_toast("Launcher shown (F8)", duration_ms=900)
            else:
                self.iconify()
                self._show_toast("Launcher minimized (F8)", duration_ms=900)
        except Exception:  # window is closing: nothing to toggle
            pass

    def _on_tab_shortcut(self, event):
        """Ctrl+1..5 (Cmd on macOS) → tab by position. Uses the physical key (Windows virtual keycodes
        '1'=0x31…'5'=0x35, macOS kVK codes), which stay the same under non-Latin layouts (keysyms
        change with the layout, like in clipboard.py). See app.ui.keys."""
        if event.state & 0x0001:  # Shift held: leave Ctrl+Shift+digit to other bindings
            return None
        digit = shortcut_key(event)
        idx = int(digit) - 1 if digit.isdigit() else -1
        if 0 <= idx < len(TAB_ORDER):
            self._switch_tab(TAB_ORDER[idx])
            return "break"
        return None

    def _switch_tab(self, tab_key: str):
        if self._mini_mode and tab_key != "accounts":
            self._toggle_mini_mode()
        self._active_tab = tab_key
        for k, view in self._views.items():
            if k == tab_key:
                view.pack(fill="both", expand=True)
            else:
                view.pack_forget()
        for k, btn in self._nav_buttons.items():
            if k == tab_key:
                btn.configure(bg=THEME["surface_alt"], fg=THEME["fg"])
            else:
                btn.configure(bg=THEME["bg"], fg=THEME["fg_dim"])

    def _sync_normal_minsize(self, ensure_geometry: bool = False):
        """Ensure normal-mode minimum width never clips top-bar pills (e.g. FPS box)."""
        if self._mini_mode or not hasattr(self, "header"):
            return
        self.update_idletasks()
        min_w = max(WINDOW_NORMAL_MIN[0], self.header.winfo_reqwidth() + 6)
        self.minsize(min_w, WINDOW_NORMAL_MIN[1])
        if ensure_geometry and WINDOW_NORMAL_SIZE[0] < min_w:
            self.geometry(f"{min_w}x{WINDOW_NORMAL_SIZE[1]}")

    def _toggle_mini_mode(self):
        self._mini_mode = not self._mini_mode
        if self._mini_mode:
            # Remember user's current normal window dimensions before shrinking to Ultra-Mini
            try:
                cur_w, cur_h = self.winfo_width(), self.winfo_height()
                if cur_w <= 1 or cur_h <= 1:
                    geo = self.geometry().split("+", 1)[0]
                    if "x" in geo:
                        cur_w, cur_h = (int(v) for v in geo.split("x", 1))
                if cur_w >= WINDOW_NORMAL_MIN[0] and cur_h >= WINDOW_NORMAL_MIN[1]:
                    self._pre_mini_geometry = (cur_w, cur_h)
            except (tk.TclError, ValueError):
                pass
            # Collapse log if open, remember active tab, stay on Accounts view, shrink window to Ultra-Mini
            self._pre_mini_tab = self._active_tab
            if self._log_visible:
                self._toggle_log_drawer()
            self._switch_tab("accounts")
            self.nav_box.pack_forget()
            self.pill_macro.pack_forget()
            self.pill_fps.pack_forget()
            self.launch_all_btn.configure(text="■" if self.is_launching else "▶", padx=8)
            self.mini_btn.configure(image=self._icons["expand"])
            self.minsize(*WINDOW_MINI_MIN)
            self.geometry(f"{WINDOW_MINI_SIZE[0]}x{WINDOW_MINI_SIZE[1]}")
            self.accounts_view.set_mini_mode(True)
        else:
            self.nav_box.pack(side="left", after=self.refresh_btn)
            self.pill_macro.pack(side="left", padx=(2, 0), after=self.pill_watcher)
            if not feature_unavailable(self.win_utils, "fflags"):  # macOS: no FPS cap, so no FPS pill
                self.pill_fps.pack(side="left", padx=(2, 0), after=self.pill_macro)
            self.launch_all_btn.configure(text="■ Stop" if self.is_launching else "▶ Launch", padx=8)
            self.mini_btn.configure(image=self._icons["mini"])
            self._sync_normal_minsize()
            min_w = max(WINDOW_NORMAL_SIZE[0], self.header.winfo_reqwidth() + 6)
            if self._pre_mini_geometry:
                norm_w = max(min_w, self._pre_mini_geometry[0])
                norm_h = max(WINDOW_NORMAL_MIN[1], self._pre_mini_geometry[1])
            else:
                norm_w, norm_h = min_w, WINDOW_NORMAL_SIZE[1]
            self.geometry(f"{norm_w}x{norm_h}")
            self.accounts_view.set_mini_mode(False)
            if self._pre_mini_tab in self._views:
                self._switch_tab(self._pre_mini_tab)

    def _pill_toggle_multi(self):
        self.multi_var.set(not self.multi_var.get())
        self._toggle_multi()

    def _pill_toggle_watcher(self):
        self.auto_relaunch_var.set(not self.auto_relaunch_var.get())
        self._toggle_auto_relaunch()

    def _toggle_monitor_window(self):
        if self._monitor_win is not None:
            try:
                self._monitor_win.close()
            except Exception:  # monitor already closing
                pass
            self._monitor_win = None
            self._update_monitor_btn_style()
            return

        def on_mon_closed():
            self._monitor_win = None
            self._update_monitor_btn_style()

        self._monitor_win = MonitorWindow(self, on_close=on_mon_closed)
        self._update_monitor_btn_style()

    def _update_monitor_btn_style(self):
        if not hasattr(self, "monitor_btn"):
            return
        try:
            if self._monitor_win is not None:
                self.monitor_btn.config(
                    image=self._icons["monitor_on"],
                    bg=THEME["sky_deep"],
                    highlightbackground=THEME["sky_deep"],
                )
            else:
                self.monitor_btn.config(
                    image=self._icons["monitor_off"],
                    bg=THEME["surface"],
                    highlightbackground=THEME["border"],
                )
        except tk.TclError:
            pass

    def _update_header_pills(self):
        def style_text_pill(lbl, text, active, color_on=THEME["green_deep"], fg_on=THEME["green_soft"]):
            if active:
                lbl.config(text=text, bg=color_on, fg=fg_on, highlightbackground=color_on)
            else:
                lbl.config(text=text, bg=THEME["surface"], fg=THEME["fg_muted"], highlightbackground=THEME["border"])

        def style_icon_pill(lbl, icon_on, icon_off, active, color_on=THEME["green_deep"]):
            if active:
                lbl.config(image=icon_on, bg=color_on, highlightbackground=color_on)
            else:
                lbl.config(image=icon_off, bg=THEME["surface"], highlightbackground=THEME["border"])

        style_icon_pill(
            self.pill_multi,
            self._icons["multi_on"],
            self._icons["multi_off"],
            self.multi_var.get(),
            color_on=THEME["green_deep"],
        )
        style_icon_pill(
            self.pill_watcher,
            self._icons["watcher_on"],
            self._icons["watcher_off"],
            self.auto_relaunch_var.get(),
            color_on=THEME["purple_deep"],
        )
        fps_on = self.fps_enabled_var.get()
        fps_val = self.fps_value_var.get().strip() or "60"
        style_text_pill(
            self.pill_fps,
            f"{fps_val} fps" if fps_on else "FPS",
            fps_on,
            color_on=THEME["blue_deep"],
            fg_on=THEME["blue_soft"],
        )

    # -----------------------------
    # Collapsible Log & Clipboard
    # -----------------------------
    def _apply_log_height(self):
        if self._log_expanded:
            max_h = max(140, self.winfo_height() - 220)
            h = min(220, max_h)
            self.log_drawer.configure(height=h)
            self.log_expand_btn.configure(text="⤡ Compact")
        else:
            self.log_drawer.configure(height=115)
            self.log_expand_btn.configure(text="⤢ Expand")

    def _toggle_expand_log(self):
        """Clean 1-click toggle between compact (115px) and expanded Activity Log."""
        if not self._log_visible:
            return
        self._log_expanded = not self._log_expanded
        self._apply_log_height()

    def _toggle_log_drawer(self):
        if self._log_visible:
            self.log_drawer.pack_forget()
            self._log_visible = False
            self.log_toggle_btn.config(text="▲ Log")
        else:
            self._apply_log_height()
            # Pack AFTER status_bar with side="bottom" so status_bar stays pinned at the very bottom
            self.log_drawer.pack(fill="x", side="bottom", after=self.status_bar)
            self._log_visible = True
            self.log_toggle_btn.config(text="▼ Log")
            self.log_text.see("end")

    def report_callback_exception(self, exc_type, exc, tb):
        """Tk calls this for an exception in any callback (this window and its dialogs).

        Tk's default prints to stderr, which goes nowhere under pythonw.
        """
        error_log.log_exception(app_config.ERROR_LOG, "Tk callback", exc_type, exc, tb)
        self._notify_unexpected_error(error_log.summary(exc))

    def _notify_unexpected_error(self, text: str):
        """Tell the user an unexpected error happened and where the details are (Tk thread only)."""
        try:
            self._set_status("Unexpected error — details in error.log")
            self._append_log(f"[Error] {text} — details in {app_config.ERROR_LOG}")
        except Exception:  # never let error reporting raise into Tk again
            pass

    def _append_log(self, msg: str):
        # Masked here so no caller can put a cookie/ticket in the log ("Copy all" puts it on the clipboard).
        msg = error_log.mask_secrets(str(msg))
        ts = time.strftime("%H:%M:%S")

        def _do():
            self.log_text.insert("end", f"[{ts}] {msg}\n")
            lines = int(self.log_text.index("end-1c").split(".")[0])
            if lines > 500:
                self.log_text.delete("1.0", f"{lines - 400}.0")
            self.log_text.see("end")

        self.after(0, _do)

    def _clear_log(self):
        self.log_text.delete("1.0", "end")

    def _copy_all_log(self):
        text = self.log_text.get("1.0", "end-1c").strip()
        if text:
            self._copy_to_clipboard(text)

    def _copy_to_clipboard(self, text: str, silent: bool = False):
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            if not silent:
                preview = text.replace("\n", " | ")
                self._set_status(f"Copied: {preview[:55]}{'…' if len(preview) > 55 else ''}", log=False)
        except tk.TclError:
            pass

    def _copy_tree_field(self, field: str):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        values = []
        for idx in sel:
            acc = self.accounts[idx]
            if field == "status":
                values.append(str(acc.get("_status", "Idle")))
            elif field == "presence":
                values.append(str(acc.get("_presence_text", "—")))
            else:
                values.append(str(acc.get(field, "")))
        self._copy_to_clipboard("\n".join(values))

    def _copy_selected_rows(self):
        sel = self.accounts_view.get_selected_indices()
        if not sel:
            return
        lines = []
        for idx in sel:
            acc = self.accounts[idx]
            uname = f"Account #{idx + 1}" if self.hide_user_var.get() else acc.get("username", "Unknown")
            alias = acc.get("alias", "")
            target = acc.get("target", "")
            pres = acc.get("_presence_text", "—")
            st = acc.get("_status", "Idle")
            lines.append(f"{uname}\t{alias}\t{target}\t{pres}\t{st}")
        self._copy_to_clipboard("\n".join(lines))

    def _fit_status_text(self):
        """Show status_var in the status bar, ending in '…' when it is wider than the label."""
        try:
            full = self.status_var.get()
            avail = self.status_lbl.winfo_width()
            # Before the first layout the width is 1: show the full text and let <Configure> refit it.
            shown = full if avail <= 1 else elide_text(self._status_font, full, avail - 6)
            if self.status_lbl.cget("text") != shown:
                self.status_lbl.configure(text=shown)
        except tk.TclError:
            pass

    def _set_status(self, msg: str, log: bool = False):
        msg = error_log.mask_secrets(str(msg))
        self.after(0, lambda: self.status_var.set(msg))
        if log:
            self._append_log(msg)

    def _on_close(self):
        # Every step runs even if an earlier one fails, and the window is always destroyed:
        # otherwise the X button does nothing and the 773 lock / multi-Roblox mutex stay held.
        def step(label, fn):
            try:
                fn()
            except Exception:
                logger.exception("Shutdown step failed: %s", label)

        self._add_login_cancel.set()
        if self._startup_refresh_id:
            try:
                self.after_cancel(self._startup_refresh_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._startup_refresh_id = None
        if getattr(self, "_signin_check_id", None):
            try:
                self.after_cancel(self._signin_check_id)
            except tk.TclError:  # Tk is already gone
                pass
            self._signin_check_id = None
        if self._folder_access_check_id:
            try:
                self.after_cancel(self._folder_access_check_id)
            except Exception:  # timer already fired, or Tk is gone
                pass
            self._folder_access_check_id = None
        step("stop macros", self._shutdown_macros)
        step("stop Discord bot", self._stop_discord_bot)
        step("cancel periodic timer", self._cancel_periodic_timer)
        step("cancel watcher timer", self._cancel_watcher_timer)
        step("cancel presence timer", self._cancel_presence_timer)
        step("hide toast", self._hide_toast)
        if self._monitor_win is not None:
            try:
                self._monitor_win.close()
            except Exception:  # monitor already closing
                pass
            self._monitor_win = None
        step("stop global hotkeys", self.hotkey_mgr.stop)
        step("release 773 fix", self.win_utils.disable_773_fix)
        step("release multi-Roblox", self.win_utils.disable_multi_roblox)
        self.destroy()
