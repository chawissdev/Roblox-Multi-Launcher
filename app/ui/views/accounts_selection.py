"""Row selection, keyboard navigation and inline row actions of the Accounts view."""

import tkinter as tk

from app.config import THEME
from app.ui.keys import SHORTCUT_STATE, shortcut_key
from app.ui.scrolling import update_clamped_scrollregion


class AccountsSelectionMixin:
    """Mixed into AccountsView: uses its rows (`_row_refs`), `selected_indices`, `canvas` and `app`."""

    def _on_ctrl_key(self, event):
        key = shortcut_key(event)  # physical key, so it works under a Thai layout too
        if key == "c":  # Ctrl+C (Cmd+C on macOS)
            self.app._copy_selected_rows()
            return "break"
        if key == "a":  # Ctrl+A (Cmd+A on macOS)
            self.selected_indices = set(range(len(self.app.accounts)))
            self.refresh()
            return "break"
        return None

    def _move_selection(self, delta: int):
        n = len(self.app.accounts)
        if n == 0:
            return "break"
        cur = self._last_clicked_idx
        if cur is None or not (0 <= cur < n):
            nxt = 0 if delta > 0 else n - 1
        else:
            nxt = max(0, min(n - 1, cur + delta))
        self.selected_indices = {nxt}
        self._last_clicked_idx = nxt
        self._update_row_highlights()
        self._scroll_row_into_view(nxt)
        return "break"

    def _scroll_row_into_view(self, idx: int):
        if not (0 <= idx < len(self._row_refs)):
            return
        row = self._row_refs[idx]["row"]
        try:
            self.canvas.update_idletasks()
            update_clamped_scrollregion(self.canvas, self.rows_frame)
            total_h = max(self.rows_frame.winfo_height(), self.rows_frame.winfo_reqheight())
            view_h = self.canvas.winfo_height()
            if total_h <= view_h or total_h <= 1 or view_h <= 1:
                return
            row_top = row.winfo_y()
            row_bottom = row_top + max(row.winfo_height(), row.winfo_reqheight())
            frac_top, frac_bot = self.canvas.yview()
            vis_top = frac_top * total_h
            vis_bot = frac_bot * total_h
            if row_top < vis_top:
                self.canvas.yview_moveto(max(0.0, row_top / total_h))
            elif row_bottom > vis_bot:
                target_top = max(0.0, row_bottom - view_h)
                self.canvas.yview_moveto(min(1.0, target_top / total_h))
        except tk.TclError:
            pass

    def _on_space_key(self, _event=None):
        if self.selected_indices:
            self.app._toggle_selected_check()
            return "break"
        return None

    def get_selected_indices(self) -> list:
        valid = sorted(i for i in self.selected_indices if 0 <= i < len(self.app.accounts))
        return valid

    def _select_row(self, idx: int, event=None):
        self.canvas.focus_set()
        ctrl = bool(event and (event.state & SHORTCUT_STATE))  # Ctrl+click; Cmd+click on macOS
        shift = bool(event and (event.state & 0x1))
        if shift and self._last_clicked_idx is not None:
            lo, hi = sorted((self._last_clicked_idx, idx))
            self.selected_indices = set(range(lo, hi + 1))
        elif ctrl:
            if idx in self.selected_indices:
                self.selected_indices.remove(idx)
            else:
                self.selected_indices.add(idx)
            self._last_clicked_idx = idx
        else:
            self.selected_indices = {idx}
            self._last_clicked_idx = idx
        self._update_row_highlights()

    def _on_row_right_click(self, idx: int, event):
        if idx not in self.selected_indices:
            self.selected_indices = {idx}
            self._last_clicked_idx = idx
            self._update_row_highlights()
        self.row_menu.tk_popup(event.x_root, event.y_root)

    def _toggle_row_check(self, idx: int):
        if 0 <= idx < len(self.app.accounts):
            self.app.accounts[idx]["enabled"] = not self.app.accounts[idx].get("enabled", True)
            self.app._save_accounts()
            self.refresh()

    def _inline_action(self, idx: int):
        if not (0 <= idx < len(self.app.accounts)):
            return
        acc = self.app.accounts[idx]
        self.selected_indices = {idx}
        self._last_clicked_idx = idx
        self._update_row_highlights()
        is_running = bool(acc.get("_pids")) or acc.get("_status") in ("Running ✓", "Launched ✓")
        if is_running:
            self.app._close_highlighted()
        else:
            self.app._launch_highlighted()

    def _update_row_highlights(self):
        for ref in self._row_refs:
            idx = ref["idx"]
            selected = idx in self.selected_indices
            bg = THEME["surface_alt"] if selected else THEME["card"]
            self._cfg(ref, ref["row"], bg=bg)
            for w in ref["bg_widgets"]:
                try:
                    self._cfg(ref, w, bg=bg)
                except tk.TclError:
                    pass
        self._update_summary()
