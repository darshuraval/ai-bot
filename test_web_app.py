"""Web companion tests that use only local HTTP and a mocked AI provider."""
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import web_app


class LocalResponse:
    def __init__(self, response):
        self.status = response.status
        self.headers = response.headers
        self.body = response.read()
        response.close()

    def read(self):
        return self.body


class RecordingConnection:
    def __init__(self):
        self.calls = []

    def execute(self, query, params):
        self.calls.append((query, params))
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def close(self):
        return None


class WebAppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {
            "WEB_APP_PASSWORD": "test-password",
            "WEB_SESSION_SECRET": "test-session-secret",
            "WEB_PROVIDER": "openai_compatible",
            "WEB_MODEL": "test-model",
            "WEB_BASE_URL": "https://provider.example/v1",
        })
        self.environment.start()
        self.data_dir = patch.object(web_app, "DATA_DIR", self.temp_dir.name)
        self.data_dir.start()
        web_app.WebHandler.login_attempts.clear()
        web_app._initialize_database()
        self.server = web_app.ThreadingHTTPServer(("127.0.0.1", 0), web_app.WebHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.assistant = patch("web_app._assistant_reply", return_value="Hello from AI.")
        self.assistant.start()

    def tearDown(self):
        self.assistant.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.data_dir.stop()
        self.environment.stop()
        self.temp_dir.cleanup()

    def _request(self, path, method="GET", body=None, cookie="", origin=None):
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if method == "POST":
            headers["Origin"] = origin or self.base_url
        if cookie:
            headers["Cookie"] = cookie
        request = Request(
            self.base_url + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
            method=method)
        try:
            return LocalResponse(urlopen(request))
        except HTTPError as response:
            return LocalResponse(response)

    def _login(self):
        response = self._request(
            "/api/login", "POST", {"password": "test-password"})
        self.assertEqual(response.status, 200)
        return response.headers["Set-Cookie"].split(";", 1)[0]

    def test_api_requires_login(self):
        response = self._request("/api/conversations")
        self.assertEqual(response.status, 401)

    def test_public_shell_has_security_headers_and_install_manifest(self):
        response = self._request("/")
        self.assertEqual(response.status, 200)
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("manifest.webmanifest", response.body.decode("utf-8"))

    def test_health_check_works_without_authentication(self):
        response = self._request("/healthz")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.body)["status"], "ok")

    def test_postgres_queries_use_driver_placeholders(self):
        connection = RecordingConnection()
        with patch.object(web_app, "DATABASE_URL", "postgresql://example"):
            web_app._execute(
                connection, "SELECT * FROM messages WHERE id = ? LIMIT ?",
                ("message-id", 20))
        self.assertEqual(
            connection.calls,
            [("SELECT * FROM messages WHERE id = %s LIMIT %s",
              ("message-id", 20))])

    def test_postgres_database_initializes_with_identity_primary_key(self):
        connection = RecordingConnection()
        postgres_error = type("Error", (Exception,), {})
        postgres = types.SimpleNamespace(
            connect=lambda *args, **kwargs: connection,
            Error=postgres_error,
        )
        rows = types.SimpleNamespace(dict_row=object())
        with patch.object(web_app, "DATABASE_URL", "postgresql://example"):
            with patch.dict(sys.modules, {
                "psycopg": postgres,
                "psycopg.rows": rows,
            }):
                web_app._initialize_database()
        statements = "\n".join(query for query, _ in connection.calls)
        self.assertIn("BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", statements)
        self.assertIn("CREATE TABLE IF NOT EXISTS web_conversations", statements)
        self.assertIn("CREATE INDEX IF NOT EXISTS web_messages_conversation", statements)

    def test_cross_origin_posts_are_rejected(self):
        response = self._request(
            "/api/login", "POST", {"password": "test-password"},
            origin="https://attacker.example")
        self.assertEqual(response.status, 403)

    def test_login_persists_chat_and_returns_provider_reply(self):
        cookie = self._login()
        response = self._request(
            "/api/conversations", "POST", {}, cookie)
        self.assertEqual(response.status, 201)
        conversation_id = json.load(response)["id"]

        response = self._request(
            f"/api/conversations/{conversation_id}/messages",
            "POST", {"content": "Say hello"}, cookie)
        self.assertEqual(response.status, 201)
        self.assertEqual(json.load(response)["content"], "Hello from AI.")

        response = self._request(
            f"/api/conversations/{conversation_id}/messages", cookie=cookie)
        messages = json.load(response)["messages"]
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertEqual(messages[0]["content"], "Say hello")

    def test_expired_or_modified_session_is_rejected(self):
        self.assertFalse(web_app._valid_session("1.invalid"))

    def test_empty_and_oversized_prompts_are_rejected(self):
        cookie = self._login()
        response = self._request("/api/conversations", "POST", {}, cookie)
        conversation_id = json.load(response)["id"]

        response = self._request(
            f"/api/conversations/{conversation_id}/messages",
            "POST", {"content": " "}, cookie)
        self.assertEqual(response.status, 400)
        response = self._request(
            f"/api/conversations/{conversation_id}/messages",
            "POST", {"content": "x" * (web_app.MAX_PROMPT_LENGTH + 1)}, cookie)
        self.assertEqual(response.status, 400)


if __name__ == "__main__":
    unittest.main()
