"""Personal Agent（Beta 5.2）记忆模块请求校验模型。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


MemoryCategory = Literal["preference", "task_decision", "source_note", "entity_link"]
MemoryScopeType = Literal["global", "task", "topic"]
MemoryLayer = Literal["user", "project_memory"]
MemorySourceKind = Literal[
    "user_input",
    "conversation_message",
    "task_revision",
    "decision",
    "document_ref",
]


class MemorySourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: MemorySourceKind = "user_input"
    conversation_id: str | None = Field(default=None, max_length=64)
    message_id: str | None = Field(default=None, max_length=64)
    task_id: str | None = Field(default=None, max_length=64)
    task_revision: int | None = Field(default=None, ge=1)
    decision_id: str | None = Field(default=None, max_length=64)
    ref: dict[str, Any] | None = None
    doc_name: str | None = Field(default=None, max_length=260)
    excerpt: str = Field(default="", max_length=1200)
    source_event_key: str | None = Field(default=None, max_length=160)


class CreateMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: MemoryCategory = "preference"
    memory_layer: MemoryLayer = "project_memory"
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(min_length=1, max_length=2000)
    why_remembered: str = Field(default="", max_length=500)
    scope_type: MemoryScopeType = "topic"
    scope_task_id: str | None = Field(default=None, max_length=64)
    scope_topic: str = Field(default="", max_length=200)
    use_cases: list[str] = Field(default_factory=list, max_length=10)
    locked: bool = False
    user_confirmed: bool = True
    sources: list[MemorySourceInput] = Field(default_factory=list, max_length=12)
    idempotency_key: str | None = Field(default=None, max_length=160)

    @field_validator("title", "content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("字段不能为空")
        return text


class UpdateMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_revision: int = Field(ge=1)
    memory_layer: MemoryLayer | None = None
    title: str | None = Field(default=None, min_length=1, max_length=160)
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    why_remembered: str | None = Field(default=None, max_length=500)
    scope_type: MemoryScopeType | None = None
    scope_task_id: str | None = Field(default=None, max_length=64)
    scope_topic: str | None = Field(default=None, max_length=200)
    use_cases: list[str] | None = Field(default=None, max_length=10)
    resume_auto_override: bool | None = None
    change_reason: str = Field(default="", max_length=240)
    actor: Literal["user", "agent"] = "user"
    idempotency_key: str | None = Field(default=None, max_length=160)


class LockMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locked: bool
    auto_override_paused: bool | None = None
    base_revision: int | None = Field(default=None, ge=1)


class ConfirmMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = True


class ArchiveMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archived: bool = True


class RestoreMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_revision: int | None = Field(default=None, ge=1)
    reason: str = Field(default="", max_length=240)


class PurgeMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False
