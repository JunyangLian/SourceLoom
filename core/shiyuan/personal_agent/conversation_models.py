"""Personal Agent（Beta 5.1）多对话与流式查证数据契约与白名单映射。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import RefInput

MAX_CONVERSATION_CITATIONS = 8
MAX_HISTORY_TURNS = 4


class CreateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=120)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)


class UpdateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=120)
    pinned: bool | None = None
    task_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def ensure_any_field(self) -> "UpdateConversationRequest":
        if not self.model_fields_set:
            raise ValueError("至少需要提供一个更新字段")
        return self


class TurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    base_revision: int | None = Field(default=None, ge=1, strict=True)
    reply_to_message_id: str | None = Field(default=None, min_length=1, max_length=128)
    execution_mode: Literal["auto", "direct", "plan_first"] = "auto"

    @model_validator(mode="after")
    def validate_semantics(self) -> "TurnRequest":
        if self.base_revision is not None and self.task_id is None:
            raise ValueError("指定任务版本时必须同时提供任务标识")
        return self


class ConfirmTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    confirmed: bool = True
    override_scope: str | None = Field(default=None, max_length=128)
    override_mode: Literal["direct", "cancel"] | None = None


def clean_ref_dict(raw: dict[str, Any]) -> dict[str, Any]:
    return RefInput(
        source_id=raw["source_id"],
        location_id=raw["location_id"],
        asset_id=raw["asset_id"],
        version_id=raw["version_id"],
        chunk_id=raw["chunk_id"],
        start=int(raw["start"]),
        end=int(raw["end"]),
        normalization=raw["normalization"],
        quote_hash=raw["quote_hash"],
    ).model_dump()


def summarize_title(text: str, *, max_len: int = 36) -> str:
    clean = " ".join((text or "").split()).strip()
    if not clean:
        return "新对话"
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"
