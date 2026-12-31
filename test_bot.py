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
