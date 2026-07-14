from __future__ import annotations

import os

os.environ["PDD_REPORT_DISABLE_SCHEDULER"] = "1"

from fastapi.testclient import TestClient

from app.main import app


def test_health_and_index() -> None:
    client = TestClient(app)
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    index = client.get("/")
    assert index.status_code == 200
    assert "拼多多商品推广自动分析" in index.text
    assert "往前截图" in index.text
    assert "业务数据随程序目录" in index.text
