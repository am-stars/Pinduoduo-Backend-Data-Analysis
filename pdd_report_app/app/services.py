from __future__ import annotations

from .feishu_client import FeishuClient
from .model_client import OpenAICompatibleVisionClient


def feishu_test_send(target: dict) -> dict:
    client = FeishuClient.from_target(target)
    client.send_text("拼多多商品推广自动分析程序：飞书连接测试成功。")
    return {"ok": True}


def model_test_connectivity(profile: dict) -> dict:
    client = OpenAICompatibleVisionClient(profile)
    result = {"text": None, "vision": None}
    result["text"] = client.test_text()
    try:
        result["vision"] = client.test_vision()
    except Exception as exc:
        result["vision"] = {"ok": False, "error": str(exc)}
    return {"ok": bool(result["text"]["ok"]), **result}
