"""Discord: event notifications through a webhook, and remote control through a bot.

Settings live in the encrypted accounts file with the other settings. `_notify_event` may be called
from any thread (the Watcher worker calls it); it only reads the plain `_discord_cfg` snapshot, which
the Tk thread refreshes whenever a Discord setting changes.
"""

import threading
import tkinter as tk

from app.core.discord import (
    AUTH_FAILED_STATUS,
    DiscordBot,
    DiscordError,
    DiscordNotifier,
    is_snowflake,
    is_webhook_url,
    parse_id_list,
    post_webhook,
)

# Event kind -> the notification switch that covers it.
_EVENT_GROUP = {
    "relaunch": "relaunch",
    "paused": "problems",
    "resumed": "problems",
    "backoff": "problems",
    "signed_out": "problems",
}
BOT_REPLY_TIMEOUT_SECS = 15.0

HELP_TEXT = (
    "**Roblox Multi-Launcher commands**\n"
    "`!status` – every account and the Watcher state\n"
    "`!launch <name|all>` – launch accounts (`all` = the checked ☑ ones)\n"
    "`!stop <name|all>` – close their Roblox clients\n"
    "`!relaunch <name|all>` – close, then launch again\n"
    "`!watcher on|off` – turn the Auto-Relaunch Watcher on or off\n"
    "Names are usernames or aliases; several can be given, separated by spaces."
)


class DiscordMixin:
    """Mixin for RobloxLauncherApp. Relies on attributes set in RobloxLauncherApp.__init__."""

    def _init_discord_vars(self):
        self.discord_webhook_var = tk.StringVar(value="")
        self.discord_notify_relaunch_var = tk.BooleanVar(value=True)
        self.discord_notify_problems_var = tk.BooleanVar(value=True)
        self.discord_bot_enabled_var = tk.BooleanVar(value=False)
        self.discord_bot_token_var = tk.StringVar(value="")
        self.discord_channel_var = tk.StringVar(value="")
        self.discord_allowed_var = tk.StringVar(value="")
        self.discord_status_var = tk.StringVar(value="Bot is off.")
        self._discord_cfg = {"webhook": "", "relaunch": True, "problems": True}
        self._discord_notifier = DiscordNotifier(on_error=self._on_discord_webhook_error)
        self._discord_bot = None
        self._discord_bot_key = None

    # -----------------------------
    # Settings
    # -----------------------------
    def _discord_settings(self) -> dict:
        return {
            "discord_webhook": self.discord_webhook_var.get().strip(),
            "discord_notify_relaunch": bool(self.discord_notify_relaunch_var.get()),
            "discord_notify_problems": bool(self.discord_notify_problems_var.get()),
            "discord_bot_enabled": bool(self.discord_bot_enabled_var.get()),
            "discord_bot_token": self.discord_bot_token_var.get().strip(),
            "discord_channel": self.discord_channel_var.get().strip(),
            "discord_allowed_ids": self.discord_allowed_var.get().strip(),
        }

    def _apply_discord_loaded_settings(self, s: dict) -> None:
        for key, var, cast in (
            ("discord_webhook", self.discord_webhook_var, str),
            ("discord_notify_relaunch", self.discord_notify_relaunch_var, bool),
            ("discord_notify_problems", self.discord_notify_problems_var, bool),
            ("discord_bot_enabled", self.discord_bot_enabled_var, bool),
            ("discord_bot_token", self.discord_bot_token_var, str),
            ("discord_channel", self.discord_channel_var, str),
            ("discord_allowed_ids", self.discord_allowed_var, str),
        ):
            if key in s:
                var.set(cast(s[key]))

    def _on_discord_setting_changed(self):
        """Any Discord field changed: refresh the snapshot, (re)start or stop the bot, save."""
        self._sync_discord()
        self._on_setting_changed()

    def _sync_discord(self):
        url = self.discord_webhook_var.get().strip()
        self._discord_cfg = {
            "webhook": url if is_webhook_url(url) else "",
            "relaunch": bool(self.discord_notify_relaunch_var.get()),
            "problems": bool(self.discord_notify_problems_var.get()),
        }
        self._sync_discord_bot()

    # -----------------------------
    # Notifications (webhook)
    # -----------------------------
    def _notify_event(self, kind: str, text: str) -> None:
        """Send one event line to the webhook if its switch is on. Safe from any thread."""
        cfg = getattr(self, "_discord_cfg", None) or {}
        group = _EVENT_GROUP.get(kind, "problems")
        if cfg.get("webhook") and cfg.get(group):
            self._discord_notifier.send(cfg["webhook"], text)

    def _on_discord_webhook_error(self, msg: str) -> None:
        self._append_log(f"[Discord] Notification not sent: {msg}")

    def _discord_test_webhook(self):
        url = self.discord_webhook_var.get().strip()
        if not is_webhook_url(url):
            self._set_status("Paste a Discord webhook URL first (Channel settings → Integrations → Webhooks).", log=True)
            return
        self._set_status("Sending a test message to Discord…")

        def worker():
            try:
                post_webhook(url, "✅ Roblox Multi-Launcher is connected. Watcher events will appear here.")
                self._set_status("Discord test message sent.", log=True)
            except DiscordError as e:
                self._set_status(f"Discord test failed: {e}", log=True)

        threading.Thread(target=worker, daemon=True, name="DiscordTest").start()

    # -----------------------------
    # Remote control (bot)
    # -----------------------------
    @staticmethod
    def _discord_bot_config_problem(token: str, channel: str, allowed: set) -> str:
        if not token:
            return "Bot token is empty."
        if not is_snowflake(channel):
            return "Channel ID must be a number (right-click the channel → Copy Channel ID)."
        if not allowed:
            return "Add at least one allowed Discord user ID, or anyone in the channel could control your accounts."
        return ""

    def _sync_discord_bot(self):
        """Start, restart or stop the bot to match the settings (Tk thread)."""
        enabled = bool(self.discord_bot_enabled_var.get())
        token = self.discord_bot_token_var.get().strip()
        channel = self.discord_channel_var.get().strip()
        allowed = parse_id_list(self.discord_allowed_var.get())
        key = (token, channel, tuple(sorted(allowed))) if enabled else None
        if key == self._discord_bot_key and (key is None or (self._discord_bot and self._discord_bot.running)):
            return
        if key is not None and key == getattr(self, "_discord_bot_auth_failed_key", None):
            return  # Discord refused this token: retry only once the token (or channel/users) changes
        self._stop_discord_bot()
        self._discord_bot_key = key
        self._discord_bot_auth_failed_key = None
        if not enabled:
            self.discord_status_var.set("Bot is off.")
            return
        problem = self._discord_bot_config_problem(token, channel, allowed)
        if problem:
            self.discord_status_var.set(f"Bot not started: {problem}")
            return
        self.discord_status_var.set("Bot connecting…")
        bot = DiscordBot(
            token,
            channel,
            allowed,
            handler=self._discord_bot_handler,
            on_status=lambda text: self._on_discord_bot_status(text, bot),
        )
        self._discord_bot = bot
        bot.start()

    def _stop_discord_bot(self):
        if self._discord_bot is not None:
            self._discord_bot.stop()
            self._discord_bot = None

    def _on_discord_bot_status(self, text: str, bot=None) -> None:
        """Bot thread: show its state; log errors and stops. A bot that was replaced or turned off
        (settings changed) may still report "Stopped" late: that must not hide the current bot's state."""

        def show():
            if bot is not None and bot is not self._discord_bot:
                return
            self.discord_status_var.set(f"Bot: {text}")
            if text.startswith(AUTH_FAILED_STATUS):
                self._discord_bot_auth_failed_key = getattr(self, "_discord_bot_key", None)
            if not text.startswith("Connected"):
                self._append_log(f"[Discord bot] {text}")

        try:
            self.after(0, show)
        except RuntimeError:  # the app is closing
            pass

    def _discord_bot_handler(self, cmd: str, args: list) -> str:
        """Bot thread: run the command on the Tk thread and wait for its reply.

        A command the Tk thread doesn't get to within BOT_REPLY_TIMEOUT_SECS is dropped, not run
        later: the user was told to try again, and a late `!launch` on top of the retry would open
        every client twice."""
        box = {}
        done = threading.Event()
        lock = threading.Lock()

        def run():
            with lock:
                if box.get("cancelled"):
                    return
                box["started"] = True
            try:
                box["reply"] = self._discord_run_command(cmd, args)
            except Exception as e:  # reported back to Discord instead of a Tk error dialog
                box["reply"] = f"⚠️ Command failed: {str(e)[:150]}"
            finally:
                done.set()

        self.after(0, run)
        if not done.wait(BOT_REPLY_TIMEOUT_SECS):
            with lock:
                if not box.get("started"):
                    box["cancelled"] = True
                    return "⚠️ The launcher is busy, so the command was not run. Try again in a moment."
            # It started just now: wait for its answer (bounded: a modal dialog could hold it up).
            if not done.wait(BOT_REPLY_TIMEOUT_SECS * 3):
                return "⏳ The command is still running on the launcher; check `!status` in a moment."
        return box.get("reply", "")

    def _discord_run_command(self, cmd: str, args: list) -> str:
        """Tk thread: carry out one bot command and return the reply text."""
        if cmd in ("help", "commands"):
            return HELP_TEXT
        if cmd == "status":
            return self._discord_status_text()
        if cmd == "watcher":
            return self._discord_set_watcher(args)
        if cmd in ("launch", "start", "stop", "close", "relaunch"):
            if not args:
                return f"Usage: `!{cmd} <name|all>`"
            if cmd in ("launch", "start"):
                return self._discord_launch(args)
            return self._discord_close(args, relaunch=(cmd == "relaunch"))
        return f"Unknown command `!{cmd}`. Type `!help`."

    def _discord_match(self, args: list, all_filter) -> tuple:
        """`(indices, unknown names)` for usernames/aliases in `args`; "all" picks rows where `all_filter(acc)`."""
        if any(a.lower() == "all" for a in args):
            return [i for i, a in enumerate(self.accounts) if all_filter(a)], []
        indices, unknown = [], []
        for name in args:
            low = name.lower()
            hits = [
                i
                for i, a in enumerate(self.accounts)
                if low in (str(a.get("username", "")).lower(), str(a.get("alias", "")).lower())
            ]
            if hits:
                indices.extend(i for i in hits if i not in indices)
            else:
                unknown.append(name)
        return indices, unknown

    def _discord_names(self, indices: list) -> str:
        return ", ".join(str(self.accounts[i].get("username", "?")) for i in indices)

    def _discord_launch(self, args: list) -> str:
        if self.is_launching:
            return "⏳ A launch is already running; wait for it to finish."
        indices, unknown = self._discord_match(args, lambda a: a.get("enabled", True))
        note = f" (not found: {', '.join(unknown)})" if unknown else ""
        if not indices:
            return f"No matching accounts{note}."
        self._run_launch_thread(indices)
        return f"🚀 Launching {len(indices)}: {self._discord_names(indices)}{note}"

    def _discord_close(self, args: list, relaunch: bool) -> str:
        if relaunch and self.is_launching:
            return "⏳ A launch is already running; wait for it to finish."
        if getattr(self, "_close_busy", False):
            return "⏳ Still closing the previous accounts; try again in a moment."
        indices, unknown = self._discord_match(
            args, lambda a: bool(a.get("_pids")) or a.get("_status") in ("Running ✓", "Launched ✓")
        )
        note = f" (not found: {', '.join(unknown)})" if unknown else ""
        if not indices:
            return f"Nothing to {'relaunch' if relaunch else 'stop'}{note}."
        then = self._discord_relaunch_after_close([self.accounts[i] for i in indices]) if relaunch else None
        self._close_accounts(indices, on_done=then)
        verb = "🔁 Relaunching" if relaunch else "⏹️ Closing"
        return f"{verb} {len(indices)}: {self._discord_names(indices)}{note}"

    def _discord_relaunch_after_close(self, targets: list):
        """`on_done` for !relaunch: launch the same account dicts again (rows may have moved or
        been removed while the clients were closing)."""

        def relaunch():
            indices = [i for i, a in enumerate(self.accounts) if any(a is t for t in targets)]
            if not indices:
                return
            if self.is_launching:
                self._append_log(
                    "[Discord bot] !relaunch: a launch was already running, so the closed accounts were not relaunched."
                )
                return
            self._run_launch_thread(indices)

        return relaunch

    def _discord_set_watcher(self, args: list) -> str:
        want = args[0].lower() if args else ""
        if want not in ("on", "off"):
            return f"Watcher is {'ON' if self.auto_relaunch_var.get() else 'OFF'}. Use `!watcher on` or `!watcher off`."
        self.auto_relaunch_var.set(want == "on")
        self._toggle_auto_relaunch()
        return f"👁️ Watcher turned {want.upper()}."

    def _discord_status_text(self) -> str:
        watcher = "ON" if self.auto_relaunch_var.get() else "OFF"
        pause = getattr(getattr(self, "_watcher_guard_state", None), "pause", None)
        if watcher == "ON" and pause is not None and pause.reason:
            watcher += f" (paused: {pause.reason.replace('_', ' ')})"
        lines = [f"**Watcher:** {watcher} · **Launching:** {'yes' if self.is_launching else 'no'}"]
        for acc in self.accounts:
            st = str(acc.get("_status") or "Idle")
            running = bool(acc.get("_pids")) or st in ("Running ✓", "Launched ✓")
            if running:
                icon = "🟢"
            elif st.startswith(("Error", "Signed out")):
                icon = "🔴"
            elif st.startswith(("Disconnected", "Waiting", "Retry", "Launching", "Relaunching")):
                icon = "🟡"
            else:
                icon = "⚪"
            pres = str(acc.get("_presence_text") or "").strip()
            extra = f" · {pres}" if pres and running else ""
            lines.append(f"{icon} {acc.get('username', '?')} — {st}{extra}")
        if len(lines) == 1:
            lines.append("No accounts.")
        return "\n".join(lines)
