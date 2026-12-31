"""Tests that never touch the mouse, keyboard, or network."""
import os
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from io import StringIO

import bot
from data_store import DataStore


class ParseTests(unittest.TestCase):
    def test_chained_commands(self):
        self.assertEqual(bot.local_parse("open notepad and type hi."), [
            {"action": "open_app", "name": "notepad"},
            {"action": "type", "text": "hi."}])

    def test_type_in_app(self):
        self.assertEqual(bot.local_parse("type hello in notepad"), [
            {"action": "open_app", "name": "notepad"},
            {"action": "type", "text": "hello"}])

    def test_write_requests_go_to_the_ai(self):
        self.assertIsNone(bot.local_parse("write down steps to learn dsa"))
        self.assertIsNone(bot.local_parse("open notepad and write a Python script"))

    @patch("bot.ask", return_value={"action": "reply", "text": "Start with arrays."})
    def test_write_request_reaches_the_ai_without_becoming_a_type_action(self, ask):
        output = StringIO()
        with redirect_stdout(output):
            bot.handle("write down steps to learn dsa")
        ask.assert_called_once()
        self.assertIn("Start with arrays.", output.getvalue())

    def test_url_keeps_case(self):
        self.assertEqual(bot.local_parse("open github.com/A/B")[0]["url"],
                         "https://github.com/A/B")

    def test_key_with_spaces(self):
        self.assertEqual(bot.local_parse("press ctrl + s")[0]["keys"], "ctrl+s")

    def test_unclear_commands_go_to_ai(self):
        for cmd in ("press the blue button", "open my resume", "scroll down to the end"):
            self.assertIsNone(bot.local_parse(cmd), cmd)


class SafetyTests(unittest.TestCase):
    def test_confirmation_handler_can_replace_terminal_prompt(self):
        with patch.object(bot, "confirmation_handler", return_value=True) as handler, \
                patch("builtins.input") as ask_user:
            self.assertTrue(bot.confirm("Allow access?"))
        handler.assert_called_once_with("Allow access?")
        ask_user.assert_not_called()

    def test_rejects_unsafe_steps(self):
        for step in ({"action": "open_app", "name": "notepad & del x"},
                     {"action": "url", "url": "file:///C:/Windows/System32/cmd.exe"},
                     {"action": "key", "keys": "ctrl+nope"},
                     {"action": "click", "x": "left"},
                     {"action": "format_disk"},
                     "not a step"):
            with self.assertRaises(bot.BotError, msg=step):
                bot.check_step(step)


class FileActionTests(unittest.TestCase):
    def test_write_file_returns_the_absolute_saved_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "dsa_topics.txt")
            output = StringIO()
            with redirect_stdout(output):
                result = bot.file_action({
                    "action": "write_file", "path": path, "content": "Arrays"})
            self.assertEqual(result, f"File written: {os.path.abspath(path)}")
            with open(path, encoding="utf-8") as file:
                self.assertEqual(file.read(), "Arrays")


class AgentTests(unittest.TestCase):
    def setUp(self):
        bot.history.clear()
        bot.access_granted = False

    @patch("bot.powershell", return_value="exit code 0\nhello")
    def test_result_goes_back_to_the_model(self, powershell):
        replies = [{"action": "run", "command": "echo hello"},
                   {"action": "reply", "text": "It said hello."}]
        with patch("bot.ask", side_effect=replies) as ask, \
                patch("builtins.input", return_value="y"):
            bot.handle("what does echo say?")
        self.assertIn("hello", ask.call_args.args[0][0])
        powershell.assert_called_once_with("echo hello")

    @patch("bot.powershell")
    def test_yes_grants_access_without_asking(self, powershell):
        replies = [{"action": "run", "command": "echo x"},
                   {"action": "reply", "text": "ok"}]
        with patch("bot.ask", side_effect=replies), \
                patch("builtins.input") as ask_user:
            bot.handle("clean up", auto_yes=True)
        ask_user.assert_not_called()
        powershell.assert_called_once_with("echo x")

    @patch("bot.powershell", return_value="exit code 0")
    def test_access_is_approved_once_for_the_session(self, powershell):
        replies = [{"action": "run", "command": "echo one"},
                   {"action": "reply", "text": "first done"},
                   {"action": "run", "command": "echo two"},
                   {"action": "reply", "text": "ok"}]
        with patch("bot.ask", side_effect=replies), \
                patch("builtins.input", return_value="y") as ask_user:
            bot.handle("first task")
            bot.handle("second task")
        ask_user.assert_called_once()
        self.assertEqual(powershell.call_count, 2)

    @patch("bot.run_step")
    def test_control_needs_approval(self, run_step):
        replies = [{"action": "open_app", "name": "notepad"},
                   {"action": "reply", "text": "ok"}]
        with patch("bot.ask", side_effect=replies), \
                patch("builtins.input", return_value=""):
            bot.handle("get me somewhere to jot notes")
        run_step.assert_not_called()

    @patch("bot.run_step")
    def test_refused_step_is_reported_not_run(self, run_step):
        replies = [{"action": "open_app", "name": "evil"},
                   {"action": "reply", "text": "I can't open that."}]
        with patch("bot.ask", side_effect=replies):
            bot.handle("open the thing", auto_yes=True)
        run_step.assert_not_called()
        self.assertIn("not allowed", "\n".join(bot.history))


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        bot._data_store = DataStore(self.temporary.name)
        bot._conversation_id = None
        bot._history_sink = None
        settings = bot._data_store.get_settings()
        settings["providers"]["gemini"]["model"] = bot.MODELS[0]
        bot._data_store.save_settings(settings)

    def tearDown(self):
        bot._data_store = None
        self.temporary.cleanup()

    def test_retries_without_thinking_setting_on_400(self):
        refusal = bot.provider_api.ProviderError(
            "Gemini rejected the thinking configuration", 400)
        reply = type("Reply", (), {"text": '{"steps": []}'})()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch("bot.call_model", side_effect=[refusal, reply]) as call, \
                patch("bot.rejects_thinking_off", set()) as rejected:
            self.assertEqual(bot.ask(["hi"], "system"), {"steps": []})
            self.assertEqual(rejected, {bot.MODELS[0]})
        self.assertEqual(call.call_count, 2)

    def test_retries_temporary_provider_errors_with_bounded_backoff(self):
        temporary_error = bot.provider_api.ProviderError(
            "service temporarily unavailable", 503)
        reply = type("Reply", (), {"text": '{"action":"reply","text":"ok"}'})()
        output = StringIO()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch("bot.call_model",
                      side_effect=[temporary_error, temporary_error, reply]) as call, \
                patch("bot.time.sleep") as sleep, redirect_stdout(output):
            self.assertEqual(
                bot.ask(["hello"], "system"),
                {"action": "reply", "text": "ok"})
        self.assertEqual(call.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_any_call(1)
        sleep.assert_any_call(2)
        self.assertIn("retrying in 1s", output.getvalue())

    def test_reports_transient_provider_error_after_retries(self):
        temporary_error = bot.provider_api.ProviderError(
            "service temporarily unavailable", 503)
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch("bot.call_model", side_effect=temporary_error) as call, \
                patch("bot.time.sleep"):
            with self.assertRaisesRegex(
                    bot.BotError, "temporarily unavailable \\(HTTP 503\\) after 2 retries"):
                bot.ask(["hello"], "system")
        self.assertEqual(call.call_count, 3)

    def test_model_call_records_reported_tokens_locally(self):
        response = {
            "text": '{"action":"reply","text":"ok"}',
            "input_tokens": 13,
            "output_tokens": 5,
        }
        with patch("bot.provider_api.generate_json", return_value=response):
            bot.call_model(
                "model-test", ["hello"], "system", provider="gemini",
                config={}, api_key="test-key")
        usage = bot._data_store.get_usage_report()[0]
        self.assertEqual(usage["daily_calls"], 1)
        self.assertEqual(usage["daily_input"], 13)
        self.assertEqual(usage["daily_output"], 5)

    def test_usage_caps_warn_without_blocking_requests(self):
        settings = bot._data_store.get_settings()
        settings["usage"]["budgets"] = {
            f"gemini|{bot.MODELS[0]}": {"daily_calls": 1, "weekly_calls": 1}}
        bot._data_store.save_settings(settings)
        bot._data_store.record_usage("gemini", bot.MODELS[0], 10, 5)
        reply = type("Reply", (), {
            "text": '{"action":"reply","text":"ok"}',
            "input_tokens": 2, "output_tokens": 1})()
        output = StringIO()
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch("bot.call_model", return_value=reply) as call_model, \
                redirect_stdout(output):
            self.assertEqual(
                bot.ask(["hello"], "system"),
                {"action": "reply", "text": "ok"})
        self.assertIn("daily request limit", output.getvalue())
        call_model.assert_called_once()


if __name__ == "__main__":
    unittest.main()
