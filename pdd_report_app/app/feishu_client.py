from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

from .credentials import resolve_secret


class FeishuError(RuntimeError):
    pass


class FeishuClient:
    def __init__(self, app_id: str, app_secret: str, chat_id: str | None = None) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.chat_id = chat_id
        self.base_url = "https://open.feishu.cn"
        self._token: str | None = None

    @classmethod
    def from_target(cls, target: dict[str, Any]) -> "FeishuClient":
        try:
            app_id = resolve_secret(str(target["app_id_env"]), "飞书 App ID")
            app_secret = resolve_secret(str(target["app_secret_env"]), "飞书 App Secret")
        except RuntimeError as exc:
            raise FeishuError(str(exc)) from exc
        return cls(app_id=app_id, app_secret=app_secret, chat_id=str(target["chat_id"]))

    @classmethod
    def from_bot(cls, bot: dict[str, Any]) -> "FeishuClient":
        try:
            app_id = resolve_secret(str(bot["app_id_env"]), "飞书 App ID")
            app_secret = resolve_secret(str(bot["app_secret_env"]), "飞书 App Secret")
        except RuntimeError as exc:
            raise FeishuError(str(exc)) from exc
        return cls(app_id=app_id, app_secret=app_secret)

    def _chat_id(self, chat_id: str | None) -> str:
        value = chat_id or self.chat_id
        if not value:
            raise FeishuError("未指定飞书群 chat_id")
        return value

    def token(self) -> str:
        if self._token:
            return self._token
        url = f"{self.base_url}/open-apis/auth/v3/tenant_access_token/internal"
        payload = {"app_id": self.app_id, "app_secret": self.app_secret}
        with httpx.Client(timeout=30) as client:
            response = client.post(url, json=payload)
        if response.status_code >= 400:
            raise FeishuError(f"获取飞书 token 失败：HTTP {response.status_code} {response.text[:500]}")
        data = response.json()
        if data.get("code") != 0:
            raise FeishuError(f"获取飞书 token 失败：{data}")
        self._token = data["tenant_access_token"]
        return self._token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token()}"}

    def upload_file(self, path: Path) -> str:
        url = f"{self.base_url}/open-apis/im/v1/files"
        data = {"file_type": "stream", "file_name": path.name}
        with path.open("rb") as fh:
            files = {"file": (path.name, fh, "text/html")}
            with httpx.Client(timeout=120) as client:
                response = client.post(url, headers=self._headers(), data=data, files=files)
        if response.status_code >= 400:
            raise FeishuError(f"上传飞书文件失败：HTTP {response.status_code} {response.text[:500]}")
        body = response.json()
        if body.get("code") != 0:
            raise FeishuError(f"上传飞书文件失败：{body}")
        return body["data"]["file_key"]

    def send_text(self, text: str, chat_id: str | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/open-apis/im/v1/messages?receive_id_type=chat_id"
        payload = {
            "receive_id": self._chat_id(chat_id),
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(url, headers={**self._headers(), "Content-Type": "application/json"}, json=payload)
        if response.status_code >= 400:
            raise FeishuError(f"发送飞书消息失败：HTTP {response.status_code} {response.text[:500]}")
        body = response.json()
        if body.get("code") != 0:
            raise FeishuError(f"发送飞书消息失败：{body}")
        return body

    def send_file(self, file_key: str, chat_id: str | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/open-apis/im/v1/messages?receive_id_type=chat_id"
        payload = {
            "receive_id": self._chat_id(chat_id),
            "msg_type": "file",
            "content": json.dumps({"file_key": file_key}, ensure_ascii=False),
        }
        with httpx.Client(timeout=30) as client:
            response = client.post(url, headers={**self._headers(), "Content-Type": "application/json"}, json=payload)
        if response.status_code >= 400:
            raise FeishuError(f"发送飞书文件失败：HTTP {response.status_code} {response.text[:500]}")
        body = response.json()
        if body.get("code") != 0:
            raise FeishuError(f"发送飞书文件失败：{body}")
        return body

    def send_report_files(self, title: str, files: list[Path]) -> None:
        self.send_text(title)
        for path in files:
            file_key = self.upload_file(path)
            self.send_file(file_key)
