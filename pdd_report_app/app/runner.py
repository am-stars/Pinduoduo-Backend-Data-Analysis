from __future__ import annotations

import shutil
import traceback
from pathlib import Path
from typing import Any

from . import database as db
from .analysis_engine import build_analysis
from .config import CONFIG
from .feishu_client import FeishuClient, FeishuError
from .model_client import ModelClientError, OpenAICompatibleVisionClient
from .report_renderer import render_reports
from .snapshot_detector import SnapshotGroup, find_baseline_group, latest_complete_group


class RunError(RuntimeError):
    pass


def _append_log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(message.rstrip() + "\n")


def _active_model_profile() -> dict[str, Any]:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE enabled=1 ORDER BY id LIMIT 1")
    if not profile:
        raise RunError("没有启用的模型配置。请先在 Web 界面启用一个多模态模型。")
    return profile


def _active_feishu_target() -> dict[str, Any] | None:
    return db.fetch_one("SELECT * FROM feishu_targets WHERE enabled=1 ORDER BY id LIMIT 1")


def _create_run(slot_id: int, log_path: Path) -> int:
    return db.insert_and_get_id(
        """
        INSERT INTO runs (slot_id, status, started_at, log_path)
        VALUES (?, 'running', ?, ?)
        """,
        (slot_id, db.now_iso(), str(log_path)),
    )


def _finish_run(run_id: int, status: str, message: str | None = None, current_group_key: str | None = None, baseline_group_key: str | None = None) -> None:
    db.execute(
        """
        UPDATE runs
        SET status=?, finished_at=?, message=?, current_group_key=COALESCE(?, current_group_key),
            baseline_group_key=COALESCE(?, baseline_group_key)
        WHERE id=?
        """,
        (status, db.now_iso(), message, current_group_key, baseline_group_key, run_id),
    )


def _record_snapshot(run_id: int, role: str, group: SnapshotGroup) -> None:
    db.execute(
        """
        INSERT INTO snapshots (run_id, role, folder_path, group_key, captured_at, file_manifest_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (run_id, role, str(group.folder), group.group_key, group.captured_at.isoformat(timespec="seconds"), db.to_json(group.manifest)),
    )


def _record_artifacts(run_id: int, artifacts: dict[str, Path]) -> None:
    for kind, path in artifacts.items():
        db.execute(
            "INSERT INTO artifacts (run_id, kind, path, created_at) VALUES (?, ?, ?, ?)",
            (run_id, kind, str(path), db.now_iso()),
        )


def _archive_group(slot_name: str, group: SnapshotGroup) -> list[Path]:
    date_part = group.captured_at.strftime("%Y-%m-%d")
    time_part = group.captured_at.strftime("%H-%M")
    dest_dir = CONFIG.archive_dir / slot_name / date_part / time_part
    dest_dir.mkdir(parents=True, exist_ok=True)
    moved: list[Path] = []
    for file in group.files:
        target = dest_dir / file.path.name
        if target.exists():
            target = dest_dir / f"{file.path.stem}_{db.now_iso().replace(':', '-')}{file.path.suffix}"
        shutil.move(str(file.path), str(target))
        moved.append(target)
    return moved


def _send_feishu(slot_name: str, artifacts: dict[str, Path], log_path: Path) -> None:
    target = _active_feishu_target()
    if not target:
        _append_log(log_path, "未启用飞书目标，跳过发送。")
        return
    client = FeishuClient.from_target(target)
    client.send_report_files(
        f"拼多多商品推广报告已生成：{slot_name}",
        [artifacts["deep_latest"], artifacts["summary_latest"]],
    )
    _append_log(log_path, "飞书报告发送成功。")


def run_slot(slot_id: int, manual: bool = False) -> None:
    log_path = CONFIG.logs_dir / f"run_{slot_id}_{db.now_iso().replace(':', '-')}.log"
    run_id = _create_run(slot_id, log_path)
    try:
        slot = db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))
        if not slot:
            raise RunError(f"时段不存在：{slot_id}")
        folder = Path(slot["folder_path"])
        _append_log(log_path, f"开始运行 slot={slot['name']} folder={folder} manual={manual}")
        current_group = latest_complete_group(folder)
        if not current_group:
            raise RunError(f"未找到完整截图组：{folder}")
        baseline_group = find_baseline_group(CONFIG.archive_dir, str(slot["name"]), current_group.captured_at)
        db.execute(
            "UPDATE runs SET current_group_key=?, baseline_group_key=? WHERE id=?",
            (current_group.group_key, baseline_group.group_key if baseline_group else None, run_id),
        )
        _record_snapshot(run_id, "current", current_group)
        if baseline_group:
            _record_snapshot(run_id, "baseline", baseline_group)
        profile = _active_model_profile()
        model = OpenAICompatibleVisionClient(profile)
        _append_log(log_path, "调用模型抽取当前截图组。")
        extraction_current = model.extract_group(current_group)
        extraction_baseline = None
        if baseline_group:
            _append_log(log_path, "调用模型抽取历史基准截图组。")
            extraction_baseline = model.extract_group(baseline_group)
        analysis = build_analysis(extraction_current, extraction_baseline)
        _append_log(log_path, "渲染深度报告和总结报告。")
        artifacts = render_reports(slot, run_id, analysis, extraction_current, extraction_baseline)
        _record_artifacts(run_id, artifacts)
        moved = _archive_group(str(slot["name"]), current_group)
        _append_log(log_path, "已归档当前截图：" + ", ".join(str(path) for path in moved))
        status = "success"
        message = "报告生成成功。"
        try:
            _send_feishu(str(slot["name"]), artifacts, log_path)
        except FeishuError as exc:
            status = "success_with_warning"
            message = f"报告生成成功，飞书发送失败：{exc}"
            _append_log(log_path, message)
        _finish_run(run_id, status, message, current_group.group_key, baseline_group.group_key if baseline_group else None)
    except (RunError, ModelClientError, FeishuError, Exception) as exc:
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        _append_log(log_path, detail)
        _finish_run(run_id, "failed", str(exc))

