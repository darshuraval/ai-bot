"""Small, authenticated web companion for the AI assistant."""
import hashlib
import hmac
import json
import mimetypes
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import provider_api


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
DATA_DIR = Path(os.getenv("AI_DATA_DIR", str(ROOT / "data"))).resolve()
SESSION_COOKIE = "ai_session"
SESSION_LIFETIME = 14 * 24 * 60 * 60
MAX_BODY_BYTES = 64 * 1024
MAX_PROMPT_LENGTH = 8000
MAX_CONTEXT_MESSAGES = 20
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.js": "app.js",
    "/styles.css": "styles.css",
    "/manifest.webmanifest": "manifest.webmanifest",
    "/sw.js": "sw.js",
    "/icon.svg": "icon.svg",
}


class WebAppError(Exception):
    """An expected error safe to show to the user."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _database_path():
    data_dir = Path(DATA_DIR)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "web_assistant.sqlite3"


@contextmanager
def _connect():
    connection = sqlite3.connect(_database_path(), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _initialize_database():
    with _connect() as connection:
        connection.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS web_conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS web_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL
                    REFERENCES web_conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS web_messages_conversation
                ON web_messages(conversation_id, id);
            """
        )


def _session_secret():
    return (os.getenv("WEB_SESSION_SECRET") or
            os.getenv("WEB_APP_PASSWORD", "")).encode("utf-8")


def _make_session_cookie():
    expiry = int(time.time()) + SESSION_LIFETIME
    value = str(expiry)
    signature = hmac.new(
        _session_secret(), value.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{value}.{signature}"


def _valid_session(cookie):
    if not cookie or len(cookie) > 256:
        return False
    try:
        expiry_text, signature = cookie.split(".", 1)
        expiry = int(expiry_text)
    except (ValueError, TypeError):
        return False
    if expiry <= int(time.time()) or expiry > int(time.time()) + SESSION_LIFETIME:
        return False
    expected = hmac.new(
        _session_secret(), expiry_text.encode("ascii"),
        hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def _provider_config():
    provider = os.getenv("WEB_PROVIDER", "gemini").strip().lower()
    if provider not in provider_api.PROVIDER_LABELS:
        raise WebAppError("WEB_PROVIDER is not a supported provider.")
    model = os.getenv("WEB_MODEL", "").strip()
    if not model:
        raise WebAppError("Set WEB_MODEL to a model supported by your provider.")
    config = {}
    base_url = os.getenv("WEB_BASE_URL", "").strip()
    if base_url:
        config["base_url"] = base_url
    key_name = provider_api.ENV_KEYS.get(provider)
    api_key = os.getenv(key_name, "") if key_name else ""
    if provider == "gemini":
        api_key = api_key or os.getenv("GOOGLE_API_KEY", "")
    return provider, model, config, api_key


def _assistant_reply(history, prompt):
    provider, model, config, api_key = _provider_config()
    transcript = "\n".join(
        f"{'User' if item['role'] == 'user' else 'Assistant'}: {item['content']}"
        for item in history[-MAX_CONTEXT_MESSAGES:])
    current_turn = (f"Conversation so far:\n{transcript}\n\n"
                    f"User: {prompt}" if transcript else prompt)
    system = (
        "You are a helpful assistant in a private, single-user web app. "
        "Answer the user's request conversationally. This web version cannot "
        "access the user's computer, files, screen, or run commands. "
        "Return exactly one JSON object and no Markdown, in this format: "
        '{"action":"reply","text":"your complete answer"}')
    result = provider_api.generate_json(
        provider, config, model, [current_turn], system, api_key)
    try:
        response = json.loads(result.get("text", ""))
    except (json.JSONDecodeError, TypeError) as exc:
        raise WebAppError("The AI provider returned an invalid response.") from exc
    if not isinstance(response, dict) or response.get("action") != "reply":
        raise WebAppError("The AI provider returned an unsupported response.")
    answer = response.get("text")
    if not isinstance(answer, str) or not answer.strip():
        raise WebAppError("The AI provider returned an empty response.")
    return answer.strip()


def _conversation_exists(connection, conversation_id):
    return connection.execute(
        "SELECT 1 FROM web_conversations WHERE id = ?",
        (conversation_id,)).fetchone() is not None


class WebHandler(BaseHTTPRequestHandler):
    server_version = "AIWorkspace"
    sys_version = ""
    login_attempts = {}

    def log_message(self, _format, *_args):
        return

    def _json(self, status, value, headers=()):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; worker-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'")

    def _same_origin_request(self):
        origin = self.headers.get("Origin", "")
        try:
            parsed = urlsplit(origin)
            return (parsed.scheme in ("http", "https")
                    and parsed.netloc.lower() == self.headers.get(
                        "Host", "").lower())
        except ValueError:
            return False

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise WebAppError("Invalid request size.") from exc
        if length <= 0 or length > MAX_BODY_BYTES:
            raise WebAppError("Request body is empty or too large.")
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebAppError("Request body must be valid JSON.") from exc
        if not isinstance(value, dict):
            raise WebAppError("Request body must be a JSON object.")
        return value

    def _authenticated(self):
        cookie = next(
            (part.strip().split("=", 1)[1]
             for part in self.headers.get("Cookie", "").split(";")
             if part.strip().startswith(SESSION_COOKIE + "=")),
            "")
        if not _valid_session(cookie):
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Please sign in."})
            return False
        return True

    def _set_cookie(self, value, max_age):
        secure = "; Secure" if os.getenv("WEB_SECURE_COOKIE", "").lower() in (
            "1", "true", "yes") else ""
        return (
            f"{SESSION_COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict"
            f"; Max-Age={max_age}{secure}")

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        filename = STATIC_FILES.get(path)
        if filename:
            file_path = WEB_ROOT / filename
            try:
                body = file_path.read_bytes()
            except OSError:
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR,
                           {"error": "Web app files are unavailable."})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type", mimetypes.guess_type(filename)[0] or
                "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Cache-Control",
                "no-cache" if filename in ("index.html", "sw.js")
                else "public, max-age=3600")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/me":
            if not self._authenticated():
                return
            try:
                provider, model, _, _ = _provider_config()
                self._json(HTTPStatus.OK, {
                    "authenticated": True,
                    "provider": provider_api.PROVIDER_LABELS[provider],
                    "model": model,
                })
            except WebAppError as exc:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        if path == "/api/conversations":
            if not self._authenticated():
                return
            with _connect() as connection:
                rows = connection.execute(
                    "SELECT id, title, updated_at FROM web_conversations "
                    "ORDER BY updated_at DESC").fetchall()
            self._json(HTTPStatus.OK, {"conversations": [dict(row) for row in rows]})
            return
        if path.startswith("/api/conversations/") and path.endswith("/messages"):
            if not self._authenticated():
                return
            conversation_id = path[len("/api/conversations/"):-len("/messages")]
            try:
                conversation_id = str(uuid.UUID(conversation_id))
            except ValueError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Conversation not found."})
                return
            with _connect() as connection:
                if not _conversation_exists(connection, conversation_id):
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Conversation not found."})
                    return
                rows = connection.execute(
                    "SELECT id, role, content, created_at FROM web_messages "
                    "WHERE conversation_id = ? ORDER BY id",
                    (conversation_id,)).fetchall()
            self._json(HTTPStatus.OK, {"messages": [dict(row) for row in rows]})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    def do_POST(self):
        if not self._same_origin_request():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Invalid request origin."})
            return
        path = unquote(urlsplit(self.path).path)
        if path == "/api/login":
            try:
                body = self._read_json()
            except WebAppError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            password = os.getenv("WEB_APP_PASSWORD", "")
            if not password:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE,
                           {"error": "WEB_APP_PASSWORD is not configured."})
                return
            address = self.client_address[0]
            now = time.time()
            attempts, started = self.login_attempts.get(address, (0, now))
            if now - started >= 900:
                attempts, started = 0, now
            if attempts >= 10:
                self._json(HTTPStatus.TOO_MANY_REQUESTS,
                           {"error": "Too many sign-in attempts. Try again later."})
                return
            if not isinstance(body.get("password"), str) or not hmac.compare_digest(
                    body["password"], password):
                self.login_attempts[address] = (attempts + 1, started)
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Incorrect password."})
                return
            self.login_attempts.pop(address, None)
            self._json(
                HTTPStatus.OK, {"authenticated": True},
                (("Set-Cookie", self._set_cookie(
                    _make_session_cookie(), SESSION_LIFETIME)),))
            return
        if path == "/api/logout":
            self._json(
                HTTPStatus.OK, {"authenticated": False},
                (("Set-Cookie", self._set_cookie("", 0)),))
            return
        if not self._authenticated():
            return
        try:
            body = self._read_json()
        except WebAppError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        if path == "/api/conversations":
            conversation_id = str(uuid.uuid4())
            now = _utc_now()
            with _connect() as connection:
                connection.execute(
                    "INSERT INTO web_conversations (id, title, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (conversation_id, "New conversation", now, now))
            self._json(HTTPStatus.CREATED, {"id": conversation_id})
            return
        if path.startswith("/api/conversations/") and path.endswith("/messages"):
            conversation_id = path[len("/api/conversations/"):-len("/messages")]
            try:
                conversation_id = str(uuid.UUID(conversation_id))
            except ValueError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Conversation not found."})
                return
            prompt = body.get("content")
            if not isinstance(prompt, str) or not prompt.strip():
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Message cannot be empty."})
                return
            prompt = prompt.strip()
            if len(prompt) > MAX_PROMPT_LENGTH:
                self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": f"Message must be {MAX_PROMPT_LENGTH} characters or less."})
                return
            with _connect() as connection:
                if not _conversation_exists(connection, conversation_id):
                    self._json(HTTPStatus.NOT_FOUND, {"error": "Conversation not found."})
                    return
                history = [dict(row) for row in connection.execute(
                    "SELECT role, content FROM web_messages "
                    "WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
                    (conversation_id, MAX_CONTEXT_MESSAGES)).fetchall()[::-1]]
                now = _utc_now()
                connection.execute(
                    "INSERT INTO web_messages "
                    "(conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                    (conversation_id, "user", prompt, now))
                connection.execute(
                    "UPDATE web_conversations SET updated_at = ?, "
                    "title = CASE WHEN title = 'New conversation' THEN ? ELSE title END "
                    "WHERE id = ?",
                    (now, prompt[:64], conversation_id))
            try:
                answer = _assistant_reply(history, prompt)
            except (WebAppError, provider_api.ProviderError) as exc:
                self._json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return
            except Exception:
                self._json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {"error": "The assistant could not complete this request."})
                return
            now = _utc_now()
            with _connect() as connection:
                connection.execute(
                    "INSERT INTO web_messages "
                    "(conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                    (conversation_id, "assistant", answer, now))
                connection.execute(
                    "UPDATE web_conversations SET updated_at = ? WHERE id = ?",
                    (now, conversation_id))
            self._json(HTTPStatus.CREATED, {"role": "assistant", "content": answer})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})


def main():
    if not os.getenv("WEB_APP_PASSWORD"):
        raise SystemExit("Set WEB_APP_PASSWORD before starting the web app.")
    try:
        _provider_config()
        _initialize_database()
    except WebAppError as exc:
        raise SystemExit(str(exc)) from exc
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), WebHandler)
    print(f"AI Workspace web app listening on {host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
