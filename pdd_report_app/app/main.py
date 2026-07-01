from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import database as db
from .config import CONFIG
from .runner import RunError, run_slot
from .scheduler import scheduler_service
from .schemas import FeishuTargetIn, ModelProfileIn, SlotIn, SlotPatch
from .credentials import mask_secret
from .services import feishu_test_send, model_test_connectivity


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    if os.environ.get("PDD_REPORT_DISABLE_SCHEDULER") != "1":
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
def health() -> dict[str, str]:
    return {"status": "ok", "root": str(CONFIG.root_dir)}


@app.get("/api/slots")
def list_slots() -> list[dict]:
    return db.fetch_all("SELECT * FROM slots ORDER BY run_time, name")


def _resolve_slot_folder(name: str, folder_path: str | None) -> str:
    raw = (folder_path or "").strip()
    safe_name = re.sub(r'[<>:"/\\|?*]+', "_", name).strip(" .") or "slot"
    path = Path(raw) if raw else CONFIG.root_dir / safe_name
    if not path.is_absolute():
        path = CONFIG.root_dir / path
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(400, f"无法创建文件夹：{path}。请检查路径是否包含 Windows 不允许的字符。") from exc
    return str(path.resolve())


@app.post("/api/slots")
def create_slot(slot: SlotIn) -> dict:
    timestamp = db.now_iso()
    name = slot.name.strip()
    if not name:
        raise HTTPException(400, "时段名称不能为空")
    folder_path = _resolve_slot_folder(name, slot.folder_path)
    try:
        slot_id = db.insert_and_get_id(
            """
            INSERT INTO slots (name, folder_path, run_time, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name, folder_path, slot.run_time, int(slot.enabled), timestamp, timestamp),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(400, f"时段名称已存在：{name}") from exc
    scheduler_service.refresh()
    return db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))


@app.patch("/api/slots/{slot_id}")
def update_slot(slot_id: int, patch: SlotPatch) -> dict:
    current = db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))
    if not current:
        raise HTTPException(404, "slot not found")
    data = patch.model_dump(exclude_unset=True)
    if not data:
        return current
    fields = []
    params = []
    for key, value in data.items():
        if key == "name" and value is not None:
            value = str(value).strip()
            if not value:
                raise HTTPException(400, "时段名称不能为空")
        if key == "folder_path":
            value = _resolve_slot_folder(str(data.get("name") or current["name"]), value)
        fields.append(f"{key}=?")
        params.append(int(value) if key == "enabled" else value)
    fields.append("updated_at=?")
    params.append(db.now_iso())
    params.append(slot_id)
    try:
        db.execute(f"UPDATE slots SET {', '.join(fields)} WHERE id=?", tuple(params))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(400, "时段名称已存在") from exc
    scheduler_service.refresh()
    return db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,))


@app.post("/api/slots/{slot_id}/run")
def run_slot_now(slot_id: int, background_tasks: BackgroundTasks) -> dict:
    if not db.fetch_one("SELECT * FROM slots WHERE id=?", (slot_id,)):
        raise HTTPException(404, "slot not found")
    background_tasks.add_task(run_slot, slot_id, True)
    return {"queued": True}


@app.get("/api/model-profiles")
def list_model_profiles() -> list[dict]:
    rows = db.fetch_all("SELECT * FROM model_profiles ORDER BY id")
    for row in rows:
        row["api_key_display"] = mask_secret(str(row.get("api_key_env") or ""))
    return rows


@app.post("/api/model-profiles")
def upsert_model_profile(profile: ModelProfileIn) -> dict:
    timestamp = db.now_iso()
    existing = db.fetch_one("SELECT * FROM model_profiles WHERE name=?", (profile.name,))
    if existing:
        db.execute(
            """
            UPDATE model_profiles
            SET base_url=?, model=?, api_key_env=?, enabled=?, timeout_seconds=?, updated_at=?
            WHERE id=?
            """,
            (
                profile.base_url,
                profile.model,
                profile.api_key_env,
                int(profile.enabled),
                profile.timeout_seconds,
                timestamp,
                existing["id"],
            ),
        )
        profile_id = existing["id"]
    else:
        profile_id = db.insert_and_get_id(
            """
            INSERT INTO model_profiles
              (name, provider, base_url, model, api_key_env, enabled, timeout_seconds, created_at, updated_at)
            VALUES (?, 'openai_compatible', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                profile.name,
                profile.base_url,
                profile.model,
                profile.api_key_env,
                int(profile.enabled),
                profile.timeout_seconds,
                timestamp,
                timestamp,
            ),
        )
    if profile.enabled:
        db.execute("UPDATE model_profiles SET enabled=0 WHERE id<>?", (profile_id,))
    row = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    row["api_key_display"] = mask_secret(str(row.get("api_key_env") or ""))
    return row


@app.post("/api/model-profiles/{profile_id}/test")
def test_model_profile(profile_id: int) -> dict:
    profile = db.fetch_one("SELECT * FROM model_profiles WHERE id=?", (profile_id,))
    if not profile:
        raise HTTPException(404, "model profile not found")
    try:
        return model_test_connectivity(profile)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/feishu-targets")
def list_feishu_targets() -> list[dict]:
    rows = db.fetch_all("SELECT * FROM feishu_targets ORDER BY id")
    for row in rows:
        row["app_id_display"] = mask_secret(str(row.get("app_id_env") or ""))
        row["app_secret_display"] = mask_secret(str(row.get("app_secret_env") or ""))
    return rows


@app.post("/api/feishu-targets")
def upsert_feishu_target(target: FeishuTargetIn) -> dict:
    timestamp = db.now_iso()
    existing = db.fetch_one("SELECT * FROM feishu_targets WHERE name=?", (target.name,))
    if existing:
        db.execute(
            """
            UPDATE feishu_targets
            SET app_id_env=?, app_secret_env=?, chat_id=?, enabled=?, updated_at=?
            WHERE id=?
            """,
            (
                target.app_id_env,
                target.app_secret_env,
                target.chat_id,
                int(target.enabled),
                timestamp,
                existing["id"],
            ),
        )
        target_id = existing["id"]
    else:
        target_id = db.insert_and_get_id(
            """
            INSERT INTO feishu_targets
              (name, app_id_env, app_secret_env, chat_id, enabled, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                target.name,
                target.app_id_env,
                target.app_secret_env,
                target.chat_id,
                int(target.enabled),
                timestamp,
                timestamp,
            ),
        )
    if target.enabled:
        db.execute("UPDATE feishu_targets SET enabled=0 WHERE id<>?", (target_id,))
    row = db.fetch_one("SELECT * FROM feishu_targets WHERE id=?", (target_id,))
    row["app_id_display"] = mask_secret(str(row.get("app_id_env") or ""))
    row["app_secret_display"] = mask_secret(str(row.get("app_secret_env") or ""))
    return row


@app.post("/api/feishu-targets/{target_id}/test")
def test_feishu(target_id: int) -> dict:
    target = db.fetch_one("SELECT * FROM feishu_targets WHERE id=?", (target_id,))
    if not target:
        raise HTTPException(404, "feishu target not found")
    return feishu_test_send(target)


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
    run = db.fetch_one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise HTTPException(404, "run not found")
    run["snapshots"] = db.fetch_all("SELECT * FROM snapshots WHERE run_id=? ORDER BY role", (run_id,))
    run["artifacts"] = db.fetch_all("SELECT * FROM artifacts WHERE run_id=? ORDER BY kind", (run_id,))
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
