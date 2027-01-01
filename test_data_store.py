"""Tests for local settings, history, summaries, usage, and DPAPI secrets."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import data_store
from data_store import DataStore


class DataStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = DataStore(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_persists_provider_and_memory_settings_without_secrets(self):
        settings = self.store.get_settings()
        settings["active_provider"] = "openai"
        settings["memory"]["summary_threshold"] = 0.8
        settings["memory"]["cross_chat_summaries"] = False
        self.store.save_settings(settings)
        loaded = DataStore(self.temporary.name).get_settings()
        self.assertEqual(loaded["active_provider"], "openai")
        self.assertEqual(loaded["memory"]["summary_threshold"], 0.8)
        self.assertFalse(loaded["memory"]["cross_chat_summaries"])
        self.assertFalse(self.store.credentials_path.exists())

    def test_frozen_app_data_uses_local_app_data_directory(self):
        with patch.object(data_store.sys, "frozen", True, create=True):
            with patch.dict(os.environ, {"LOCALAPPDATA": self.temporary.name}):
                self.assertEqual(
                    data_store._application_root(),
                    Path(self.temporary.name) / "AIWorkspace")

    def test_conversation_history_and_summary_resume_at_checkpoint(self):
        conversation_id = self.store.new_conversation()
        self.store.add_message(conversation_id, "user", "Remember my preferences.")
        event_id = self.store.add_context_event(
            conversation_id, "User: prefers concise answers.")
        self.store.save_summary(
            conversation_id, "Prefers concise answers.", event_id)
        self.store.add_context_event(conversation_id, "User: next task.")

        self.assertEqual(
            self.store.get_context(conversation_id),
            ["Conversation memory summary: Prefers concise answers.",
             "User: next task."])
        self.assertEqual(
            self.store.get_messages(conversation_id)[0]["content"],
            "Remember my preferences.")
        self.assertEqual(
            self.store.list_conversations()[0]["id"], conversation_id)

    def test_other_conversation_summaries_exclude_current_and_unsummarized_chats(self):
        older_id = self.store.new_conversation()
        self.store.add_message(older_id, "user", "Raw transcript must not be shared.")
        self.store.add_context_event(older_id, "Unsummarized event.")
        self.store.save_summary(older_id, "Likes concise explanations.", 0)
        current_id = self.store.new_conversation()
        self.store.save_summary(current_id, "Current chat memory.", 0)
        self.store.new_conversation()

        self.assertEqual(
            self.store.get_other_conversation_summaries(current_id),
            ["Likes concise explanations."])

    def test_history_includes_conversations_beyond_first_two_hundred(self):
        for _ in range(201):
            self.store.new_conversation()
        self.assertEqual(len(self.store.list_conversations()), 201)

    def test_usage_is_aggregated_by_provider_and_model(self):
        self.store.record_usage("openai", "gpt-test", 10, 4)
        self.store.record_usage("openai", "gpt-test", 8, 3)
        self.store.record_usage("gemini", "flash-test", None, None)

        report = {
            (row["provider"], row["model"]): row
            for row in self.store.get_usage_report()
        }
        openai = report[("openai", "gpt-test")]
        self.assertEqual(openai["daily_calls"], 2)
        self.assertEqual(openai["weekly_calls"], 2)
        self.assertEqual(openai["daily_input"] + openai["daily_output"], 25)
        self.assertEqual(openai["daily_reported"], 2)
        self.assertEqual(report[("gemini", "flash-test")]["daily_reported"], 0)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI is required")
    def test_credentials_are_encrypted_and_round_trip(self):
        secret = "local-test-token-not-for-logs"
        self.store.set_credential("openai", secret)
        encrypted = self.store.credentials_path.read_bytes()
        self.assertNotIn(secret.encode("utf-8"), encrypted)
        self.assertEqual(self.store.get_credential("openai"), secret)


if __name__ == "__main__":
    unittest.main()
