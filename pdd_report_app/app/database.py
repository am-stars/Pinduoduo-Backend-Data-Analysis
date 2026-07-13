from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .config import CONFIG
from .constants import DEFAULT_FEISHU_MESSAGE_TEMPLATE


SCHEMA = f"""
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS slots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  folder_path TEXT NOT NULL,
  run_time TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  feishu_message_template TEXT NOT NULL DEFAULT '{DEFAULT_FEISHU_MESSAGE_TEMPLATE}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_profiles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  provider TEXT NOT NULL DEFAULT 'openai_compatible',
  base_url TEXT NOT NULL,
  model TEXT NOT NULL,
  api_key_env TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0,
  timeout_seconds INTEGER NOT NULL DEFAULT 120,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feishu_targets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  app_id_env TEXT NOT NULL,
  app_secret_env TEXT NOT NULL,
  chat_id TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slot_id INTEGER NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  current_group_key TEXT,
  baseline_group_key TEXT,
  message TEXT,
  log_path TEXT,
  FOREIGN KEY(slot_id) REFERENCES slots(id)
);

CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL,
  role TEXT NOT NULL,
  folder_path TEXT NOT NULL,
  group_key TEXT NOT NULL,
  captured_at TEXT,
  file_manifest_json TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES runs(id)
);

CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(run_id) REFERENCES runs(id)
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""

SCHEMA_VERSION = 3


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def dict_factory(cursor: sqlite3.Cursor, row: sqlite3.Row) -> dict[str, Any]:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


def ensure_dirs() -> None:
    for path in (CONFIG.data_dir, CONFIG.archive_dir, CONFIG.reports_dir, CONFIG.logs_dir):
        path.mkdir(parents=True, exist_ok=True)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(CONFIG.database_path)
    conn.row_factory = dict_factory
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        migrate_schema(conn)
        seed_defaults(conn)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_column(conn: sqlite3.Connection, table: str, definition: str) -> None:
    name = definition.split()[0]
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")


def migrate_schema(conn: sqlite3.Connection) -> None:
    """Upgrade existing local databases without discarding legacy configuration."""
    current = int(conn.execute("PRAGMA user_version").fetchone()["user_version"])
    if current >= SCHEMA_VERSION:
        return

    conn.executescript(
        """
        BEGIN IMMEDIATE;
        CREATE TABLE IF NOT EXISTS slot_schedules (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          slot_id INTEGER NOT NULL,
          run_time TEXT NOT NULL,
          created_at TEXT NOT NULL,
          UNIQUE(slot_id, run_time),
          FOREIGN KEY(slot_id) REFERENCES slots(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS feishu_bots (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL UNIQUE,
          app_id_env TEXT NOT NULL,
          app_secret_env TEXT NOT NULL,
          enabled INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS feishu_chats (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          bot_id INTEGER NOT NULL,
          name TEXT NOT NULL,
          chat_id TEXT NOT NULL,
          enabled INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(bot_id, name),
          UNIQUE(bot_id, chat_id),
          FOREIGN KEY(bot_id) REFERENCES feishu_bots(id) ON DELETE RESTRICT
        );

        CREATE TABLE IF NOT EXISTS slot_feishu_chats (
          slot_id INTEGER NOT NULL,
          chat_id INTEGER NOT NULL,
          PRIMARY KEY(slot_id, chat_id),
          FOREIGN KEY(slot_id) REFERENCES slots(id) ON DELETE CASCADE,
          FOREIGN KEY(chat_id) REFERENCES feishu_chats(id) ON DELETE RESTRICT
        );
        """
    )

    _ensure_column(conn, "slots", "model_profile_id INTEGER REFERENCES model_profiles(id)")
    _ensure_column(
        conn,
        "slots",
        f"feishu_message_template TEXT NOT NULL DEFAULT '{DEFAULT_FEISHU_MESSAGE_TEMPLATE}'",
    )
    _ensure_column(conn, "model_profiles", "is_default INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "runs", "trigger_source TEXT NOT NULL DEFAULT 'manual'")
    _ensure_column(conn, "runs", "scheduled_for TEXT")
    _ensure_column(conn, "runs", "duration_seconds REAL")

    timestamp = now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO slot_schedules (slot_id, run_time, created_at)
        SELECT id, run_time, ? FROM slots WHERE run_time IS NOT NULL AND run_time <> ''
        """,
        (timestamp,),
    )
    active_model = conn.execute(
        "SELECT id FROM model_profiles WHERE enabled=1 ORDER BY id LIMIT 1"
    ).fetchone()
    if active_model:
        conn.execute("UPDATE model_profiles SET is_default=(id=?)", (active_model["id"],))

    legacy_targets = conn.execute("SELECT * FROM feishu_targets ORDER BY id").fetchall()
    for target in legacy_targets:
        conn.execute(
            """
            INSERT OR IGNORE INTO feishu_bots
              (name, app_id_env, app_secret_env, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                target["name"], target["app_id_env"], target["app_secret_env"],
                target["enabled"], timestamp, timestamp,
            ),
        )
        bot = conn.execute("SELECT id FROM feishu_bots WHERE name=?", (target["name"],)).fetchone()
        conn.execute(
            """
            INSERT OR IGNORE INTO feishu_chats
              (bot_id, name, chat_id, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (bot["id"], target["name"], target["chat_id"], target["enabled"], timestamp, timestamp),
        )
        chat = conn.execute(
            "SELECT id FROM feishu_chats WHERE bot_id=? AND chat_id=?",
            (bot["id"], target["chat_id"]),
        ).fetchone()
        if target["enabled"]:
            conn.execute(
                """
                INSERT OR IGNORE INTO slot_feishu_chats (slot_id, chat_id)
                SELECT id, ? FROM slots
                """,
                (chat["id"],),
            )

    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.commit()


def seed_defaults(conn: sqlite3.Connection) -> None:
    timestamp = now_iso()
    for name, run_time in (("10.30", "10:30"), ("16.00", "16:00"), ("23.45", "23:45")):
        folder = CONFIG.root_dir / name
        if folder.exists():
            conn.execute(
                """
                INSERT OR IGNORE INTO slots (name, folder_path, run_time, enabled, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (name, str(folder), run_time, timestamp, timestamp),
            )
            slot = conn.execute("SELECT id FROM slots WHERE name=?", (name,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO slot_schedules (slot_id, run_time, created_at) VALUES (?, ?, ?)",
                (slot["id"], run_time, timestamp),
            )
    conn.execute(
        """
        INSERT OR IGNORE INTO model_profiles
          (name, provider, base_url, model, api_key_env, enabled, timeout_seconds, created_at, updated_at, is_default)
        VALUES
          ('默认多模态模型', 'openai', 'https://api.openai.com/v1', 'gpt-4.1', 'OPENAI_API_KEY', 0, 120, ?, ?, 0)
        """,
        (timestamp, timestamp),
    )


def fetch_all(query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with connect() as conn:
        return list(conn.execute(query, params).fetchall())


def fetch_one(query: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    with connect() as conn:
        return conn.execute(query, params).fetchone()


def insert_and_get_id(query: str, params: tuple[Any, ...]) -> int:
    with connect() as conn:
        cur = conn.execute(query, params)
        return int(cur.lastrowid)


def execute(query: str, params: tuple[Any, ...] = ()) -> None:
    with connect() as conn:
        conn.execute(query, params)


def to_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)
