from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .config import CONFIG


SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS slots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  folder_path TEXT NOT NULL,
  run_time TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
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
        seed_defaults(conn)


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
    conn.execute(
        """
        INSERT OR IGNORE INTO model_profiles
          (name, provider, base_url, model, api_key_env, enabled, timeout_seconds, created_at, updated_at)
        VALUES
          ('默认多模态模型', 'openai_compatible', 'https://api.openai.com/v1', 'gpt-4.1', 'OPENAI_API_KEY', 0, 120, ?, ?)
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

