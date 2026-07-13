from __future__ import annotations

import sqlite3
from pathlib import Path

from app.config import AppConfig
from app import storage_setup as setup


def configure_storage(monkeypatch, tmp_path: Path) -> AppConfig:
    private = tmp_path / "private"
    config = AppConfig(
        root_dir=tmp_path / "documents" / "拼多多分析数据",
        app_dir=setup.CONFIG.app_dir,
        data_dir=private / "data",
        database_path=private / "data" / "app.db",
        archive_dir=tmp_path / "documents" / "拼多多分析数据" / "archive",
        reports_dir=tmp_path / "documents" / "拼多多分析数据" / "reports",
        logs_dir=private / "logs",
    )
    monkeypatch.setattr(setup, "CONFIG", config)
    monkeypatch.setattr(setup, "PRIVATE_DIR", private)
    monkeypatch.setattr(setup, "SETUP_MARKER", private / "setup.json")
    monkeypatch.setattr(setup, "MIGRATION_LOG", private / "migration.json")
    monkeypatch.setattr(setup, "LOCATION_PATHS", {
        "business": config.root_dir, "screenshots": config.root_dir,
        "archive": config.archive_dir, "reports": config.reports_dir,
        "database": config.database_path, "logs": config.logs_dir,
    })
    return config


def test_storage_initialization_and_status(monkeypatch, tmp_path: Path) -> None:
    config = configure_storage(monkeypatch, tmp_path)
    setup.initialize_storage()
    for name in ("10.30", "16.00", "23.45"):
        assert (config.root_dir / name).is_dir()
    status = setup.storage_status()
    assert status["business"]["exists"] is True
    assert status["database"]["path"].endswith("app.db")


def test_legacy_migration_copies_and_rewrites_paths(monkeypatch, tmp_path: Path) -> None:
    config = configure_storage(monkeypatch, tmp_path)
    source = tmp_path / "legacy"
    old_data = source / "pdd_report_app" / "data"
    old_data.mkdir(parents=True)
    (source / "10.30").mkdir()
    old_image = source / "10.30" / "商品概况.jpeg"
    old_image.write_bytes(b"image")
    with sqlite3.connect(old_data / "app.db") as conn:
        conn.executescript("""
        CREATE TABLE slots (id INTEGER PRIMARY KEY, folder_path TEXT);
        CREATE TABLE snapshots (id INTEGER PRIMARY KEY, folder_path TEXT);
        CREATE TABLE artifacts (id INTEGER PRIMARY KEY, path TEXT);
        CREATE TABLE runs (id INTEGER PRIMARY KEY, log_path TEXT);
        """)
        conn.execute("INSERT INTO slots VALUES (1, ?)", (str(source / "10.30"),))
    setup.MIGRATION.update(status="idle", copied_files=0, copied_bytes=0, errors=[])
    setup.migrate_legacy(str(source))
    assert old_image.exists()
    assert (config.root_dir / "10.30" / old_image.name).exists()
    with sqlite3.connect(config.database_path) as conn:
        folder = conn.execute("SELECT folder_path FROM slots").fetchone()[0]
    assert folder == str(config.root_dir / "10.30")
    assert setup.SETUP_MARKER.exists()
    assert setup.MIGRATION.get()["status"] == "complete"
