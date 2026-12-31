"""Local settings, conversations, encrypted credentials, and usage history."""
import ctypes
import json
import os
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _application_root():
    if getattr(sys, "frozen", False):
        local_app_data = Path(
            os.environ.get(
                "LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local_app_data / "AIWorkspace"
    return Path(__file__).resolve().parent


ROOT = _application_root()
DATA_DIR = ROOT / "data"

PROVIDER_DEFAULTS = {
    "gemini": {
        "enabled": True,
        "model": os.getenv("GEMINI_MODELS", "gemini-3.5-flash-lite").split(",")[0].strip(),
        "base_url": "",
        "models": [],
    },
    "openai": {
        "enabled": False,
        "model": "gpt-4o-mini",
        "base_url": "https://api.openai.com/v1",
        "models": [],
    },
    "anthropic": {
        "enabled": False,
        "model": "claude-3-5-haiku-latest",
        "base_url": "https://api.anthropic.com",
        "models": [],
    },
    "openai_compatible": {
        "enabled": False,
        "model": "",
        "base_url": "",
        "models": [],
    },
    "ollama": {
        "enabled": False,
        "model": "",
        "base_url": "http://localhost:11434/v1",
        "models": [],
    },
}

DEFAULT_SETTINGS = {
    "active_provider": "gemini",
    "providers": PROVIDER_DEFAULTS,
    "memory": {
        "summary_mode": "both",
        "summary_threshold": 0.7,
        "context_budget_tokens": 100000,
        "cross_chat_summaries": True,
    },
    "usage": {
        "tracking_enabled": True,
        "limit_behavior": "warn",
        "budgets": {},
    },
}


class DataStoreError(Exception):
    """A local data or credential operation failed."""


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _copy_defaults():
    return json.loads(json.dumps(DEFAULT_SETTINGS))


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _blob_from_bytes(data):
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return _DataBlob(len(data), buffer), buffer


def _dpapi_transform(data, protect):
    if os.name != "nt":
        raise DataStoreError("Credential encryption is supported on Windows only.")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    input_blob, input_buffer = _blob_from_bytes(data)
    output_blob = _DataBlob()
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        transform = crypt32.CryptProtectData
        transform.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_wchar_p,
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_ulong, ctypes.POINTER(_DataBlob),
        ]
        succeeded = transform(
            ctypes.byref(input_blob), "AI desktop assistant credentials",
            None, None, None, flags, ctypes.byref(output_blob))
    else:
        description = ctypes.c_wchar_p()
        transform = crypt32.CryptUnprotectData
        transform.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_ulong, ctypes.POINTER(_DataBlob),
        ]
        succeeded = transform(
            ctypes.byref(input_blob), ctypes.byref(description),
            None, None, None, flags, ctypes.byref(output_blob))

    if not succeeded:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)
        if not protect and description:
            kernel32.LocalFree(description)
        del input_buffer


class DataStore:
    def __init__(self, data_dir=DATA_DIR):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "settings.json"
        self.credentials_path = self.data_dir / "credentials.dpapi"
        self.database_path = self.data_dir / "assistant.sqlite3"
        self._initialize_database()
        if not self.settings_path.exists():
            self.save_settings(_copy_defaults())
        else:
            self.save_settings(self.get_settings())

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize_database(self):
        try:
            with self._connect() as connection:
                connection.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS conversations (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL DEFAULT '',
                        summary_through_id INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL REFERENCES conversations(id)
                            ON DELETE CASCADE,
                        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS context_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL REFERENCES conversations(id)
                            ON DELETE CASCADE,
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS usage (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        input_tokens INTEGER,
                        output_tokens INTEGER,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS context_events_conversation
                        ON context_events(conversation_id, id);
                    CREATE INDEX IF NOT EXISTS messages_conversation
                        ON messages(conversation_id, id);
                    CREATE INDEX IF NOT EXISTS usage_created_at
                        ON usage(created_at, provider, model);
                    """
                )
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not initialize local data: {exc}") from exc

    def get_settings(self):
        try:
            settings = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DataStoreError(f"Could not read settings: {exc}") from exc
        defaults = _copy_defaults()
        defaults.update({key: value for key, value in settings.items()
                         if key not in ("providers", "memory", "usage")})
        for section in ("memory", "usage"):
            defaults[section].update(settings.get(section, {}))
        for provider, config in settings.get("providers", {}).items():
            if provider in defaults["providers"]:
                defaults["providers"][provider].update(config)
        return defaults

    def save_settings(self, settings):
        path = self.settings_path
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(
                json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
            os.replace(temporary, path)
        except OSError as exc:
            raise DataStoreError(f"Could not save settings: {exc}") from exc

    def _read_credentials(self):
        if not self.credentials_path.exists():
            return {}
        try:
            contents = _dpapi_transform(self.credentials_path.read_bytes(), False)
            result = json.loads(contents.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DataStoreError(f"Could not decrypt saved credentials: {exc}") from exc
        if not isinstance(result, dict):
            raise DataStoreError("Saved credentials have an invalid format.")
        return result

    def get_credential(self, provider):
        value = self._read_credentials().get(provider, "")
        if not isinstance(value, str):
            raise DataStoreError(f"Saved credential for {provider} is invalid.")
        return value

    def set_credential(self, provider, value):
        credentials = self._read_credentials()
        if value:
            credentials[provider] = value
        else:
            credentials.pop(provider, None)
        try:
            encrypted = _dpapi_transform(
                json.dumps(credentials, ensure_ascii=False).encode("utf-8"), True)
        except OSError as exc:
            raise DataStoreError(f"Could not encrypt provider credentials: {exc}") from exc
        temporary = self.credentials_path.with_suffix(".dpapi.tmp")
        try:
            temporary.write_bytes(encrypted)
            os.replace(temporary, self.credentials_path)
        except OSError as exc:
            raise DataStoreError(f"Could not save encrypted credentials: {exc}") from exc

    def new_conversation(self, title="New conversation"):
        conversation_id = uuid.uuid4().hex
        timestamp = _utc_now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO conversations (id, title, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (conversation_id, title, timestamp, timestamp))
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not create conversation: {exc}") from exc
        return conversation_id

    def list_conversations(self):
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """
                    SELECT c.id, c.title, c.created_at, c.updated_at,
                           COUNT(m.id) AS message_count
                    FROM conversations c
                    LEFT JOIN messages m ON m.conversation_id = c.id
                    GROUP BY c.id
                    ORDER BY c.updated_at DESC
                    """).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not load conversation history: {exc}") from exc
        return [dict(row) for row in rows]

    def add_message(self, conversation_id, role, content):
        if role not in ("user", "assistant"):
            raise ValueError(f"Unsupported message role: {role}")
        timestamp = _utc_now()
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO messages (conversation_id, role, content, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (conversation_id, role, content, timestamp))
                if role == "user":
                    title = " ".join(content.split())[:72] or "New conversation"
                    connection.execute(
                        "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                        (title, timestamp, conversation_id))
                else:
                    connection.execute(
                        "UPDATE conversations SET updated_at = ? WHERE id = ?",
                        (timestamp, conversation_id))
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not save conversation message: {exc}") from exc

    def get_messages(self, conversation_id):
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT role, content, created_at FROM messages "
                    "WHERE conversation_id = ? ORDER BY id",
                    (conversation_id,)).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not read conversation: {exc}") from exc
        return [dict(row) for row in rows]

    def delete_conversation(self, conversation_id):
        try:
            with self._connect() as connection:
                connection.execute(
                    "DELETE FROM conversations WHERE id = ?", (conversation_id,))
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not delete conversation: {exc}") from exc

    def add_context_event(self, conversation_id, content):
        timestamp = _utc_now()
        try:
            with self._connect() as connection:
                cursor = connection.execute(
                    "INSERT INTO context_events (conversation_id, content, created_at) "
                    "VALUES (?, ?, ?)", (conversation_id, content, timestamp))
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (timestamp, conversation_id))
                return cursor.lastrowid
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not save conversation memory: {exc}") from exc

    def get_context(self, conversation_id):
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT summary, summary_through_id FROM conversations WHERE id = ?",
                    (conversation_id,)).fetchone()
                if row is None:
                    raise DataStoreError("Conversation no longer exists.")
                events = connection.execute(
                    "SELECT id, content FROM context_events "
                    "WHERE conversation_id = ? AND id > ? ORDER BY id",
                    (conversation_id, row["summary_through_id"])).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not load conversation memory: {exc}") from exc
        lines = []
        if row["summary"]:
            lines.append("Conversation memory summary: " + row["summary"])
        lines.extend(event["content"] for event in events)
        return lines

    def get_other_conversation_summaries(self, conversation_id):
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    "SELECT summary FROM conversations "
                    "WHERE id != ? AND TRIM(summary) != '' "
                    "ORDER BY updated_at DESC, created_at DESC, rowid DESC",
                    (conversation_id,)).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(
                f"Could not load previous conversation summaries: {exc}") from exc
        return [row["summary"] for row in rows]

    def get_summary_source(self, conversation_id):
        try:
            with self._connect() as connection:
                conversation = connection.execute(
                    "SELECT summary, summary_through_id FROM conversations WHERE id = ?",
                    (conversation_id,)).fetchone()
                if conversation is None:
                    raise DataStoreError("Conversation no longer exists.")
                events = connection.execute(
                    "SELECT id, content FROM context_events "
                    "WHERE conversation_id = ? AND id > ? ORDER BY id",
                    (conversation_id, conversation["summary_through_id"])).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not prepare conversation summary: {exc}") from exc
        text = []
        if conversation["summary"]:
            text.append("Previous summary:\n" + conversation["summary"])
        text.extend(event["content"] for event in events)
        through_id = events[-1]["id"] if events else conversation["summary_through_id"]
        return "\n".join(text), through_id, len(events)

    def save_summary(self, conversation_id, summary, through_id):
        try:
            with self._connect() as connection:
                connection.execute(
                    "UPDATE conversations SET summary = ?, summary_through_id = ?, "
                    "updated_at = ? WHERE id = ?",
                    (summary, through_id, _utc_now(), conversation_id))
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not save conversation summary: {exc}") from exc

    def record_usage(self, provider, model, input_tokens=None, output_tokens=None):
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO usage (provider, model, input_tokens, output_tokens, "
                    "created_at) VALUES (?, ?, ?, ?, ?)",
                    (provider, model, input_tokens, output_tokens, _utc_now()))
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not save local usage data: {exc}") from exc

    def get_usage_report(self):
        now = datetime.now(timezone.utc)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(
            timespec="seconds")
        week_start = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """
                    SELECT provider, model,
                        SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS daily_calls,
                        SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS weekly_calls,
                        SUM(CASE WHEN created_at >= ? THEN COALESCE(input_tokens, 0)
                                 ELSE 0 END) AS daily_input,
                        SUM(CASE WHEN created_at >= ? THEN COALESCE(output_tokens, 0)
                                 ELSE 0 END) AS daily_output,
                        SUM(CASE WHEN created_at >= ? THEN COALESCE(input_tokens, 0)
                                 ELSE 0 END) AS weekly_input,
                        SUM(CASE WHEN created_at >= ? THEN COALESCE(output_tokens, 0)
                                 ELSE 0 END) AS weekly_output,
                        SUM(CASE WHEN created_at >= ? AND input_tokens IS NOT NULL
                                 AND output_tokens IS NOT NULL THEN 1 ELSE 0 END)
                            AS daily_reported,
                        SUM(CASE WHEN created_at >= ? AND input_tokens IS NOT NULL
                                 AND output_tokens IS NOT NULL THEN 1 ELSE 0 END)
                            AS weekly_reported
                    FROM usage
                    GROUP BY provider, model
                    ORDER BY provider, model
                    """,
                    (day_start, week_start, day_start, day_start, week_start,
                     week_start, day_start, week_start)).fetchall()
        except sqlite3.Error as exc:
            raise DataStoreError(f"Could not read local usage data: {exc}") from exc
        return [dict(row) for row in rows]

    def get_usage_counts(self, provider, model):
        for row in self.get_usage_report():
            if row["provider"] == provider and row["model"] == model:
                return row["daily_calls"], row["weekly_calls"]
        return 0, 0

