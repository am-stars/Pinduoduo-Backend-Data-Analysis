from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.snapshot_detector import SnapshotFile, SnapshotGroup


def make_group(folder: Path, timestamp: datetime) -> SnapshotGroup:
    stamp = timestamp.strftime("%Y-%m-%d-%H-%M-%S")
    files: list[SnapshotFile] = []
    for prefix, page_type, detail_index in (
        ("商品概况", "overview", None),
        ("商品明细0.", "detail", 0),
        ("商品明细1.", "detail", 1),
        ("推广数据", "promo", None),
    ):
        path = folder / f"{prefix}{stamp}.jpeg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.name, encoding="utf-8")
        files.append(SnapshotFile(path, page_type, detail_index, timestamp))
    return SnapshotGroup(
        folder=folder,
        group_key=timestamp.strftime("%Y-%m-%d_%H-%M"),
        captured_at=timestamp,
        files=tuple(files),
    )


def test_archive_and_refresh_mirror_uses_baseline_before_moving_source_files(
    tmp_path: Path,
) -> None:
    from app.runner import _archive_and_refresh_baseline

    source = tmp_path / "screenshots"
    baseline = make_group(source, datetime(2026, 7, 12, 16, 0, 30))
    current = make_group(source, datetime(2026, 7, 13, 16, 0, 32))
    paths = SimpleNamespace(
        archive=tmp_path / "archive" / "任务",
        baseline_mirror=source / "往前截图",
    )

    moved, warnings = _archive_and_refresh_baseline(
        paths,
        source,
        baseline,
        current,
        run_id=21,
    )

    assert warnings == []
    assert len(moved) == 8
    assert not any(path.is_file() for path in source.iterdir())
    assert sorted(path.name for path in paths.baseline_mirror.iterdir()) == sorted(
        file.path.name for file in baseline.files
    )
    for group in (baseline, current):
        archive_folder = paths.archive / group.captured_at.strftime("%Y-%m-%d") / "16-00"
        assert sorted(path.name for path in archive_folder.iterdir()) == sorted(
            file.path.name for file in group.files
        )


def test_completion_status_combines_mirror_and_feishu_warnings() -> None:
    from app.runner import _completion_status

    status, message = _completion_status(
        ["往前截图同步失败：模拟权限不足"],
        {"success": 1, "failed": 2, "errors": ["a", "b"]},
    )

    assert status == "success_with_warning"
    assert message == (
        "报告生成成功；往前截图同步失败：模拟权限不足；"
        "飞书成功 1，失败 2"
    )


def test_archive_and_refresh_copies_baseline_that_already_lives_in_archive(
    tmp_path: Path,
) -> None:
    from app.runner import _archive_and_refresh_baseline

    source = tmp_path / "screenshots"
    archive = tmp_path / "archive" / "任务"
    baseline_folder = archive / "2026-07-12" / "16-00"
    baseline = make_group(baseline_folder, datetime(2026, 7, 12, 16, 0, 30))
    current = make_group(source, datetime(2026, 7, 13, 16, 0, 32))
    paths = SimpleNamespace(archive=archive, baseline_mirror=source / "往前截图")

    moved, warnings = _archive_and_refresh_baseline(
        paths,
        source,
        baseline,
        current,
        run_id=22,
    )

    assert warnings == []
    assert len(moved) == 4
    assert all(file.path.is_file() for file in baseline.files)
    assert sorted(path.name for path in paths.baseline_mirror.iterdir()) == sorted(
        file.path.name for file in baseline.files
    )


def test_mirror_prepare_failure_warns_but_archive_still_completes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import runner

    source = tmp_path / "screenshots"
    baseline = make_group(source, datetime(2026, 7, 12, 16, 0, 30))
    current = make_group(source, datetime(2026, 7, 13, 16, 0, 32))
    paths = SimpleNamespace(
        archive=tmp_path / "archive" / "任务",
        baseline_mirror=source / "往前截图",
    )
    monkeypatch.setattr(
        runner,
        "prepare_baseline_mirror",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            runner.BaselineMirrorError("模拟权限不足")
        ),
    )

    moved, warnings = runner._archive_and_refresh_baseline(
        paths,
        source,
        baseline,
        current,
        run_id=23,
    )

    assert len(moved) == 8
    assert warnings == ["往前截图同步失败：模拟权限不足"]
    assert not paths.baseline_mirror.exists()


def test_archive_failure_aborts_staged_mirror_and_preserves_old_mirror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import runner

    source = tmp_path / "screenshots"
    baseline = make_group(source, datetime(2026, 7, 12, 16, 0, 30))
    current = make_group(source, datetime(2026, 7, 13, 16, 0, 32))
    target = source / "往前截图"
    target.mkdir()
    old = target / "商品概况2026-7-11-16-0-0.jpeg"
    old.write_text("old", encoding="utf-8")
    paths = SimpleNamespace(archive=tmp_path / "archive" / "任务", baseline_mirror=target)
    monkeypatch.setattr(
        runner,
        "_archive_group",
        lambda *_args: (_ for _ in ()).throw(OSError("模拟归档失败")),
    )

    with pytest.raises(OSError, match="模拟归档失败"):
        runner._archive_and_refresh_baseline(
            paths,
            source,
            baseline,
            current,
            run_id=24,
        )

    assert old.read_text(encoding="utf-8") == "old"
    assert not (source / ".往前截图.tmp-24").exists()
    assert not (source / ".往前截图.bak-24").exists()
