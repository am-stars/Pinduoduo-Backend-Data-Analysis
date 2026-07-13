from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from .constants import DEFAULT_FEISHU_MESSAGE_TEMPLATE, FEISHU_MESSAGE_MAX_LENGTH


def _normalize_run_time(value: str) -> str:
    text = str(value).strip().replace(".", ":")
    parts = text.split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError("运行时间必须是 HH:MM 或 HH.MM 格式")
    hour, minute = map(int, parts)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("运行时间超出范围")
    return f"{hour:02d}:{minute:02d}"


def _normalize_run_times(values: list[str]) -> list[str]:
    return sorted(set(_normalize_run_time(value) for value in values))


class SlotIn(BaseModel):
    name: str
    folder_path: str | None = None
    run_time: str | None = None
    run_times: list[str] = Field(default_factory=list)
    enabled: bool = True
    model_profile_id: int | None = None
    feishu_chat_ids: list[int] = Field(default_factory=list)
    feishu_message_template: str = Field(
        default=DEFAULT_FEISHU_MESSAGE_TEMPLATE,
        max_length=FEISHU_MESSAGE_MAX_LENGTH,
    )

    @field_validator("feishu_message_template")
    @classmethod
    def validate_feishu_message_template(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("飞书提示语不能为空")
        return value

    @model_validator(mode="after")
    def normalize_schedule(self) -> "SlotIn":
        values = list(self.run_times)
        if self.run_time:
            values.append(self.run_time)
        self.run_times = _normalize_run_times(values)
        if not self.run_times:
            raise ValueError("至少需要一个运行时间")
        return self


class SlotPatch(BaseModel):
    name: str | None = None
    folder_path: str | None = None
    run_time: str | None = None
    run_times: list[str] | None = None
    enabled: bool | None = None
    model_profile_id: int | None = None
    feishu_chat_ids: list[int] | None = None
    feishu_message_template: str | None = Field(
        default=None,
        max_length=FEISHU_MESSAGE_MAX_LENGTH,
    )

    @field_validator("feishu_message_template")
    @classmethod
    def validate_feishu_message_template(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("飞书提示语不能为空")
        return value

    @model_validator(mode="after")
    def normalize_schedule(self) -> "SlotPatch":
        if self.run_times is not None or self.run_time is not None:
            values = list(self.run_times or [])
            if self.run_time:
                values.append(self.run_time)
            self.run_times = _normalize_run_times(values)
            if not self.run_times:
                raise ValueError("至少需要一个运行时间")
        return self


class ModelProfileIn(BaseModel):
    name: str
    provider: str = "custom"
    base_url: str
    model: str
    api_key_env: str
    enabled: bool = True
    is_default: bool = False
    timeout_seconds: int = Field(default=120, ge=5, le=600)

    @field_validator("name", "base_url", "model", "api_key_env")
    @classmethod
    def required_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("字段不能为空")
        return value.strip()


class ModelProfilePatch(BaseModel):
    name: str | None = None
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key_env: str | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    timeout_seconds: int | None = Field(default=None, ge=5, le=600)


class FeishuBotIn(BaseModel):
    name: str
    app_id_env: str
    app_secret_env: str
    enabled: bool = True


class FeishuBotPatch(BaseModel):
    name: str | None = None
    app_id_env: str | None = None
    app_secret_env: str | None = None
    enabled: bool | None = None


class FeishuChatIn(BaseModel):
    bot_id: int
    name: str
    chat_id: str
    enabled: bool = True


class FeishuChatPatch(BaseModel):
    bot_id: int | None = None
    name: str | None = None
    chat_id: str | None = None
    enabled: bool | None = None


# Legacy request shape kept for API compatibility during the first migration release.
class FeishuTargetIn(BaseModel):
    name: str
    app_id_env: str
    app_secret_env: str
    chat_id: str
    enabled: bool = False
