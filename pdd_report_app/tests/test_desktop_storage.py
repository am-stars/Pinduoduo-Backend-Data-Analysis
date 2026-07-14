from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

from app import config as config_module
from app.config import AppConfig
from app import slot_storage
from app import storage_setup as setup


def configure_storage(
    monkeypatch,
    tmp_path: Path,
    root_dir: Path | None = None,
) -> AppConfig:
    private = tmp_path / "private"
    business_root = root_dir or tmp_path / "documents" / "拼多多分析数据"
    config = AppConfig(
        root_dir=business_root,
        app_dir=setup.CONFIG.app_dir,
        data_dir=private / "data",
        database_path=private / "data" / "app.db",
        archive_dir=business_root / "archive",
        reports_dir=business_root / "reports",
        logs_dir=private / "logs",
    )
    monkeypatch.setattr(setup, "CONFIG", config)
    monkeypatch.setattr(slot_storage, "CONFIG", config)
    monkeypatch.setattr(setup, "PRIVATE_DIR", private)
    monkeypatch.setattr(setup, "SETUP_MARKER", private / "setup.json")
    monkeypatch.setattr(setup, "MIGRATION_LOG", private / "migration.json")
    monkeypatch.setattr(setup, "LOCATION_PATHS", {
        "business": config.root_dir, "screenshots": config.root_dir,
        "archive": config.archive_dir, "reports": config.reports_dir,
        "database": config.database_path, "logs": config.logs_dir,
    })
    return config


def test_frozen_config_defaults_business_root_beside_executable(
    monkeypatch,
    tmp_path: Path,
) -> None:
    executable = tmp_path / "PDDReportApp" / "PDDReportApp.exe"
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(config_module.sys, "executable", str(executable))
    monkeypatch.delenv("PDD_REPORT_ROOT", raising=False)

    config = config_module.load_config()

    assert config.root_dir == executable.parent / "拼多多分析数据"


def test_initialize_storage_migrates_documents_root_beside_executable(
    monkeypatch,
    tmp_path: Path,
) -> None:
    application_root = tmp_path / "application" / "拼多多分析数据"
    config = configure_storage(monkeypatch, tmp_path, application_root)
    documents = tmp_path / "documents"
    legacy_root = documents / "拼多多分析数据"
    legacy_image = legacy_root / "archive" / "测试" / "2026-07-13" / "16-00" / "商品概况.jpeg"
    legacy_image.parent.mkdir(parents=True)
    legacy_image.write_bytes(b"archive-image")
    config.data_dir.mkdir(parents=True)
    with sqlite3.connect(config.database_path) as conn:
        conn.executescript("""
        CREATE TABLE slots (id INTEGER PRIMARY KEY, folder_path TEXT);
        CREATE TABLE snapshots (id INTEGER PRIMARY KEY, folder_path TEXT);
        CREATE TABLE artifacts (id INTEGER PRIMARY KEY, path TEXT);
        CREATE TABLE runs (id INTEGER PRIMARY KEY, log_path TEXT);
        """)
        conn.execute(
            "INSERT INTO slots VALUES (1, ?)",
            (str(legacy_root / "10.30"),),
        )
        conn.execute(
            "INSERT INTO artifacts VALUES (1, ?)",
            (str(legacy_root / "reports" / "10.30" / "latest" / "report.html"),),
        )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("PDD_REPORT_DOCUMENTS_DIR", str(documents))
    monkeypatch.delenv("PDD_REPORT_ROOT", raising=False)

    setup.initialize_storage()

    migrated_image = application_root / legacy_image.relative_to(legacy_root)
    assert legacy_image.read_bytes() == b"archive-image"
    assert migrated_image.read_bytes() == b"archive-image"
    with sqlite3.connect(config.database_path) as conn:
        folder_path = conn.execute("SELECT folder_path FROM slots WHERE id=1").fetchone()[0]
        artifact_path = conn.execute("SELECT path FROM artifacts WHERE id=1").fetchone()[0]
    assert folder_path == str(application_root / "10.30")
    assert artifact_path == str(
        application_root / "reports" / "10.30" / "latest" / "report.html"
    )


def test_documents_root_migration_rolls_back_new_copy_when_database_rewrite_fails(
    monkeypatch,
    tmp_path: Path,
) -> None:
    application_root = tmp_path / "application" / "拼多多分析数据"
    config = configure_storage(monkeypatch, tmp_path, application_root)
    documents = tmp_path / "documents"
    legacy_root = documents / "拼多多分析数据"
    legacy_file = legacy_root / "archive" / "keep.txt"
    legacy_file.parent.mkdir(parents=True)
    legacy_file.write_text("keep", encoding="utf-8")
    config.data_dir.mkdir(parents=True)
    config.database_path.write_bytes(b"database")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("PDD_REPORT_DOCUMENTS_DIR", str(documents))
    monkeypatch.delenv("PDD_REPORT_ROOT", raising=False)
    monkeypatch.setattr(
        setup,
        "_rewrite_database",
        lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError("database locked")),
    )

    with pytest.raises(sqlite3.OperationalError, match="database locked"):
        setup.initialize_storage()

    assert legacy_file.read_text(encoding="utf-8") == "keep"
    assert not application_root.exists()
    assert not (application_root.parent / ".拼多多分析数据.migrating").exists()


def test_storage_initialization_and_status(monkeypatch, tmp_path: Path) -> None:
    config = configure_storage(monkeypatch, tmp_path)
    setup.initialize_storage()
    for name in ("10.30", "16.00", "23.45"):
        assert (config.root_dir / name).is_dir()
        assert (config.archive_dir / name).is_dir()
        assert (config.reports_dir / name / "latest").is_dir()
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
