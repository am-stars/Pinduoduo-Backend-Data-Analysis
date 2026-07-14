from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from app.snapshot_detector import SnapshotFile, SnapshotGroup


def make_group(folder: Path, timestamp: datetime) -> SnapshotGroup:
    files: list[SnapshotFile] = []
    for name, page_type, detail_index in (
        ("商品概况.jpeg", "overview", None),
        ("商品明细0.jpeg", "detail", 0),
        ("商品明细1.jpeg", "detail", 1),
        ("推广数据.jpeg", "promo", None),
    ):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
        files.append(SnapshotFile(path, page_type, detail_index, timestamp))
    return SnapshotGroup(
        folder=folder,
        group_key=timestamp.strftime("%Y-%m-%d_%H-%M"),
        captured_at=timestamp,
        files=tuple(files),
    )


def test_first_commit_creates_latest_baseline_mirror(tmp_path: Path) -> None:
    from app.baseline_mirror import prepare_baseline_mirror

    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    expected_mtime = datetime(2026, 7, 12, 16, 0).timestamp()
    for file in group.files:
        os.utime(file.path, (expected_mtime, expected_mtime))
    target = tmp_path / "screenshots" / "往前截图"

    prepared = prepare_baseline_mirror(target, group, run_id=7)

    assert not target.exists()
    assert prepared.staging_dir.is_dir()
    assert prepared.commit() == []
    assert sorted(path.name for path in target.iterdir()) == sorted(
        file.path.name for file in group.files
    )
    assert [path.read_text(encoding="utf-8") for path in sorted(target.iterdir())] == [
        path.read_text(encoding="utf-8") for path in sorted(file.path for file in group.files)
    ]
    assert all(int(path.stat().st_mtime) == int(expected_mtime) for path in target.iterdir())


def test_commit_replaces_old_screenshots_and_preserves_extra_entries(tmp_path: Path) -> None:
    from app.baseline_mirror import prepare_baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old_screenshot = target / "商品概况2026-7-11-16-0-0.jpeg"
    old_screenshot.write_text("old", encoding="utf-8")
    note = target / "备注.txt"
    note.write_text("keep-note", encoding="utf-8")
    unrelated_image = target / "现场照片.jpeg"
    unrelated_image.write_text("keep-image", encoding="utf-8")
    nested_note = target / "资料" / "说明.txt"
    nested_note.parent.mkdir()
    nested_note.write_text("keep-folder", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))

    prepared = prepare_baseline_mirror(target, group, run_id=8)
    warnings = prepared.commit()

    assert warnings == []
    assert not old_screenshot.exists()
    assert note.read_text(encoding="utf-8") == "keep-note"
    assert unrelated_image.read_text(encoding="utf-8") == "keep-image"
    assert nested_note.read_text(encoding="utf-8") == "keep-folder"
    for file in group.files:
        assert (target / file.path.name).read_text(encoding="utf-8") == file.path.name


def test_prepare_rejects_preserved_directory_that_matches_a_baseline_filename(
    tmp_path: Path,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    conflicting_directory = target / "商品概况.jpeg"
    conflicting_directory.mkdir(parents=True)
    marker = conflicting_directory / "备注.txt"
    marker.write_text("keep", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))

    with pytest.raises(baseline_mirror.BaselineMirrorError, match="与基线截图重名"):
        baseline_mirror.prepare_baseline_mirror(target, group, run_id=81)

    assert marker.read_text(encoding="utf-8") == "keep"
    assert not (target.parent / ".往前截图.tmp-81").exists()


def test_abort_removes_staging_and_keeps_existing_mirror(tmp_path: Path) -> None:
    from app.baseline_mirror import prepare_baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old = target / "商品概况2026-7-11-16-0-0.jpeg"
    old.write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))

    prepared = prepare_baseline_mirror(target, group, run_id=9)
    prepared.abort()

    assert old.read_text(encoding="utf-8") == "old"
    assert not prepared.staging_dir.exists()
    assert not prepared.backup_dir.exists()


def test_prepare_failure_cleans_staging_and_keeps_existing_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old = target / "商品概况2026-7-11-16-0-0.jpeg"
    old.write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    original_copy2 = baseline_mirror.shutil.copy2

    def fail_baseline_copy(source, destination, *args, **kwargs):
        if Path(source).parent == group.folder:
            raise PermissionError("模拟复制权限不足")
        return original_copy2(source, destination, *args, **kwargs)

    monkeypatch.setattr(baseline_mirror.shutil, "copy2", fail_baseline_copy)

    with pytest.raises(baseline_mirror.BaselineMirrorError, match="模拟复制权限不足"):
        baseline_mirror.prepare_baseline_mirror(target, group, run_id=10)

    assert old.read_text(encoding="utf-8") == "old"
    assert not (target.parent / ".往前截图.tmp-10").exists()
    assert not (target.parent / ".往前截图.bak-10").exists()


def test_commit_failure_restores_existing_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old = target / "商品概况2026-7-11-16-0-0.jpeg"
    old.write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    prepared = baseline_mirror.prepare_baseline_mirror(target, group, run_id=11)
    original_rename = Path.rename

    def fail_staging_swap(path: Path, destination: Path):
        if path == prepared.staging_dir:
            raise PermissionError("模拟正式目录切换失败")
        return original_rename(path, destination)

    monkeypatch.setattr(Path, "rename", fail_staging_swap)

    with pytest.raises(baseline_mirror.BaselineMirrorError, match="模拟正式目录切换失败"):
        prepared.commit()

    assert old.read_text(encoding="utf-8") == "old"
    assert not prepared.staging_dir.exists()
    assert not prepared.backup_dir.exists()


def test_prepare_rejects_existing_backup_without_creating_staging(tmp_path: Path) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    backup = target.parent / ".往前截图.bak-12"
    backup.mkdir()
    marker = backup / "旧备份.txt"
    marker.write_text("keep", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))

    with pytest.raises(baseline_mirror.BaselineMirrorError, match="临时目录已存在"):
        baseline_mirror.prepare_baseline_mirror(target, group, run_id=12)

    assert marker.read_text(encoding="utf-8") == "keep"
    assert not (target.parent / ".往前截图.tmp-12").exists()


def test_commit_reports_backup_cleanup_failure_without_losing_new_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    (target / "商品概况2026-7-11-16-0-0.jpeg").write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    prepared = baseline_mirror.prepare_baseline_mirror(target, group, run_id=13)
    original_rmtree = baseline_mirror.shutil.rmtree

    def fail_backup_cleanup(path, *args, **kwargs):
        if Path(path) == prepared.backup_dir:
            raise PermissionError("模拟备份清理失败")
        return original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(baseline_mirror.shutil, "rmtree", fail_backup_cleanup)

    warnings = prepared.commit()

    assert len(warnings) == 1
    assert "旧往前截图备份清理失败" in warnings[0]
    assert prepared.backup_dir.is_dir()
    for file in group.files:
        assert (target / file.path.name).is_file()


def test_commit_keeps_old_mirror_in_backup_when_automatic_restore_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old = target / "商品概况2026-7-11-16-0-0.jpeg"
    old.write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    prepared = baseline_mirror.prepare_baseline_mirror(target, group, run_id=14)
    original_rename = Path.rename

    def fail_swap_and_restore(path: Path, destination: Path):
        if path in {prepared.staging_dir, prepared.backup_dir}:
            raise PermissionError("模拟切换和恢复失败")
        return original_rename(path, destination)

    monkeypatch.setattr(Path, "rename", fail_swap_and_restore)

    with pytest.raises(baseline_mirror.BaselineMirrorError, match="旧目录保留在"):
        prepared.commit()

    assert not target.exists()
    assert (prepared.backup_dir / old.name).read_text(encoding="utf-8") == "old"
    assert not prepared.staging_dir.exists()


def test_abort_reports_cleanup_failure_without_touching_existing_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import baseline_mirror

    target = tmp_path / "screenshots" / "往前截图"
    target.mkdir(parents=True)
    old = target / "备注.txt"
    old.write_text("old", encoding="utf-8")
    group = make_group(tmp_path / "source", datetime(2026, 7, 12, 16, 0))
    prepared = baseline_mirror.prepare_baseline_mirror(target, group, run_id=15)
    original_rmtree = baseline_mirror.shutil.rmtree

    def fail_staging_cleanup(path, *args, **kwargs):
        if Path(path) == prepared.staging_dir:
            raise PermissionError("模拟临时目录清理失败")
        return original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(baseline_mirror.shutil, "rmtree", fail_staging_cleanup)

    warnings = prepared.abort()

    assert len(warnings) == 1
    assert "往前截图临时目录清理失败" in warnings[0]
    assert prepared.staging_dir.is_dir()
    assert old.read_text(encoding="utf-8") == "old"
