from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

from .credentials import resolve_secret
from .snapshot_detector import SnapshotGroup


EXTRACTION_PROMPT = """
你是电商数据截图解析器。请从拼多多后台截图中提取结构化数据，只输出 JSON。

严格规则：
1. 只提取截图里的主值/实时值，不要提取灰色“昨日”“前一日”“环比参考值”参与任何字段。
2. 商品明细只提取截图可见行，不推断未截图分页。
3. 金额字段输出数字，不要带货币符号；百分比输出数字，例如 8.86% 输出 8.86。
4. 如果某字段不可见，填 null，不要猜。
5. JSON 必须符合如下结构：
{
  "captured_at": "YYYY-MM-DD HH:mm:ss 或 null",
  "overview": {
    "visitors": number|null,
    "views": number|null,
    "visited_products": number|null,
    "amount": number|null,
    "orders": number|null,
    "buyers": number|null,
    "conversion_rate": number|null
  },
  "promo": {
    "active_campaigns": number|null,
    "paused_campaigns": number|null,
    "cost": number|null,
    "transaction_amount": number|null,
    "roi": number|null,
    "net_transaction_amount": number|null,
    "net_roi": number|null,
    "net_orders": number|null,
    "net_cost_per_order": number|null,
    "net_amount_share": number|null,
    "net_order_share": number|null,
    "exempt_orders": number|null,
    "exempt_amount": number|null
  },
  "products": [
    {
      "id": "商品ID字符串",
      "name": "商品名，按截图可见内容",
      "visitors": number|null,
      "views": number|null,
      "amount": number|null,
      "pieces": number|null,
      "orders": number|null,
      "source_page": "detail0/detail1/..."
    }
  ],
  "warnings": ["抽取时的不确定点"]
}
"""


class ModelClientError(RuntimeError):
    pass


def _mime_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".png":
        return "image/png"
    if suffix == ".webp":
        return "image/webp"
    return "application/octet-stream"


def _image_data_url(path: Path) -> str:
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{_mime_for(path)};base64,{data}"


def _extract_json(text: str) -> dict[str, Any]:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
        if match:
            return json.loads(match.group(1))
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


class OpenAICompatibleVisionClient:
    def __init__(self, profile: dict[str, Any]) -> None:
        self.profile = profile
        self.base_url = str(profile["base_url"]).rstrip("/")
        self.model = str(profile["model"])
        self.api_key_env = str(profile["api_key_env"])
        self.timeout = int(profile.get("timeout_seconds") or 120)

    @property
    def api_key(self) -> str:
        try:
            return resolve_secret(self.api_key_env, "模型 API Key")
        except RuntimeError as exc:
            raise ModelClientError(str(exc)) from exc

    def _post_chat_completion(self, messages: list[dict[str, Any]], timeout: int | None = None) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        url = f"{self.base_url}/chat/completions"
        with httpx.Client(timeout=timeout or self.timeout) as client:
            response = client.post(url, headers=headers, json=payload)
        if response.status_code >= 400:
            raise ModelClientError(f"模型接口失败：HTTP {response.status_code} {response.text[:500]}")
        return response.json()

    def list_models(self) -> list[str]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        with httpx.Client(timeout=min(self.timeout, 30)) as client:
            response = client.get(f"{self.base_url}/models", headers=headers)
        if response.status_code >= 400:
            raise ModelClientError(f"获取模型列表失败：HTTP {response.status_code} {response.text[:500]}")
        body = response.json()
        items = body.get("data") if isinstance(body, dict) else None
        if not isinstance(items, list):
            raise ModelClientError("模型列表响应缺少 data 数组")
        return sorted(
            {str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")}
        )

    def test_text(self) -> dict[str, Any]:
        body = self._post_chat_completion(
            [{"role": "user", "content": "请只回复 OK，用于连通性测试。"}],
            timeout=min(self.timeout, 30),
        )
        text = body["choices"][0]["message"]["content"]
        return {"ok": True, "response_preview": str(text)[:80]}

    def test_vision(self) -> dict[str, Any]:
        tiny_png = (
            "data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFElEQVR4nGP4TyJgGNUwqmH4agAAr639H708R/EAAAAASUVORK5CYII="
        )
        body = self._post_chat_completion(
            [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "这是一张 1x1 测试图片。请只回复 OK。"},
                        {"type": "image_url", "image_url": {"url": tiny_png}},
                    ],
                }
            ],
            timeout=min(self.timeout, 30),
        )
        text = body["choices"][0]["message"]["content"]
        return {"ok": True, "response_preview": str(text)[:80]}

    def extract_group(self, group: SnapshotGroup) -> dict[str, Any]:
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    EXTRACTION_PROMPT
                    + "\n\n"
                    + f"本组文件夹：{group.folder}\n本组文件："
                    + ", ".join(path.name for path in group.paths)
                ),
            }
        ]
        for path in group.paths:
            content.append({"type": "text", "text": f"文件名：{path.name}"})
            content.append({"type": "image_url", "image_url": {"url": _image_data_url(path)}})
        body = self._post_chat_completion([{"role": "user", "content": content}])
        text = body["choices"][0]["message"]["content"]
        result = _extract_json(text)
        result.setdefault("warnings", [])
        return result
