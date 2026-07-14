from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import database as db
from .config import CONFIG
from .credentials import mask_secret
from .model_client import OpenAICompatibleVisionClient
from .native_dialog import NativeDialogError, select_folder
from .runner import is_slot_running, run_slot
from .scheduler import scheduler_service
from .schemas import (
    FeishuBotIn,
    FeishuBotPatch,
    FeishuChatIn,
    FeishuChatPatch,
    FeishuTargetIn,
    ModelProfileIn,
    ModelProfilePatch,
    SlotIn,
    SlotPatch,
)
from .services import feishu_test_send, model_test_connectivity
from .snapshot_detector import inspect_snapshot_folder
from .slot_storage import (
    SlotStorageConflict,
    SlotStorageError,
    StorageMutation,
    ensure_slot_structure,
    find_slot_path_conflict,
    is_managed_screenshot_path,
    move_slot_structure,
    path_key,
    rewrite_manifest_paths,
    rewrite_path_prefix,
    slot_paths,
)
from .storage_setup import (
    MIGRATION, complete_setup, initialize_storage, inspect_legacy, open_location,
    setup_required, start_migration, storage_status,
)
from .desktop_state import exit_app, show_window, valid_token


MODEL_PRESETS = [
    {"id": "openai", "name": "OpenAI", "base_url": "https://api.openai.com/v1", "key_hint": "OPENAI_API_KEY"},
    {"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "key_hint": "DEEPSEEK_API_KEY"},
    {"id": "siliconflow", "name": "SiliconFlow", "base_url": "https://api.siliconflow.cn/v1", "key_hint": "SILICONFLOW_API_KEY"},
    {"id": "bailian", "name": "阿里云百炼", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "key_hint": "DASHSCOPE_API_KEY"},
    {"id": "custom", "name": "自定义 OpenAI 兼容服务", "base_url": "", "key_hint": "API_KEY"},
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_storage()
    db.init_db()
    if os.environ.get("PDD_REPORT_DISABLE_SCHEDULER") != "1" and not setup_required():
        scheduler_service.start()
    try:
        yield
    finally:
        scheduler_service.stop()


app = FastAPI(title="拼多多商品推广自动分析程序", lifespan=lifespan)
templates = Jinja2Templates(directory=str(CONFIG.app_dir / "templates"))
app.mount("/static", StaticFiles(directory=str(CONFIG.app_dir / "static")), name="static")


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "root": str(CONFIG.root_dir), "timezone": CONFIG.timezone}


def _local_request(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(403, "此操作仅允许本机访问")


@app.get("/api/system/storage")
def get_storage(request: Request) -> dict:
    _local_request(request)
    return storage_status()


@app.post("/api/system/open-location")
def api_open_location(request: Request, payload: dict) -> dict:
    _local_request(request)
    try:
        open_location(str(payload.get("key") or ""))
    except KeyError as exc:
        raise HTTPException(400, "未知存储位置") from exc
    except OSError as exc:
        raise HTTPException(400, f"无法打开目录：{exc}") from exc
    return {"ok": True}


@app.get("/api/setup/status")
def setup_status(request: Request) -> dict:
    _local_request(request)
    migration = MIGRATION.get()
    if migration.get("status") == "complete" and not scheduler_service.started and os.environ.get("PDD_REPORT_DISABLE_SCHEDULER") != "1":
        db.init_db()
        scheduler_service.start()
    return {"required": setup_required(), "migration": migration, "default_legacy": inspect_legacy(None)}


@app.post("/api/setup/inspect-legacy")
def setup_inspect_legacy(request: Request, payload: dict) -> dict:
    _local_request(request)
    return inspect_legacy(str(payload.get("path") or ""))


@app.post("/api/setup/migrate")
def setup_migrate(request: Request, payload: dict) -> dict:
    _local_request(request)
    if not setup_required():
        raise HTTPException(409, "首次设置已经完成")
    try:
        start_migration(str(payload.get("path") or ""))
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"started": True}


@app.get("/api/setup/migrate/status")
def setup_migration_status(request: Request) -> dict:
    _local_request(request)
    return MIGRATION.get()


@app.post("/api/setup/complete")
def setup_complete(request: Request) -> dict:
    _local_request(request)
    complete_setup("fresh")
    db.init_db()
    if not scheduler_service.started and os.environ.get("PDD_REPORT_DISABLE_SCHEDULER") != "1":
        scheduler_service.start()
    return {"ok": True}


@app.post("/api/desktop/show")
def desktop_show(request: Request) -> dict:
    _local_request(request)
    if not valid_token(request.headers.get("X-Desktop-Token")):
        raise HTTPException(403, "无效桌面会话")
    return {"shown": show_window()}


@app.post("/api/desktop/exit")
def desktop_exit(request: Request) -> dict:
    _local_request(request)
    if not valid_token(request.headers.get("X-Desktop-Token")):
        raise HTTPException(403, "无效桌面会话")
    return {"exiting": exit_app()}


def _validate_model(model_id: int | None) -> None:
    if model_id is not None and not db.fetch_one(
        "SELECT id FROM model_profiles WHERE id=? AND enabled=1", (model_id,)
    ):
        raise HTTPException(400, "指定模型不存在或已停用")


def _validate_chat_ids(chat_ids: list[int]) -> None:
    if not chat_ids:
        return
    marks = ",".join("?" for _ in chat_ids)
    rows = db.fetch_all(f"SELECT id FROM feishu_chats WHERE id IN ({marks})", tuple(chat_ids))
    if len({row["id"] for row in rows}) != len(set(chat_ids)):
        raise HTTPException(400, "包含不存在的飞书群")


def _sync_slot_relations(
    slot_id: int,
    run_times: list[str] | None,
    chat_ids: list[int] | None,
    conn: sqlite3.Connection | None = None,
) -> None:
    def execute(query: str, params: tuple = ()) -> None:
        if conn is None:
            db.execute(query, params)
        else:
            conn.execute(query, params)

    if run_times is not None:
        execute("DELETE FROM slot_schedules WHERE slot_id=?", (slot_id,))
        for run_time in run_times:
            execute(
                "INSERT INTO slot_schedules (slot_id, run_time, created_at) VALUES (?, ?, ?)",
                (slot_id, run_time, db.now_iso()),
            )
        execute("UPDATE slots SET run_time=? WHERE id=?", (run_times[0], slot_id))
    if chat_ids is not None:
        execute("DELETE FROM slot_feishu_chats WHERE slot_id=?", (slot_id,))
        for chat_id in sorted(set(chat_ids)):
            execute(
                "INSERT INTO slot_feishu_chats (slot_id, chat_id) VALUES (?, ?)",
                (slot_id, chat_id),
            )


def _validate_slot_storage(paths, exclude_slot_id: int | None = None) -> None:
    conflict = find_slot_path_conflict(
        paths,
        db.fetch_all("SELECT id, name, folder_path FROM slots"),
        exclude_slot_id=exclude_slot_id,
    )
    if conflict:
        slot, path = conflict
        raise HTTPException(409, f"目录已被任务“{slot['name']}”占用：{path}")


def _rollback_storage(mutation: StorageMutation | None) -> None:
    if mutation is None:
        return
    try:
        mutation.rollback()
    except SlotStorageError as exc:
        raise HTTPException(500, f"任务保存失败，且目录回滚不完整：{exc}") from exc


def _rewrite_slot_history_paths(
    conn: sqlite3.Connection,
    slot_id: int,
    replacements: list[tuple[Path, Path]],
) -> None:
    if not replacements:
        return
    artifacts = conn.execute(
        """
        SELECT a.id, a.path FROM artifacts a
        JOIN runs r ON r.id=a.run_id WHERE r.slot_id=?
        """,
        (slot_id,),
    ).fetchall()
    for artifact in artifacts:
        updated = rewrite_path_prefix(str(artifact["path"]), replacements)
        if updated != artifact["path"]:
            conn.execute("UPDATE artifacts SET path=? WHERE id=?", (updated, artifact["id"]))

    snapshots = conn.execute(
        """
        SELECT s.id, s.folder_path, s.file_manifest_json FROM snapshots s
        JOIN runs r ON r.id=s.run_id WHERE r.slot_id=?
        """,
        (slot_id,),
    ).fetchall()
    for snapshot in snapshots:
        folder_path = rewrite_path_prefix(str(snapshot["folder_path"]), replacements)
        manifest = rewrite_manifest_paths(str(snapshot["file_manifest_json"]), replacements)
        if folder_path != snapshot["folder_path"] or manifest != snapshot["file_manifest_json"]:
            conn.execute(
                "UPDATE snapshots SET folder_path=?, file_manifest_json=? WHERE id=?",
                (folder_path, manifest, snapshot["id"]),
            )


def _serialize_slot(row: dict) -> dict:
    result = dict(row)
    result["run_times"] = [
        item["run_time"]
        for item in db.fetch_all(
            "SELECT run_time FROM slot_schedules WHERE slot_id=? ORDER BY run_time", (row["id"],)
        )
    ]
    result["feishu_chat_ids"] = [
        item["chat_id"]
        for item in db.fetch_all(
            "SELECT chat_id FROM slot_feishu_chats WHERE slot_id=? ORDER BY chat_id", (row["id"],)
        )
    ]
    result["next_run"] = scheduler_service.next_run_for_slot(int(row["id"]))
    result["last_run"] = db.fetch_one(
        "SELECT id, status, started_at, finished_at FROM runs WHERE slot_id=? ORDER BY id DESC LIMIT 1",
        (row["id"],),
    )
    if row.get("model_profile_id"):
        model = db.fetch_one("SELECT name FROM model_profiles WHERE id=?", (row["model_profile_id"],))
        result["model_profile_name"] = model["name"] if model else None
    else:
        result["model_profile_name"] = None
    return result


@app.get("/api/slots")
def list_slots() -> list[dict]:
    return [_serialize_slot(row) for row in db.fetch_all("SELECT * FROM slots ORDER BY run_time, name")]


@app.post("/api/slots")
def create_slot(slot: SlotIn) -> dict:
    name = slot.name.strip()
    if not name:
        raise HTTPException(400, "时段名称不能为空")
    _validate_model(slot.model_profile_id)
    _validate_chat_ids(slot.feishu_chat_ids)
    try:
        paths = slot_paths(name, slot.folder_path)
        _validate_slot_storage(paths)
        mutation = ensure_slot_structure(paths)
    except SlotStorageConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, SlotStorageError) as exc:
        raise HTTPException(400, str(exc)) from exc

    timestamp = db.now_iso()
    try:
        with db.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO slots
                  (name, folder_path, run_time, enabled, model_profile_id, feishu_message_template, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name, str(paths.screenshots), slot.run_times[0], int(slot.enabled),
                    slot.model_profile_id, slot.feishu_message_template, timestamp, timestamp,
                ),
            )
            slot_id = int(cursor.lastrowid)
            _sync_slot_relations(
                slot_id,
                slot.run_times,
                slot.feishu_chat_ids,
                conn=conn,
            )
    except sqlite3.IntegrityError as exc:
        _rollback_storage(mutation)
        raise HTTPException(400, f"时段名称已存在：{name}") from exc
    except Exception:
        _rollback_storage(mutation)
        raise
    scheduler_service.refresh()
    return _serialize_slot(db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,)))


@app.patch("/api/slots/{slot_id}")
def update_slot(slot_id: int, patch: SlotPatch) -> dict:
    current = db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))
    if not current:
        raise HTTPException(404, "时段不存在")
    data = patch.model_dump(exclude_unset=True)
    run_times = data.pop("run_times", None)
    data.pop("run_time", None)
    chat_ids = data.pop("feishu_chat_ids", None)
    if "model_profile_id" in data:
        _validate_model(data["model_profile_id"])
    if chat_ids is not None:
        _validate_chat_ids(chat_ids)
    if "name" in data:
        data["name"] = str(data["name"] or "").strip()
        if not data["name"]:
            raise HTTPException(400, "时段名称不能为空")

    old_name = str(current["name"])
    new_name = str(data.get("name") or old_name)
    name_changed = new_name != old_name
    folder_supplied = "folder_path" in data
    try:
        old_paths = slot_paths(old_name, str(current["folder_path"]))
        old_screenshot_is_managed = is_managed_screenshot_path(old_name, str(current["folder_path"]))
        desired_folder = data.get("folder_path") if folder_supplied else current["folder_path"]
        if name_changed and old_screenshot_is_managed:
            supplied_is_old_path = folder_supplied and desired_folder and (
                path_key(slot_paths(old_name, desired_folder).screenshots)
                == path_key(old_paths.screenshots)
            )
            if not folder_supplied or not desired_folder or supplied_is_old_path:
                desired_folder = None
        new_paths = slot_paths(new_name, desired_folder)
        move_screenshots = name_changed and old_screenshot_is_managed and (
            path_key(new_paths.screenshots) == path_key(slot_paths(new_name).screenshots)
        )
        _validate_slot_storage(new_paths, exclude_slot_id=slot_id)
        if name_changed:
            mutation = move_slot_structure(old_paths, new_paths, move_screenshots)
        elif folder_supplied:
            mutation = ensure_slot_structure(new_paths)
        else:
            mutation = None
    except SlotStorageConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, SlotStorageError) as exc:
        raise HTTPException(400, str(exc)) from exc

    if name_changed or folder_supplied:
        data["folder_path"] = str(new_paths.screenshots)

    fields, params = [], []
    for key, value in data.items():
        fields.append(f"{key}=?")
        params.append(int(value) if key == "enabled" else value)
    replacements: list[tuple[Path, Path]] = []
    if name_changed:
        replacements = [
            (old_paths.archive, new_paths.archive),
            (old_paths.reports, new_paths.reports),
        ]
        if move_screenshots:
            replacements.insert(0, (old_paths.screenshots, new_paths.screenshots))
        replacements = [
            (source, target)
            for source, target in replacements
            if path_key(source) != path_key(target)
        ]
    try:
        with db.connect() as conn:
            if fields:
                fields.append("updated_at=?")
                params.extend([db.now_iso(), slot_id])
                conn.execute(f"UPDATE slots SET {', '.join(fields)} WHERE id=?", tuple(params))
            _sync_slot_relations(slot_id, run_times, chat_ids, conn=conn)
            _rewrite_slot_history_paths(conn, slot_id, replacements)
    except sqlite3.IntegrityError as exc:
        _rollback_storage(mutation)
        raise HTTPException(400, "时段名称已存在") from exc
    except Exception:
        _rollback_storage(mutation)
        raise
    scheduler_service.refresh()
    return _serialize_slot(db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,)))


@app.delete("/api/slots/{slot_id}")
def delete_slot(slot_id: int) -> dict:
    if db.fetch_one("SELECT id FROM runs WHERE slot_id=? LIMIT 1", (slot_id,)):
        raise HTTPException(409, "该时段已有运行记录，请停用而不是删除")
    if not db.fetch_one("SELECT id FROM slots WHERE id=?", (slot_id,)):
        raise HTTPException(404, "时段不存在")
    db.execute("DELETE FROM slots WHERE id=?", (slot_id,))
    scheduler_service.refresh()
    return {"ok": True}


@app.post("/api/slots/{slot_id}/run")
def run_slot_now(slot_id: int, background_tasks: BackgroundTasks) -> dict:
    if not db.fetch_one("SELECT id FROM slots WHERE id=?", (slot_id,)):
        raise HTTPException(404, "时段不存在")
    recent_cutoff = (datetime.now() - timedelta(hours=6)).replace(microsecond=0).isoformat()
    if is_slot_running(slot_id) or db.fetch_one(
        "SELECT id FROM runs WHERE slot_id=? AND status='running' AND started_at>=? LIMIT 1",
        (slot_id, recent_cutoff),
    ):
        raise HTTPException(409, "该时段正在运行，请勿重复提交")
    background_tasks.add_task(run_slot, slot_id, True)
    return {"queued": True}


@app.get("/api/folders/inspect")
def inspect_folder(path: str = Query(..., min_length=1)) -> dict:
    try:
        return inspect_snapshot_folder(Path(path).expanduser().resolve())
    except OSError as exc:
        raise HTTPException(400, f"无法检查目录：{exc}") from exc


@app.post("/api/system/select-folder")
def choose_folder(request: Request, payload: dict | None = None) -> dict:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(403, "文件夹选择仅允许本机访问")
    try:
        selected = select_folder(str((payload or {}).get("initial_path") or "") or None)
    except NativeDialogError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"selected": bool(selected), "path": selected}


def _mask_model(row: dict) -> dict:
    result = dict(row)
    result["api_key_display"] = mask_secret(str(row.get("api_key_env") or ""))
    result["api_key_env"] = result["api_key_display"]
    return result


@app.get("/api/model-presets")
def model_presets() -> list[dict]:
    return MODEL_PRESETS


@app.get("/api/model-profiles")
def list_model_profiles() -> list[dict]:
    return [_mask_model(row) for row in db.fetch_all("SELECT * FROM model_profiles ORDER BY is_default DESC, id")]


@app.post("/api/model-profiles")
def create_model_profile(profile: ModelProfileIn) -> dict:
    timestamp = db.now_iso()
    try:
        profile_id = db.insert_and_get_id(
            """
            INSERT INTO model_profiles
              (name, provider, base_url, model, api_key_env, enabled, is_default,
               timeout_seconds, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (profile.name, profile.provider, profile.base_url.rstrip("/"), profile.model,
             profile.api_key_env, int(profile.enabled or profile.is_default), int(profile.is_default),
             profile.timeout_seconds, timestamp, timestamp),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(400, "模型配置名称已存在") from exc
    if profile.is_default:
        db.execute("UPDATE model_profiles SET is_default=(id=?)", (profile_id,))
    return _mask_model(db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,)))


@app.patch("/api/model-profiles/{profile_id}")
def update_model_profile(profile_id: int, patch: ModelProfilePatch) -> dict:
    current = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not current:
        raise HTTPException(404, "模型配置不存在")
    data = patch.model_dump(exclude_unset=True)
    if current["is_default"] and data.get("enabled") is False:
        raise HTTPException(409, "默认模型不能直接停用，请先设置其他默认模型")
    if current["is_default"] and data.get("is_default") is False:
        raise HTTPException(409, "默认模型不能直接取消，请将其他模型设为默认")
    fields, params = [], []
    for key, value in data.items():
        if key == "base_url" and value:
            value = value.rstrip("/")
        fields.append(f"{key}=?")
        params.append(int(value) if key in {"enabled", "is_default"} else value)
    if fields:
        fields.append("updated_at=?")
        params.extend([db.now_iso(), profile_id])
        try:
            db.execute(f"UPDATE model_profiles SET {', '.join(fields)} WHERE id=?", tuple(params))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "模型配置名称已存在") from exc
    if data.get("is_default"):
        db.execute("UPDATE model_profiles SET is_default=(id=?)", (profile_id,))
        db.execute("UPDATE model_profiles SET enabled=1 WHERE id=?", (profile_id,))
    return _mask_model(db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,)))


@app.post("/api/model-profiles/{profile_id}/default")
def set_default_model(profile_id: int) -> dict:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not profile:
        raise HTTPException(404, "模型配置不存在")
    db.execute("UPDATE model_profiles SET is_default=(id=?), enabled=CASE WHEN id=? THEN 1 ELSE enabled END", (profile_id, profile_id))
    return _mask_model(db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,)))


@app.delete("/api/model-profiles/{profile_id}")
def delete_model_profile(profile_id: int) -> dict:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not profile:
        raise HTTPException(404, "模型配置不存在")
    if profile["is_default"]:
        raise HTTPException(409, "默认模型不能删除，请先设置其他默认模型")
    if db.fetch_one("SELECT id FROM slots WHERE model_profile_id=? LIMIT 1", (profile_id,)):
        raise HTTPException(409, "模型正被时段使用，请先解除绑定")
    db.execute("DELETE FROM model_profiles WHERE id=?", (profile_id,))
    return {"ok": True}


@app.post("/api/model-profiles/{profile_id}/test")
def test_model_profile(profile_id: int) -> dict:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not profile:
        raise HTTPException(404, "模型配置不存在")
    try:
        return model_test_connectivity(profile)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/model-profiles/{profile_id}/models")
def fetch_remote_models(profile_id: int) -> dict:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not profile:
        raise HTTPException(404, "模型配置不存在")
    try:
        models = OpenAICompatibleVisionClient(profile).list_models()
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"models": models, "count": len(models)}


def _mask_bot(row: dict) -> dict:
    result = dict(row)
    result["app_id_display"] = mask_secret(str(row.get("app_id_env") or ""))
    result["app_secret_display"] = mask_secret(str(row.get("app_secret_env") or ""))
    result["app_id_env"] = result["app_id_display"]
    result["app_secret_env"] = result["app_secret_display"]
    return result


@app.get("/api/feishu-bots")
def list_feishu_bots() -> list[dict]:
    return [_mask_bot(row) for row in db.fetch_all("SELECT * FROM feishu_bots ORDER BY id")]


@app.post("/api/feishu-bots")
def create_feishu_bot(bot: FeishuBotIn) -> dict:
    timestamp = db.now_iso()
    try:
        bot_id = db.insert_and_get_id(
            """
            INSERT INTO feishu_bots (name, app_id_env, app_secret_env, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (bot.name.strip(), bot.app_id_env.strip(), bot.app_secret_env.strip(), int(bot.enabled), timestamp, timestamp),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(400, "机器人名称已存在") from exc
    return _mask_bot(db.fetch_one("SELECT * FROM feishu_bots WHERE id=?", (bot_id,)))


@app.patch("/api/feishu-bots/{bot_id}")
def update_feishu_bot(bot_id: int, patch: FeishuBotPatch) -> dict:
    if not db.fetch_one("SELECT id FROM feishu_bots WHERE id=?", (bot_id,)):
        raise HTTPException(404, "机器人不存在")
    data = patch.model_dump(exclude_unset=True)
    fields, params = [], []
    for key, value in data.items():
        fields.append(f"{key}=?")
        params.append(int(value) if key == "enabled" else str(value).strip())
    if fields:
        fields.append("updated_at=?")
        params.extend([db.now_iso(), bot_id])
        try:
            db.execute(f"UPDATE feishu_bots SET {', '.join(fields)} WHERE id=?", tuple(params))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "机器人名称已存在") from exc
    return _mask_bot(db.fetch_one("SELECT * FROM feishu_bots WHERE id=?", (bot_id,)))


@app.delete("/api/feishu-bots/{bot_id}")
def delete_feishu_bot(bot_id: int) -> dict:
    if db.fetch_one("SELECT id FROM feishu_chats WHERE bot_id=? LIMIT 1", (bot_id,)):
        raise HTTPException(409, "机器人下仍有群，请先删除或迁移群")
    if not db.fetch_one("SELECT id FROM feishu_bots WHERE id=?", (bot_id,)):
        raise HTTPException(404, "机器人不存在")
    db.execute("DELETE FROM feishu_bots WHERE id=?", (bot_id,))
    return {"ok": True}


@app.post("/api/feishu-bots/{bot_id}/test")
def test_feishu_bot(bot_id: int) -> dict:
    bot = db.fetch_one("SELECT * FROM feishu_bots WHERE id=?", (bot_id,))
    chat = db.fetch_one("SELECT chat_id FROM feishu_chats WHERE bot_id=? ORDER BY id LIMIT 1", (bot_id,))
    if not bot:
        raise HTTPException(404, "机器人不存在")
    if not chat:
        raise HTTPException(400, "请先为机器人添加至少一个群")
    try:
        return feishu_test_send({**bot, "chat_id": chat["chat_id"]})
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/feishu-chats")
def list_feishu_chats() -> list[dict]:
    return db.fetch_all(
        """
        SELECT c.*, b.name AS bot_name, b.enabled AS bot_enabled
        FROM feishu_chats c JOIN feishu_bots b ON b.id=c.bot_id ORDER BY b.id, c.id
        """
    )


@app.post("/api/feishu-chats")
def create_feishu_chat(chat: FeishuChatIn) -> dict:
    if not db.fetch_one("SELECT id FROM feishu_bots WHERE id=?", (chat.bot_id,)):
        raise HTTPException(400, "所属机器人不存在")
    timestamp = db.now_iso()
    try:
        chat_pk = db.insert_and_get_id(
            """
            INSERT INTO feishu_chats (bot_id, name, chat_id, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (chat.bot_id, chat.name.strip(), chat.chat_id.strip(), int(chat.enabled), timestamp, timestamp),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(400, "该机器人下的群名称或 chat_id 已存在") from exc
    return db.fetch_one("SELECT * FROM feishu_chats WHERE id=?", (chat_pk,))


@app.patch("/api/feishu-chats/{chat_pk}")
def update_feishu_chat(chat_pk: int, patch: FeishuChatPatch) -> dict:
    if not db.fetch_one("SELECT id FROM feishu_chats WHERE id=?", (chat_pk,)):
        raise HTTPException(404, "飞书群不存在")
    data = patch.model_dump(exclude_unset=True)
    if data.get("bot_id") and not db.fetch_one("SELECT id FROM feishu_bots WHERE id=?", (data["bot_id"],)):
        raise HTTPException(400, "所属机器人不存在")
    fields, params = [], []
    for key, value in data.items():
        fields.append(f"{key}=?")
        params.append(int(value) if key == "enabled" else value)
    if fields:
        fields.append("updated_at=?")
        params.extend([db.now_iso(), chat_pk])
        try:
            db.execute(f"UPDATE feishu_chats SET {', '.join(fields)} WHERE id=?", tuple(params))
        except sqlite3.IntegrityError as exc:
            raise HTTPException(400, "该机器人下的群名称或 chat_id 已存在") from exc
    return db.fetch_one("SELECT * FROM feishu_chats WHERE id=?", (chat_pk,))


@app.delete("/api/feishu-chats/{chat_pk}")
def delete_feishu_chat(chat_pk: int) -> dict:
    if db.fetch_one("SELECT slot_id FROM slot_feishu_chats WHERE chat_id=? LIMIT 1", (chat_pk,)):
        raise HTTPException(409, "飞书群正被时段使用，请先解除绑定")
    if not db.fetch_one("SELECT id FROM feishu_chats WHERE id=?", (chat_pk,)):
        raise HTTPException(404, "飞书群不存在")
    db.execute("DELETE FROM feishu_chats WHERE id=?", (chat_pk,))
    return {"ok": True}


@app.post("/api/feishu-chats/{chat_pk}/test")
def test_feishu_chat(chat_pk: int) -> dict:
    target = db.fetch_one(
        """
        SELECT c.chat_id, b.app_id_env, b.app_secret_env
        FROM feishu_chats c JOIN feishu_bots b ON b.id=c.bot_id WHERE c.id=?
        """,
        (chat_pk,),
    )
    if not target:
        raise HTTPException(404, "飞书群不存在")
    try:
        return feishu_test_send(target)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


# Legacy endpoints remain readable/writable for one release.
@app.get("/api/feishu-targets")
def list_legacy_feishu_targets() -> list[dict]:
    rows = db.fetch_all("SELECT * FROM feishu_targets ORDER BY id")
    for row in rows:
        row["app_id_display"] = mask_secret(str(row.get("app_id_env") or ""))
        row["app_secret_display"] = mask_secret(str(row.get("app_secret_env") or ""))
        row["app_id_env"] = row["app_id_display"]
        row["app_secret_env"] = row["app_secret_display"]
    return rows


@app.post("/api/feishu-targets")
def create_legacy_feishu_target(target: FeishuTargetIn) -> dict:
    timestamp = db.now_iso()
    existing = db.fetch_one("SELECT id FROM feishu_targets WHERE name=?", (target.name,))
    if existing:
        db.execute(
            "UPDATE feishu_targets SET app_id_env=?, app_secret_env=?, chat_id=?, enabled=?, updated_at=? WHERE id=?",
            (target.app_id_env, target.app_secret_env, target.chat_id, int(target.enabled), timestamp, existing["id"]),
        )
        target_id = existing["id"]
    else:
        target_id = db.insert_and_get_id(
            """
            INSERT INTO feishu_targets (name, app_id_env, app_secret_env, chat_id, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (target.name, target.app_id_env, target.app_secret_env, target.chat_id, int(target.enabled), timestamp, timestamp),
        )
    row = db.fetch_one("SELECT * FROM feishu_targets WHERE id=?", (target_id,))
    row["app_id_env"] = mask_secret(str(row["app_id_env"]))
    row["app_secret_env"] = mask_secret(str(row["app_secret_env"]))
    return row


@app.post("/api/feishu-targets/{target_id}/test")
def test_legacy_feishu(target_id: int) -> dict:
    target = db.fetch_one("SELECT * FROM feishu_targets WHERE id=?", (target_id,))
    if not target:
        raise HTTPException(404, "飞书目标不存在")
    try:
        return feishu_test_send(target)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/scheduler/status")
def scheduler_status() -> dict:
    return scheduler_service.status()


@app.get("/api/dashboard")
def dashboard() -> dict:
    status = scheduler_service.status()
    default_model = db.fetch_one(
        "SELECT id, name, model FROM model_profiles WHERE enabled=1 AND is_default=1 LIMIT 1"
    )
    target_count = db.fetch_one(
        """
        SELECT COUNT(*) AS count FROM feishu_chats c JOIN feishu_bots b ON b.id=c.bot_id
        WHERE c.enabled=1 AND b.enabled=1
        """
    )
    return {
        **status,
        "default_model": default_model,
        "feishu_target_count": target_count["count"] if target_count else 0,
        "latest_run": db.fetch_one(
            """
            SELECT r.*, s.name AS slot_name FROM runs r JOIN slots s ON s.id=r.slot_id
            ORDER BY r.id DESC LIMIT 1
            """
        ),
    }


@app.get("/api/runs")
def list_runs() -> list[dict]:
    return db.fetch_all(
        """
        SELECT runs.*, slots.name AS slot_name
        FROM runs JOIN slots ON runs.slot_id=slots.id
        ORDER BY runs.id DESC LIMIT 100
        """
    )


@app.get("/api/runs/{run_id}")
def get_run(run_id: int) -> dict:
    run = db.fetch_one(
        "SELECT runs.*, slots.name AS slot_name FROM runs JOIN slots ON slots.id=runs.slot_id WHERE runs.id=?",
        (run_id,),
    )
    if not run:
        raise HTTPException(404, "运行记录不存在")
    run["snapshots"] = db.fetch_all("SELECT * FROM snapshots WHERE run_id=? ORDER BY role", (run_id,))
    run["artifacts"] = db.fetch_all("SELECT * FROM artifacts WHERE run_id=? ORDER BY kind", (run_id,))
    log_path = Path(run["log_path"]) if run.get("log_path") else None
    if log_path and log_path.exists():
        run["log_tail"] = log_path.read_text(encoding="utf-8", errors="replace")[-12000:]
    else:
        run["log_tail"] = ""
    return run


@app.get("/reports/{path:path}")
def serve_report(path: str) -> FileResponse:
    target = (CONFIG.reports_dir / path).resolve()
    reports_root = CONFIG.reports_dir.resolve()
    if reports_root not in target.parents and target != reports_root:
        raise HTTPException(403, "invalid path")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "report not found")
    return FileResponse(target)
