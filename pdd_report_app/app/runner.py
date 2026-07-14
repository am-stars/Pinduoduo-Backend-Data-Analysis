from __future__ import annotations

import shutil
import traceback
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import database as db
from .analysis_engine import build_analysis
from .baseline_mirror import BaselineMirrorError, prepare_baseline_mirror
from .config import CONFIG
from .constants import DEFAULT_FEISHU_MESSAGE_TEMPLATE
from .feishu_client import FeishuClient, FeishuError
from .model_client import ModelClientError, OpenAICompatibleVisionClient
from .report_renderer import render_reports
from .snapshot_detector import SnapshotGroup, find_group_for_date
from .slot_storage import SlotPaths, slot_paths


class RunError(RuntimeError):
    pass


def _append_log(log_path: Path, message: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(message.rstrip() + "\n")


_slot_locks: dict[int, threading.Lock] = defaultdict(threading.Lock)


def is_slot_running(slot_id: int) -> bool:
    return _slot_locks[slot_id].locked()


def _active_model_profile(slot: dict[str, Any]) -> dict[str, Any]:
    profile = None
    if slot.get("model_profile_id"):
        profile = db.fetch_one(
            "SELECT * FROM model_profiles WHERE id=? AND enabled=1",
            (slot["model_profile_id"],),
        )
        if not profile:
            raise RunError("该时段指定的模型已停用或不存在，请重新选择模型")
    if not profile:
        profile = db.fetch_one(
            "SELECT * FROM model_profiles WHERE enabled=1 AND is_default=1 ORDER BY id LIMIT 1"
        )
    if not profile:
        raise RunError("没有可用的默认模型。请先启用并设定一个多模态模型。")
    return profile


def _create_run(
    slot_id: int,
    log_path: Path,
    trigger_source: str,
    scheduled_for: str | None,
) -> int:
    return db.insert_and_get_id(
        """
        INSERT INTO runs (slot_id, status, started_at, log_path, trigger_source, scheduled_for)
        VALUES (?, 'running', ?, ?, ?, ?)
        """,
        (slot_id, db.now_iso(), str(log_path), trigger_source, scheduled_for),
    )


def _finish_run(run_id: int, status: str, message: str | None = None, current_group_key: str | None = None, baseline_group_key: str | None = None) -> None:
    started = db.fetch_one("SELECT started_at FROM runs WHERE id=?", (run_id,))
    duration = None
    if started:
        duration = max(0.0, (datetime.fromisoformat(db.now_iso()) - datetime.fromisoformat(started["started_at"])).total_seconds())
    db.execute(
        """
        UPDATE runs
        SET status=?, finished_at=?, message=?, current_group_key=COALESCE(?, current_group_key),
            baseline_group_key=COALESCE(?, baseline_group_key), duration_seconds=?
        WHERE id=?
        """,
        (status, db.now_iso(), message, current_group_key, baseline_group_key, duration, run_id),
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


def _archive_group(archive_dir: Path, group: SnapshotGroup) -> list[Path]:
    date_part = group.captured_at.strftime("%Y-%m-%d")
    time_part = group.captured_at.strftime("%H-%M")
    dest_dir = archive_dir / date_part / time_part
    dest_dir.mkdir(parents=True, exist_ok=True)
    moved: list[Path] = []
    for file in group.files:
        target = dest_dir / file.path.name
        if target.exists():
            target = dest_dir / f"{file.path.stem}_{db.now_iso().replace(':', '-')}{file.path.suffix}"
        shutil.move(str(file.path), str(target))
        moved.append(target)
    return moved


def _archive_and_refresh_baseline(
    paths: SlotPaths,
    source_folder: Path,
    baseline_group: SnapshotGroup,
    current_group: SnapshotGroup,
    run_id: int,
) -> tuple[list[Path], list[str]]:
    warnings: list[str] = []
    prepared = None
    try:
        prepared = prepare_baseline_mirror(paths.baseline_mirror, baseline_group, run_id)
    except BaselineMirrorError as exc:
        warnings.append(f"往前截图同步失败：{exc}")

    moved: list[Path] = []
    try:
        if baseline_group.folder.resolve() == source_folder.resolve():
            moved.extend(_archive_group(paths.archive, baseline_group))
        if current_group.folder.resolve() == source_folder.resolve():
            moved.extend(_archive_group(paths.archive, current_group))
    except Exception as exc:
        if prepared is not None:
            for warning in prepared.abort():
                exc.add_note(warning)
        raise

    if prepared is not None:
        try:
            warnings.extend(prepared.commit())
        except BaselineMirrorError as exc:
            warnings.append(f"往前截图同步失败：{exc}")
    return moved, warnings


def _select_comparison_groups(
    archive_root: Path,
    storage_name: str,
    run_date: date,
    source_folder: Path,
) -> tuple[SnapshotGroup, SnapshotGroup, date, date, bool]:
    """Select a consecutive comparison pair no more than one day behind the run date."""
    current_date = run_date
    current_group = find_group_for_date(
        archive_root,
        storage_name,
        current_date,
        source_folder=source_folder,
    )
    used_yesterday_fallback = False
    if current_group is None:
        current_date = run_date - timedelta(days=1)
        current_group = find_group_for_date(
            archive_root,
            storage_name,
            current_date,
            source_folder=source_folder,
        )
        used_yesterday_fallback = current_group is not None
    if current_group is None:
        raise RunError(
            "未找到当天或昨天的完整截图组"
            f"（允许日期：{run_date.isoformat()}、{(run_date - timedelta(days=1)).isoformat()}）："
            f"{source_folder}"
        )

    baseline_date = current_date - timedelta(days=1)
    baseline_group = find_group_for_date(
        archive_root,
        storage_name,
        baseline_date,
        source_folder=source_folder,
    )
    if baseline_group is None:
        raise RunError(
            f"已找到 {current_date.isoformat()} 的完整截图组，但未找到连续前一天"
            f"（{baseline_date.isoformat()}）的完整截图组：{source_folder}"
        )
    return current_group, baseline_group, current_date, baseline_date, used_yesterday_fallback


def _render_feishu_message(
    template: str | None,
    slot_name: str,
    generated_at: datetime | None = None,
) -> str:
    now = generated_at or datetime.now()
    message = (template or DEFAULT_FEISHU_MESSAGE_TEMPLATE).strip()
    replacements = {
        "{slot}": slot_name,
        "{date}": now.strftime("%Y-%m-%d"),
        "{time}": now.strftime("%H:%M"),
    }
    for placeholder, value in replacements.items():
        message = message.replace(placeholder, value)
    return message


def _send_feishu(
    slot_id: int,
    slot_name: str,
    artifacts: dict[str, Path],
    log_path: Path,
    message_template: str | None = None,
) -> dict[str, Any]:
    targets = db.fetch_all(
        """
        SELECT c.id AS chat_pk, c.name AS chat_name, c.chat_id, c.bot_id,
               b.name AS bot_name, b.app_id_env, b.app_secret_env
        FROM slot_feishu_chats sc
        JOIN feishu_chats c ON c.id=sc.chat_id
        JOIN feishu_bots b ON b.id=c.bot_id
        WHERE sc.slot_id=? AND c.enabled=1 AND b.enabled=1
        ORDER BY b.id, c.id
        """,
        (slot_id,),
    )
    if not targets:
        _append_log(log_path, "该时段未绑定启用的飞书群，跳过发送。")
        return {"success": 0, "failed": 0, "errors": []}

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for target in targets:
        grouped[int(target["bot_id"])].append(target)
    success = 0
    errors: list[str] = []
    report_files = [artifacts["deep_latest"], artifacts["summary_latest"]]
    title = _render_feishu_message(message_template, slot_name)
    for bot_targets in grouped.values():
        bot = bot_targets[0]
        try:
            client = FeishuClient.from_bot(bot)
            file_keys = [client.upload_file(path) for path in report_files]
        except Exception as exc:
            for target in bot_targets:
                errors.append(f"{bot['bot_name']} / {target['chat_name']}：{exc}")
            continue
        for target in bot_targets:
            try:
                client.send_text(title, target["chat_id"])
                for file_key in file_keys:
                    client.send_file(file_key, target["chat_id"])
                success += 1
            except Exception as exc:
                errors.append(f"{bot['bot_name']} / {target['chat_name']}：{exc}")
    for error in errors:
        _append_log(log_path, "飞书发送失败：" + error)
    _append_log(log_path, f"飞书发送完成：成功 {success}，失败 {len(errors)}。")
    return {"success": success, "failed": len(errors), "errors": errors}


def _completion_status(
    warnings: list[str],
    send_result: dict[str, Any],
) -> tuple[str, str]:
    messages = list(warnings)
    if send_result["failed"]:
        messages.append(
            f"飞书成功 {send_result['success']}，失败 {send_result['failed']}"
        )
    if messages:
        return "success_with_warning", "报告生成成功；" + "；".join(messages)
    return "success", "报告生成成功。"


def run_slot(
    slot_id: int,
    manual: bool = False,
    trigger_source: str | None = None,
    scheduled_for: str | None = None,
) -> None:
    source = trigger_source or ("manual" if manual else "scheduled")
    lock = _slot_locks[slot_id]
    if not lock.acquire(blocking=False):
        return
    log_path = CONFIG.logs_dir / f"run_{slot_id}_{db.now_iso().replace(':', '-')}.log"
    run_id: int | None = None
    try:
        run_id = _create_run(slot_id, log_path, source, scheduled_for)
        slot = db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))
        if not slot:
            raise RunError(f"时段不存在：{slot_id}")
        paths = slot_paths(str(slot["name"]), str(slot["folder_path"]))
        folder = paths.screenshots
        _append_log(log_path, f"开始运行 slot={slot['name']} folder={folder} source={source}")
        run_date = (
            datetime.fromisoformat(scheduled_for).date()
            if scheduled_for
            else datetime.now(ZoneInfo(CONFIG.timezone)).date()
        )
        (
            current_group,
            baseline_group,
            current_date,
            baseline_date,
            used_yesterday_fallback,
        ) = _select_comparison_groups(
            paths.archive.parent,
            paths.storage_name,
            run_date,
            folder,
        )
        if used_yesterday_fallback:
            _append_log(
                log_path,
                f"当天 {run_date.isoformat()} 截图尚未生成，使用最近的连续两天："
                f"{current_date.isoformat()} 对比 {baseline_date.isoformat()}。",
            )
        db.execute(
            "UPDATE runs SET current_group_key=?, baseline_group_key=? WHERE id=?",
            (current_group.group_key, baseline_group.group_key if baseline_group else None, run_id),
        )
        _record_snapshot(run_id, "current", current_group)
        _record_snapshot(run_id, "baseline", baseline_group)
        profile = _active_model_profile(slot)
        model = OpenAICompatibleVisionClient(profile)
        _append_log(log_path, "调用模型抽取当前截图组。")
        extraction_current = model.extract_group(current_group)
        _append_log(log_path, "调用模型抽取前一天截图组。")
        extraction_baseline = model.extract_group(baseline_group)
        analysis = build_analysis(extraction_current, extraction_baseline)
        _append_log(log_path, "渲染深度报告和总结报告。")
        artifacts = render_reports(slot, run_id, analysis, extraction_current, extraction_baseline)
        _record_artifacts(run_id, artifacts)
        moved, mirror_warnings = _archive_and_refresh_baseline(
            paths,
            folder,
            baseline_group,
            current_group,
            run_id,
        )
        if moved:
            _append_log(log_path, "已归档当前目录截图：" + ", ".join(str(path) for path in moved))
        if mirror_warnings:
            for warning in mirror_warnings:
                _append_log(log_path, warning)
        else:
            _append_log(log_path, f"已更新往前截图：{paths.baseline_mirror}")
        send_result = _send_feishu(
            slot_id,
            str(slot["name"]),
            artifacts,
            log_path,
            slot.get("feishu_message_template"),
        )
        status, message = _completion_status(mirror_warnings, send_result)
        if status == "success_with_warning":
            _append_log(log_path, message)
        _finish_run(run_id, status, message, current_group.group_key, baseline_group.group_key)
    except (RunError, ModelClientError, FeishuError, Exception) as exc:
        detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        _append_log(log_path, detail)
        if run_id is not None:
            _finish_run(run_id, "failed", str(exc))
    finally:
        lock.release()
