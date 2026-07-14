from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.runner import RunError, _select_comparison_groups
from app.snapshot_detector import (
    build_groups,
    classify_file,
    complete_group_for_date,
    find_group_for_date,
    latest_complete_group,
    parse_capture_time,
)


def write_complete_group(folder: Path, timestamp: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in [
        f"商品概况{timestamp}.jpeg",
        f"商品明细0.{timestamp}.jpeg",
        f"商品明细1.{timestamp}.jpeg",
        f"推广数据{timestamp}.jpeg",
    ]:
        (folder / name).write_bytes(b"x")


def test_classify_file_names() -> None:
    assert classify_file(Path("商品概况2026-7-1-10-30-15.jpeg")) == ("overview", None)
    assert classify_file(Path("推广数据2026-7-1-10-30-15.jpeg")) == ("promo", None)
    assert classify_file(Path("商品明细1.2026-7-1-10-30-15.jpeg")) == ("detail", 1)
    assert classify_file(Path("其他.jpeg")) is None


def test_parse_capture_time_formats() -> None:
    assert parse_capture_time(Path("商品概况2026-7-1-10-30-15.jpeg")).strftime("%Y-%m-%d %H:%M:%S") == "2026-07-01 10:30:15"
    assert parse_capture_time(Path("商品概况_202606291143.jpeg")).strftime("%Y-%m-%d %H:%M:%S") == "2026-06-29 11:43:00"


def test_build_complete_group(tmp_path) -> None:
    for name in [
        "商品概况2026-7-1-10-30-15.jpeg",
        "商品明细0.2026-7-1-10-30-15.jpeg",
        "商品明细1.2026-7-1-10-30-15.jpeg",
        "推广数据2026-7-1-10-30-15.jpeg",
    ]:
        (tmp_path / name).write_bytes(b"x")
    groups = build_groups(tmp_path)
    assert len(groups) == 1
    assert groups[0].group_key == "2026-07-01_10-30"
    assert len(groups[0].files) == 4


def test_group_selection_uses_requested_calendar_date(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    write_complete_group(source_folder, "2026-7-12-10-30-30")
    write_complete_group(source_folder, "2026-7-13-10-30-32")

    selected = complete_group_for_date(source_folder, date(2026, 7, 12))

    assert selected is not None
    assert selected.group_key == "2026-07-12_10-30"


def test_baseline_uses_previous_calendar_day_from_source_folder(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-12-10-30-30")
    write_complete_group(source_folder, "2026-7-13-10-30-32")
    write_complete_group(archive_root / "10.30" / "2026-07-01" / "10-30", "2026-7-1-10-30-15")

    current = latest_complete_group(source_folder)
    assert current is not None
    baseline = find_group_for_date(
        archive_root,
        "10.30",
        date(2026, 7, 12),
        source_folder=source_folder,
    )

    assert current.group_key == "2026-07-13_10-30"
    assert baseline is not None
    assert baseline.group_key == "2026-07-12_10-30"


def test_baseline_does_not_fall_back_to_an_older_date(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-13-10-30-32")
    write_complete_group(archive_root / "10.30" / "2026-07-01" / "10-30", "2026-7-1-10-30-15")

    baseline = find_group_for_date(
        archive_root,
        "10.30",
        date(2026, 7, 12),
        source_folder=source_folder,
    )

    assert baseline is None


def test_requested_day_can_be_loaded_from_archive(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-12-10-30-30")
    write_complete_group(archive_root / "10.30" / "2026-07-13" / "10-30", "2026-7-13-10-30-32")

    current = find_group_for_date(
        archive_root,
        "10.30",
        date(2026, 7, 13),
        source_folder=source_folder,
    )

    assert current is not None
    assert current.group_key == "2026-07-13_10-30"


def test_comparison_falls_back_only_to_yesterday_when_today_is_not_ready(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-12-10-30-30")
    write_complete_group(source_folder, "2026-7-13-10-30-32")

    current, baseline, current_date, baseline_date, used_fallback = _select_comparison_groups(
        archive_root,
        "10.30",
        date(2026, 7, 14),
        source_folder,
    )

    assert current.group_key == "2026-07-13_10-30"
    assert baseline.group_key == "2026-07-12_10-30"
    assert current_date == date(2026, 7, 13)
    assert baseline_date == date(2026, 7, 12)
    assert used_fallback is True


def test_comparison_prefers_today_and_yesterday_when_both_exist(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-13-10-30-30")
    write_complete_group(source_folder, "2026-7-14-10-30-32")

    current, baseline, current_date, baseline_date, used_fallback = _select_comparison_groups(
        archive_root,
        "10.30",
        date(2026, 7, 14),
        source_folder,
    )

    assert current.group_key == "2026-07-14_10-30"
    assert baseline.group_key == "2026-07-13_10-30"
    assert current_date == date(2026, 7, 14)
    assert baseline_date == date(2026, 7, 13)
    assert used_fallback is False


def test_comparison_never_falls_back_more_than_one_day(tmp_path) -> None:
    source_folder = tmp_path / "10.30"
    archive_root = tmp_path / "archive"
    write_complete_group(source_folder, "2026-7-1-10-30-30")
    write_complete_group(source_folder, "2026-7-2-10-30-32")

    with pytest.raises(RunError, match="允许日期：2026-07-14、2026-07-13"):
        _select_comparison_groups(
            archive_root,
            "10.30",
            date(2026, 7, 14),
            source_folder,
        )
