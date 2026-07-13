from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


@dataclass(frozen=True)
class SnapshotFile:
    path: Path
    page_type: str
    detail_index: int | None
    captured_at: datetime


@dataclass(frozen=True)
class SnapshotGroup:
    folder: Path
    group_key: str
    captured_at: datetime
    files: tuple[SnapshotFile, ...]

    @property
    def manifest(self) -> list[dict]:
        return [
            {
                "path": str(item.path),
                "name": item.path.name,
                "page_type": item.page_type,
                "detail_index": item.detail_index,
                "captured_at": item.captured_at.isoformat(timespec="seconds"),
            }
            for item in self.files
        ]

    @property
    def paths(self) -> list[Path]:
        return [item.path for item in self.files]


def classify_file(path: Path) -> tuple[str, int | None] | None:
    name = path.name
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None
    if "商品概况" in name:
        return "overview", None
    if "推广数据" in name:
        return "promo", None
    match = re.search(r"商品明细(\d+)", name)
    if match:
        return "detail", int(match.group(1))
    return None


def parse_capture_time(path: Path) -> datetime:
    name = path.stem
    compact = re.search(r"(20\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{0,2})", name)
    if compact:
        year, month, day, hour, minute, second = compact.groups()
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second or "0"),
        )
    dashed = re.search(
        r"(20\d{2})[-_.](\d{1,2})[-_.](\d{1,2})(?:[-_.](\d{1,2})[-_.](\d{1,2})(?:[-_.](\d{1,2}))?)?",
        name,
    )
    if dashed:
        year, month, day, hour, minute, second = dashed.groups()
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour or "0"),
            int(minute or "0"),
            int(second or "0"),
        )
    return datetime.fromtimestamp(path.stat().st_mtime)


def iter_snapshot_files(folder: Path) -> Iterable[SnapshotFile]:
    if not folder.exists():
        return []
    items: list[SnapshotFile] = []
    for path in folder.iterdir():
        if not path.is_file():
            continue
        classified = classify_file(path)
        if classified is None:
            continue
        page_type, detail_index = classified
        items.append(SnapshotFile(path, page_type, detail_index, parse_capture_time(path)))
    return items


def group_key_for(captured_at: datetime) -> str:
    return captured_at.strftime("%Y-%m-%d_%H-%M")


def build_groups(folder: Path) -> list[SnapshotGroup]:
    by_key: dict[str, list[SnapshotFile]] = {}
    for item in iter_snapshot_files(folder):
        by_key.setdefault(group_key_for(item.captured_at), []).append(item)
    groups: list[SnapshotGroup] = []
    for key, files in by_key.items():
        page_types = {item.page_type for item in files}
        detail_indexes = {item.detail_index for item in files if item.page_type == "detail"}
        if not {"overview", "promo", "detail"}.issubset(page_types):
            continue
        if not {0, 1}.issubset(detail_indexes):
            continue
        captured_at = min(item.captured_at for item in files)
        files_sorted = tuple(
            sorted(
                files,
                key=lambda item: (
                    {"overview": 0, "detail": 1, "promo": 2}.get(item.page_type, 9),
                    item.detail_index if item.detail_index is not None else -1,
                    item.path.name,
                ),
            )
        )
        groups.append(SnapshotGroup(folder=folder, group_key=key, captured_at=captured_at, files=files_sorted))
    return sorted(groups, key=lambda group: group.captured_at)


def latest_complete_group(folder: Path) -> SnapshotGroup | None:
    groups = build_groups(folder)
    return groups[-1] if groups else None


def complete_group_for_date(folder: Path, target_date: date) -> SnapshotGroup | None:
    groups = [group for group in build_groups(folder) if group.captured_at.date() == target_date]
    return groups[-1] if groups else None


def inspect_snapshot_folder(folder: Path) -> dict:
    result = {
        "path": str(folder),
        "exists": folder.exists(),
        "is_directory": folder.is_dir(),
        "readable": False,
        "writable": False,
        "image_count": 0,
        "recognized_count": 0,
        "complete": False,
        "latest_group_key": None,
        "latest_captured_at": None,
        "missing": [],
    }
    if not folder.exists() or not folder.is_dir():
        return result
    try:
        paths = list(folder.iterdir())
    except OSError:
        return result
    result["readable"] = True
    result["writable"] = os.access(folder, os.W_OK)
    result["image_count"] = sum(
        1 for path in paths if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    recognized = list(iter_snapshot_files(folder))
    result["recognized_count"] = len(recognized)
    groups = build_groups(folder)
    if groups:
        latest = groups[-1]
        result.update(
            complete=True,
            latest_group_key=latest.group_key,
            latest_captured_at=latest.captured_at.isoformat(timespec="seconds"),
        )
        return result

    missing = ["商品概况", "推广数据", "商品明细0", "商品明细1"]
    if recognized:
        newest_key = max(group_key_for(item.captured_at) for item in recognized)
        newest = [item for item in recognized if group_key_for(item.captured_at) == newest_key]
        present = set()
        for item in newest:
            if item.page_type == "overview":
                present.add("商品概况")
            elif item.page_type == "promo":
                present.add("推广数据")
            elif item.page_type == "detail" and item.detail_index in {0, 1}:
                present.add(f"商品明细{item.detail_index}")
        missing = [name for name in missing if name not in present]
        result["latest_group_key"] = newest_key
    result["missing"] = missing
    return result


def find_group_for_date(
    archive_root: Path,
    slot_name: str,
    target_date: date,
    source_folder: Path | None = None,
) -> SnapshotGroup | None:
    slot_archive = archive_root / slot_name
    candidates: list[SnapshotGroup] = []
    folders: list[Path] = []
    if slot_archive.exists():
        folders.append(slot_archive)
        folders.extend(folder for folder in slot_archive.rglob("*") if folder.is_dir())
    if source_folder is not None:
        folders.append(source_folder)
    for folder in folders:
        group = complete_group_for_date(folder, target_date)
        if group is not None:
            candidates.append(group)
    candidates.sort(key=lambda group: group.captured_at)
    return candidates[-1] if candidates else None
