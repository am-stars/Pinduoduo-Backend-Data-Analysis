from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import database as db
from app import main as main_module
from app import runner as runner_module
from app import scheduler as scheduler_module
from app.config import AppConfig


def make_config(tmp_path: Path) -> AppConfig:
    data_dir = tmp_path / "app-data"
    return AppConfig(
        root_dir=tmp_path,
        app_dir=main_module.CONFIG.app_dir,
        data_dir=data_dir,
        database_path=data_dir / "app.db",
        archive_dir=tmp_path / "archive",
        reports_dir=tmp_path / "reports",
        logs_dir=data_dir / "logs",
    )


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = make_config(tmp_path)
    monkeypatch.setattr(db, "CONFIG", config)
    monkeypatch.setattr(main_module, "CONFIG", config)
    monkeypatch.setattr(scheduler_module, "CONFIG", config)
    with TestClient(main_module.app) as client:
        yield client, config


def test_legacy_database_migrates_without_losing_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = make_config(tmp_path)
    monkeypatch.setattr(db, "CONFIG", config)
    db.ensure_dirs()
    timestamp = db.now_iso()
    with sqlite3.connect(config.database_path) as conn:
        conn.executescript(db.SCHEMA)
        conn.execute(
            "INSERT INTO slots (name, folder_path, run_time, enabled, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)",
            ("旧时段", str(tmp_path / "legacy"), "08:30", timestamp, timestamp),
        )
        conn.execute(
            """
            INSERT INTO model_profiles
              (name, provider, base_url, model, api_key_env, enabled, timeout_seconds, created_at, updated_at)
            VALUES ('旧模型', 'openai_compatible', 'https://example.test/v1', 'vision', 'MODEL_KEY', 1, 120, ?, ?)
            """,
            (timestamp, timestamp),
        )
        conn.execute(
            """
            INSERT INTO feishu_targets
              (name, app_id_env, app_secret_env, chat_id, enabled, created_at, updated_at)
            VALUES ('旧飞书', 'APP_ID', 'APP_SECRET', 'oc_legacy', 1, ?, ?)
            """,
            (timestamp, timestamp),
        )
    db.init_db()
    assert db.fetch_one("PRAGMA user_version")["user_version"] == db.SCHEMA_VERSION
    assert db.fetch_one("SELECT COUNT(*) AS count FROM slots")["count"] == 1
    assert db.fetch_one("SELECT run_time FROM slot_schedules")["run_time"] == "08:30"
    assert db.fetch_one("SELECT is_default FROM model_profiles WHERE name='旧模型'")["is_default"] == 1
    assert db.fetch_one("SELECT COUNT(*) AS count FROM feishu_bots")["count"] == 1
    assert db.fetch_one("SELECT COUNT(*) AS count FROM feishu_chats")["count"] == 1
    assert db.fetch_one("SELECT COUNT(*) AS count FROM slot_feishu_chats")["count"] == 1
    assert db.fetch_one("SELECT feishu_message_template FROM slots")["feishu_message_template"] == "拼多多商品推广报告已生成：{slot}"


def test_multi_schedule_model_and_feishu_bindings(isolated_client) -> None:
    client, config = isolated_client
    model = client.post(
        "/api/model-profiles",
        json={
            "name": "图片模型", "provider": "custom", "base_url": "https://example.test/v1",
            "model": "vision-model", "api_key_env": "sk-super-secret-value", "enabled": True,
            "is_default": True, "timeout_seconds": 90,
        },
    )
    assert model.status_code == 200
    model_body = model.json()
    assert "sk-super-secret-value" not in model_body["api_key_env"]

    bot = client.post(
        "/api/feishu-bots",
        json={"name": "运营机器人", "app_id_env": "FEISHU_APP_ID", "app_secret_env": "FEISHU_APP_SECRET", "enabled": True},
    ).json()
    chat = client.post(
        "/api/feishu-chats",
        json={"bot_id": bot["id"], "name": "运营群", "chat_id": "oc_test", "enabled": True},
    ).json()
    folder = config.root_dir / "screenshots"
    response = client.post(
        "/api/slots",
        json={
            "name": "多时段任务", "folder_path": str(folder),
            "run_times": ["16.00", "08:30", "08:30"], "enabled": True,
            "model_profile_id": model_body["id"], "feishu_chat_ids": [chat["id"]],
            "feishu_message_template": "今日 {slot} 报告已就绪（{date} {time}）",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["run_times"] == ["08:30", "16:00"]
    assert body["feishu_chat_ids"] == [chat["id"]]
    assert body["model_profile_id"] == model_body["id"]
    assert body["feishu_message_template"] == "今日 {slot} 报告已就绪（{date} {time}）"
    assert client.delete(f"/api/model-profiles/{model_body['id']}").status_code == 409
    assert client.delete(f"/api/feishu-chats/{chat['id']}").status_code == 409


def test_folder_inspection_reports_missing_and_complete_groups(isolated_client) -> None:
    client, config = isolated_client
    folder = config.root_dir / "inspect"
    folder.mkdir()
    (folder / "商品概况2026-7-1-10-30-15.jpeg").write_bytes(b"x")
    partial = client.get("/api/folders/inspect", params={"path": str(folder)}).json()
    assert partial["complete"] is False
    assert "推广数据" in partial["missing"]
    for name in [
        "商品明细0.2026-7-1-10-30-15.jpeg",
        "商品明细1.2026-7-1-10-30-15.jpeg",
        "推广数据2026-7-1-10-30-15.jpeg",
    ]:
        (folder / name).write_bytes(b"x")
    complete = client.get("/api/folders/inspect", params={"path": str(folder)}).json()
    assert complete["complete"] is True
    assert complete["latest_group_key"] == "2026-07-01_10-30"


def test_startup_catchup_queues_only_latest_missed_time(isolated_client) -> None:
    client, _ = isolated_client
    model = client.post(
        "/api/model-profiles",
        json={
            "name": "默认", "provider": "custom", "base_url": "https://example.test/v1",
            "model": "vision", "api_key_env": "MODEL_KEY", "enabled": True, "is_default": True,
        },
    ).json()
    slot = client.post(
        "/api/slots",
        json={"name": "补跑任务", "run_times": ["00:01", "00:02"], "model_profile_id": model["id"]},
    ).json()

    captured = []

    class FakeScheduler:
        def add_job(self, *args, **kwargs):
            captured.append((args, kwargs))

    service = scheduler_module.SchedulerService()
    service.scheduler = FakeScheduler()
    service.run_missed_today()
    assert len(captured) == 1
    assert captured[0][1]["args"][0] == slot["id"]
    assert captured[0][1]["args"][1:3] == ["00:02", "catchup"]


def test_multi_chat_send_reuses_upload_and_keeps_going(
    isolated_client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, _ = isolated_client
    bot = client.post(
        "/api/feishu-bots",
        json={"name": "机器人", "app_id_env": "APP_ID", "app_secret_env": "APP_SECRET"},
    ).json()
    chats = [
        client.post(
            "/api/feishu-chats",
            json={"bot_id": bot["id"], "name": name, "chat_id": chat_id},
        ).json()
        for name, chat_id in [("成功群", "oc_ok"), ("失败群", "oc_fail")]
    ]
    slot = client.post(
        "/api/slots",
        json={"name": "发送任务", "run_times": ["10:00"], "feishu_chat_ids": [item["id"] for item in chats]},
    ).json()

    class FakeClient:
        uploads = 0
        messages = []

        def upload_file(self, path):
            self.uploads += 1
            return f"key-{path.name}"

        def send_text(self, text, chat_id):
            self.messages.append((text, chat_id))
            if chat_id == "oc_fail":
                raise RuntimeError("模拟发送失败")

        def send_file(self, file_key, chat_id):
            return None

    fake = FakeClient()
    monkeypatch.setattr(runner_module.FeishuClient, "from_bot", lambda _: fake)
    deep, summary = tmp_path / "deep.html", tmp_path / "summary.html"
    deep.write_text("deep", encoding="utf-8")
    summary.write_text("summary", encoding="utf-8")
    result = runner_module._send_feishu(
        slot["id"], slot["name"], {"deep_latest": deep, "summary_latest": summary}, tmp_path / "send.log",
        "{slot} 报告已经准备好",
    )
    assert fake.uploads == 2
    assert result["success"] == 1
    assert result["failed"] == 1
    assert "失败群" in result["errors"][0]
    assert fake.messages[0] == ("发送任务 报告已经准备好", "oc_ok")


def test_feishu_message_template_validation_and_placeholders(isolated_client) -> None:
    client, _ = isolated_client
    response = client.post(
        "/api/slots",
        json={"name": "自定义文案", "run_times": ["10:30"], "feishu_message_template": "   "},
    )
    assert response.status_code == 422
    rendered = runner_module._render_feishu_message(
        "{date} {time} · {slot} · {unknown}",
        "10.30",
        runner_module.datetime(2026, 7, 13, 10, 31),
    )
    assert rendered == "2026-07-13 10:31 · 10.30 · {unknown}"


def test_manual_run_rejects_duplicate_in_process(
    isolated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = isolated_client
    slot = client.post("/api/slots", json={"name": "运行任务", "run_times": ["10:00"]}).json()
    monkeypatch.setattr(main_module, "is_slot_running", lambda _: True)
    response = client.post(f"/api/slots/{slot['id']}/run")
    assert response.status_code == 409
