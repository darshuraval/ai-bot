"""Tests for desktop transcript formatting that do not create a window."""
import unittest

from desktop_app import format_assistant_output


class AssistantOutputTests(unittest.TestCase):
    def test_hides_internal_action_and_provider_diagnostics(self):
        raw = (
            "  AI: gemini/model ...\n"
            "-> {\"action\": \"type\", \"text\": \"down steps\"}\n"
            "  AI replied in 12s\n"
            "\n"
            "Here are the steps:\n1. Arrays\n2. Hash maps\n")
        self.assertEqual(
            format_assistant_output(raw),
            "Here are the steps:\n1. Arrays\n2. Hash maps")

    def test_keeps_user_relevant_statuses(self):
        self.assertEqual(
            format_assistant_output("-> {action}\nCancelled.\n"),
            "Cancelled.")


if __name__ == "__main__":
    unittest.main()
