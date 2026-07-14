from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .config import CONFIG


INVALID_WINDOWS_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class SlotStorageError(RuntimeError):
    pass


class SlotStorageConflict(SlotStorageError):
    pass


@dataclass(frozen=True)
class SlotPaths:
    storage_name: str
    screenshots: Path
    baseline_mirror: Path
    archive: Path
    reports: Path
    reports_latest: Path

    def roots(self) -> tuple[Path, Path, Path]:
        return self.screenshots, self.archive, self.reports

    def directories(self) -> tuple[Path, Path, Path, Path]:
        return self.screenshots, self.archive, self.reports, self.reports_latest


@dataclass
class StorageMutation:
    created_dirs: list[Path] = field(default_factory=list)
    moved_dirs: list[tuple[Path, Path]] = field(default_factory=list)

    def rollback(self) -> None:
        errors: list[str] = []
        for path in sorted(set(self.created_dirs), key=lambda item: len(item.parts), reverse=True):
            try:
                path.rmdir()
            except FileNotFoundError:
                continue
            except OSError:
                pass
        for source, target in reversed(self.moved_dirs):
            if not target.exists():
                continue
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                if source.exists():
                    raise OSError(f"原目录已存在：{source}")
                shutil.move(str(target), str(source))
            except OSError as exc:
                errors.append(f"无法回滚目录 {target} -> {source}：{exc}")
        for path in sorted(set(self.created_dirs), key=lambda item: len(item.parts), reverse=True):
            try:
                path.rmdir()
            except (FileNotFoundError, OSError):
                pass
        self.created_dirs.clear()
        self.moved_dirs.clear()
        if errors:
            raise SlotStorageError("；".join(errors))


def safe_slot_name(name: str) -> str:
    safe_name = INVALID_WINDOWS_NAME.sub("_", str(name)).strip(" .") or "slot"
    if safe_name.upper() in RESERVED_WINDOWS_NAMES:
        safe_name = f"_{safe_name}"
    return safe_name


def slot_paths(name: str, folder_path: str | Path | None = None) -> SlotPaths:
    storage_name = safe_slot_name(name)
    raw = str(folder_path or "").strip()
    screenshots = Path(raw).expanduser() if raw else CONFIG.root_dir / storage_name
    if not screenshots.is_absolute():
        screenshots = CONFIG.root_dir / screenshots
    screenshots = screenshots.resolve()
    archive = (CONFIG.archive_dir / storage_name).resolve()
    reports = (CONFIG.reports_dir / storage_name).resolve()
    return SlotPaths(
        storage_name=storage_name,
        screenshots=screenshots,
        baseline_mirror=screenshots / "往前截图",
        archive=archive,
        reports=reports,
        reports_latest=reports / "latest",
    )


def is_managed_screenshot_path(name: str, folder_path: str | Path) -> bool:
    return path_key(slot_paths(name).screenshots) == path_key(slot_paths(name, folder_path).screenshots)


def path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path.resolve())))


def find_slot_path_conflict(
    proposed: SlotPaths,
    existing_slots: Iterable[dict[str, Any]],
    exclude_slot_id: int | None = None,
) -> tuple[dict[str, Any], Path] | None:
    proposed_paths = {path_key(path) for path in proposed.roots()}
    for slot in existing_slots:
        if exclude_slot_id is not None and int(slot["id"]) == exclude_slot_id:
            continue
        existing = slot_paths(str(slot["name"]), str(slot["folder_path"]))
        for path in existing.roots():
            if path_key(path) in proposed_paths:
                return slot, path
    return None


def validate_slot_paths(paths: SlotPaths) -> None:
    roots = paths.roots()
    keys = [path_key(path) for path in roots]
    if len(set(keys)) != len(keys):
        raise SlotStorageConflict("截图、归档和报告目录不能使用同一路径")


def _ensure_directory(path: Path, mutation: StorageMutation) -> None:
    missing: list[Path] = []
    cursor = path
    while not cursor.exists():
        missing.append(cursor)
        parent = cursor.parent
        if parent == cursor:
            break
        cursor = parent
    if path.exists() and not path.is_dir():
        raise OSError(f"路径不是文件夹：{path}")
    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise OSError(f"路径不是文件夹：{directory}")
        else:
            mutation.created_dirs.append(directory)


def _ensure_structure(paths: SlotPaths, mutation: StorageMutation) -> None:
    seen: set[str] = set()
    for directory in paths.directories():
        key = path_key(directory)
        if key in seen:
            continue
        seen.add(key)
        _ensure_directory(directory, mutation)


def ensure_slot_structure(paths: SlotPaths) -> StorageMutation:
    validate_slot_paths(paths)
    mutation = StorageMutation()
    try:
        _ensure_structure(paths, mutation)
    except OSError as exc:
        try:
            mutation.rollback()
        except SlotStorageError as rollback_exc:
            raise SlotStorageError(f"无法创建任务目录：{exc}；回滚失败：{rollback_exc}") from exc
        raise SlotStorageError(f"无法创建任务目录：{exc}") from exc
    return mutation


def move_slot_structure(
    old_paths: SlotPaths,
    new_paths: SlotPaths,
    move_screenshots: bool,
) -> StorageMutation:
    validate_slot_paths(new_paths)
    plans = [(old_paths.archive, new_paths.archive), (old_paths.reports, new_paths.reports)]
    if move_screenshots:
        plans.insert(0, (old_paths.screenshots, new_paths.screenshots))
    plans = [(source, target) for source, target in plans if path_key(source) != path_key(target)]
    for _, target in plans:
        if target.exists():
            raise SlotStorageConflict(f"目标目录已存在，无法安全改名：{target}")

    mutation = StorageMutation()
    try:
        for source, target in plans:
            _ensure_directory(target.parent, mutation)
            if source.exists():
                if not source.is_dir():
                    raise OSError(f"源路径不是文件夹：{source}")
                shutil.move(str(source), str(target))
                mutation.moved_dirs.append((source, target))
            else:
                _ensure_directory(target, mutation)
        _ensure_structure(new_paths, mutation)
    except (OSError, SlotStorageConflict) as exc:
        try:
            mutation.rollback()
        except SlotStorageError as rollback_exc:
            raise SlotStorageError(f"无法调整任务目录：{exc}；回滚失败：{rollback_exc}") from exc
        if isinstance(exc, SlotStorageConflict):
            raise
        raise SlotStorageError(f"无法调整任务目录：{exc}") from exc
    return mutation


def rewrite_path_prefix(
    value: str,
    replacements: Iterable[tuple[Path, Path]],
) -> str:
    normalized_value = os.path.normpath(str(value))
    normalized_value_key = os.path.normcase(normalized_value)
    for old_root, new_root in replacements:
        old_text = os.path.normpath(str(old_root))
        old_key = os.path.normcase(old_text)
        if normalized_value_key == old_key:
            return str(new_root)
        prefix = old_key + os.sep
        if normalized_value_key.startswith(prefix):
            relative = normalized_value[len(old_text) + 1 :]
            return str(new_root / relative)
    return value


def rewrite_manifest_paths(
    manifest_json: str,
    replacements: Iterable[tuple[Path, Path]],
) -> str:
    replacements = list(replacements)
    try:
        manifest = json.loads(manifest_json)
    except (TypeError, json.JSONDecodeError):
        return manifest_json

    changed = False

    def rewrite(value: Any) -> None:
        nonlocal changed
        if isinstance(value, list):
            for item in value:
                rewrite(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key == "path" and isinstance(item, str):
                    updated = rewrite_path_prefix(item, replacements)
                    if updated != item:
                        value[key] = updated
                        changed = True
                else:
                    rewrite(item)

    rewrite(manifest)
    return json.dumps(manifest, ensure_ascii=False, indent=2) if changed else manifest_json
