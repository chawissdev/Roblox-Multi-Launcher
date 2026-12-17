"""Discord webhook + bot (app/core/discord.py) and the bot's commands (app/ui/controllers/discord.py).

No request ever leaves the machine: the HTTP layer and the bot client are faked.
"""

import json
import threading
import time
import unittest
from unittest import mock

from app.core import discord as dc
from app.core.error_log import mask_secrets
from app.ui.controllers.discord import DiscordMixin

HOOK = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68
TOKEN = "MTIzNDU2Nzg5MDEyMzQ1Njc4OQ.GabcDE." + "x" * 38


class ParsingTests(unittest.TestCase):
    def test_webhook_url(self):
        self.assertTrue(dc.is_webhook_url(HOOK))
        self.assertTrue(dc.is_webhook_url(HOOK.replace("discord.com", "discordapp.com")))
        self.assertFalse(dc.is_webhook_url(HOOK.replace("https", "http")))
        self.assertFalse(dc.is_webhook_url("https://evil.example/api/webhooks/1234567/" + "a" * 40))
        self.assertFalse(dc.is_webhook_url(""))

    def test_ids_and_commands(self):
        self.assertEqual(dc.parse_id_list("111111, 222222 abc;333333"), {"111111", "222222", "333333"})
        self.assertEqual(dc.parse_command("!Launch alt1 alt2"), ("launch", ["alt1", "alt2"]))
        self.assertEqual(dc.parse_command("hello"), ("", []))
        self.assertEqual(dc.parse_command("!"), ("", []))

    def test_split_message_respects_limit(self):
        text = "\n".join("line %03d" % i for i in range(500))
        chunks = dc.split_message(text, limit=200)
        self.assertTrue(all(len(c) <= 200 for c in chunks))
        self.assertEqual("\n".join(chunks), text)

    def test_secrets_are_masked_in_logs(self):
        masked = mask_secrets(f"posting to {HOOK} with Bot {TOKEN}")
        self.assertNotIn("a" * 68, masked)
        self.assertNotIn(TOKEN, masked)
        self.assertIn("webhooks/123456789012345678/[hidden]", masked)


class WebhookTests(unittest.TestCase):
    def test_post_waits_once_on_rate_limit(self):
        answers = [(429, json.dumps({"retry_after": 0.01}), {}), (204, "", {})]
        sent = []

        def fake_http(method, url, payload=None, headers=None, timeout=15.0):
            sent.append(payload["content"])
            return answers.pop(0)

        with mock.patch.object(dc, "_http", fake_http):
            dc.post_webhook(HOOK, "hello")
        self.assertEqual(sent, ["hello", "hello"])

    def test_post_reports_a_deleted_webhook(self):
        with mock.patch.object(dc, "_http", return_value=(404, '{"message": "Unknown Webhook"}', {})):
            with self.assertRaises(dc.DiscordError) as cm:
                dc.post_webhook(HOOK, "x")
        self.assertEqual(cm.exception.status, 404)
        self.assertNotIn("a" * 68, str(cm.exception))

    def test_http_refuses_other_hosts(self):
        with self.assertRaises(dc.DiscordError):
            dc._http("GET", "https://example.com/api")

    def test_notifier_batches_lines_and_reports_errors_once(self):
        posted, errors = [], []
        done = threading.Event()

        def poster(url, text):
            posted.append(text)
            done.set()
            raise dc.DiscordError("Webhook failed (HTTP 404)", 404)

        n = dc.DiscordNotifier(on_error=errors.append, batch_secs=0.2, poster=poster)
        n.send(HOOK, "one")
        n.send(HOOK, "two")
        self.assertTrue(done.wait(3))
        done.clear()
        n.send(HOOK, "three")
        self.assertTrue(done.wait(3))
        time.sleep(0.05)
        self.assertEqual(posted, ["one\ntwo", "three"])
        self.assertEqual(errors, ["Webhook failed (HTTP 404)"])


class _FakeClient:
    def __init__(self, batches, me="999"):
        self.batches = list(batches)
        self.sent = []
        self.me = me

    def get_me(self):
        return {"id": self.me, "username": "LauncherBot"}

    def latest_message_id(self, channel_id):
        return "100"

    def messages_after(self, channel_id, after_id):
        if not self.batches:
            raise dc.DiscordError("bad token", 401)
        return self.batches.pop(0)

    def send(self, channel_id, content, reply_to=""):
        self.sent.append((content, reply_to))


def _msg(mid, author, content, bot=False):
    return {"id": str(mid), "content": content, "author": {"id": author, "bot": bot}}


class BotTests(unittest.TestCase):
    def _run_bot(self, batches, handler):
        client = _FakeClient(batches)
        statuses = []
        bot = dc.DiscordBot("t", "555555", {"111111"}, handler, on_status=statuses.append, client=client, poll_secs=0)
        bot.start()
        bot._thread.join(3)
        return client, statuses

    def test_only_allowed_users_run_commands(self):
        calls = []
        client, statuses = self._run_bot(
            [[
                _msg(101, "111111", "!status"),
                _msg(102, "222222", "!stop all"),
                _msg(103, "111111", "just chatting"),
                _msg(104, "999", "!status"),  # the bot itself
                _msg(105, "333333", "!launch all", bot=True),
            ]],
            lambda cmd, args: calls.append((cmd, args)) or "done",
        )
        self.assertEqual(calls, [("status", [])])
        self.assertEqual(client.sent[0], ("done", "101"))
        self.assertIn("allow list", client.sent[1][0])
        self.assertEqual(len(client.sent), 2)
        self.assertEqual(statuses[0], "Connected as LauncherBot")
        self.assertIn("token is wrong", statuses[-1])  # 401 stops the bot

    def test_a_failing_command_is_reported_not_fatal(self):
        def boom(cmd, args):
            raise ValueError("nope")

        client, _ = self._run_bot([[_msg(101, "111111", "!status")], [_msg(102, "111111", "!help")]], boom)
        self.assertEqual(len(client.sent), 2)
        self.assertIn("Command failed", client.sent[0][0])

    def test_stopped_bot_ignores_messages_it_already_fetched(self):
        calls = []
        client = _FakeClient([])
        bot = dc.DiscordBot("t", "555555", {"111111"}, lambda c, a: calls.append(c) or "ok", client=client, poll_secs=0)

        def fetch(channel_id, after_id):  # the bot is turned off while this request is out
            bot.stop()
            return [_msg(101, "111111", "!launch all")]

        client.messages_after = fetch
        bot.start()
        bot._thread.join(3)
        self.assertEqual(calls, [])
        self.assertEqual(client.sent, [])


class _TkStub:
    """Runs `after(0, fn)` callbacks when `pump()` is called, like the Tk event loop would."""

    def __init__(self):
        self.queue = []

    def after(self, _ms, fn):
        self.queue.append(fn)

    def pump(self):
        while self.queue:
            self.queue.pop(0)()


class _StatusApp(_TkStub, DiscordMixin):
    def __init__(self):
        super().__init__()
        self.discord_status_var = _Var("")
        self.logs = []
        self._discord_bot = None

    def _append_log(self, text):
        self.logs.append(text)


class _FakeBot:
    def __init__(self, token, channel, allowed, handler=None, on_status=None):
        self.token = token
        self.alive = True

    def start(self):
        pass

    def stop(self):
        self.alive = False

    @property
    def running(self):
        return self.alive


class _SyncApp(_StatusApp):
    def __init__(self):
        super().__init__()
        self.discord_bot_enabled_var = _Var(True)
        self.discord_bot_token_var = _Var("tok")
        self.discord_channel_var = _Var("555555")
        self.discord_allowed_var = _Var("111111")
        self._discord_bot_key = None
        self.bots = []

    def _sync_discord_bot(self):
        def make(*a, **k):
            bot = _FakeBot(*a, **k)
            self.bots.append(bot)
            return bot

        with mock.patch("app.ui.controllers.discord.DiscordBot", side_effect=make):
            DiscordMixin._sync_discord_bot(self)


class BotWiringTests(unittest.TestCase):
    def test_status_of_a_replaced_bot_is_ignored(self):
        app = _StatusApp()
        old, new = object(), object()
        app._discord_bot = new
        app._on_discord_bot_status("Connected as Bot", new)
        app._on_discord_bot_status("Stopped", old)  # the old bot finishes late
        app.pump()
        self.assertEqual(app.discord_status_var.get(), "Bot: Connected as Bot")
        self.assertEqual(app.logs, [])

    def test_current_bot_stop_is_shown_and_logged(self):
        app = _StatusApp()
        bot = object()
        app._discord_bot = bot
        app._on_discord_bot_status("Stopped: the bot token is wrong or was reset", bot)
        app.pump()
        self.assertIn("token is wrong", app.discord_status_var.get())
        self.assertEqual(len(app.logs), 1)

    def test_command_not_started_in_time_is_dropped(self):
        app = _StatusApp()  # nobody pumps the Tk queue: the launcher is busy
        ran = []
        app._discord_run_command = lambda cmd, args: ran.append(cmd) or "ok"
        with mock.patch("app.ui.controllers.discord.BOT_REPLY_TIMEOUT_SECS", 0.05):
            reply = app._discord_bot_handler("launch", ["all"])
        self.assertIn("not run", reply)
        app.pump()  # Tk gets to it later
        self.assertEqual(ran, [])

    def test_command_that_started_late_and_hangs_does_not_block_the_bot_forever(self):
        app = _StatusApp()
        release = threading.Event()

        def slow(cmd, args):  # e.g. a modal dialog on the Tk thread
            release.wait(5)
            return "late"

        app._discord_run_command = slow
        tk_thread = threading.Timer(0.01, app.pump)  # Tk starts it in time, then it hangs
        tk_thread.start()
        with mock.patch("app.ui.controllers.discord.BOT_REPLY_TIMEOUT_SECS", 0.5):
            reply = app._discord_bot_handler("launch", ["all"])
        release.set()
        tk_thread.join()
        self.assertIn("still running", reply)

    def test_bot_refused_by_discord_is_not_restarted_by_unrelated_changes(self):
        app = _SyncApp()
        app._sync_discord_bot()
        self.assertEqual(len(app.bots), 1)
        app._on_discord_bot_status(dc.AUTH_FAILED_STATUS, app.bots[0])
        app.bots[0].alive = False
        app.pump()
        app._sync_discord_bot()  # e.g. the "Relaunches" box was ticked
        self.assertEqual(len(app.bots), 1)
        self.assertIn("token is wrong", app.discord_status_var.get())
        app.discord_bot_token_var.set("new-token")
        app._sync_discord_bot()
        self.assertEqual(len(app.bots), 2)

    def test_turning_the_bot_off_and_on_retries_the_same_token(self):
        app = _SyncApp()
        app._sync_discord_bot()
        app._on_discord_bot_status(dc.AUTH_FAILED_STATUS, app.bots[0])
        app.bots[0].alive = False
        app.pump()
        app.discord_bot_enabled_var.set(False)
        app._sync_discord_bot()
        app.discord_bot_enabled_var.set(True)
        app._sync_discord_bot()
        self.assertEqual(len(app.bots), 2)

    def test_command_answer_comes_back(self):
        app = _StatusApp()
        app._discord_run_command = lambda cmd, args: f"did {cmd}"
        pumper = threading.Timer(0.05, app.pump)
        pumper.start()
        self.assertEqual(app._discord_bot_handler("status", []), "did status")
        pumper.join()


class _Var:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class _CmdApp(DiscordMixin):
    def __init__(self):
        self.accounts = [
            {"username": "Alpha", "alias": "main", "enabled": True, "_pids": [11], "_status": "Running ✓"},
            {"username": "Beta", "alias": "", "enabled": True, "_status": "Signed out ✕"},
            {"username": "Gamma", "alias": "", "enabled": False, "_status": "Idle"},
        ]
        self.is_launching = False
        self.auto_relaunch_var = _Var(False)
        self.launched, self.closed = [], []
        self.toggled = 0

    def _run_launch_thread(self, indices):
        self.launched.append(list(indices))

    def _close_accounts(self, indices, on_done=None):
        self.closed.append(list(indices))
        if on_done:
            on_done()

    def _toggle_auto_relaunch(self):
        self.toggled += 1


class CommandTests(unittest.TestCase):
    def test_launch_by_name_alias_and_all(self):
        app = _CmdApp()
        self.assertIn("Launching 2", app._discord_run_command("launch", ["main", "gamma"]))
        self.assertIn("Launching 2: Alpha, Beta", app._discord_run_command("launch", ["all"]))  # checked only
        self.assertEqual(app.launched, [[0, 2], [0, 1]])
        self.assertIn("not found: nobody", app._discord_run_command("launch", ["alpha", "nobody"]))

    def test_launch_refused_while_launching(self):
        app = _CmdApp()
        app.is_launching = True
        self.assertIn("already running", app._discord_run_command("launch", ["all"]))
        self.assertEqual(app.launched, [])

    def test_stop_and_relaunch(self):
        app = _CmdApp()
        self.assertIn("Closing 1: Alpha", app._discord_run_command("stop", ["all"]))  # only running ones
        self.assertIn("Relaunching 1: Beta", app._discord_run_command("relaunch", ["beta"]))
        self.assertEqual(app.closed, [[0], [1]])
        self.assertEqual(app.launched, [[1]])

    def test_watcher_and_status_and_help(self):
        app = _CmdApp()
        self.assertIn("ON", app._discord_run_command("watcher", ["on"]))
        self.assertTrue(app.auto_relaunch_var.get())
        self.assertEqual(app.toggled, 1)
        status = app._discord_run_command("status", [])
        self.assertIn("**Watcher:** ON", status)
        self.assertIn("🟢 Alpha", status)
        self.assertIn("🔴 Beta", status)
        self.assertIn("!relaunch", app._discord_run_command("help", []))
        self.assertIn("Unknown command", app._discord_run_command("dance", []))

    def test_relaunch_follows_the_account_not_its_row(self):
        app = _CmdApp()
        pending = []
        app._close_accounts = lambda indices, on_done=None: pending.append(on_done)
        app._discord_run_command("relaunch", ["beta"])
        app.accounts.insert(0, {"username": "New", "alias": "", "enabled": True})  # rows shift meanwhile
        pending[0]()
        self.assertEqual(app.launched, [[2]])  # Beta's new row

    def test_relaunch_skipped_when_a_launch_started_meanwhile(self):
        app = _CmdApp()
        pending, logs = [], []
        app._close_accounts = lambda indices, on_done=None: pending.append(on_done)
        app._append_log = logs.append
        app._discord_run_command("relaunch", ["beta"])
        app.is_launching = True
        pending[0]()
        self.assertEqual(app.launched, [])
        self.assertIn("not relaunched", logs[0])

    def test_bot_needs_an_allow_list(self):
        problem = DiscordMixin._discord_bot_config_problem("tok", "555555", set())
        self.assertIn("allowed", problem)
        self.assertEqual(DiscordMixin._discord_bot_config_problem("tok", "555555", {"1"}), "")


if __name__ == "__main__":
    unittest.main()
