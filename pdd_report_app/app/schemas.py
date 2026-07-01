from __future__ import annotations

from pydantic import BaseModel, field_validator


class SlotIn(BaseModel):
    name: str
    folder_path: str | None = None
    run_time: str
    enabled: bool = True

    @field_validator("run_time", mode="before")
    @classmethod
    def normalize_run_time(cls, value: str) -> str:
        return _normalize_run_time(value)


class SlotPatch(BaseModel):
    name: str | None = None
    folder_path: str | None = None
    run_time: str | None = None
    enabled: bool | None = None

    @field_validator("run_time", mode="before")
    @classmethod
    def normalize_patch_run_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_run_time(value)


def _normalize_run_time(value: str) -> str:
    text = str(value).strip().replace(".", ":")
    parts = text.split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError("运行时间必须是 HH:MM 或 HH.MM 格式")
    hour = int(parts[0])
    minute = int(parts[1])
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError("运行时间超出范围")
    return f"{hour:02d}:{minute:02d}"


class ModelProfileIn(BaseModel):
    name: str
    base_url: str
    model: str
    api_key_env: str
    enabled: bool = False
    timeout_seconds: int = 120


class FeishuTargetIn(BaseModel):
    name: str
    app_id_env: str
    app_secret_env: str
    chat_id: str
    enabled: bool = False
