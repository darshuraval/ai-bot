"""Tests for desktop transcript formatting that do not create a window."""
import queue
import tempfile
import unittest
from unittest.mock import patch

import bot
from data_store import DataStore
from desktop_app import (
    DesktopApp, conversation_text, format_assistant_output,
    normalize_prompt_text,
)


class AssistantOutputTests(unittest.TestCase):
    def test_prompt_normalization_removes_a_stuck_placeholder_prefix(self):
        self.assertEqual(
            normalize_prompt_text(
                "Ask anything, or describe what you need... write down DSA topics"),
            "write down DSA topics")
        self.assertEqual(
            normalize_prompt_text("Ask anything, or describe what you need..."),
            "")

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

    def test_conversation_copy_uses_readable_roles_and_hides_internal_logs(self):
        messages = [
            {"role": "user", "content": "write down dsa topics"},
            {"role": "assistant", "content": (
                "-> {\"action\": \"run\"}\n"
                "Topics: arrays, graphs, and dynamic programming.")},
        ]
        self.assertEqual(
            conversation_text(messages),
            "You:\nwrite down dsa topics\n\n"
            "Assistant:\nTopics: arrays, graphs, and dynamic programming.")

    def test_markdown_transcript_renders_blocks_and_inline_emphasis(self):
        class RecordingTranscript:
            def __init__(self):
                self.insertions = []

            def configure(self, **_kwargs):
                pass

            def insert(self, _position, text, tag):
                self.insertions.append((text, tag))

            def see(self, _position):
                pass

        app = DesktopApp.__new__(DesktopApp)
        app.transcript = RecordingTranscript()
        app._append_markdown(
            "# Plan\n- **Arrays**\nUse `map()` to keep _state_.\n"
            "```python\nprint('ready')\n```")

        rendered = "".join(text for text, _tag in app.transcript.insertions)
        tags = {tag for _text, tag in app.transcript.insertions}
        self.assertIn("Plan", rendered)
        self.assertIn("•  Arrays", rendered)
        self.assertIn("Use map() to keep state.", rendered)
        self.assertIn("print('ready')", rendered)
        self.assertNotIn("**", rendered)
        self.assertNotIn("```", rendered)
        self.assertTrue({"answer_heading", "answer_list", "inline_bold",
                         "inline_code", "inline_italic", "answer_code"}
                        .issubset(tags))


class ManualSummaryTests(unittest.TestCase):
    def test_summary_status_is_saved_and_returned_to_the_ui(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DataStore(directory)
            conversation_id = store.new_conversation()
            app = DesktopApp.__new__(DesktopApp)
            app.store = store
            app.current_conversation_id = conversation_id
            app.events = queue.Queue()

            with patch("desktop_app.bot.summarize_context",
                       return_value="User prefers clear steps."), \
                    patch("desktop_app.bot.configure_persistence"):
                app._run_manual_summary("conversation context", 0)

            self.assertEqual(
                app.events.get_nowait(),
                ("output", "Conversation memory summary saved.\n"))
            self.assertEqual(app.events.get_nowait(), ("done", None))
            self.assertEqual(
                store.get_context(conversation_id),
                ["Conversation memory summary: User prefers clear steps."])


class CrossChatContextTests(unittest.TestCase):
    def test_context_contains_only_saved_other_chat_summaries_when_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DataStore(directory)
            older_id = store.new_conversation()
            store.save_summary(older_id, "Prefers concise answers.", 0)
            current_id = store.new_conversation()
            store.add_context_event(current_id, "Current conversation event.")
            app = DesktopApp.__new__(DesktopApp)
            app.store = store

            self.assertEqual(
                app._context_for_conversation(current_id),
                ["Previous conversation summary: Prefers concise answers.",
                 "Current conversation event."])

            settings = store.get_settings()
            settings["memory"]["cross_chat_summaries"] = False
            store.save_settings(settings)
            self.assertEqual(
                app._context_for_conversation(current_id),
                ["Current conversation event."])


if __name__ == "__main__":
    unittest.main()
