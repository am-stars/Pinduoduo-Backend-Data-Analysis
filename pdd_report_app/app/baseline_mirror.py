from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from .snapshot_detector import SnapshotGroup, classify_file


class BaselineMirrorError(RuntimeError):
    pass


@dataclass
class PreparedBaselineMirror:
    target_dir: Path
    staging_dir: Path
    backup_dir: Path

    def commit(self) -> list[str]:
        target_was_backed_up = False
        try:
            if self.target_dir.exists():
                self.target_dir.rename(self.backup_dir)
                target_was_backed_up = True
            self.staging_dir.rename(self.target_dir)
        except OSError as exc:
            restore_error: OSError | None = None
            if target_was_backed_up and self.backup_dir.exists():
                try:
                    self.backup_dir.rename(self.target_dir)
                except OSError as rollback_exc:
                    restore_error = rollback_exc
            if self.staging_dir.exists():
                shutil.rmtree(self.staging_dir, ignore_errors=True)
            if restore_error is not None:
                raise BaselineMirrorError(
                    f"无法更新往前截图：{exc}；旧目录保留在 {self.backup_dir}，"
                    f"但自动恢复失败：{restore_error}"
                ) from exc
            raise BaselineMirrorError(f"无法更新往前截图：{exc}") from exc

        warnings: list[str] = []
        if self.backup_dir.exists():
            try:
                shutil.rmtree(self.backup_dir)
            except OSError as exc:
                warnings.append(f"旧往前截图备份清理失败：{self.backup_dir}（{exc}）")
        return warnings

    def abort(self) -> list[str]:
        warnings: list[str] = []
        if self.staging_dir.exists():
            try:
                shutil.rmtree(self.staging_dir)
            except OSError as exc:
                warnings.append(
                    f"往前截图临时目录清理失败：{self.staging_dir}（{exc}）"
                )
        return warnings


def prepare_baseline_mirror(
    target_dir: Path,
    group: SnapshotGroup,
    run_id: int,
) -> PreparedBaselineMirror:
    staging_dir = target_dir.with_name(f".{target_dir.name}.tmp-{run_id}")
    backup_dir = target_dir.with_name(f".{target_dir.name}.bak-{run_id}")
    staging_created = False
    try:
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if staging_dir.exists() or backup_dir.exists():
            raise BaselineMirrorError(
                f"往前截图临时目录已存在："
                f"{staging_dir if staging_dir.exists() else backup_dir}"
            )
        staging_dir.mkdir()
        staging_created = True
        if target_dir.exists():
            for entry in target_dir.iterdir():
                if entry.is_file() and classify_file(entry) is not None:
                    continue
                destination = staging_dir / entry.name
                if entry.is_dir():
                    shutil.copytree(entry, destination)
                else:
                    shutil.copy2(entry, destination)
        for file in group.files:
            destination = staging_dir / file.path.name
            if destination.exists():
                raise BaselineMirrorError(
                    f"往前截图中的保留项与基线截图重名：{destination}"
                )
            shutil.copy2(file.path, destination)
    except (OSError, BaselineMirrorError) as exc:
        if staging_created:
            shutil.rmtree(staging_dir, ignore_errors=True)
        if isinstance(exc, BaselineMirrorError):
            raise
        raise BaselineMirrorError(f"无法准备往前截图：{exc}") from exc
    return PreparedBaselineMirror(
        target_dir=target_dir,
        staging_dir=staging_dir,
        backup_dir=backup_dir,
    )
