"""Provider adapter tests that never send network requests."""
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import provider_api


class ProviderApiTests(unittest.TestCase):
    @patch("provider_api._request_json")
    def test_openai_compatible_completion_and_usage(self, request_json):
        request_json.return_value = {
            "choices": [{"message": {"content": '{"action":"reply","text":"ok"}'}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4},
        }
        result = provider_api.generate_json(
            "openai_compatible", {"base_url": "https://example.test/v1"},
            "model-x", ["hello"], "system", "test-key")

        self.assertEqual(result["input_tokens"], 12)
        self.assertEqual(result["output_tokens"], 4)
        args = request_json.call_args.args
        self.assertEqual(args[0], "https://example.test/v1/chat/completions")
        self.assertEqual(args[2]["response_format"], {"type": "json_object"})
        self.assertEqual(args[3]["Authorization"], "Bearer test-key")

    @patch("provider_api._request_json")
    def test_retries_compatible_endpoint_without_json_mode(self, request_json):
        observed_payloads = []
        responses = [
            provider_api.ProviderError("Provider returned HTTP 400", 400),
            {"choices": [{"message": {"content": '{"action":"reply"}'}}]},
        ]

        def request(*args):
            observed_payloads.append(dict(args[2]))
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        request_json.side_effect = request
        provider_api.generate_json(
            "openai_compatible", {"base_url": "https://example.test/v1"},
            "model-x", ["hello"], "system", "")

        self.assertEqual(request_json.call_count, 2)
        self.assertIn("response_format", observed_payloads[0])
        self.assertNotIn("response_format", observed_payloads[1])

    @patch("provider_api._request_json")
    def test_discovers_custom_endpoint_models(self, request_json):
        request_json.return_value = {
            "data": [{"id": "z-model"}, {"id": "a-model"}]}
        models = provider_api.discover_models(
            "openai_compatible", {"base_url": "https://example.test/v1"}, "")
        self.assertEqual(models, ["a-model", "z-model"])

    @patch("provider_api._request_json")
    def test_discovers_models_across_openai_pages(self, request_json):
        request_json.side_effect = [
            {"data": [{"id": "first"}], "has_more": True, "last_id": "cursor-1"},
            {"data": [{"id": "second"}], "has_more": False},
        ]
        models = provider_api.discover_models(
            "openai", {"base_url": "https://api.openai.com/v1"}, "test-key")
        self.assertEqual(models, ["first", "second"])
        self.assertIn("limit=10000", request_json.call_args_list[0].args[0])
        self.assertIn("after=cursor-1", request_json.call_args_list[1].args[0])

    @patch("provider_api._request_json")
    def test_discovers_models_across_anthropic_pages(self, request_json):
        request_json.side_effect = [
            {"data": [{"id": "first"}], "has_more": True, "last_id": "cursor-1"},
            {"data": [{"id": "second"}], "has_more": False},
        ]
        models = provider_api.discover_models(
            "anthropic", {"base_url": "https://api.anthropic.com"}, "test-key")
        self.assertEqual(models, ["first", "second"])
        self.assertIn("limit=1000", request_json.call_args_list[0].args[0])
        self.assertIn("after_id=cursor-1", request_json.call_args_list[1].args[0])

    def test_missing_required_key_is_reported(self):
        with self.assertRaisesRegex(provider_api.ProviderError, "Anthropic API key"):
            provider_api.discover_models("anthropic", {}, "")

    def test_gemini_retries_without_unsupported_thinking_budget(self):
        observed_configs = []

        class BadRequest(Exception):
            code = 400

        class Client:
            def __init__(self, **_kwargs):
                self.models = self

            def generate_content(self, **kwargs):
                observed_configs.append(kwargs["config"])
                if len(observed_configs) == 1:
                    raise BadRequest("invalid thinking configuration")
                return SimpleNamespace(
                    text='{"action":"reply","text":"Hello."}',
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=3, candidates_token_count=2))

        class GenaiTypes:
            @staticmethod
            def HttpOptions(**kwargs):
                return kwargs

            @staticmethod
            def ThinkingConfig(**kwargs):
                return kwargs

            @staticmethod
            def GenerateContentConfig(**kwargs):
                return kwargs

        genai = types.ModuleType("google.genai")
        genai.Client = Client
        google = types.ModuleType("google")
        google.genai = genai
        genai_types = types.ModuleType("google.genai.types")
        genai_types.HttpOptions = GenaiTypes.HttpOptions
        genai_types.ThinkingConfig = GenaiTypes.ThinkingConfig
        genai_types.GenerateContentConfig = GenaiTypes.GenerateContentConfig

        with patch.dict(sys.modules, {
                "google": google,
                "google.genai": genai,
                "google.genai.types": genai_types}):
            result = provider_api.generate_json(
                "gemini", {}, "model-x", ["hello"], "system", "test-key")

        self.assertEqual(len(observed_configs), 2)
        self.assertIn("thinking_config", observed_configs[0])
        self.assertNotIn("thinking_config", observed_configs[1])
        self.assertEqual(result["input_tokens"], 3)
        self.assertEqual(result["output_tokens"], 2)


if __name__ == "__main__":
    unittest.main()
