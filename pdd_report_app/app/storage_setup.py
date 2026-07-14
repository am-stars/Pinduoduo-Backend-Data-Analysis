from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import CONFIG
from .slot_storage import ensure_slot_structure, slot_paths


PRIVATE_DIR = CONFIG.data_dir.parent
SETUP_MARKER = PRIVATE_DIR / "setup.json"
MIGRATION_LOG = PRIVATE_DIR / "migration.json"
LOCATION_PATHS = {
    "business": CONFIG.root_dir,
    "screenshots": CONFIG.root_dir,
    "archive": CONFIG.archive_dir,
    "reports": CONFIG.reports_dir,
    "database": CONFIG.database_path,
    "logs": CONFIG.logs_dir,
}


def _migrate_documents_business_root_if_needed() -> None:
    if not getattr(sys, "frozen", False) or os.environ.get("PDD_REPORT_ROOT"):
        return
    documents = Path(
        os.environ.get("PDD_REPORT_DOCUMENTS_DIR", Path.home() / "Documents")
    )
    source = (documents / "拼多多分析数据").resolve()
    target = CONFIG.root_dir.resolve()
    if source == target or not source.is_dir() or target.exists():
        return

    staging = target.with_name(f".{target.name}.migrating")
    if staging.exists():
        raise OSError(f"业务数据迁移临时目录已存在：{staging}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target_created = False
    try:
        shutil.copytree(source, staging, copy_function=shutil.copy2)
        staging.rename(target)
        target_created = True
        if CONFIG.database_path.exists():
            _rewrite_database(CONFIG.database_path, source)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if target_created and target.exists():
            shutil.rmtree(target, ignore_errors=True)
        raise


def initialize_storage() -> None:
    _migrate_documents_business_root_if_needed()
    for path in (PRIVATE_DIR, CONFIG.data_dir, CONFIG.logs_dir, CONFIG.root_dir, CONFIG.archive_dir, CONFIG.reports_dir):
        path.mkdir(parents=True, exist_ok=True)
    for name in ("10.30", "16.00", "23.45"):
        ensure_slot_structure(slot_paths(name))


def setup_required() -> bool:
    return os.environ.get("PDD_REPORT_DESKTOP") == "1" and not SETUP_MARKER.exists()


def complete_setup(mode: str, source: str | None = None) -> None:
    initialize_storage()
    SETUP_MARKER.write_text(json.dumps({"completed_at": datetime.now().isoformat(), "mode": mode, "source": source}, ensure_ascii=False, indent=2), encoding="utf-8")


def _dir_stats(path: Path) -> tuple[int, int]:
    files = 0
    size = 0
    if path.exists():
        for item in path.rglob("*"):
            if item.is_file():
                files += 1
                try: size += item.stat().st_size
                except OSError: pass
    return files, size


def inspect_legacy(path: str | None) -> dict[str, Any]:
    candidate = Path(path or r"D:\拼多多数据").expanduser().resolve()
    database = candidate / "pdd_report_app" / "data" / "app.db"
    files = 0
    size = 0
    if candidate.exists():
        for name in ("10.30", "16.00", "23.45", "archive", "reports", "往前数据"):
            count, total = _dir_stats(candidate / name)
            files += count
            size += total
        count, total = _dir_stats(candidate / "pdd_report_app" / "data")
        files += count
        size += total
        for item in candidate.iterdir():
            if item.is_file() and item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".html"}:
                files += 1
                try: size += item.stat().st_size
                except OSError: pass
    return {"path": str(candidate), "exists": candidate.is_dir(), "valid": database.is_file(), "database": str(database), "files": files, "bytes": size}


class MigrationState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.value: dict[str, Any] = {"status": "idle", "copied_files": 0, "copied_bytes": 0, "current": None, "errors": []}

    def get(self) -> dict[str, Any]:
        with self.lock: return dict(self.value)

    def update(self, **values: Any) -> None:
        with self.lock: self.value.update(values)


MIGRATION = MigrationState()


def _copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        try:
            if source.stat().st_size == target.stat().st_size:
                return
        except OSError: pass
        target = target.with_name(f"{target.stem}.legacy-{datetime.now():%Y%m%d%H%M%S}{target.suffix}")
    shutil.copy2(source, target)
    state = MIGRATION.get()
    MIGRATION.update(copied_files=state["copied_files"] + 1, copied_bytes=state["copied_bytes"] + source.stat().st_size, current=str(source))


def _rewrite_database(database: Path, old_root: Path) -> None:
    replacements = [(str(old_root), str(CONFIG.root_dir)), (str(old_root / "pdd_report_app" / "data"), str(CONFIG.data_dir))]
    with sqlite3.connect(database) as conn:
        for table, column in (("slots", "folder_path"), ("snapshots", "folder_path"), ("artifacts", "path"), ("runs", "log_path")):
            try:
                rows = conn.execute(f"SELECT rowid, {column} FROM {table} WHERE {column} IS NOT NULL").fetchall()
            except sqlite3.OperationalError:
                continue
            for rowid, value in rows:
                updated = str(value)
                for old, new in replacements:
                    if updated.lower().startswith(old.lower()):
                        updated = new + updated[len(old):]
                        break
                if updated != value:
                    conn.execute(f"UPDATE {table} SET {column}=? WHERE rowid=?", (updated, rowid))


def migrate_legacy(source_path: str) -> None:
    if MIGRATION.get()["status"] == "running":
        raise RuntimeError("迁移正在进行")
    source = Path(source_path).resolve()
    info = inspect_legacy(str(source))
    if not info["valid"]:
        raise RuntimeError("未找到有效的旧项目数据库")
    MIGRATION.update(status="running", source=str(source), total_files=info["files"], total_bytes=info["bytes"], copied_files=0, copied_bytes=0, current=None, errors=[])
    try:
        initialize_storage()
        old_db = Path(info["database"])
        if CONFIG.database_path.exists():
            shutil.copy2(CONFIG.database_path, CONFIG.database_path.with_suffix(f".pre-migration-{datetime.now():%Y%m%d%H%M%S}.bak"))
        shutil.copy2(old_db, CONFIG.database_path)
        for name in ("10.30", "16.00", "23.45", "archive", "reports", "往前数据"):
            src = source / name
            if src.exists():
                for item in src.rglob("*"):
                    if item.is_file(): _copy_file(item, CONFIG.root_dir / name / item.relative_to(src))
        loose = CONFIG.root_dir / "导入文件"
        for item in source.iterdir():
            if item.is_file() and item.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".html"}:
                _copy_file(item, loose / item.name)
        _rewrite_database(CONFIG.database_path, source)
        complete_setup("migrated", str(source))
        report = {**MIGRATION.get(), "status": "complete", "completed_at": datetime.now().isoformat(), "destination": str(CONFIG.root_dir)}
        MIGRATION_LOG.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        MIGRATION.update(**report)
    except Exception as exc:
        MIGRATION.update(status="failed", errors=[str(exc)])


def start_migration(source_path: str) -> None:
    thread = threading.Thread(target=migrate_legacy, args=(source_path,), name="legacy-migration", daemon=True)
    thread.start()


def storage_status() -> dict[str, Any]:
    result = {}
    for key, path in LOCATION_PATHS.items():
        target = path.parent if key == "database" else path
        files, size = _dir_stats(target) if target.is_dir() else (int(path.exists()), path.stat().st_size if path.exists() else 0)
        result[key] = {"path": str(path), "exists": path.exists(), "readable": os.access(target, os.R_OK), "writable": os.access(target, os.W_OK), "files": files, "bytes": size}
    return result


def open_location(key: str) -> None:
    if key not in LOCATION_PATHS:
        raise KeyError(key)
    path = LOCATION_PATHS[key]
    target = path.parent if key == "database" else path
    target.mkdir(parents=True, exist_ok=True)
    os.startfile(str(target))
