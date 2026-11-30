"""候选知识分级治理（v0.7 Task 51）。

只依据可复现的确定性证据决定候选走向，不把“模型自信”“关键词命中”
“多个模型一致”当成晋升依据：

```text
A  deterministic   规则/原生元数据/表格/用户确认：沿用原有自动晋升
B  quote_verified  主体/数值/单位/限定条件全部逐字出现在同一引文，
                   且引文不含否定、推测、引用他人研究：自动晋升
C  review          证据合法但需要语义判断（定义、关系、冲突等）：待审核
D  unsupported     缺少可核验依据：应在提交校验阶段拒绝
```

治理动作全部写入 `knowledge_candidate_events`，不删除未处理候选；
批量晋升只允许 A/B 级，C 级必须逐条审核。
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta

from . import store

TIER_DETERMINISTIC = "A"
TIER_QUOTE_VERIFIED = "B"
TIER_REVIEW = "C"
TIER_UNSUPPORTED = "D"

_TIER_SCORE = {
    TIER_DETERMINISTIC: 90, TIER_QUOTE_VERIFIED: 80,
    TIER_REVIEW: 50, TIER_UNSUPPORTED: 10,
}
_NEGATION = re.compile(
    r"(?:未|并未|尚未|从未|没有|不曾)(?:使用|采用|检测|发现|纳入|采集|保留|达到|是|为)"
    r"|(?:并非|不是|不属于|不支持|不能|不会)")
_UNCERTAIN = re.compile(
    r"(?:可能|或许|也许|推测|估计|预计|疑似|有待|尚不|不确定|大约|约)")
_EXTERNAL_REFERENCE = re.compile(
    r"(?:研究表明|研究显示|据报道|文献显示|已有研究|前人研究|引自|参考了)")
_DOI = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")

REVIEW_STATUS = "needs_review"
APPROVED_STATUS = "approved"
EXPIRED_STATUS = "expired"


def _compact(text: str) -> str:
    return "".join(str(text or "").split())


def _value_variants(value) -> set[str]:
    text = str(value)
    variants = {text, text.replace(",", "")}
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return {_compact(item) for item in variants if item}
    variants.add(str(number))
    if number.is_integer():
        variants.add(str(int(number)))
    return {_compact(item) for item in variants if item}


def assess(payload: dict, evidence: list[dict], source: str, *,
          deterministic_sources: set[str] | None = None) -> dict:
    """判定候选等级；返回 tier / verification_level / eligible_auto / reasons。"""
    deterministic_sources = deterministic_sources or set()
    reasons: list[str] = []
    if source in deterministic_sources:
        return {
            "tier": TIER_DETERMINISTIC,
            "verification_level": "source_supported",
            "eligible_auto": True,
            "eligible_bulk": True,
            "priority": _TIER_SCORE[TIER_DETERMINISTIC],
            "reasons": ["deterministic_source"],
        }
    quotes = [_compact(item.get("quote")) for item in evidence or []
              if item.get("quote")]
    if not quotes:
        return {
            "tier": TIER_UNSUPPORTED,
            "verification_level": "unverified",
            "eligible_auto": False,
            "eligible_bulk": False,
            "priority": _TIER_SCORE[TIER_UNSUPPORTED],
            "reasons": ["missing_quote"],
        }
    joined = "".join(quotes)
    if _NEGATION.search(joined) or _UNCERTAIN.search(joined):
        reasons.append("negated_or_uncertain")
    if _EXTERNAL_REFERENCE.search(joined):
        reasons.append("external_reference")
    subject = _compact(payload.get("subject"))
    kind = payload.get("knowledge_type")
    predicate = payload.get("predicate")
    if kind == "measurement" and predicate == "value":
        if not subject or subject not in joined:
            reasons.append("subject_not_verbatim")
        if not any(variant and variant in joined
                   for variant in _value_variants(payload.get("value"))):
            reasons.append("value_not_verbatim")
        unit = _compact(payload.get("unit"))
        if unit and unit not in joined:
            reasons.append("unit_not_verbatim")
    elif kind == "definition" and predicate == "defined_as":
        if not subject or subject not in joined:
            reasons.append("subject_not_verbatim")
        definition = _compact(payload.get("value"))
        if not definition or definition not in joined:
            reasons.append("definition_not_verbatim")
    elif kind == "relation" and predicate == "mentions_doi":
        if not _DOI.search(joined):
            reasons.append("identifier_not_verbatim")
        elif subject and subject not in joined:
            reasons.append("subject_not_verbatim")
    else:
        reasons.append("requires_semantic_review")
    for key, values in (payload.get("qualifiers") or {}).items():
        for value in values if isinstance(values, list) else [values]:
            if _compact(value) not in joined:
                reasons.append(f"qualifier_not_verbatim:{key}")
    eligible = not reasons
    tier = TIER_QUOTE_VERIFIED if eligible else TIER_REVIEW
    priority = _TIER_SCORE[tier] + (
        5 if eligible and payload.get("qualifiers") else 0)
    # 非确定性来源永远不自动进入正式知识：B 级只表示“逐字可核验、
    # 可批量审核”，避免把“引文里有数字/关键词”当成晋升依据。
    return {
        "tier": tier,
        "verification_level": "quote_verified" if eligible else "reference_validated",
        "eligible_auto": False,
        "eligible_bulk": eligible,
        "priority": priority,
        "reasons": reasons,
    }


def event(conn: sqlite3.Connection, candidate_id: str, action: str, *,
          actor: str = "governance", reason: str | None = None) -> None:
    conn.execute(
        "INSERT INTO knowledge_candidate_events"
        " (event_id, candidate_id, action, actor, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        ("kce_" + uuid.uuid4().hex[:16], candidate_id, action, actor,
         reason, store.now_iso()))


def backlog(conn: sqlite3.Connection, *, overdue_days: int = 14,
            stale_days: int = 30) -> dict:
    """候选与待审核原子的积压；只统计，不删除。"""
    candidates = {
        row["status"]: int(row["n"]) for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM knowledge_candidates"
            " GROUP BY status")
    }
    atoms = {
        row["lifecycle_status"]: int(row["n"]) for row in conn.execute(
            "SELECT lifecycle_status, COUNT(*) AS n FROM knowledge_atoms"
            " GROUP BY lifecycle_status")
    }
    tiers = {
        (row["tier"] or "unknown"): int(row["n"]) for row in conn.execute(
            "SELECT tier, COUNT(*) AS n FROM knowledge_candidates"
            " WHERE status = ? GROUP BY tier", (REVIEW_STATUS,))
    }
    now = datetime.now().astimezone()

    def _older_than(days: int) -> int:
        cutoff = (now - timedelta(days=max(0, days))).isoformat(timespec="seconds")
        return int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_candidates"
            " WHERE status = ? AND updated_at <= ?",
            (REVIEW_STATUS, cutoff)).fetchone()[0])

    rejected_reasons = {
        row["reason"] or "": int(row["n"]) for row in conn.execute(
            "SELECT reason, COUNT(*) AS n FROM knowledge_candidates"
            " WHERE status = 'rejected' GROUP BY reason")
    }
    unsupported = sum(
        count for reason, count in rejected_reasons.items()
        if any(token in reason for token in (
            "unsupported", "missing", "quote", "subject", "value", "unit")))
    return {
        "candidates": candidates,
        "atoms": atoms,
        "review_queue": candidates.get(REVIEW_STATUS, 0),
        "overdue": _older_than(overdue_days),
        "stale": _older_than(stale_days),
        "unsupported": unsupported,
        "duplicate": candidates.get("merged", 0),
        "auto_promoted": int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_candidate_events"
            " WHERE action = 'promote_auto'").fetchone()[0]),
        "tiers": tiers,
        "overdue_days": overdue_days,
        "stale_days": stale_days,
        "statement": "统计候选与待审核原子；过期只标记，不删除未处理候选。",
    }


def queue(conn: sqlite3.Connection, *, status: str = REVIEW_STATUS,
          knowledge_type: str | None = None, source: str | None = None,
          tier: str | None = None, limit: int = 50, offset: int = 0) -> dict:
    where = ["status = ?"]
    params: list = [status]
    if knowledge_type:
        where.append("knowledge_type = ?")
        params.append(knowledge_type)
    if source:
        where.append("source = ?")
        params.append(source)
    if tier:
        where.append("COALESCE(tier, '') = ?")
        params.append(tier)
    clause = " AND ".join(where)
    total = int(conn.execute(
        f"SELECT COUNT(*) FROM knowledge_candidates WHERE {clause}",
        params).fetchone()[0])
    rows = conn.execute(
        "SELECT candidate_id, knowledge_type, statement, source, status, tier,"
        " verification_level, priority, reason, atom_id, created_at, updated_at"
        f" FROM knowledge_candidates WHERE {clause}"
        " ORDER BY priority DESC, updated_at ASC LIMIT ? OFFSET ?",
        [*params, max(1, min(limit, 200)), max(0, offset)]).fetchall()
    items = []
    for row in rows:
        evidence_count = conn.execute(
            "SELECT COUNT(*) FROM knowledge_atom_evidence WHERE atom_id = ?",
            (row["atom_id"],)).fetchone()[0] if row["atom_id"] else 0
        items.append({**dict(row), "evidence_count": int(evidence_count)})
    return {"total": total, "items": items, "status": status}


def review(conn: sqlite3.Connection, candidate_id: str, action: str, *,
           actor: str = "user", reason: str | None = None) -> dict:
    """单条审核：approve / reject / expire；所有动作写审计事件。"""
    candidate = conn.execute(
        "SELECT * FROM knowledge_candidates WHERE candidate_id = ?",
        (candidate_id,)).fetchone()
    if candidate is None:
        return {"candidate_id": candidate_id, "status": "missing"}
    if action not in {"approve", "reject", "expire"}:
        return {"candidate_id": candidate_id, "status": "invalid_action"}
    if candidate["status"] in {APPROVED_STATUS, "rejected", EXPIRED_STATUS}:
        return {"candidate_id": candidate_id, "status": candidate["status"],
                "reason": "already_final"}
    now = store.now_iso()
    atom_id = candidate["atom_id"]
    if action == "approve":
        if not atom_id:
            return {"candidate_id": candidate_id, "status": "no_atom"}
        conn.execute(
            "UPDATE knowledge_atoms SET lifecycle_status = 'active',"
            " verification_level = COALESCE(verification_level, 'reviewed'),"
            " updated_at = ? WHERE atom_id = ?", (now, atom_id))
        status = APPROVED_STATUS
        event(conn, candidate_id, "review_approve", actor=actor, reason=reason)
    elif action == "reject":
        if atom_id:
            conn.execute(
                "UPDATE knowledge_atoms SET lifecycle_status = 'rejected',"
                " updated_at = ? WHERE atom_id = ?", (now, atom_id))
        status = "rejected"
        event(conn, candidate_id, "review_reject", actor=actor, reason=reason)
    else:
        if atom_id:
            conn.execute(
                "UPDATE knowledge_atoms SET lifecycle_status = 'rejected',"
                " updated_at = ? WHERE atom_id = ?", (now, atom_id))
        status = EXPIRED_STATUS
        event(conn, candidate_id, "expire", actor=actor, reason=reason)
    conn.execute(
        "UPDATE knowledge_candidates SET status = ?, reason = ?, reviewed_at = ?,"
        " reviewed_by = ?, updated_at = ? WHERE candidate_id = ?",
        (status, reason or candidate["reason"], now, actor, now, candidate_id))
    return {"candidate_id": candidate_id, "status": status, "atom_id": atom_id}


def bulk_review(conn: sqlite3.Connection, candidate_ids: list[str], action: str,
                *, actor: str = "user", reason: str | None = None,
                limit: int = 200) -> dict:
    """批量审核：approve 只允许 A/B 级；其余逐条返回跳过原因。"""
    handled, skipped = [], []
    for candidate_id in candidate_ids[: max(1, min(limit, 500))]:
        candidate = conn.execute(
            "SELECT tier, status FROM knowledge_candidates WHERE candidate_id = ?",
            (candidate_id,)).fetchone()
        if candidate is None:
            skipped.append({"candidate_id": candidate_id, "reason": "missing"})
            continue
        if action == "approve" and (candidate["tier"] or "") not in {
                TIER_DETERMINISTIC, TIER_QUOTE_VERIFIED}:
            skipped.append({"candidate_id": candidate_id,
                            "reason": "tier_requires_individual_review"})
            continue
        result = review(conn, candidate_id, action, actor=actor, reason=reason)
        if result["status"] in {"missing", "invalid_action", "no_atom"}:
            skipped.append({"candidate_id": candidate_id,
                            "reason": result["status"]})
        else:
            handled.append(result)
    return {"handled": handled, "skipped": skipped,
            "handled_count": len(handled), "skipped_count": len(skipped)}


def expire_stale(conn: sqlite3.Connection, *, days: int = 30,
                 actor: str = "maintenance", limit: int = 500) -> dict:
    """把超期未审核候选标记为 expired；不删除记录，保留审计链。"""
    cutoff = (datetime.now().astimezone()
              - timedelta(days=max(0, days))).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT candidate_id FROM knowledge_candidates"
        " WHERE status = ? AND updated_at <= ? LIMIT ?",
        (REVIEW_STATUS, cutoff, max(1, min(limit, 2000)))).fetchall()
    for row in rows:
        review(conn, row["candidate_id"], "expire", actor=actor,
               reason=f"stale_over_{days}_days")
    return {"expired": len(rows), "days": days}
