"""Personal Agent（Beta 2）数据契约与异常定义。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PaError(Exception):
    """Beta 2 业务异常：映射到结构化 HTTP 错误体，不泄露路径或 SQL。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = dict(extra or {})

    @property
    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


def _clean_terms(terms: list[str]) -> list[str]:
    if any(not term or len(term) > 100 for term in terms):
        raise ValueError("每条核对关键词限 1 至 100 个字符")
    return list(dict.fromkeys(terms))


class RefInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_id: str = Field(min_length=1, max_length=128)
    location_id: str = Field(min_length=1, max_length=128)
    asset_id: str = Field(min_length=1, max_length=128)
    version_id: str = Field(min_length=1, max_length=128)
    chunk_id: str = Field(min_length=1, max_length=128)
    start: int = Field(ge=0, strict=True)
    end: int = Field(ge=1, strict=True)
    normalization: Literal["ws-v1"]
    quote_hash: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def validate_bounds(self) -> "RefInput":
        if self.end <= self.start:
            raise ValueError("引用区间结束偏移必须大于起始偏移")
        return self


class CandidatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    goal: str = Field(min_length=1, max_length=500)
    hard_constraints: list[str] = Field(default_factory=list, max_length=6)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    max_chars: int = Field(default=4000, ge=200, le=12000, strict=True)
    focus_asset_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("hard_constraints")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        return _clean_terms(terms)


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128)
    goal: str = Field(min_length=1, max_length=500)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    hard_constraints: list[str] = Field(default_factory=list, max_length=6)
    progress: str = Field(default="", max_length=4000)
    next_step: str = Field(default="", max_length=4000)
    references: list[RefInput] = Field(default_factory=list, max_length=8)
    max_chars: int = Field(default=4000, ge=200, le=12000, strict=True)

    @field_validator("hard_constraints")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        return _clean_terms(terms)


class UpdateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: str = Field(min_length=1, max_length=128)
    base_revision: int = Field(ge=1, strict=True)
    goal: str = Field(min_length=1, max_length=500)
    hard_constraints: list[str] = Field(default_factory=list, max_length=6)
    progress: str = Field(default="", max_length=4000)
    next_step: str = Field(default="", max_length=4000)
    references: list[RefInput] = Field(default_factory=list, max_length=8)
    max_chars: int = Field(default=4000, ge=200, le=12000, strict=True)

    @field_validator("hard_constraints")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        return _clean_terms(terms)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str | None = Field(default=None, min_length=1, max_length=128)
    base_revision: int | None = Field(default=None, ge=1, strict=True)
    source_id: str | None = Field(default=None, min_length=1, max_length=128)
    goal: str | None = Field(default=None, max_length=500)
    hard_constraints: list[str] = Field(default_factory=list, max_length=6)
    references: list[RefInput] = Field(default_factory=list, max_length=8)

    @field_validator("hard_constraints")
    @classmethod
    def validate_terms(cls, terms: list[str]) -> list[str]:
        return _clean_terms(terms)


class TextSpanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: int = Field(ge=0, strict=True)
    end: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def validate_bounds(self) -> "TextSpanInput":
        if self.end <= self.start:
            raise ValueError("区间结束偏移必须大于起始偏移")
        return self


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1, max_length=128)
    base_revision: int = Field(ge=1, strict=True)
    left_ref: RefInput
    right_ref: RefInput
    focus: str = Field(min_length=1, max_length=100)
    left_span: TextSpanInput | None = None
    right_span: TextSpanInput | None = None

    @model_validator(mode="after")
    def validate_distinct_refs(self) -> "CompareRequest":
        if self.left_ref.model_dump() == self.right_ref.model_dump():
            raise ValueError("左右两侧不能选择完全相同的原文引用")
        return self


class DecisionOptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    option_id: Literal["A", "B"]
    label: str = Field(min_length=1, max_length=100)
    qualitative_notes: str = Field(default="", max_length=1000)


class DecisionConstraintInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    constraint_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["amount", "duration"]
    operator: Literal["<=", "<", ">=", ">", "==", "range"]
    value: str = Field(min_length=1, max_length=40)
    range_high: str | None = Field(default=None, max_length=40)
    unit: str = Field(min_length=1, max_length=24)
    tax_basis: Literal["included", "excluded", "unspecified"] = "unspecified"
    start_event: str | None = Field(default=None, max_length=40)
    scope_note: str | None = Field(default=None, max_length=100)
    source_mode: Literal["user_defined", "evidence"] = "user_defined"
    source_ref: RefInput | None = None
    source_span: TextSpanInput | None = None
    confirmed: bool | None = None

    @model_validator(mode="after")
    def validate_constraint(self) -> "DecisionConstraintInput":
        from decimal import Decimal, InvalidOperation
        from . import compare_extract as cx

        if self.confirmed is None:
            self.confirmed = self.source_mode == "user_defined"

        def _dec(raw: str) -> Decimal:
            try:
                d = Decimal(raw.replace(",", "").replace("\u2212", "-").replace("\uff0d", "-"))
            except InvalidOperation as exc:
                raise ValueError("硬约束数值格式无效") from exc
            if not d.is_finite():
                raise ValueError("硬约束数值必须为有限实数")
            return d

        v_lo = _dec(self.value)
        if self.operator == "range":
            if self.range_high is None:
                raise ValueError("区间约束必须同时指定上限值")
            v_hi = _dec(self.range_high)
            if v_hi < v_lo:
                raise ValueError("区间上限不能小于下限")
        elif self.range_high is not None:
            raise ValueError("非区间约束不应传入区间上限")

        spec = cx._UNIT_LOOKUP.get(self.unit.strip())  # noqa: SLF001
        if spec is None:
            raise ValueError(f"暂不支持该约束单位：{self.unit}")
        fam = spec[1]
        if self.kind == "amount" and fam not in ("currency_cny", "currency_usd"):
            raise ValueError("金额约束仅支持人民币或美元单位")
        if self.kind == "duration" and fam not in (
            "duration_exact",
            "workday",
            "calendar_day",
            "trading_day",
            "month",
            "day_unspecified",
        ):
            raise ValueError("时长约束仅支持受支持的时长或日期单位")

        if self.source_mode == "evidence":
            if self.source_ref is None:
                raise ValueError("来自原文的硬约束必须提供原文引用")
        elif self.source_ref is not None or self.source_span is not None:
            raise ValueError("用户设定约束不应附带原文引用或选区")
        return self


class DecisionBindingInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    option_id: Literal["A", "B"]
    constraint_id: str = Field(min_length=1, max_length=64)
    ref: RefInput
    span: TextSpanInput | None = None
    relation_mode: Literal["same_metric", "quote_against_budget"] = "same_metric"
    confirmed: bool = False


class DecisionEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1, max_length=128)
    base_revision: int = Field(ge=1, strict=True)
    question: str = Field(min_length=1, max_length=300)
    options: list[DecisionOptionInput] = Field(min_length=2, max_length=2)
    constraints: list[DecisionConstraintInput] = Field(min_length=1, max_length=4)
    bindings: list[DecisionBindingInput] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def validate_structure(self) -> "DecisionEvaluateRequest":
        opt_ids = [o.option_id for o in self.options]
        if set(opt_ids) != {"A", "B"}:
            raise ValueError("方案列表必须严格包含方案 A 与方案 B")
        c_ids = [c.constraint_id for c in self.constraints]
        if len(set(c_ids)) != len(c_ids):
            raise ValueError("硬约束编号不能重复")
        c_set = set(c_ids)
        seen_cells: set[tuple[str, str]] = set()
        for b in self.bindings:
            if b.constraint_id not in c_set:
                raise ValueError("证据绑定指向了不存在的硬约束")
            key = (b.option_id, b.constraint_id)
            if key in seen_cells:
                raise ValueError("同一方案的同一约束只能绑定一条有效证据")
            seen_cells.add(key)
        return self


class DecisionCreateRequest(DecisionEvaluateRequest):
    request_id: str = Field(min_length=1, max_length=128)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    choice: Literal["A", "B", "defer"]
    rationale: str = Field(default="", max_length=4000)
    next_step: str = Field(default="", max_length=4000)
