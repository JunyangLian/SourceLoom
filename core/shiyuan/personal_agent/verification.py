"""Personal Agent 统一事实与引用核验契约（v0.13 Track A）。

将普通 RAG 问答（`fact_checks.py` / `agent.py`）与 Personal Agent（`grounding.py`）
的字面核验与文档生效状态核验收敛到同一套纯函数底座：
- 零数据库访问、零模型调用、零 `pa_*` 表耦合；
- 统一输入契约 `EvidenceWindow` 与输出契约 `VerificationIssue`；
- 保守校验：匹配通过不代表语义完全正确，仅拦截可客观证明的编号/数值/单位/原句/状态升级错误。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from . import semantics

_VALID_CLAIM_KINDS = frozenset({"fact", "decision", "inference", "gap"})
_MAX_STRUCTURED_CLAIMS = 12
_MAX_CLAIM_TEXT_LEN = 280
_MIN_BINDING_QUOTE_LEN = 4

_CITE = re.compile(r"\[(\d{1,3})\]")
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?%?")
_QUANTITY = re.compile(
    r"([+-]?\d+(?:\.\d+)?)\s*(亿元|万元|元|英亩|公里|千米|米|千克|毫克|公斤|克|"
    r"小时|分钟|秒|天|年|月|日|%|(?:km|kg|mg|ms|acres?|GB|MB|TB)(?![a-z]))",
    re.I,
)
_ALIASES = {
    "acre": "英亩",
    "acres": "英亩",
    "kg": "千克",
    "公斤": "千克",
    "km": "公里",
    "千米": "公里",
    "mg": "毫克",
}
_CURRENT_RULE_RE = re.compile(
    r"(?:现行(?:规则|规定|条款|要求|制度|规范)|当前(?:规则|规定|要求|制度)|"
    r"目前(?:的)?(?:规则|规定|要求|制度)|现在(?:的)?(?:规则|规定|要求))"
)


@dataclass(frozen=True)
class EvidenceWindow:
    """统一证据窗口契约，供普通 RAG 与 Personal Agent 共用。"""

    n: int | str
    text: str
    name: str = ""
    source_id: str | None = None
    page: int | None = None
    sheet: str | None = None
    doc_status: str | None = None

    @classmethod
    def from_obj(cls, obj: EvidenceWindow | Mapping[str, Any]) -> EvidenceWindow:
        if isinstance(obj, cls):
            return obj
        return cls(
            n=obj.get("n", ""),
            text=str(obj.get("text") or obj.get("snippet") or obj.get("excerpt") or ""),
            name=str(obj.get("name") or ""),
            source_id=str(obj["source_id"]) if obj.get("source_id") is not None else None,
            page=int(obj["page"]) if obj.get("page") is not None else None,
            sheet=str(obj["sheet"]) if obj.get("sheet") is not None else None,
            doc_status=str(obj["doc_status"]) if obj.get("doc_status") is not None else None,
        )


@dataclass(frozen=True)
class VerificationIssue:
    """统一核验问题契约。"""

    kind: str
    detail: str
    severity: str = "error"
    source_ids: tuple[str, ...] = ()
    clause: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "detail": self.detail}


def normalize(text: str) -> str:
    return semantics.normalize_text(text)


def quantities(text: str) -> set[tuple[str, str]]:
    """Only literal units, no guessed conversions."""
    cleaned = re.sub(r"(?<=\d)-(?=\d)", " ", normalize(_CITE.sub("", text)))
    return {(v, _ALIASES.get(unit.lower(), unit.lower())) for v, unit in _QUANTITY.findall(cleaned)}


def numbers(text: str) -> set[str]:
    # Avoid treating range delimiters as signs or citation labels as values.
    cleaned = re.sub(r"(?<=\d)-(?=\d)", " ", normalize(_CITE.sub("", text)))
    return set(_NUMBER.findall(cleaned))


def compact(text: str) -> str:
    return re.sub(r"\s+", "", normalize(text))


def extract_quotes(text: str, *, min_len: int = 8) -> list[str]:
    pattern = re.compile(rf"“([^”\n]{{{min_len},}})”|「([^」\n]{{{min_len},}})」")
    return [a or b for a, b in pattern.findall(str(text or "")) if (a or b)]


def check_literal_support(
    claim: str,
    evidence_texts: Sequence[str],
    *,
    source_ids: tuple[str, ...] = (),
    min_quote_len: int = 8,
) -> list[VerificationIssue]:
    """核对断言中的数值、单位与直接引文是否均能落到实际引用的原文集合中。"""
    clean = re.sub(r"^\s*(?:[-*]|\d+[、.]\s+)", "", _CITE.sub("", str(claim or "")))
    joined = "\n".join(str(t or "") for t in evidence_texts)
    issues: list[VerificationIssue] = []

    missing = numbers(clean) - numbers(joined)
    if missing:
        issues.append(VerificationIssue(
            kind="number",
            detail="引文中未找到数值 " + "、".join(sorted(missing)[:6]),
            source_ids=source_ids,
            clause=clean.strip(),
        ))

    observed = quantities(joined)
    units = [
        (value, unit)
        for value, unit in quantities(clean) - observed
        if value not in missing and any(v == value for v, _ in observed)
    ]
    if units:
        issues.append(VerificationIssue(
            kind="unit",
            detail="引文中的单位需要核对 " + "、".join(v + u for v, u in sorted(units)[:6]),
            source_ids=source_ids,
            clause=clean.strip(),
        ))

    ev_compacts = [compact(t) for t in evidence_texts]
    for raw_quote in extract_quotes(clean, min_len=min_quote_len):
        quote = compact(raw_quote)
        if quote and not any(quote in ec for ec in ev_compacts):
            issues.append(VerificationIssue(
                kind="quote",
                detail="引文中未找到原句「" + quote[:48] + "」",
                source_ids=source_ids,
                clause=clean.strip(),
            ))
    return issues


def check_document_status_upgrade(
    claim: str,
    evidence_windows: Sequence[EvidenceWindow],
) -> VerificationIssue | None:
    """拦截将未批准讨论稿/提议或已废止/撤销文件升级表述为“现行规定/规则”。"""
    if not evidence_windows:
        return None
    clean = re.sub(r"\s+", "", _CITE.sub("", str(claim or "")))
    if not _CURRENT_RULE_RE.search(clean):
        return None
    if semantics.UNCONFIRMED_CUE_RE.search(clean) or semantics.REVOKED_DOC_RE.search(clean):
        return None

    statuses: list[str] = []
    for win in evidence_windows:
        st = win.doc_status or semantics.classify_rule_document_status(win.name, win.text)
        statuses.append(st)
    if statuses and all(st in {"draft_or_unconfirmed", "revoked"} for st in statuses):
        src_ids = tuple(str(w.n) for w in evidence_windows if w.n != "")
        reason_label = "已撤销/失效" if all(st == "revoked" for st in statuses) else "尚未批准的讨论稿/提议或已失效"
        return VerificationIssue(
            kind="status_upgrade",
            detail=f"引用来源为{reason_label}，不能表述为现行规定",
            source_ids=src_ids,
            clause=clean[:80],
        )
    return None


def verify_citation_windows(
    sections: Sequence[tuple[str, str]] | Sequence[list[str]],
    windows: Sequence[EvidenceWindow | Mapping[str, Any]],
    *,
    check_doc_status: bool = True,
) -> list[VerificationIssue]:
    """按实际引用窗口逐句核验（在重新编号前调用），不扩展至整份文件。"""
    normalized_windows = [EvidenceWindow.from_obj(w) for w in windows]
    lookup: dict[int, EvidenceWindow] = {}
    for win in normalized_windows:
        try:
            lookup[int(win.n)] = win
        except (TypeError, ValueError):
            continue

    issues: list[VerificationIssue] = []
    for _, body in sections:
        text = re.sub(r"([。！？])\s*((?:\[\d{1,3}\])+)", r"\2\1", str(body or ""))
        for part in re.split(r"[。！？\n]+", text):
            refs = [int(n) for n in _CITE.findall(part)]
            if not refs:
                continue
            cited_windows = [lookup[n] for n in refs if n in lookup]
            if len(cited_windows) != len(refs):
                issues.append(VerificationIssue(
                    kind="invalid_reference",
                    detail="引用编号缺失或越界",
                    source_ids=tuple(str(n) for n in refs if n not in lookup),
                    clause=part.strip(),
                ))
            if not cited_windows:
                continue
            src_ids = tuple(str(w.n) for w in cited_windows)
            issues.extend(check_literal_support(
                part,
                [w.text for w in cited_windows],
                source_ids=src_ids,
                min_quote_len=8,
            ))
            if check_doc_status:
                status_issue = check_document_status_upgrade(part, cited_windows)
                if status_issue is not None:
                    issues.append(status_issue)

    deduped: dict[str, VerificationIssue] = {}
    for issue in issues:
        deduped.setdefault(issue.detail, issue)
    return list(deduped.values())[:8]


# ---------------------------------------------------------------- Track B：结构化证据绑定契约

@dataclass(frozen=True)
class StructuredClaim:
    """结构化证据绑定主张：将每条断言显式绑定到 E#/M# 来源与原文子串。"""

    claim_text: str
    kind: str
    source_ids: tuple[str, ...] = ()
    memory_ids: tuple[str, ...] = ()
    supporting_quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_text": self.claim_text,
            "kind": self.kind,
            "source_ids": list(self.source_ids),
            "memory_ids": list(self.memory_ids),
            "supporting_quote": self.supporting_quote,
        }


def parse_structured_claims(raw_claims: Any) -> tuple[list[StructuredClaim] | None, str | None]:
    """校验并解析模型输出的可选 `claims` 结构化数组。"""
    if not isinstance(raw_claims, list):
        return None, "claims 必须是数组"
    if len(raw_claims) > _MAX_STRUCTURED_CLAIMS:
        return None, f"claims 数量超过上限（{_MAX_STRUCTURED_CLAIMS}）"

    parsed: list[StructuredClaim] = []
    for idx, item in enumerate(raw_claims, start=1):
        if not isinstance(item, dict):
            return None, f"第 {idx} 条 claim 必须是对象"
        claim_text = " ".join(re.sub(r"[\r\n\t]+", " ", str(item.get("claim_text") or "")).split())
        if not claim_text:
            return None, f"第 {idx} 条 claim 缺少 claim_text"
        if len(claim_text) > _MAX_CLAIM_TEXT_LEN:
            return None, f"第 {idx} 条 claim_text 过长"
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in _VALID_CLAIM_KINDS:
            return None, f"第 {idx} 条 claim 的 kind 无效：{kind or '(empty)'}"

        raw_sids = item.get("source_ids")
        if raw_sids is None:
            source_ids: list[str] = []
        elif isinstance(raw_sids, list):
            source_ids = list(dict.fromkeys(str(s or "").strip() for s in raw_sids if str(s or "").strip()))
        else:
            return None, f"第 {idx} 条 claim 的 source_ids 必须是数组"

        raw_mids = item.get("memory_ids")
        if raw_mids is None:
            memory_ids: list[str] = []
        elif isinstance(raw_mids, list):
            memory_ids = list(dict.fromkeys(str(m or "").strip() for m in raw_mids if str(m or "").strip()))
        else:
            return None, f"第 {idx} 条 claim 的 memory_ids 必须是数组"

        supporting_quote = " ".join(re.sub(r"[\r\n\t]+", " ", str(item.get("supporting_quote") or "")).split())
        parsed.append(StructuredClaim(
            claim_text=claim_text,
            kind=kind,
            source_ids=tuple(source_ids),
            memory_ids=tuple(memory_ids),
            supporting_quote=supporting_quote,
        ))
    return parsed, None


def _is_valid_decision_memory(mem: Mapping[str, Any]) -> bool:
    if str(mem.get("category") or "") != "task_decision":
        return False
    if not bool(mem.get("user_confirmed")):
        return False
    if str(mem.get("status") or "").lower() in {"deleted", "archived", "purged", "needs_review"}:
        return False
    if str(mem.get("verify_state") or "").lower() in {"revoked", "deleted", "purged", "invalidated"}:
        return False
    return True


def verify_structured_claims(
    claims: Sequence[StructuredClaim],
    evidence_windows: Sequence[EvidenceWindow | Mapping[str, Any]],
    recalled_memories: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """对结构化 `claims` 执行确定性客观不变量核验（fail-closed）。"""
    ev_by_id: dict[str, EvidenceWindow] = {}
    for raw_w in evidence_windows:
        win = EvidenceWindow.from_obj(raw_w)
        key = str(win.n).strip()
        if not key:
            continue
        ev_by_id[key] = win
        if key.isdigit():
            ev_by_id[f"E{key}"] = win

    mem_by_id: dict[str, Mapping[str, Any]] = {}
    for mem in recalled_memories or ():
        if not isinstance(mem, Mapping):
            continue
        mid = str(mem.get("id") or "").strip()
        if mid:
            mem_by_id[mid] = mem

    accepted: list[StructuredClaim] = []
    rejected: list[dict[str, Any]] = []
    all_issues: list[VerificationIssue] = []
    verified_e_ids: list[str] = []
    verified_m_ids: list[str] = []

    for claim in claims:
        issues: list[VerificationIssue] = []

        bad_sids = [sid for sid in claim.source_ids if sid not in ev_by_id]
        if bad_sids:
            issues.append(VerificationIssue(
                kind="invalid_reference",
                detail=f"引用了不存在的原文编号：{'、'.join(bad_sids)}",
                source_ids=tuple(bad_sids),
                clause=claim.claim_text,
            ))

        bad_mids = [mid for mid in claim.memory_ids if mid not in mem_by_id]
        if bad_mids:
            issues.append(VerificationIssue(
                kind="invalid_memory_reference",
                detail=f"引用了未召回的记忆编号：{'、'.join(bad_mids)}",
                source_ids=tuple(bad_mids),
                clause=claim.claim_text,
            ))

        if claim.kind == "gap":
            if issues:
                rejected.append({"claim": claim, "issues": issues})
                all_issues.extend(issues)
            else:
                accepted.append(claim)
                for sid in claim.source_ids:
                    if sid not in verified_e_ids:
                        verified_e_ids.append(sid)
                for mid in claim.memory_ids:
                    if mid not in verified_m_ids:
                        verified_m_ids.append(mid)
            continue

        cited_windows = [ev_by_id[sid] for sid in claim.source_ids if sid in ev_by_id]
        cited_mems = [mem_by_id[mid] for mid in claim.memory_ids if mid in mem_by_id]

        # 按 kind 检查最小来源绑定要求
        if claim.kind == "fact":
            if not cited_windows:
                issues.append(VerificationIssue(
                    kind="missing_evidence_source",
                    detail="fact 声明必须绑定至少一条有效原文证据编号（不能仅凭个人记忆断言文档事实）",
                    clause=claim.claim_text,
                ))
            if len(compact(claim.supporting_quote)) < _MIN_BINDING_QUOTE_LEN:
                issues.append(VerificationIssue(
                    kind="missing_quote",
                    detail=f"fact 声明缺少长度至少为 {_MIN_BINDING_QUOTE_LEN} 的 supporting_quote",
                    source_ids=claim.source_ids,
                    clause=claim.claim_text,
                ))
        elif claim.kind == "decision":
            valid_dec_mems = [m for m in cited_mems if _is_valid_decision_memory(m)]
            if not valid_dec_mems and not cited_windows:
                issues.append(VerificationIssue(
                    kind="missing_decision_source",
                    detail="decision 声明必须绑定有效的已确认历史决定记忆或原文证据编号",
                    source_ids=claim.source_ids + claim.memory_ids,
                    clause=claim.claim_text,
                ))
        elif claim.kind == "inference":
            if not cited_windows and not cited_mems:
                issues.append(VerificationIssue(
                    kind="missing_evidence_source",
                    detail="inference 声明必须绑定至少一条有效原文或记忆编号",
                    clause=claim.claim_text,
                ))

        # 引文子串包含检查
        if claim.supporting_quote and (cited_windows or cited_mems):
            q_compact = compact(claim.supporting_quote)
            if cited_windows:
                haystacks = [compact(w.text) for w in cited_windows]
            else:
                haystacks = [compact(str(m.get("content") or "")) for m in cited_mems]
            if q_compact and not any(q_compact in h for h in haystacks):
                issues.append(VerificationIssue(
                    kind="quote_mismatch",
                    detail=f"supporting_quote 未在所引来源原文中找到：「{claim.supporting_quote[:48]}」",
                    source_ids=claim.source_ids if cited_windows else claim.memory_ids,
                    clause=claim.claim_text,
                ))

        # 数值与单位字面核验
        cited_texts = [w.text for w in cited_windows] + [str(m.get("content") or "") for m in cited_mems]
        if cited_texts:
            issues.extend(check_literal_support(
                claim.claim_text,
                cited_texts,
                source_ids=claim.source_ids or claim.memory_ids,
                min_quote_len=4,
            ))

        # 批次/轮次一致性核验
        claim_cohorts = set(semantics.extract_cohorts(claim.claim_text))
        if claim_cohorts and (cited_windows or cited_mems):
            src_cohorts: set[str] = set()
            for w in cited_windows:
                src_cohorts.update(semantics.extract_cohorts(f"{w.name} {w.text}"))
            for m in cited_mems:
                src_cohorts.update(semantics.extract_cohorts(
                    f"{m.get('title') or ''} {m.get('scope_topic') or ''} {m.get('content') or ''}"
                ))
            if not claim_cohorts.issubset(src_cohorts):
                issues.append(VerificationIssue(
                    kind="cohort_mismatch",
                    detail=f"声明适用批次/轮次（{'、'.join(sorted(claim_cohorts))}）与所引来源不一致",
                    source_ids=claim.source_ids or claim.memory_ids,
                    clause=claim.claim_text,
                ))

        # 文档生效状态升级拦截
        if cited_windows:
            st_issue = check_document_status_upgrade(claim.claim_text, cited_windows)
            if st_issue is not None:
                issues.append(st_issue)

        if issues:
            rejected.append({"claim": claim, "issues": issues})
            all_issues.extend(issues)
        else:
            accepted.append(claim)
            for sid in claim.source_ids:
                if sid not in verified_e_ids:
                    verified_e_ids.append(sid)
            for mid in claim.memory_ids:
                if mid not in verified_m_ids:
                    verified_m_ids.append(mid)

    return {
        "accepted": accepted,
        "rejected": rejected,
        "issues": all_issues,
        "selected_ids": verified_e_ids,
        "used_memory_ids": verified_m_ids,
    }
