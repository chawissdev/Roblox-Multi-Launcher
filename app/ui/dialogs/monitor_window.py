"""Compact Pop-out System & Per-Account Resource Monitor (CPU, RAM, CPU Temp)."""

import threading
import time
import tkinter as tk
from tkinter import ttk

from app.config import THEME
from app.system.monitor import SystemMonitor
from app.system.win_utils import apply_dark_titlebar
from app.ui.theme import attach_tooltip, make_btn
from app.ui.visibility import is_hidden


class MonitorWindow(tk.Toplevel):
    """
    On-demand floating monitor window.
    Only polls CPU/RAM/Temp while open; closing stops all timers (0% CPU overhead).
    """

    POLL_MS = 2000
    TEMP_POLL_SEC = 20.0

    def __init__(self, app, on_close=None):
        super().__init__(app)
        self.app = app
        self._on_close_cb = on_close
        self.monitor = SystemMonitor()
        self._closed = False
        self._timer_id = None
        self._poll_busy = False
        self._temp_busy = False
        self._last_temp_query_ts = 0.0
        self._pinned = False
        self._paused = False  # True while minimized/hidden: polling skipped to save CPU

        self.title("Resource Monitor")
        self.geometry("410x300")
        self.minsize(350, 230)
        self.configure(bg=THEME["bg"])
        apply_dark_titlebar(self)

        # Position cleanly beside main window if space allows
        try:
            px = app.winfo_rootx() + app.winfo_width() + 8
            py = app.winfo_rooty()
            sw = self.winfo_screenwidth()
            if px + 410 > sw:
                px = max(20, app.winfo_rootx() + 40)
                py = app.winfo_rooty() + 40
            self.geometry(f"410x300+{px}+{py}")
        except Exception:
            pass

        self.cpu_val_var = tk.StringVar(value="—")
        self.ram_val_var = tk.StringVar(value="—")
        self.ram_sub_var = tk.StringVar(value="System RAM")
        self.temp_val_var = tk.StringVar(value="...")
        self.temp_sub_var = tk.StringVar(value="Probing sensor...")
        self.rbx_total_var = tk.StringVar(value="Roblox: 0 running")

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Map>", self._on_map, add="+")

        # Prime baseline CPU deltas immediately, then start 2s refresh loop
        self.monitor.get_system_cpu_percent()
        self._trigger_temp_query(force_retry=False)
        self.after(250, self._poll_once)

    def _build_ui(self):
        # 1) Top Summary Cards (CPU %, RAM, CPU Temp)
        cards = tk.Frame(self, bg=THEME["bg"], padx=8, pady=8)
        cards.pack(fill="x")
        for c in range(3):
            cards.columnconfigure(c, weight=1, uniform="mcard")

        def make_metric_card(col, title, val_var, sub_var=None, sub_text=""):
            box = tk.Frame(
                cards,
                bg=THEME["card"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
                padx=8,
                pady=6,
            )
            box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 4, 0))
            tk.Label(box, text=title, bg=THEME["card"], fg=THEME["fg_muted"], font=("Segoe UI", 7, "bold")).pack(anchor="w")
            val_lbl = tk.Label(box, textvariable=val_var, bg=THEME["card"], fg=THEME["fg"], font=("Segoe UI", 13, "bold"))
            val_lbl.pack(anchor="w", pady=(1, 0))
            if sub_var is not None:
                sub_lbl = tk.Label(box, textvariable=sub_var, bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 7))
            else:
                sub_lbl = tk.Label(box, text=sub_text, bg=THEME["card"], fg=THEME["fg_dim"], font=("Segoe UI", 7))
            sub_lbl.pack(anchor="w")
            return box, val_lbl, sub_lbl

        _, self.cpu_lbl, _ = make_metric_card(0, "SYSTEM CPU", self.cpu_val_var, sub_text="All cores")
        _, self.ram_lbl, _ = make_metric_card(1, "SYSTEM RAM", self.ram_val_var, sub_var=self.ram_sub_var)
        self.temp_card, self.temp_lbl, self.temp_sub_lbl = make_metric_card(2, "CPU TEMP", self.temp_val_var, sub_var=self.temp_sub_var)

        # Clicking the Temp card retries sensor detection
        for w in (self.temp_card, self.temp_lbl, self.temp_sub_lbl):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e: self._trigger_temp_query(force_retry=True))
        attach_tooltip(
            self.temp_card,
            lambda: f"Source: {self.monitor._last_temp_source or 'Probing...'}\nClick to re-check CPU temperature sensor",
        )

        # 2) Middle Bar (Roblox Totals + Controls)
        bar = tk.Frame(self, bg=THEME["bg"], padx=8)
        bar.pack(fill="x", pady=(0, 5))

        tk.Label(
            bar,
            textvariable=self.rbx_total_var,
            bg=THEME["bg"],
            fg=THEME["fg_dim"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        self.pin_btn = make_btn(bar, "📌 Pin", self._toggle_pin, padx=7, pady=1, font_size=8)
        self.pin_btn.pack(side="right", padx=(4, 0))
        make_btn(bar, "🧹 Trim", self._trim_and_refresh, bg=THEME["purple"], padx=7, pady=1, font_size=8).pack(side="right")

        # 3) Per-Account Table
        tbl_wrap = tk.Frame(
            self,
            bg=THEME["card"],
            highlightthickness=1,
            highlightbackground=THEME["border"],
        )
        tbl_wrap.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        cols = ("account", "pid", "cpu", "ram")
        self.tree = ttk.Treeview(tbl_wrap, columns=cols, show="headings", selectmode="browse", style="Minimal.Treeview")
        self.tree.heading("account", text="Account")
        self.tree.heading("pid", text="PID")
        self.tree.heading("cpu", text="CPU %")
        self.tree.heading("ram", text="RAM")

        self.tree.column("account", width=155, anchor="w")
        self.tree.column("pid", width=65, anchor="center")
        self.tree.column("cpu", width=70, anchor="e")
        self.tree.column("ram", width=80, anchor="e")

        scroll = ttk.Scrollbar(tbl_wrap, orient="vertical", command=self.tree.yview, style="Minimal.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _toggle_pin(self):
        self._pinned = not self._pinned
        self.attributes("-topmost", self._pinned)
        self.pin_btn.configure(
            bg=THEME["blue"] if self._pinned else THEME["surface"],
            fg="#ffffff" if self._pinned else THEME["fg_dim"],
        )

    def _trim_and_refresh(self):
        self.app._trim_ram()
        self.after(200, self._poll_once)

    def _trigger_temp_query(self, force_retry: bool = False):
        if self._closed or self._temp_busy:
            return
        if not force_retry and self.monitor._temp_provider == "unavailable":
            return
        self._temp_busy = True
        self._last_temp_query_ts = time.monotonic()
        if force_retry:
            self.temp_val_var.set("...")
            self.temp_sub_var.set("Checking...")

        def worker():
            try:
                temp_c, source = self.monitor.query_cpu_temperature(force_retry=force_retry)

                def apply_temp():
                    if self._closed:
                        return
                    if temp_c is not None:
                        self.temp_val_var.set(f"{temp_c:.0f}°C")
                        self.temp_sub_var.set(source[:18])
                        color = THEME["red_fg"] if temp_c >= 85 else (THEME["amber_fg"] if temp_c >= 75 else THEME["green_fg"])
                        self.temp_lbl.configure(fg=color)
                    else:
                        self.temp_val_var.set("N/A")
                        self.temp_sub_var.set("Click to retry")
                        self.temp_lbl.configure(fg=THEME["fg_muted"])

                if not self._closed:
                    self.after(0, apply_temp)
            finally:
                self._temp_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def _schedule_next(self):
        if self._closed:
            return
        if self._timer_id:
            try:
                self.after_cancel(self._timer_id)
            except Exception:
                pass
        self._timer_id = self.after(self.POLL_MS, self._poll_once)

    def _on_map(self, event):
        """Window shown again: resume polling immediately instead of waiting a full tick."""
        if event.widget is self and self._paused and not self._closed:
            self._paused = False
            self.monitor.reset_deltas()
            self.monitor.get_system_cpu_percent()  # re-prime CPU baseline after the pause
            self._schedule_next()

    def _poll_once(self):
        if self._closed:
            return
        self._timer_id = None
        if is_hidden(self):
            # Minimized: skip all Win32/process queries; the cheap Tk timer keeps checking.
            self._paused = True
            self._schedule_next()
            return
        if self._poll_busy:
            self._schedule_next()
            return
        self._poll_busy = True

        # Refresh temperature periodically only when a valid sensor provider is active
        # and not in the middle of launching clients (spawning PowerShell competes for CPU/commit).
        if (
            not self.app.is_launching
            and self.monitor._temp_provider not in (None, "unavailable")
            and (time.monotonic() - self._last_temp_query_ts) >= self.TEMP_POLL_SEC
        ):
            self._trigger_temp_query(force_retry=False)

        accounts_snapshot = list(self.app.accounts)
        hide_names = self.app.hide_user_var.get()

        def worker():
            try:
                sys_cpu = self.monitor.get_system_cpu_percent()
                used_gb, total_gb, ram_pct = self.monitor.get_system_memory()

                all_rbx_pids = set(self.app.win_utils._enum_roblox_pids())
                matched_pids = set()
                rows = []

                for idx, acc in enumerate(accounts_snapshot):
                    uname = f"Account #{idx + 1}" if hide_names else acc.get("username", "Unknown")
                    tracked = [p for p in (acc.get("_pids") or []) if p in all_rbx_pids]
                    if not tracked and (all_rbx_pids - matched_pids):
                        tracked = self.app.win_utils.find_roblox_pids_for_account(
                            tracked_pids=[],
                            tracker_id=acc.get("_tracker_id") or "",
                            username=acc.get("username", ""),
                            user_id=str(acc.get("user_id") or ""),
                        )
                        tracked = [p for p in tracked if p in all_rbx_pids and p not in matched_pids]
                    if tracked:
                        acc["_pids"] = tracked
                        matched_pids.update(tracked)
                        acc_cpu = 0.0
                        acc_ram = 0.0
                        for pid in tracked:
                            c, r = self.monitor.get_process_stats(pid)
                            acc_cpu += c
                            acc_ram += r
                        pid_str = ",".join(str(p) for p in tracked)
                        rows.append((uname, pid_str, acc_cpu, acc_ram))

                # Any remaining Roblox processes not matched to a saved account
                for pid in sorted(all_rbx_pids - matched_pids):
                    c, r = self.monitor.get_process_stats(pid)
                    rows.append(("Roblox (Other)", str(pid), c, r))

                self.monitor.prune_stale_pids(all_rbx_pids)
                rows.sort(key=lambda item: item[3], reverse=True)

                total_rbx_cpu = sum(r[2] for r in rows)
                total_rbx_ram = sum(r[3] for r in rows)

                def apply_ui():
                    if self._closed:
                        return
                    self.cpu_val_var.set(f"{sys_cpu:.1f}%")
                    cpu_fg = THEME["red_fg"] if sys_cpu >= 90 else (THEME["amber_fg"] if sys_cpu >= 75 else THEME["green_fg"])
                    self.cpu_lbl.configure(fg=cpu_fg)

                    self.ram_val_var.set(f"{ram_pct}%")
                    self.ram_sub_var.set(f"{used_gb:.1f} / {total_gb:.1f} GB")
                    ram_fg = THEME["red_fg"] if ram_pct >= 90 else (THEME["amber_fg"] if ram_pct >= 75 else THEME["sky"])
                    self.ram_lbl.configure(fg=ram_fg)

                    if rows:
                        ram_txt = f"{total_rbx_ram / 1024.0:.2f} GB" if total_rbx_ram >= 1024 else f"{total_rbx_ram:.0f} MB"
                        self.rbx_total_var.set(f"Roblox ({len(rows)}): {total_rbx_cpu:.1f}% CPU · {ram_txt}")
                    else:
                        self.rbx_total_var.set("Roblox: 0 running")

                    sel = self.tree.selection()
                    self.tree.delete(*self.tree.get_children())
                    for i, (name, pid_str, cpu_v, ram_v) in enumerate(rows):
                        self.tree.insert("", "end", iid=str(i), values=(name, pid_str, f"{cpu_v:.1f}%", f"{ram_v:.0f} MB"))
                    if sel and sel[0] in self.tree.get_children():
                        self.tree.selection_set(sel[0])

                    self._schedule_next()

                if not self._closed:
                    self.after(0, apply_ui)
            finally:
                self._poll_busy = False

        threading.Thread(target=worker, daemon=True).start()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._timer_id:
            try:
                self.after_cancel(self._timer_id)
            except Exception:
                pass
            self._timer_id = None
        try:
            self.destroy()
        except Exception:
            pass
        if self._on_close_cb:
            try:
                self._on_close_cb()
            except Exception:
                pass
