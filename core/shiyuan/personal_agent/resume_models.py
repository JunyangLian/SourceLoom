"""Personal Agent（Beta 5.0）“接着上次做”数据契约与白名单映射。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import RefInput

MAX_MODEL_CALLS = 2
MAX_RETRIEVAL_CALLS = 2
MAX_EVIDENCE_ITEMS = 8
CANDIDATE_PAGE_SIZE = 5

TOTAL_BUDGET_S = 24.0
WORK_CUTOFF_S = 20.0
PER_MODEL_CALL_MAX_S = 8.0

_STATE_LABELS = {
    "current": "版本未变",
    "pending": "有更新待确认",
    "changed": "版本已变",
    "unavailable": "已移除或不在范围",
    "check_failed": "本次未能核验",
}

_REASON_NOTICES = {
    "version_changed": "原知识库已确认采用新版，当前依据不能继续沿用旧摘录。",
    "file_modified_unindexed": "源文件已在磁盘修改且尚未完成重新索引。",
    "chunk_missing": "文档已重新分块，原片段标识无法对应当前位置。",
    "excerpt_changed": "当前版本同位置的摘录内容已变化。",
    "asset_replaced": "原路径已指向另一份文档资产，停止沿用原引用。",
    "unselected": "该文件已从知识库取消入库。",
    "source_removed": "任务绑定的原知识库已移除。",
    "source_inactive": "任务绑定的原知识库当前已停用。",
    "asset_superseded": "原文档已被其他版本取代。",
    "pending_update": "磁盘存在待确认更新；在知识库确认前，暂不向模型或新建议透传未确认摘录。",
    "scope_mismatch": "引用不属于当前任务范围。",
    "location_missing": "原文件位置已不存在。",
    "location_unavailable": "原文件当前离线或不可访问。",
    "asset_unavailable": "原文档资产当前不可用。",
    "no_current_version": "该文档当前没有已解析版本。",
    "check_failed": "本次核验未能完成，暂不沿用缓存摘录。",
    "incomplete_review": "核验结果不完整，已停止沿用缓存摘录。",
}


class ResumeRequest(BaseModel):
    """POST /api/personal-agent/resume 请求体，严格禁止额外参数。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=500)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    base_revision: int | None = Field(default=None, ge=1, strict=True)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    candidate_offset: int = Field(default=0, ge=0, le=1000, strict=True)
    candidate_q: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_semantics(self) -> "ResumeRequest":
        if self.base_revision is not None and self.task_id is None:
            raise ValueError("指定任务版本时必须同时提供任务标识")
        if self.candidate_q is not None and not self.candidate_q.strip():
            self.candidate_q = None
        return self


def strict_ref_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """校验并投影严格 9 字段引用身份，剥离 path、snippet 等衍生字段。"""
    validated = RefInput(
        source_id=raw["source_id"],
        location_id=raw["location_id"],
        asset_id=raw["asset_id"],
        version_id=raw["version_id"],
        chunk_id=raw["chunk_id"],
        start=int(raw["start"]),
        end=int(raw["end"]),
        normalization=raw["normalization"],
        quote_hash=raw["quote_hash"],
    )
    return validated.model_dump()


def state_label(state: str) -> str:
    return _STATE_LABELS.get(state, "状态未知")


def reason_notice(reason: str | None) -> str:
    if not reason:
        return "引用状态已变化，请在手动工作区复核。"
    return _REASON_NOTICES.get(reason, f"核验状态变化（{reason}），请在手动工作区复核。")
