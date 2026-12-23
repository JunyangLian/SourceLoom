"""Personal Agent 主动跟进版本扫描、模型复核队列与换版重绑引擎（v0.13 拆分自 followups.py）。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

from .. import indexer, store
from . import evidence, maintenance, resume_model, rule_matcher
from .conversation_models import clean_ref_dict
from .followup_rules import (
    INITIAL_BATCH,
    LOOKBACK_BATCH,
    LOOKBACK_WINDOW_S,
    MAX_DIRECT_REFS,
    MAX_NEAR_REFS,
    MAX_REVIEW_ATTEMPTS,
    MODEL_TOTAL_BUDGET_S,
    PENDING_REVIEW_BATCH,
    STALE_CLAIM_S,
    _Clause,
    _REVIEW_DEFER_ERRORS,
    _SILENCE_TEXT,
    _build_ref,
    _candidate_key,
    _clause_hash,
    _cursor_tuple,
    _due_reached,
    _evaluate_clause,
    _evidence_payload,
    _expire_if_due,
    _infer_blockers,
    _invalidate_finding,
    _json_dict,
    _json_list,
    _legacy_review_key,
    _load_followup,
    _local_summary,
    _location_label,
    _new_stats,
    _prepare,
    _review_key,
    _stop_followup,
    _uid,
    _current_version_for_asset,
    extract_clauses,
    get_state,
    status,
)

def _resolve_scope(conn, followup: dict[str, Any]) -> tuple[str | None, str | None]:
    """返回 (限定的 source_id, 阻断原因)。显式限定任务/知识库时，缺任务、任务被删或来源失效必须阻断。"""
    scope_type = str(followup["scope_type"] or "all")
    if scope_type == "source":
        sid = str(followup.get("scope_source_id") or "")
        if not sid:
            return None, "scope_unspecified"
        row = conn.execute("SELECT state FROM sources WHERE source_id = ?", (sid,)).fetchone()
        if row is None or row["state"] != "active":
            return None, "source_unavailable"
        return sid, None
    if scope_type == "task":
        tid = str(followup.get("scope_task_id") or followup.get("task_id") or "")
        if not tid:
            return None, "scope_unspecified"
        row = conn.execute("SELECT source_id FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            return None, "task_deleted"
        if row["source_id"]:
            srow = conn.execute("SELECT state FROM sources WHERE source_id = ?", (row["source_id"],)).fetchone()
            if srow is None or srow["state"] != "active":
                return None, "source_unavailable"
            return str(row["source_id"]), None
        # 任务未绑定知识库时，任务范围本来就是全部已入库资料
        return None, None
    return None, None


# 复合游标：同一可用时间戳内也按版本 ID、位置 ID 翻页，批次填满时仍能持续推进
_AVAILABLE_VERSION_SQL = """
WITH av AS (
    SELECT v.version_id, v.asset_id, v.hash, al.source_id, al.location_id, al.path, al.ext,
           al.selected_at, pa.created_at AS parsed_at, v.observed_at,
           GREATEST(v.observed_at, COALESCE(al.selected_at, ''), COALESCE(pa.created_at, '')) AS available_at
    FROM content_versions v
    JOIN asset_locations al ON al.asset_id = v.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
    JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'
    JOIN parse_artifacts pa ON pa.version_id = v.version_id AND pa.state = 'ok' AND pa.parser_signature = ?
    WHERE v.is_current = 1 AND v.state = 'confirmed'
      AND (?::text IS NULL OR al.source_id = ?)
      AND (?::text IS NULL OR EXISTS (
            SELECT 1 FROM chunks c WHERE c.version_id = v.version_id AND (c.text LIKE ? OR c.search_text LIKE ?)))
)
SELECT * FROM av
WHERE ((available_at, version_id, location_id) > (?, ?, ?))
  AND (?::text IS NULL OR available_at <= ?)
ORDER BY available_at, version_id, location_id
LIMIT ?
"""


def _available_versions(
    conn,
    *,
    after: tuple[str, str, str] | None,
    limit: int,
    source_id: str | None = None,
    subject: str = "",
    until_at: str | None = None,
) -> list[dict[str, Any]]:
    """只读列出已选入、可用、索引完成的现行版本；after 为复合游标（不含），until_at 为回看上界。"""
    cursor = after or ("", "", "")
    like = f"%{subject}%" if subject else None
    rows = conn.execute(
        _AVAILABLE_VERSION_SQL,
        (
            str(indexer.PARSER_SIGNATURE),
            source_id,
            source_id,
            like,
            like,
            like,
            cursor[0],
            cursor[1],
            cursor[2],
            until_at,
            until_at,
            max(1, min(500, limit)),
        ),
    ).fetchall()
    return [dict(r) for r in rows]


def _record_candidate(
    conn,
    *,
    followup_id: str,
    reason: str,
    clause: _Clause,
    version: dict[str, Any],
    depends: dict[str, Any],
    now_ts: str,
) -> bool:
    family = reason.split(":", 1)[0]
    cur = conn.execute(
        """
        INSERT INTO pa_findings (
            finding_id, followup_id, dedup_key, state, silence_reason, summary,
            evidence_json, pending_json, model_json, depends_json,
            asset_id, version_id, observed_at, created_at, updated_at
        ) VALUES (?, ?, ?, 'candidate', ?, ?, '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?)
        ON CONFLICT (followup_id, dedup_key) WHERE review_key IS NULL DO NOTHING
        RETURNING finding_id
        """,
        (
            _uid("pafind"),
            followup_id,
            _candidate_key(followup_id, family, clause.text),
            reason,
            _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{clause.text[:60]}）",
            json.dumps(depends, ensure_ascii=False),
            str(version["asset_id"]),
            str(version["version_id"]),
            str(version.get("available_at") or now_ts),
            now_ts,
            now_ts,
        ),
    ).fetchone()
    return cur is not None


# _invalidate_finding moved to followup_rules.py (imported above)


def _model_judgement(
    conn,
    *,
    followup: dict[str, Any],
    source_id: str | None,
    asset_ids: list[str],
    candidates: list[dict[str, Any]],
    budget: resume_model.ResumeBudget,
) -> tuple[dict[str, Any] | None, str | None]:
    auth = resume_model.authorize_resume_model(conn, source_id=source_id, asset_ids=asset_ids)
    if not auth.get("allowed"):
        return None, "model_unavailable"
    system_prompt = (
        "你是个人知识库的核对助手。用户此前缺少一项依据，现在系统给出若干候选原文片段（编号 C1、C2…）。\n"
        "其中部分片段与用户用词不同，可能只是同义改写或措辞不同；只有在确实直接回答了缺口、对象与轮次一致时才选择。\n"
        "只能依据给定片段判断哪些片段直接回答了缺口；不得补充片段之外的事实，不得编造编号。\n"
        "只输出 JSON：{\"selected_ids\": [\"C1\"], \"reason\": \"一句话原因\", \"pending\": [\"仍需用户核对的条件\"]}\n"
        "若没有任何片段直接回答缺口，selected_ids 设为 []。pending 最多 3 条、每条不超过 60 字。"
    )
    lines = [f"缺口：{followup['gap_text']}", f"对象：{followup['subject']}", "候选片段："]
    for c in candidates:
        loc = _location_label(c["clause"])
        lines.append(f"[{c['cid']}]{'（' + loc + '）' if loc else ''} {c['clause'].text}")
    data, err_code, _ = resume_model._invoke_json_model(  # noqa: SLF001
        conn,
        auth=auth,
        budget=budget,
        system_prompt=system_prompt,
        untrusted_blocks=[("followup_and_candidates", "\n".join(lines))],
    )
    if data is None:
        return None, err_code or "model_error"
    valid = {c["cid"] for c in candidates}
    raw_sel = data.get("selected_ids")
    if not isinstance(raw_sel, list):
        return None, "invalid_model_json"
    selected: list[str] = []
    for sid in raw_sel:
        s = str(sid or "").strip()
        if s not in valid:
            return None, "invalid_model_json"
        if s not in selected:
            selected.append(s)
    reason = " ".join(str(data.get("reason") or "").split())[:160]
    pending: list[str] = []
    raw_pending = data.get("pending")
    if isinstance(raw_pending, list):
        for p in raw_pending[:3]:
            cp = " ".join(str(p or "").split())[:80]
            if cp and resume_model._is_safe_text(cp):  # noqa: SLF001
                pending.append(cp)
    if reason and not resume_model._is_safe_text(reason):  # noqa: SLF001
        reason = ""
    return {"selected_ids": selected, "reason": reason, "pending": pending}, None


# ---------------------------------------------------------------- 单个版本的核对


def _subject_in_version(conn, version: dict[str, Any], subject: str) -> bool:
    """轻量预筛：版本任一分片未出现主体词时直接静默，不加载全文。"""
    if not subject:
        return True
    row = conn.execute(
        "SELECT 1 FROM chunks WHERE version_id = ? AND (text LIKE ? OR search_text LIKE ?) LIMIT 1",
        (str(version["version_id"]), f"%{subject}%", f"%{subject}%"),
    ).fetchone()
    return row is not None


def _followup_active(conn, followup: dict[str, Any]) -> str | None:
    """复核结束后的状态核对：跟进仍为 active 且修订号未变、后台开关未关，否则返回放弃原因。"""
    row = conn.execute("SELECT status, revision FROM pa_followups WHERE followup_id = ?", (followup["followup_id"],)).fetchone()
    if row is None:
        return "followup_cancelled"
    if row["status"] == "paused":
        return "followup_paused"
    if row["status"] != "active":
        return "followup_cancelled"
    if int(row["revision"]) != int(followup["revision"]):
        return "followup_changed"
    state = get_state(conn)
    if not state["enabled"]:
        return "background_disabled"
    return None


def _dependency_alive(conn, depends: dict[str, Any]) -> str | None:
    cid = depends.get("conversation_id")
    if cid:
        row = conn.execute("SELECT status FROM pa_conversations WHERE conversation_id = ?", (cid,)).fetchone()
        if row is None or row["status"] != "active":
            return "conversation_deleted"
    tid = depends.get("task_id")
    if tid:
        row = conn.execute("SELECT 1 FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        if row is None:
            return "task_deleted"
    mid = depends.get("memory_id")
    if mid:
        row = conn.execute("SELECT status FROM pa_memories WHERE memory_id = ?", (mid,)).fetchone()
        if row is None or row["status"] in ("deleted",):
            return "memory_deleted"
    return None


def _scope_blocked_for_findings(conn, followup: dict[str, Any]) -> str | None:
    _, blocked = _resolve_scope(conn, followup)
    return blocked


def _completion_once(followup: dict[str, Any]) -> bool:
    completion = _json_dict(followup.get("completion_json"))
    return bool(completion.get("once", True)) and str(completion.get("type") or "evidence_found") == "evidence_found"


def _finding_blockers(pending_json: Any) -> list[str]:
    return _infer_blockers(pending_json)


def _has_complete_evidence(conn, followup_id: str, *, exclude_finding_id: str | None = None) -> bool:
    """是否存在可交付的完整依据（无阻塞条件、未被否定关联）。"""
    rows = conn.execute(
        "SELECT finding_id, pending_json FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link'",
        (followup_id,),
    ).fetchall()
    for r in rows:
        if exclude_finding_id and str(r["finding_id"]) == exclude_finding_id:
            continue
        if not _finding_blockers(r["pending_json"]):
            return True
    return False


def _stored_heading(row) -> str | None:
    dep = _json_dict(row["depends_json"])
    if dep.get("heading") is not None:
        return str(dep.get("heading") or "")
    ev = _json_list(row["evidence_json"])
    if ev and isinstance(ev[0], dict) and ev[0].get("heading") is not None:
        return str(ev[0].get("heading") or "")
    return None


def _rebind_finding(
    conn,
    *,
    existing,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    doc_name: str,
    now_ts: str,
) -> bool:
    """同一资产、同一规则、同一标题语境时，把已有发现挂到新版精确引用上（不重复提醒、不重复调用模型）。"""
    state = str(existing["state"])
    if state == "invalidated":
        state = str(existing["prev_state"] or "ready")
    dep = dict(_json_dict(existing["depends_json"]))
    dep.update({"version_id": str(version["version_id"]), "asset_id": str(version["asset_id"])})
    if state == "candidate":
        old_hash = str(dep.get("clause_hash") or "")
        if not old_hash and dep.get("clause_text"):
            old_hash = _clause_hash(str(dep.get("clause_text")), str(dep.get("heading") or ""))
        old_heading = dep.get("heading")
        match = next((b for b in bound if _clause_hash(b["clause"].text, b["clause"].heading) == old_hash), None)
        if not old_hash or match is None:
            return False
        if old_heading is not None and str(old_heading) != match["clause"].heading:
            return False
        dep.update({"heading": match["clause"].heading, "clause_hash": _clause_hash(match["clause"].text, match["clause"].heading)})
        dep.pop("clause_text", None)
        conn.execute(
            "UPDATE pa_findings SET state = 'candidate', silence_reason = ?, prev_state = NULL, version_id = ?,"
            " asset_id = ?, depends_json = ?::jsonb, observed_at = ?, updated_at = ? WHERE finding_id = ?",
            (
                existing["silence_reason"],
                str(version["version_id"]),
                str(version["asset_id"]),
                json.dumps(dep, ensure_ascii=False),
                str(version.get("available_at") or now_ts),
                now_ts,
                existing["finding_id"],
            ),
        )
        return True
    # ready / resolved：优先按旧证据逐条匹配新版同一片段与同一标题语境；失效清空证据后按片段摘要匹配
    old_ev = _json_list(existing["evidence_json"])
    new_bound: list[dict[str, Any]] = []
    if old_ev:
        for e in old_ev:
            if not isinstance(e, dict):
                return False
            old_excerpt = evidence.normalize_ws_v1(str(e.get("excerpt") or e.get("snippet") or "")).strip("。；; ")
            old_heading = e.get("heading")
            matches = [
                b for b in bound
                if evidence.normalize_ws_v1(b["clause"].text).strip("。；; ") == old_excerpt
                and (old_heading is None or str(old_heading) == b["clause"].heading)
            ]
            if len(matches) != 1:
                return False
            new_bound.append(matches[0])
    else:
        selected_hashes = [str(x) for x in (dep.get("selected_hashes") or [])]
        old_heading = dep.get("heading")
        for h in selected_hashes:
            matches = [
                b for b in bound
                if _clause_hash(b["clause"].text, b["clause"].heading) == h
                and (old_heading is None or str(old_heading) == b["clause"].heading or len(selected_hashes) > 1)
            ]
            if len(matches) != 1:
                return False
            new_bound.append(matches[0])
    if not new_bound:
        return False
    first = new_bound[0]
    restored_pending = [str(x) for x in (dep.get("pending_items") or _json_dict(existing["pending_json"]).get("items") or [])]
    restored_blockers = [str(x) for x in (dep.get("blockers") or _finding_blockers(existing["pending_json"]))]
    dep.update({
        "heading": first["clause"].heading,
        "clause_hash": _clause_hash(first["clause"].text, first["clause"].heading),
        "selected_hashes": [_clause_hash(b["clause"].text, b["clause"].heading) for b in new_bound],
        "pending_items": restored_pending[:5],
        "blockers": restored_blockers,
    })
    dep.pop("clause_text", None)
    summary = _local_summary(doc_name, first["clause"], restored_pending[:5] if restored_blockers else [])
    pending_payload = {"items": restored_pending[:5], "blockers": restored_blockers} if (restored_pending or restored_blockers) else {}
    conn.execute(
        "UPDATE pa_findings SET state = ?, silence_reason = NULL, prev_state = NULL, summary = ?,"
        " evidence_json = ?::jsonb, pending_json = ?::jsonb,"
        " version_id = ?, asset_id = ?, depends_json = ?::jsonb, observed_at = ?, updated_at = ? WHERE finding_id = ?",
        (
            state if state in ("ready", "resolved") else existing["state"],
            summary,
            json.dumps(_evidence_payload(doc_name, new_bound), ensure_ascii=False),
            json.dumps(pending_payload, ensure_ascii=False),
            str(version["version_id"]),
            str(version["asset_id"]),
            json.dumps(dep, ensure_ascii=False),
            str(version.get("available_at") or now_ts),
            now_ts,
            existing["finding_id"],
        ),
    )
    return True


def _handle_existing_review(
    conn,
    *,
    existing,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    doc_name: str,
    now_ts: str,
    new_key: str,
) -> dict[str, Any] | None:
    """同一复核身份已存在时的处置：去重、换版重绑或（旧记录标题语境不同）返回 None 以重新复核。"""
    state = str(existing["state"])
    review_state = str(existing["review_state"] or "") if "review_state" in existing.keys() else ""
    is_legacy_key = str(existing["review_key"] or "") != new_key
    if is_legacy_key:
        stored = _stored_heading(existing)
        if stored is not None and bound and stored != bound[0]["clause"].heading:
            # 标题语境已变化：旧记录属于旧语境，允许按新身份重新判断
            return None
    if state == "reviewing":
        return {"outcome": "duplicate"}
    if state in ("dismissed", "resolved"):
        return {"outcome": "duplicate"}
    if state == "invalidated" and (existing["silence_reason"] or "") != "version_superseded":
        return {"outcome": "duplicate"}
    same_asset = str(existing["asset_id"] or "") == str(version["asset_id"])
    # 待复核/已拒绝/已耗尽的同一输入：不重复排队；待复核换版时先重绑到新版同一片段
    if review_state in ("pending", "reviewing", "rejected", "exhausted", "legacy"):
        if review_state == "pending" and same_asset and str(existing["version_id"] or "") != str(version["version_id"]):
            with conn:
                if _rebind_finding(conn, existing=existing, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts):
                    return {"outcome": "rebound", "finding_id": existing["finding_id"]}
        return {"outcome": "duplicate"}
    if same_asset and str(existing["version_id"] or "") != str(version["version_id"]):
        with conn:
            if _rebind_finding(conn, existing=existing, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts):
                return {"outcome": "rebound", "finding_id": existing["finding_id"]}
    return {"outcome": "duplicate"}


def _check_version(
    conn,
    *,
    followup: dict[str, Any],
    version: dict[str, Any],
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    semantic_recall: bool = True,
    resume_finding_id: str | None = None,
) -> dict[str, Any]:
    fid = str(followup["followup_id"])
    subject = str(followup["subject"] or "")
    if not _subject_in_version(conn, version, subject):
        return {"outcome": "subject_mismatch"}
    chunks = maintenance._load_chunks_for_version(conn, version_id=str(version["version_id"]), asset_id=str(version["asset_id"]))  # noqa: SLF001
    if not chunks:
        return {"outcome": "indexing_incomplete"}
    clauses = extract_clauses(chunks, is_injection_fn=maintenance.contains_prompt_injection)
    doc_name = str(version.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    followup_ctx = {**followup, "_doc_name": doc_name}
    direct: list[_Clause] = []
    near: list[tuple[str, _Clause]] = []
    blocked: list[tuple[str, _Clause]] = []
    for cl in clauses:
        kind, reason = _evaluate_clause(followup_ctx, cl, now=now_dt)
        if kind == "direct":
            direct.append(cl)
        elif kind == "near":
            near.append((reason or "paraphrase_unconfirmed", cl))
        elif reason and not reason.startswith("subject_mismatch"):
            blocked.append((reason, cl))
    direct.sort(key=lambda c: (-c.score, c.ordinal, c.span_start))
    near.sort(key=lambda item: (-item[1].score, item[1].ordinal, item[1].span_start))
    depends_base = dict(_json_dict(followup["depends_json"]))
    depends_base.update({"version_id": str(version["version_id"]), "asset_id": str(version["asset_id"])})

    def _record_pairs(pairs: list[tuple[str, _Clause]]) -> int:
        seen: set[str] = set()
        recorded = 0
        for reason, cl in pairs:
            family = reason.split(":", 1)[0]
            if family in seen:
                continue
            seen.add(family)
            dep = {**depends_base, "heading": cl.heading, "clause_hash": _clause_hash(cl.text, cl.heading)}
            if _record_candidate(conn, followup_id=fid, reason=reason, clause=cl, version=version, depends=dep, now_ts=now_ts):
                recorded += 1
        return recorded

    bound_direct: list[dict[str, Any]] = []
    for cl in direct[:MAX_DIRECT_REFS]:
        built = _build_ref(conn, version, cl)
        if built is not None:
            ref, excerpt = built
            bound_direct.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": "", "kind": "direct"})
    bound_near: list[dict[str, Any]] = []
    if semantic_recall:
        for reason, cl in near[:MAX_NEAR_REFS]:
            built = _build_ref(conn, version, cl)
            if built is not None:
                ref, excerpt = built
                bound_near.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": "", "kind": "near", "near_reason": reason})
    all_bound = bound_direct + bound_near

    if not all_bound:
        # 没有可复核候选：只记录同一对象候选的静默原因；未进入复核的近似片段也按原静默原因保留
        pairs = list(blocked) + (list(near) if not bound_near else [])
        return {"outcome": "silent", "recorded_candidates": _record_pairs(pairs)}

    verdict = evidence.verify_references(conn, [b["ref"] for b in all_bound], None)
    items = verdict.get("items") or []
    current_bound: list[dict[str, Any]] = []
    for b, it in zip(all_bound, items):
        if it.get("state") == "current":
            b["snippet"] = it.get("snippet") or b["excerpt"]
            current_bound.append(b)
    if not current_bound:
        return {"outcome": "reference_not_current"}
    for i, b in enumerate(current_bound, start=1):
        b["cid"] = f"C{i}"
    bound_direct = [b for b in current_bound if b["kind"] == "direct"]
    bound_near = [b for b in current_bound if b["kind"] == "near"]

    new_key = _review_key(fid, [(b["clause"].text, b["clause"].heading) for b in current_bound])
    legacy_key = _legacy_review_key(fid, [b["clause"].text for b in current_bound])
    resume_row = None
    if resume_finding_id is not None:
        resume_row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (resume_finding_id,)).fetchone()
        if resume_row is None or str(resume_row["state"]) != "candidate" or str(resume_row["review_state"] or "") != "pending":
            return {"outcome": "duplicate"}
    existing = conn.execute(
        "SELECT * FROM pa_findings WHERE followup_id = ? AND review_key IN (?, ?) ORDER BY created_at ASC LIMIT 1",
        (fid, new_key, legacy_key),
    ).fetchone()
    finding_id: str | None = None
    attempts_prev = 0
    if resume_row is not None:
        if existing is None or str(existing["finding_id"]) != str(resume_row["finding_id"]):
            # 同一版本的候选集合已变化或已被其它流程处理：旧等待项失效，下一次扫描按新输入处理
            with conn:
                _invalidate_finding(conn, str(resume_row["finding_id"]), "followup_changed", now_ts)
            return {"outcome": "duplicate"}
        # 原子占用等待项：多连接并发时只有一个能领取
        with conn:
            claimed = conn.execute(
                "UPDATE pa_findings SET state = 'reviewing', review_state = 'reviewing', claimed_at = ?, updated_at = ?"
                " WHERE finding_id = ? AND state = 'candidate' AND review_state = 'pending' RETURNING finding_id",
                (now_ts, now_ts, resume_finding_id),
            ).fetchone()
        if claimed is None:
            return {"outcome": "duplicate"}
        finding_id = str(resume_finding_id)
        attempts_prev = int(resume_row["review_attempts"] or 0)
    else:
        if existing is not None:
            handled = _handle_existing_review(
                conn, existing=existing, version=version, bound=current_bound, doc_name=doc_name, now_ts=now_ts, new_key=new_key
            )
            if handled is not None:
                return handled
        will_call_model = budget is not None and budget.can_call_model()
        if not bound_direct and bound_near and not will_call_model:
            # 只有近似候选且本轮不能调用模型：持久化为待复核，由等待队列独立于游标与回看窗口公平续跑
            queued = _queue_pending_review(
                conn, followup_id=fid, review_key=new_key, version=version, bound=bound_near, depends_base=depends_base, now_ts=now_ts
            )
            if queued is None:
                return {"outcome": "duplicate"}
            return {"outcome": "candidate", "finding_id": queued, "pending": True}
        # 稳定复核身份 + 原子占用：同一输入只复核一次，手动与后台重叠时后者直接跳过
        finding_id = _claim_review(conn, followup_id=fid, review_key=new_key, version=version, depends=depends_base, now_ts=now_ts)
        if finding_id is None:
            return {"outcome": "duplicate"}

    # 模型复核（占用已提交，等待期间不持有写锁）：严格候选与近似候选一起给模型编号
    model_out: dict[str, Any] = {}
    state = "ready"
    silence: str | None = None
    chosen_direct = list(bound_direct)
    chosen_near: list[dict[str, Any]] = []
    summary_clause: _Clause | None = None
    has_strict = bool(bound_direct)
    final_review = "done"
    final_next_at: str | None = None
    final_error: str | None = None
    final_attempts = attempts_prev
    if resume_row is not None and (budget is None or not budget.can_call_model()):
        # 领取后预算恰好用尽：原样放回等待队列，不计失败次数
        with conn:
            conn.execute(
                "UPDATE pa_findings SET state = 'candidate', review_state = 'pending', claimed_at = NULL,"
                " review_next_at = ?, updated_at = ? WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                (now_ts, now_ts, finding_id),
            )
        return {"outcome": "duplicate"}
    if budget is not None and budget.can_call_model():
        # 新请求发出前重核资格：跟进状态与修订号、依赖、范围与后台开关
        pre_block = _followup_active(conn, followup) or _dependency_alive(conn, depends_base) or _scope_blocked_for_findings(conn, followup)
        if pre_block is not None:
            with conn:
                _invalidate_finding(conn, finding_id, pre_block, now_ts)
            return {"outcome": "abandoned", "reason": pre_block}
        judgement, err = _model_judgement(
            conn,
            followup=followup_ctx,
            source_id=_resolve_scope(conn, followup_ctx)[0],
            asset_ids=[str(version["asset_id"])],
            candidates=current_bound,
            budget=budget,
        )
        if judgement is not None:
            selected = set(judgement["selected_ids"])
            valid_ids = {b["cid"] for b in current_bound}
            agreed = bool(selected) and selected <= valid_ids
            model_out = {"selected_ids": judgement["selected_ids"], "reason": judgement["reason"], "agreed": agreed}
            if not agreed:
                # 模型明确拒绝全部近似候选：静默终态，同一输入不再自动送模
                if not has_strict and not selected:
                    final_review = "rejected"
                if has_strict or not selected:
                    state, silence = "candidate", ("model_rule_disagreement" if has_strict else (bound_near[0].get("near_reason") if bound_near else "paraphrase_unconfirmed"))
                else:
                    # 模型选择了部分无效内容：保持候选
                    state, silence = "candidate", (bound_near[0].get("near_reason") if bound_near else "paraphrase_unconfirmed")
                summary_clause = (bound_direct or bound_near)[0]["clause"]
                chosen_direct, chosen_near = [], []
            else:
                chosen_direct = [b for b in bound_direct if b["cid"] in selected]
                chosen_near = [b for b in bound_near if b["cid"] in selected]
                target_clause = (chosen_direct or chosen_near)[0]["clause"]
                for p in judgement["pending"]:
                    if p not in target_clause.pending:
                        target_clause.pending.append(p)
                for b in chosen_near:
                    note = "原文用词与缺口不同（同义表述），已由模型复核确认，请核对是否适用。"
                    if note not in b["clause"].pending:
                        b["clause"].pending.append(note)
        else:
            model_out = {"error": err}
            final_error = err
            if err in _REVIEW_DEFER_ERRORS:
                # 没有真正发出模型请求（未配置/未授权/额度受限/时间切停）：保留待复核，不计失败次数
                if not has_strict and bound_near:
                    final_review = "pending"
                    final_next_at = now_ts
            elif not has_strict and bound_near:
                # 真实请求失败（超时、格式异常等）：有界重试，耗尽后保留待核实静默
                final_attempts = attempts_prev + 1
                if final_attempts < MAX_REVIEW_ATTEMPTS:
                    final_review = "pending"
                    final_next_at = now_ts
                else:
                    final_review = "exhausted"
            if not bound_direct and bound_near:
                # 只有近似候选且模型不可用或超时：未经证实，保持候选
                state, silence = "candidate", (bound_near[0].get("near_reason") or "paraphrase_unconfirmed")
                summary_clause = bound_near[0]["clause"]
                chosen_direct, chosen_near = [], []
    elif not bound_direct and bound_near:
        # 本轮不调用模型（模型未配置或超出预算）：近似材料保持待复核，严格候选本地交付
        state, silence = "candidate", (bound_near[0].get("near_reason") or "paraphrase_unconfirmed")
        summary_clause = bound_near[0]["clause"]
        chosen_direct, chosen_near = [], []
        final_review = "pending"
        final_next_at = now_ts

    chosen = chosen_direct + chosen_near
    pending: list[str] = []
    blockers: list[str] = []
    if state == "ready" and chosen:
        for b in chosen:
            for p in b["clause"].pending:
                if p not in pending:
                    pending.append(p)
            for code in b["clause"].blockers:
                if code not in blockers:
                    blockers.append(code)
        # 非阻塞提示（如有效报价的有效期）保留在 pending 明细里，不重复拼进主摘要
        summary = _local_summary(doc_name, chosen[0]["clause"], pending if blockers else [])
        complete = not blockers
    else:
        clause_for_summary = summary_clause or (chosen[0]["clause"] if chosen else (bound_direct or bound_near)[0]["clause"])
        family = str(silence or "paraphrase_unconfirmed").split(":", 1)[0]
        if silence == "model_rule_disagreement":
            summary = _SILENCE_TEXT[family] + " " + _local_summary(doc_name, clause_for_summary, [])
        else:
            summary = _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{clause_for_summary.text[:60]}）"
            if final_review == "exhausted":
                summary = summary + " " + _SILENCE_TEXT["model_review_exhausted"]
        complete = False
    context_clause = (chosen[0]["clause"] if (state == "ready" and chosen) else (summary_clause or (bound_direct or bound_near)[0]["clause"]))
    depends_final = {**depends_base, "heading": context_clause.heading, "clause_hash": _clause_hash(context_clause.text, context_clause.heading)}
    if state == "ready" and chosen:
        depends_final["selected_hashes"] = [_clause_hash(b["clause"].text, b["clause"].heading) for b in chosen]
        # 重绑时恢复主摘要与未决项所需的最小语境（不存原文以外的派生模型输出）
        depends_final["pending_items"] = pending[:5]
        depends_final["blockers"] = blockers
    # 严格候选被模型否定时为既有回归保留证据投影（便于测试页与候选列表定位）；近似候选保持仅内部候选
    evidence_bounds = chosen if (state == "ready" and chosen) else (
        bound_direct if (state == "candidate" and silence == "model_rule_disagreement" and bound_direct) else []
    )

    # 等待期间资料可能被撤出、替换，跟进可能被取消、暂停或修改：短事务内重新核对后再写入
    with conn:
        abandon = _followup_active(conn, followup) or _dependency_alive(conn, depends_final) or _scope_blocked_for_findings(conn, followup)
        if abandon is None and state == "ready" and chosen:
            recheck = evidence.verify_references(conn, [b["ref"] for b in chosen], None)
            re_items = recheck.get("items") or []
            if not re_items or any(it.get("state") != "current" for it in re_items):
                abandon = "evidence_unavailable"
        if abandon is not None:
            _invalidate_finding(conn, finding_id, abandon, now_ts)
            return {"outcome": "abandoned", "reason": abandon}
        conn.execute(
            """
            UPDATE pa_findings
            SET state = ?, silence_reason = ?, summary = ?, evidence_json = ?::jsonb, pending_json = ?::jsonb,
                model_json = ?::jsonb, depends_json = ?::jsonb, claimed_at = NULL,
                review_state = ?, review_attempts = ?, review_next_at = ?, review_error = ?, updated_at = ?
            WHERE finding_id = ? AND state = 'reviewing'
            """,
            (
                state,
                silence,
                summary,
                json.dumps(_evidence_payload(doc_name, evidence_bounds), ensure_ascii=False) if evidence_bounds else "[]",
                json.dumps({"items": pending[:5], "blockers": blockers} if state == "ready" else {}, ensure_ascii=False),
                json.dumps(model_out, ensure_ascii=False),
                json.dumps(depends_final, ensure_ascii=False),
                final_review,
                final_attempts,
                final_next_at,
                final_error,
                now_ts,
                finding_id,
            ),
        )
        if state == "ready" and complete and _completion_once(followup):
            _stop_followup(conn, fid, "resolved", "evidence_found", now_ts, touch_findings=False, resolved_by_finding_id=finding_id)
    return {"outcome": state, "finding_id": finding_id, "complete": bool(state == "ready" and complete)}


def _queue_pending_review(
    conn,
    *,
    followup_id: str,
    review_key: str,
    version: dict[str, Any],
    bound: list[dict[str, Any]],
    depends_base: dict[str, Any],
    now_ts: str,
) -> str | None:
    """持久化待复核的近似候选：不调用模型，仅占用稳定复核身份并进入等待队列。"""
    first = bound[0]
    reason = str(first.get("near_reason") or first["clause"].near_reason or "paraphrase_unconfirmed")
    family = reason.split(":", 1)[0]
    dep = {
        **depends_base,
        "heading": first["clause"].heading,
        "clause_hash": _clause_hash(first["clause"].text, first["clause"].heading),
    }
    summary = _SILENCE_TEXT.get(family, "候选未出卡。") + f"（{first['clause'].text[:60]}）"
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_findings (
                finding_id, followup_id, dedup_key, review_key, state, review_state, review_attempts,
                silence_reason, summary, evidence_json, pending_json, model_json, depends_json,
                asset_id, version_id, observed_at, review_next_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'candidate', 'pending', 0, ?, ?, '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (followup_id, review_key) WHERE review_key IS NOT NULL DO NOTHING
            RETURNING finding_id
            """,
            (
                _uid("pafind"),
                followup_id,
                "review:" + review_key,
                review_key,
                reason,
                summary,
                json.dumps(dep, ensure_ascii=False),
                str(version["asset_id"]),
                str(version["version_id"]),
                str(version.get("available_at") or now_ts),
                now_ts,
                now_ts,
                now_ts,
            ),
        ).fetchone()
    return str(cur["finding_id"]) if cur else None


def _claim_review(
    conn,
    *,
    followup_id: str,
    review_key: str,
    version: dict[str, Any],
    depends: dict[str, Any],
    now_ts: str,
) -> str | None:
    """原子占用复核身份：已有结果（ready/candidate/invalidated）直接返回 None；崩溃遗留的 reviewing 可超时重占。"""
    stale_before = (datetime.fromisoformat(now_ts) - timedelta(seconds=STALE_CLAIM_S)).isoformat(timespec="microseconds")
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_findings (
                finding_id, followup_id, dedup_key, review_key, state, review_state, claimed_at,
                summary, evidence_json, pending_json, model_json, depends_json,
                asset_id, version_id, observed_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'reviewing', 'reviewing', ?, '', '[]'::jsonb, '{}'::jsonb, '{}'::jsonb, ?::jsonb, ?, ?, ?, ?, ?)
            ON CONFLICT (followup_id, review_key) WHERE review_key IS NOT NULL DO UPDATE
            SET state = 'reviewing', review_state = 'reviewing', claimed_at = EXCLUDED.claimed_at,
                review_next_at = NULL, review_error = NULL, updated_at = EXCLUDED.updated_at
            WHERE pa_findings.state = 'reviewing' AND pa_findings.claimed_at < ?
            RETURNING finding_id
            """,
            (
                _uid("pafind"),
                followup_id,
                "review:" + review_key,
                review_key,
                now_ts,
                json.dumps(depends, ensure_ascii=False),
                str(version["asset_id"]),
                str(version["version_id"]),
                str(version.get("available_at") or now_ts),
                now_ts,
                now_ts,
                stale_before,
            ),
        ).fetchone()
    return str(cur["finding_id"]) if cur else None


def _process_versions(
    conn,
    *,
    followup: dict[str, Any],
    versions: list[dict[str, Any]],
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    stats: dict[str, int],
    semantic_recall: bool = True,
) -> bool:
    """逐版本核对；返回是否已按一次性事项结束（之后不再核对剩余版本）。"""
    prepared = _prepare(followup)
    for version in versions:
        res = _check_version(
            conn,
            followup=prepared,
            version=version,
            now_ts=now_ts,
            now_dt=now_dt,
            budget=budget,
            semantic_recall=semantic_recall,
        )
        stats["versions"] += 1
        outcome = str(res.get("outcome") or "")
        stats[outcome if outcome in stats else "skipped"] += 1
        if res.get("complete") and _completion_once(prepared):
            return True
    return False


_LOAD_VERSION_SQL = """
SELECT v.version_id, v.asset_id, v.hash, al.source_id, al.location_id, al.path, al.ext,
       al.selected_at, pa.created_at AS parsed_at, v.observed_at,
       GREATEST(v.observed_at, COALESCE(al.selected_at, ''), COALESCE(pa.created_at, '')) AS available_at
FROM content_versions v
JOIN asset_locations al ON al.asset_id = v.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'
JOIN parse_artifacts pa ON pa.version_id = v.version_id AND pa.state = 'ok' AND pa.parser_signature = ?
WHERE v.version_id = ? AND v.asset_id = ? AND v.is_current = 1 AND v.state = 'confirmed'
LIMIT 1
"""


def _load_version_for_review(conn, version_id: str, asset_id: str) -> dict[str, Any] | None:
    row = conn.execute(_LOAD_VERSION_SQL, (str(indexer.PARSER_SIGNATURE), version_id, asset_id)).fetchone()
    return dict(row) if row else None


def _version_gone_reason(conn, version_id: str, asset_id: str) -> str:
    row = conn.execute(
        "SELECT is_current, state FROM content_versions WHERE version_id = ? AND asset_id = ?",
        (version_id, asset_id),
    ).fetchone()
    if row is not None and int(row["is_current"] or 0) == 0:
        return "version_superseded"
    return "evidence_unavailable"


def _recover_stale_reviews(conn, now_ts: str, now_dt: datetime) -> None:
    """崩溃恢复：超时仍停留在 reviewing 的待复核项按有界次数回到等待队列或标记耗尽。"""
    stale_before = (now_dt - timedelta(seconds=STALE_CLAIM_S)).isoformat(timespec="microseconds")
    rows = conn.execute(
        "SELECT finding_id, review_attempts FROM pa_findings"
        " WHERE state = 'reviewing' AND review_state = 'reviewing' AND claimed_at IS NOT NULL AND claimed_at < ?",
        (stale_before,),
    ).fetchall()
    if not rows:
        return
    with conn:
        for r in rows:
            attempts = int(r["review_attempts"] or 0) + 1
            if attempts >= MAX_REVIEW_ATTEMPTS:
                conn.execute(
                    "UPDATE pa_findings SET state = 'candidate', review_state = 'exhausted', review_attempts = ?,"
                    " claimed_at = NULL, review_error = 'review_interrupted', review_next_at = NULL, updated_at = ?"
                    " WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                    (attempts, now_ts, r["finding_id"]),
                )
            else:
                conn.execute(
                    "UPDATE pa_findings SET state = 'candidate', review_state = 'pending', review_attempts = ?,"
                    " claimed_at = NULL, review_error = 'review_interrupted', review_next_at = ?, updated_at = ?"
                    " WHERE finding_id = ? AND state = 'reviewing' AND review_state = 'reviewing'",
                    (attempts, now_ts, now_ts, r["finding_id"]),
                )


def _process_pending_reviews(
    conn,
    *,
    now_ts: str,
    now_dt: datetime,
    budget: resume_model.ResumeBudget | None,
    stats: dict[str, int],
    limit: int = PENDING_REVIEW_BATCH,
) -> None:
    """处理持久化的待复核近似候选：独立于正向游标与回看窗口，按等待时间公平续跑，受每轮模型预算约束。"""
    if budget is None:
        return
    _recover_stale_reviews(conn, now_ts, now_dt)
    rows = conn.execute(
        "SELECT finding_id, followup_id FROM pa_findings"
        " WHERE review_state = 'pending' AND state = 'candidate'"
        " AND (review_next_at IS NULL OR review_next_at <= ?)"
        " ORDER BY COALESCE(review_next_at, created_at) ASC, created_at ASC, finding_id ASC"
        " LIMIT ?",
        (now_ts, max(1, min(200, limit))),
    ).fetchall()
    for r in rows:
        finding = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (r["finding_id"],)).fetchone()
        if finding is None or str(finding["state"]) != "candidate" or str(finding["review_state"] or "") != "pending":
            continue
        fid = str(finding["followup_id"])
        finding_id = str(finding["finding_id"])
        followup = _load_followup(conn, fid)
        if followup is None:
            with conn:
                _invalidate_finding(conn, finding_id, "followup_cancelled", now_ts)
            stats["abandoned"] += 1
            continue
        status = str(followup["status"])
        if status == "paused":
            # 暂停只停止主动检查：待复核项保留，恢复后继续
            continue
        if status != "active":
            reason = str(followup.get("stopped_reason") or "followup_cancelled")
            if reason not in _SILENCE_TEXT:
                reason = "followup_cancelled"
            with conn:
                _invalidate_finding(conn, finding_id, reason, now_ts)
            stats["abandoned"] += 1
            continue
        if _due_reached(followup, now_dt):
            _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
            stats["abandoned"] += 1
            continue
        _, blocked = _resolve_scope(conn, followup)
        if blocked:
            with conn:
                _stop_followup(conn, fid, "cancelled", blocked, now_ts)
            stats["abandoned"] += 1
            continue
        dead = _dependency_alive(conn, _json_dict(followup.get("depends_json"))) or _dependency_alive(
            conn, _json_dict(finding["depends_json"])
        )
        if dead:
            with conn:
                _invalidate_finding(conn, finding_id, dead, now_ts)
            stats["abandoned"] += 1
            continue
        if not budget.can_call_model():
            break
        version = _load_version_for_review(conn, str(finding["version_id"]), str(finding["asset_id"]))
        if version is None:
            reason = _version_gone_reason(conn, str(finding["version_id"]), str(finding["asset_id"]))
            with conn:
                _invalidate_finding(conn, finding_id, reason, now_ts)
            stats["abandoned"] += 1
            continue
        res = _check_version(
            conn,
            followup=_prepare(followup),
            version=version,
            now_ts=now_ts,
            now_dt=now_dt,
            budget=budget,
            semantic_recall=True,
            resume_finding_id=finding_id,
        )
        outcome = str(res.get("outcome") or "")
        stats[outcome if outcome in stats else "skipped"] += 1


def _once_required_hashes(row) -> list[str]:
    """一次性事项重绑的身份：优先用已记录的选中片段摘要，旧数据退回按旧摘录 + 标题计算。"""
    dep = _json_dict(row["depends_json"])
    hashes = [str(x) for x in (dep.get("selected_hashes") or []) if x]
    if hashes:
        return list(dict.fromkeys(hashes))
    out: list[str] = []
    for e in _json_list(row["evidence_json"]):
        if not isinstance(e, dict):
            continue
        text = str(e.get("excerpt") or e.get("snippet") or "")
        if not text:
            continue
        heading = str(e.get("heading") or dep.get("heading") or "")
        h = _clause_hash(text, heading)
        if h not in out:
            out.append(h)
    return out


def _clause_occurrence_count(chunks: list[dict[str, Any]], text: str) -> int:
    """按源文档字符偏移近似去重重叠分片，统计同一句在版本中出现的次数，用于判断是否唯一定位。"""
    needle = evidence.normalize_ws_v1(text)
    if not needle:
        return 0
    positions: list[int] = []
    for ch in sorted(chunks, key=lambda c: int(c.get("ordinal") or 0)):
        chunk_norm = evidence.normalize_ws_v1(str(ch.get("text") or ""))
        base = int(ch.get("char_start") or 0)
        cursor = 0
        while True:
            idx = chunk_norm.find(needle, cursor)
            if idx < 0:
                break
            gpos = base + idx
            if not any(abs(gpos - p) <= 8 for p in positions):
                positions.append(gpos)
            cursor = idx + max(1, len(needle))
    return len(positions)


def _mark_once_evidence_lost(conn, row, *, now_ts: str) -> None:
    state = str(row["state"])
    if state != "invalidated":
        with conn:
            _invalidate_finding(conn, str(row["finding_id"]), "evidence_unavailable", now_ts)
    elif str(row["silence_reason"] or "") == "version_superseded":
        with conn:
            conn.execute(
                "UPDATE pa_findings SET silence_reason = ?, summary = ?, updated_at = ? WHERE finding_id = ?",
                ("evidence_unavailable", _SILENCE_TEXT["evidence_unavailable"], now_ts, row["finding_id"]),
            )


def _attempt_once_rebind(conn, row, *, now_ts: str) -> str:
    """一次性已结束事项的原文重绑：只复用同一资产新版中唯一、原文一致的片段，禁止相似句替换或重新全库搜索。"""
    state = str(row["state"])
    if state == "invalidated" and str(row["silence_reason"] or "") != "version_superseded":
        return "skip"
    if state not in ("ready", "resolved", "invalidated"):
        return "skip"
    aid = str(row["asset_id"] or "")
    if not aid:
        return "skip"
    hashes = _once_required_hashes(row)
    if not hashes:
        return "skip"
    version = _current_version_for_asset(conn, aid)
    if version is None:
        selected = conn.execute(
            "SELECT 1 FROM asset_locations al JOIN sources s ON s.source_id = al.source_id AND s.state = 'active'"
            " WHERE al.asset_id = ? AND al.selected = 1 AND al.availability = 'AVAILABLE' LIMIT 1",
            (aid,),
        ).fetchone()
        if selected is None:
            if state in ("ready", "resolved"):
                with conn:
                    _invalidate_finding(conn, str(row["finding_id"]), "evidence_unavailable", now_ts)
            return "invalid"
        return "skip"
    if str(version["version_id"]) == str(row["version_id"]):
        if state == "invalidated":
            return "skip"
        ev = _json_list(row["evidence_json"])
        refs = [clean_ref_dict(e["ref"]) for e in ev if isinstance(e, dict) and e.get("ref")]
        if not refs:
            return "skip"
        verdict = evidence.verify_references(conn, refs, None)
        items = verdict.get("items") or []
        if len(items) == len(refs) and all(str(it.get("state") or "") == "current" for it in items):
            return "current"
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    chunks = maintenance._load_chunks_for_version(conn, version_id=str(version["version_id"]), asset_id=aid)  # noqa: SLF001
    if not chunks:
        return "skip"
    clauses = extract_clauses(chunks, is_injection_fn=maintenance.contains_prompt_injection)
    by_hash: dict[str, list[_Clause]] = {}
    for cl in clauses:
        by_hash.setdefault(_clause_hash(cl.text, cl.heading), []).append(cl)
    bound: list[dict[str, Any]] = []
    for h in hashes:
        matches = by_hash.get(h) or []
        if len(matches) != 1 or _clause_occurrence_count(chunks, matches[0].text) != 1:
            _mark_once_evidence_lost(conn, row, now_ts=now_ts)
            return "invalid"
        cl = matches[0]
        built = _build_ref(conn, version, cl)
        if built is None:
            _mark_once_evidence_lost(conn, row, now_ts=now_ts)
            return "invalid"
        ref, excerpt = built
        bound.append({"cid": "", "clause": cl, "ref": ref, "excerpt": excerpt, "snippet": ""})
    verdict = evidence.verify_references(conn, [b["ref"] for b in bound], None)
    items = verdict.get("items") or []
    if len(items) != len(bound) or any(str(it.get("state") or "") != "current" for it in items):
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    for b, it in zip(bound, items):
        b["snippet"] = it.get("snippet") or b["excerpt"]
    doc_name = str(version.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    with conn:
        ok = _rebind_finding(conn, existing=row, version=version, bound=bound, doc_name=doc_name, now_ts=now_ts)
    if not ok:
        _mark_once_evidence_lost(conn, row, now_ts=now_ts)
        return "invalid"
    return "rebound"


def _reconcile_once_findings(conn, *, now_ts: str, stats: dict[str, int]) -> None:
    """已因 evidence_found 结束的一次性跟进：仅对其已交付发现做同资产新版原文重绑或失效，不重新开启全库搜索。"""
    rows = conn.execute(
        "SELECT f.* FROM pa_findings f JOIN pa_followups u ON u.followup_id = f.followup_id"
        " WHERE u.status = 'resolved' AND u.stopped_reason = 'evidence_found'"
        " AND COALESCE(f.feedback, '') != 'wrong_link'"
        " AND (f.state IN ('ready', 'resolved') OR (f.state = 'invalidated' AND f.silence_reason = 'version_superseded'))"
    ).fetchall()
    for row in rows:
        outcome = _attempt_once_rebind(conn, row, now_ts=now_ts)
        if outcome == "rebound":
            stats["rebound"] += 1
        elif outcome == "invalid":
            stats["abandoned"] += 1
