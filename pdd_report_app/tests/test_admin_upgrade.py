from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import database as db
from app import main as main_module
from app import report_renderer as report_renderer_module
from app import runner as runner_module
from app import scheduler as scheduler_module
from app import slot_storage as slot_storage_module
from app import storage_setup as storage_setup_module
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


def write_snapshot_pair(source: Path) -> tuple[list[str], list[str]]:
    baseline_names = [
        "商品概况2026-7-12-16-0-30.jpeg",
        "商品明细0.2026-7-12-16-0-30.jpeg",
        "商品明细1.2026-7-12-16-0-30.jpeg",
        "推广数据2026-7-12-16-0-30.jpeg",
    ]
    current_names = [
        name.replace("2026-7-12-16-0-30", "2026-7-13-16-0-32")
        for name in baseline_names
    ]
    source.mkdir()
    for name in baseline_names + current_names:
        (source / name).write_text(name, encoding="utf-8")
    return baseline_names, current_names


def configure_fake_run_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    config: AppConfig,
) -> None:
    class FakeModel:
        def __init__(self, _profile):
            pass

        def extract_group(self, group):
            return {"captured_at": group.captured_at.isoformat(timespec="seconds")}

    def fake_render(*_args, **_kwargs):
        artifact = config.reports_dir / "fake.html"
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text("report", encoding="utf-8")
        return {"fake": artifact}

    monkeypatch.setattr(runner_module, "_active_model_profile", lambda _slot: {})
    monkeypatch.setattr(runner_module, "OpenAICompatibleVisionClient", FakeModel)
    monkeypatch.setattr(runner_module, "build_analysis", lambda *_args: {"current": {}})
    monkeypatch.setattr(runner_module, "render_reports", fake_render)


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = make_config(tmp_path)
    monkeypatch.setattr(db, "CONFIG", config)
    monkeypatch.setattr(main_module, "CONFIG", config)
    monkeypatch.setattr(scheduler_module, "CONFIG", config)
    monkeypatch.setattr(runner_module, "CONFIG", config)
    monkeypatch.setattr(report_renderer_module, "CONFIG", config)
    monkeypatch.setattr(slot_storage_module, "CONFIG", config)
    monkeypatch.setattr(storage_setup_module, "CONFIG", config)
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
    db.execute("UPDATE slots SET enabled=0 WHERE id<>?", (slot["id"],))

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


def test_slot_creation_builds_complete_structure_and_reuses_unowned_directories(
    isolated_client,
) -> None:
    client, config = isolated_client
    managed = slot_storage_module.slot_paths("复用/任务")
    managed.screenshots.mkdir(parents=True)
    marker = managed.screenshots / "保留.txt"
    marker.write_text("existing", encoding="utf-8")

    response = client.post(
        "/api/slots",
        json={"name": "复用/任务", "run_times": ["08:00"]},
    )
    assert response.status_code == 200
    assert response.json()["folder_path"] == str(managed.screenshots)
    assert marker.read_text(encoding="utf-8") == "existing"
    assert managed.archive.is_dir()
    assert managed.reports_latest.is_dir()
    assert managed.baseline_mirror == managed.screenshots / "往前截图"
    assert not managed.baseline_mirror.exists()

    custom_folder = config.root_dir / "外部截图"
    custom = client.post(
        "/api/slots",
        json={"name": "自定义截图", "folder_path": str(custom_folder), "run_times": ["09:00"]},
    )
    assert custom.status_code == 200
    custom_paths = slot_storage_module.slot_paths("自定义截图", custom_folder)
    assert custom_folder.is_dir()
    assert custom_paths.archive.is_dir()
    assert custom_paths.reports_latest.is_dir()
    assert custom_paths.baseline_mirror == custom_folder.resolve() / "往前截图"
    assert not custom_paths.baseline_mirror.exists()


def test_slot_creation_rejects_cleaned_name_and_custom_path_conflicts(isolated_client) -> None:
    client, config = isolated_client
    first = client.post(
        "/api/slots",
        json={"name": "冲突/任务", "run_times": ["08:00"]},
    )
    assert first.status_code == 200
    cleaned_conflict = client.post(
        "/api/slots",
        json={"name": "冲突\\任务", "run_times": ["09:00"]},
    )
    assert cleaned_conflict.status_code == 409

    shared = config.root_dir / "共享截图"
    assert client.post(
        "/api/slots",
        json={"name": "共享一", "folder_path": str(shared), "run_times": ["10:00"]},
    ).status_code == 200
    shared_conflict = client.post(
        "/api/slots",
        json={"name": "共享二", "folder_path": str(shared), "run_times": ["11:00"]},
    )
    assert shared_conflict.status_code == 409
    assert db.fetch_one("SELECT id FROM slots WHERE name='共享二'") is None


def test_slot_creation_failure_rolls_back_only_new_empty_directories(
    isolated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = isolated_client
    paths = slot_storage_module.slot_paths("创建失败")
    original = slot_storage_module._ensure_directory

    def fail_at_reports(path: Path, mutation) -> None:
        if slot_storage_module.path_key(path) == slot_storage_module.path_key(paths.reports):
            raise OSError("模拟权限不足")
        original(path, mutation)

    monkeypatch.setattr(slot_storage_module, "_ensure_directory", fail_at_reports)
    response = client.post(
        "/api/slots",
        json={"name": "创建失败", "run_times": ["12:00"]},
    )
    assert response.status_code == 400
    assert db.fetch_one("SELECT id FROM slots WHERE name='创建失败'") is None
    assert not paths.screenshots.exists()
    assert not paths.archive.exists()
    assert not paths.reports.exists()


def test_managed_slot_rename_moves_structure_and_rewrites_history(isolated_client) -> None:
    client, _ = isolated_client
    created = client.post(
        "/api/slots",
        json={"name": "旧/任务", "run_times": ["13:00"]},
    ).json()
    old_paths = slot_storage_module.slot_paths(created["name"], created["folder_path"])
    screenshot = old_paths.screenshots / "today.jpeg"
    archived = old_paths.archive / "2026-07-13" / "13-00" / "yesterday.jpeg"
    report = old_paths.reports_latest / "report.html"
    mirror_note = old_paths.baseline_mirror / "备注.txt"
    screenshot.write_bytes(b"today")
    archived.parent.mkdir(parents=True)
    archived.write_bytes(b"yesterday")
    report.write_text("report", encoding="utf-8")
    mirror_note.parent.mkdir()
    mirror_note.write_text("mirror", encoding="utf-8")

    run_id = db.insert_and_get_id(
        "INSERT INTO runs (slot_id, status, started_at, log_path) VALUES (?, 'success', ?, ?)",
        (created["id"], db.now_iso(), str(old_paths.reports / "run.log")),
    )
    db.execute(
        "INSERT INTO artifacts (run_id, kind, path, created_at) VALUES (?, 'deep_latest', ?, ?)",
        (run_id, str(report), db.now_iso()),
    )
    manifest = [
        {"path": str(screenshot), "kind": "current"},
        {"nested": {"path": str(archived)}},
    ]
    db.execute(
        """
        INSERT INTO snapshots (run_id, role, folder_path, group_key, captured_at, file_manifest_json)
        VALUES (?, 'current', ?, '2026-07-14_13-00', ?, ?)
        """,
        (run_id, str(old_paths.screenshots), db.now_iso(), json.dumps(manifest, ensure_ascii=False)),
    )

    response = client.patch(
        f"/api/slots/{created['id']}",
        json={"name": "新任务", "folder_path": str(old_paths.screenshots)},
    )
    assert response.status_code == 200
    renamed = response.json()
    new_paths = slot_storage_module.slot_paths("新任务")
    assert renamed["folder_path"] == str(new_paths.screenshots)
    assert (new_paths.screenshots / screenshot.name).is_file()
    assert (new_paths.archive / archived.relative_to(old_paths.archive)).is_file()
    assert (new_paths.reports_latest / report.name).is_file()
    assert (new_paths.baseline_mirror / mirror_note.name).read_text(encoding="utf-8") == "mirror"
    assert not old_paths.screenshots.exists()
    assert not old_paths.archive.exists()
    assert not old_paths.reports.exists()

    artifact = db.fetch_one("SELECT path FROM artifacts WHERE run_id=?", (run_id,))
    snapshot = db.fetch_one(
        "SELECT folder_path, file_manifest_json FROM snapshots WHERE run_id=?", (run_id,)
    )
    rewritten_manifest = json.loads(snapshot["file_manifest_json"])
    assert artifact["path"] == str(new_paths.reports_latest / report.name)
    assert snapshot["folder_path"] == str(new_paths.screenshots)
    assert rewritten_manifest[0]["path"] == str(new_paths.screenshots / screenshot.name)
    assert rewritten_manifest[1]["nested"]["path"] == str(
        new_paths.archive / archived.relative_to(old_paths.archive)
    )


def test_custom_screenshot_stays_put_on_rename_and_delete_preserves_directories(
    isolated_client,
) -> None:
    client, config = isolated_client
    custom_folder = config.root_dir / "自定义固定截图"
    created = client.post(
        "/api/slots",
        json={"name": "自定义旧名", "folder_path": str(custom_folder), "run_times": ["14:00"]},
    ).json()
    old_paths = slot_storage_module.slot_paths(created["name"], custom_folder)
    (custom_folder / "keep.jpeg").write_bytes(b"keep")
    mirror_note = custom_folder / "往前截图" / "备注.txt"
    mirror_note.parent.mkdir()
    mirror_note.write_text("mirror", encoding="utf-8")
    (old_paths.archive / "keep.txt").write_text("archive", encoding="utf-8")
    (old_paths.reports_latest / "keep.html").write_text("report", encoding="utf-8")

    response = client.patch(
        f"/api/slots/{created['id']}",
        json={"name": "自定义新名", "folder_path": str(custom_folder)},
    )
    assert response.status_code == 200
    new_paths = slot_storage_module.slot_paths("自定义新名", custom_folder)
    assert response.json()["folder_path"] == str(custom_folder.resolve())
    assert (custom_folder / "keep.jpeg").is_file()
    assert mirror_note.read_text(encoding="utf-8") == "mirror"
    assert (new_paths.archive / "keep.txt").is_file()
    assert (new_paths.reports_latest / "keep.html").is_file()
    assert not old_paths.archive.exists()
    assert not old_paths.reports.exists()

    deleted = client.delete(f"/api/slots/{created['id']}")
    assert deleted.status_code == 200
    assert custom_folder.is_dir()
    assert mirror_note.is_file()
    assert new_paths.archive.is_dir()
    assert new_paths.reports.is_dir()


def test_slot_rename_target_conflict_and_move_failure_leave_zero_changes(
    isolated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = isolated_client
    conflict_slot = client.post(
        "/api/slots",
        json={"name": "冲突改名前", "run_times": ["15:00"]},
    ).json()
    conflict_old = slot_storage_module.slot_paths(conflict_slot["name"])
    conflict_target = slot_storage_module.slot_paths("冲突改名后")
    conflict_target.archive.mkdir(parents=True)
    response = client.patch(
        f"/api/slots/{conflict_slot['id']}",
        json={"name": "冲突改名后"},
    )
    assert response.status_code == 409
    assert conflict_old.screenshots.is_dir()
    assert conflict_old.archive.is_dir()
    assert db.fetch_one("SELECT name FROM slots WHERE id=?", (conflict_slot["id"],))["name"] == "冲突改名前"

    failed_slot = client.post(
        "/api/slots",
        json={"name": "移动失败前", "run_times": ["16:00"]},
    ).json()
    failed_old = slot_storage_module.slot_paths(failed_slot["name"])
    failed_new = slot_storage_module.slot_paths("移动失败后")
    (failed_old.screenshots / "keep.txt").write_text("screenshot", encoding="utf-8")
    (failed_old.archive / "keep.txt").write_text("archive", encoding="utf-8")
    original_move = slot_storage_module.shutil.move

    def fail_archive_move(source: str, target: str):
        if (
            slot_storage_module.path_key(Path(source)) == slot_storage_module.path_key(failed_old.archive)
            and slot_storage_module.path_key(Path(target)) == slot_storage_module.path_key(failed_new.archive)
        ):
            raise OSError("模拟移动失败")
        return original_move(source, target)

    monkeypatch.setattr(slot_storage_module.shutil, "move", fail_archive_move)
    response = client.patch(
        f"/api/slots/{failed_slot['id']}",
        json={"name": "移动失败后"},
    )
    assert response.status_code == 400
    assert (failed_old.screenshots / "keep.txt").is_file()
    assert (failed_old.archive / "keep.txt").is_file()
    assert failed_old.reports.is_dir()
    assert not failed_new.screenshots.exists()
    assert not failed_new.archive.exists()
    assert not failed_new.reports.exists()
    stored = db.fetch_one("SELECT name, folder_path FROM slots WHERE id=?", (failed_slot["id"],))
    assert stored == {"name": "移动失败前", "folder_path": str(failed_old.screenshots)}


def test_archive_and_report_outputs_use_centralized_safe_paths(
    isolated_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, config = isolated_client
    paths = slot_storage_module.slot_paths("输出/任务")
    source = config.root_dir / "source.jpeg"
    source.write_bytes(b"image")
    group = SimpleNamespace(
        captured_at=datetime(2026, 7, 14, 17, 30),
        files=[SimpleNamespace(path=source)],
    )
    moved = runner_module._archive_group(paths.archive, group)
    assert moved == [paths.archive / "2026-07-14" / "17-30" / "source.jpeg"]
    assert moved[0].is_file()

    class FakeTemplate:
        def render(self, **_):
            return "<html>ok</html>"

    class FakeEnvironment:
        def get_template(self, _):
            return FakeTemplate()

    monkeypatch.setattr(report_renderer_module, "_env", lambda: FakeEnvironment())
    artifacts = report_renderer_module.render_reports(
        {"name": "输出/任务", "folder_path": str(paths.screenshots)},
        1,
        {"current": {"captured_at": "2026-07-14 17:30:00"}},
        {},
        None,
    )
    assert artifacts["deep_latest"].parent == paths.reports_latest
    assert artifacts["deep_history"].parent == paths.reports / "2026-07-14"


def test_successful_run_publishes_the_actual_baseline_mirror(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, config = isolated_client
    source = config.root_dir / "运行镜像"
    baseline_names, _ = write_snapshot_pair(source)
    slot = client.post(
        "/api/slots",
        json={"name": "运行镜像任务", "folder_path": str(source), "run_times": ["18:00"]},
    ).json()

    configure_fake_run_pipeline(monkeypatch, config)

    runner_module.run_slot(
        slot["id"],
        trigger_source="manual",
        scheduled_for="2026-07-14T18:00:00",
    )

    paths = slot_storage_module.slot_paths(slot["name"], source)
    assert sorted(path.name for path in paths.baseline_mirror.iterdir()) == sorted(baseline_names)
    latest_run = db.fetch_one("SELECT status, current_group_key, baseline_group_key FROM runs ORDER BY id DESC")
    assert latest_run == {
        "status": "success",
        "current_group_key": "2026-07-13_16-00",
        "baseline_group_key": "2026-07-12_16-00",
    }


def test_mirror_failure_marks_run_warning_but_keeps_archive_successful(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, config = isolated_client
    source = config.root_dir / "镜像警告"
    write_snapshot_pair(source)
    slot = client.post(
        "/api/slots",
        json={"name": "镜像警告任务", "folder_path": str(source), "run_times": ["18:00"]},
    ).json()
    configure_fake_run_pipeline(monkeypatch, config)
    monkeypatch.setattr(
        runner_module,
        "prepare_baseline_mirror",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            runner_module.BaselineMirrorError("模拟权限不足")
        ),
    )

    runner_module.run_slot(
        slot["id"],
        trigger_source="manual",
        scheduled_for="2026-07-14T18:00:00",
    )

    paths = slot_storage_module.slot_paths(slot["name"], source)
    assert not paths.baseline_mirror.exists()
    assert len(list(paths.archive.rglob("*.jpeg"))) == 8
    latest_run = db.fetch_one("SELECT status, message FROM runs ORDER BY id DESC")
    assert latest_run["status"] == "success_with_warning"
    assert "往前截图同步失败：模拟权限不足" in latest_run["message"]


def test_report_failure_does_not_create_or_update_baseline_mirror(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, config = isolated_client
    source = config.root_dir / "报告失败"
    baseline_names, current_names = write_snapshot_pair(source)
    slot = client.post(
        "/api/slots",
        json={"name": "报告失败任务", "folder_path": str(source), "run_times": ["18:00"]},
    ).json()
    configure_fake_run_pipeline(monkeypatch, config)
    monkeypatch.setattr(
        runner_module,
        "render_reports",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("模拟报告失败")),
    )

    runner_module.run_slot(
        slot["id"],
        trigger_source="manual",
        scheduled_for="2026-07-14T18:00:00",
    )

    paths = slot_storage_module.slot_paths(slot["name"], source)
    assert not paths.baseline_mirror.exists()
    assert sorted(path.name for path in source.iterdir()) == sorted(baseline_names + current_names)
    latest_run = db.fetch_one("SELECT status, message FROM runs ORDER BY id DESC")
    assert latest_run["status"] == "failed"
    assert latest_run["message"] == "模拟报告失败"
