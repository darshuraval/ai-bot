"""Tests that never touch the mouse, keyboard, or network."""
import unittest
from unittest.mock import patch

import bot


class ParseTests(unittest.TestCase):
    def test_chained_commands(self):
        self.assertEqual(bot.local_parse("open notepad and type hi."), [
            {"action": "open_app", "name": "notepad"},
            {"action": "type", "text": "hi."}])

    def test_type_in_app(self):
        self.assertEqual(bot.local_parse("type hello in notepad"), [
            {"action": "open_app", "name": "notepad"},
            {"action": "type", "text": "hello"}])

    def test_url_keeps_case(self):
        self.assertEqual(bot.local_parse("open github.com/A/B")[0]["url"],
                         "https://github.com/A/B")

    def test_key_with_spaces(self):
        self.assertEqual(bot.local_parse("press ctrl + s")[0]["keys"], "ctrl+s")

    def test_unclear_commands_go_to_ai(self):
        for cmd in ("press the blue button", "open my resume", "scroll down to the end"):
            self.assertIsNone(bot.local_parse(cmd), cmd)


class SafetyTests(unittest.TestCase):
    def test_rejects_unsafe_steps(self):
        for step in ({"action": "open_app", "name": "notepad & del x"},
                     {"action": "url", "url": "file:///C:/Windows/System32/cmd.exe"},
                     {"action": "key", "keys": "ctrl+nope"},
                     {"action": "click", "x": "left"},
                     {"action": "format_disk"},
                     "not a step"):
            with self.assertRaises(bot.BotError, msg=step):
                bot.check_step(step)

    @patch("bot.run_step")
    def test_one_bad_step_runs_nothing(self, run_step):
        plan = {"steps": [{"action": "open_app", "name": "notepad"},
                          {"action": "open_app", "name": "evil"}]}
        with patch("bot.ask", return_value=plan), self.assertRaises(bot.BotError):
            bot.handle("do something clever", auto_yes=True)
        run_step.assert_not_called()

    @patch("bot.run_step")
    def test_ai_plan_needs_approval(self, run_step):
        plan = {"steps": [{"action": "open_app", "name": "notepad"}]}
        with patch("bot.ask", return_value=plan), patch("builtins.input", return_value=""):
            bot.handle("do something clever")
        run_step.assert_not_called()


class ModelTests(unittest.TestCase):
    def test_retries_without_thinking_setting_on_400(self):
        refusal = bot.errors.APIError(400, {"error": {"message": "invalid argument"}})
        reply = type("Reply", (), {"text": '{"steps": []}'})()
        with patch("bot.call_model", side_effect=[refusal, reply]) as call, \
                patch("bot.rejects_thinking_off", set()) as rejected:
            self.assertEqual(bot.ask(["hi"], "system"), {"steps": []})
            self.assertEqual(rejected, {bot.MODELS[0]})
        self.assertEqual(call.call_count, 2)


if __name__ == "__main__":
    unittest.main()
