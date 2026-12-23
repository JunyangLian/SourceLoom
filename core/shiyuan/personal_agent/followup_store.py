"""Personal Agent 主动跟进 CRUD、投影卡片、反馈核验与旧版兼容（v0.13 拆分自 followups.py）。"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from .. import store
from . import evidence, maintenance, resume_model
from .conversation_models import clean_ref_dict
from .followup_review import (
    _available_versions,
    _completion_once,
    _dependency_alive,
    _has_complete_evidence,
    _invalidate_finding,
    _process_versions,
    _resolve_scope,
    _scope_blocked_for_findings,
)
from .followup_rules import (
    DEFAULT_MAX_FOLLOWUPS,
    DEFAULT_MAX_VERSIONS,
    INITIAL_BATCH,
    LOOKBACK_WINDOW_S,
    MAX_DIRECT_REFS,
    MAX_NEAR_REFS,
    MODEL_MAX_CALLS_PER_RUN,
    MODEL_TOTAL_BUDGET_S,
    _SILENCE_TEXT,
    _STOP_REASON_TEXT,
    CreateFollowupRequest,
    FollowupFeedbackRequest,
    FollowupSettingsRequest,
    _candidate_key,
    _clause_hash,
    _cursor_tuple,
    _decode_cursor,
    _due_reached,
    _encode_cursor,
    _ensure_baseline,
    _existing_conditions,
    _expire_if_due,
    _finding_blockers,
    _followup_conditions,
    _followup_display_title,
    _hash_key,
    _infer_blockers,
    _json_dict,
    _json_list,
    _legacy_blockers,
    _load_followup,
    _local_summary,
    _new_stats,
    _scope_fingerprint,
    _shift_iso,
    _stop_followup,
    _uid,
    get_state,
    suggest_from_text,
)
from .models import PaError

def update_settings(conn, req: FollowupSettingsRequest | bool) -> dict[str, Any]:
    enabled = req.enabled if isinstance(req, FollowupSettingsRequest) else bool(req)
    now = store.now_iso_us()
    with conn:
        conn.execute(
            """
            INSERT INTO pa_followup_state (singleton_id, enabled, baseline_at, paused_at, last_run_at, last_error, updated_at)
            VALUES (1, ?, ?, ?, NULL, NULL, ?)
            ON CONFLICT (singleton_id) DO UPDATE
            SET enabled = excluded.enabled, paused_at = excluded.paused_at, updated_at = excluded.updated_at
            """,
            (enabled, None, None if enabled else now, now),
        )
    return get_state(conn)


def handle_task_deleted(conn, task_id: str) -> int:
    """任务被删除：关停引用该任务的跟进（显式限定任务范围或直接关联），旧结果失效，停止后续检索与送模。"""
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT followup_id FROM pa_followups WHERE (task_id = ? OR scope_task_id = ?) AND status IN ('active', 'paused')",
        (task_id, task_id),
    ).fetchall()
    for r in rows:
        _stop_followup(conn, str(r["followup_id"]), "cancelled", "task_deleted", now)
    return len(rows)


def reconcile_orphans(conn) -> dict[str, int]:
    """校正孤儿跟进：限定的任务已删除、知识库已失效时关停；崩溃遗留的 reviewing 由下次核对按超时重占。"""
    now = store.now_iso_us()
    stats = {"task_deleted": 0, "source_unavailable": 0, "scope_unspecified": 0}
    rows = conn.execute(
        "SELECT * FROM pa_followups WHERE status IN ('active', 'paused') AND scope_type IN ('task', 'source')"
    ).fetchall()
    with conn:
        for row in rows:
            _, blocked = _resolve_scope(conn, dict(row))
            if blocked and blocked in stats:
                _stop_followup(conn, str(row["followup_id"]), "cancelled", blocked, now)
                stats[blocked] += 1
    return stats


def _validate_scope(conn, req: CreateFollowupRequest) -> dict[str, Any]:
    depends: dict[str, Any] = {}
    if req.conversation_id:
        row = conn.execute("SELECT status FROM pa_conversations WHERE conversation_id = ?", (req.conversation_id,)).fetchone()
        if row is None or row["status"] != "active":
            raise PaError(404, "conversation_not_found", "原对话不存在或已删除，无法建立跟进")
        depends["conversation_id"] = req.conversation_id
        if req.message_id:
            mrow = conn.execute("SELECT message_id FROM pa_messages WHERE message_id = ? AND conversation_id = ?", (req.message_id, req.conversation_id)).fetchone()
            if mrow is None:
                raise PaError(404, "message_not_found", "原对话中找不到该条消息")
            depends["message_id"] = req.message_id
    if req.task_id:
        trow = conn.execute("SELECT source_id FROM pa_tasks WHERE task_id = ?", (req.task_id,)).fetchone()
        if trow is None:
            raise PaError(404, "task_not_found", "关联任务不存在")
        depends["task_id"] = req.task_id
    if req.scope_type == "task":
        # 显式限定任务范围却没有任务标识：阻断，避免空范围退化成全部资料
        if not req.task_id:
            raise PaError(422, "scope_required", "限定任务范围时必须提供 task_id")
    elif req.scope_type == "source":
        if not req.scope_source_id:
            raise PaError(422, "scope_required", "限定知识库范围时必须提供 scope_source_id")
        srow = conn.execute("SELECT state FROM sources WHERE source_id = ?", (req.scope_source_id,)).fetchone()
        if srow is None or srow["state"] != "active":
            raise PaError(409, "source_unavailable", "限定的知识库不存在或已停用")
    return {"depends": depends}


# _existing_conditions moved to followup_rules.py (imported above)


def _check_idempotency(conn, idem: str, req: CreateFollowupRequest, *, subject: str, gap: str) -> dict[str, Any] | None:
    """同一幂等键：范围不同报范围冲突，条件不同报条件冲突，完全一致才复用旧跟进。"""
    row = conn.execute(
        "SELECT followup_id, conversation_id, message_id, task_id, gap_text, subject, qualifiers_json,"
        " completion_json, due_at, scope_type, scope_source_id FROM pa_followups WHERE idempotency_key = ?",
        (idem,),
    ).fetchone()
    if row is None:
        return None
    existing_scope = f"{row['scope_type']}|{row['scope_source_id'] or ''}|{row['task_id'] or ''}"
    if existing_scope != _scope_fingerprint(req):
        raise PaError(409, "idempotency_scope_conflict", "同一幂等键不能用于不同范围的跟进，请换一个幂等键")
    if _existing_conditions(row) != _followup_conditions(req, subject=subject, gap=gap):
        raise PaError(409, "idempotency_conflict", "跟进条件已修改，请使用新的幂等键重新建立跟进")
    return get_followup(conn, str(row["followup_id"]))


def create_followup(conn, req: CreateFollowupRequest, *, use_model: bool = False, semantic_recall: bool = True) -> dict[str, Any]:
    """建立跟进并立即做一次现状查询：已有答案直接随本次响应交付；超出首批的部分由后台按游标继续。"""
    check = _validate_scope(conn, req)
    now_ts = store.now_iso_us()
    now_dt = datetime.fromisoformat(now_ts)
    fid = _uid("pafu")
    subject = req.subject.strip()
    gap = req.gap_text.strip()
    scope_fp = _scope_fingerprint(req)
    conditions = _followup_conditions(req, subject=subject, gap=gap)
    idem = req.idempotency_key or _hash_key(
        req.conversation_id or "",
        req.message_id or "",
        subject,
        gap,
        scope_fp,
        json.dumps(conditions["qualifiers"], ensure_ascii=False),
        json.dumps(conditions["completion"], ensure_ascii=False, sort_keys=True),
        conditions["due_at"] or "",
    )
    if req.idempotency_key:
        replayed = _check_idempotency(conn, idem, req, subject=subject, gap=gap)
        if replayed is not None:
            return replayed
    _ensure_baseline(conn, now_ts)
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_followups (
                followup_id, conversation_id, message_id, task_id, origin_kind, gap_text, question_text,
                subject, qualifiers_json, scope_type, scope_source_id, scope_task_id, source_object_json,
                start_ref_json, due_at, status, completion_json, reminder_json, depends_json,
                idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?::jsonb, NULL, ?, 'active', ?::jsonb, ?::jsonb, ?::jsonb, ?, ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING followup_id
            """,
            (
                fid,
                req.conversation_id,
                req.message_id,
                req.task_id,
                "task" if req.task_id and not req.conversation_id else "conversation_gap",
                gap,
                req.question_text,
                subject,
                json.dumps(conditions["qualifiers"], ensure_ascii=False),
                req.scope_type,
                req.scope_source_id,
                req.task_id,
                json.dumps({"kind": "conversation_gap" if req.conversation_id else "task", "revision": 1}, ensure_ascii=False),
                req.due_at,
                json.dumps(conditions["completion"], ensure_ascii=False),
                json.dumps(req.reminder or {}, ensure_ascii=False),
                json.dumps(check["depends"], ensure_ascii=False),
                idem,
                now_ts,
                now_ts,
            ),
        ).fetchone()
    if cur is None:
        replayed = _check_idempotency(conn, idem, req, subject=subject, gap=gap)
        if replayed is not None:
            return replayed
        existing = conn.execute("SELECT followup_id FROM pa_followups WHERE idempotency_key = ?", (idem,)).fetchone()
        return get_followup(conn, str(existing["followup_id"]))
    followup = _load_followup(conn, fid) or {}
    # 现状查询：从最早可用版本起按有限批次核对（主体预筛），结果直接随响应返回；未处理部分由后台继续
    budget = resume_model.ResumeBudget(total_s=MODEL_TOTAL_BUDGET_S, cutoff_s=MODEL_TOTAL_BUDGET_S - 2, max_model_calls=1) if use_model else None
    source_id, blocked = _resolve_scope(conn, followup)
    stats = _new_stats()
    if blocked:
        with conn:
            _stop_followup(conn, fid, "cancelled", blocked, now_ts)
    else:
        versions = _available_versions(conn, after=("", "", ""), limit=INITIAL_BATCH, source_id=source_id, subject=subject)
        _process_versions(
            conn, followup=followup, versions=versions, now_ts=now_ts, now_dt=now_dt, budget=budget, stats=stats,
            semantic_recall=semantic_recall,
        )
        last = _cursor_tuple(versions[-1]) if versions else (now_ts, "", "")
        with conn:
            conn.execute(
                "UPDATE pa_followups SET cursor_json = ?::jsonb, checked_until = ?, lookback_at = ?, last_checked_at = ?, last_check_count = ?, updated_at = ? WHERE followup_id = ? AND status = 'active'",
                (
                    json.dumps({"at": last[0], "version_id": last[1], "location_id": last[2]}),
                    last[0],
                    _shift_iso(last[0], -LOOKBACK_WINDOW_S),
                    now_ts,
                    int(stats["versions"]),
                    now_ts,
                    fid,
                ),
            )
    if not blocked:
        _expire_if_due(conn, followup, now_ts=now_ts, now_dt=now_dt)
    detail = get_followup(conn, fid)
    detail["initial_check"] = {**stats, "pending_versions": len(versions) >= INITIAL_BATCH if not blocked else 0}
    return detail


def _project_followup(conn, row) -> dict[str, Any]:
    counts = conn.execute(
        "SELECT state, COUNT(*) AS cnt FROM pa_findings WHERE followup_id = ? GROUP BY state",
        (row["followup_id"],),
    ).fetchall()
    ready = next((int(c["cnt"]) for c in counts if c["state"] == "ready"), 0)
    return {
        "followup_id": row["followup_id"],
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "origin_kind": row["origin_kind"],
        "gap_text": row["gap_text"],
        "question_text": row["question_text"],
        "subject": row["subject"],
        "qualifiers": _json_list(row["qualifiers_json"]),
        "scope_type": row["scope_type"],
        "scope_source_id": row["scope_source_id"],
        "due_at": row["due_at"],
        "status": row["status"],
        "stopped_reason": row["stopped_reason"] if "stopped_reason" in row.keys() else None,
        "resolved_by_finding_id": row["resolved_by_finding_id"] if "resolved_by_finding_id" in row.keys() else None,
        "completion": _json_dict(row["completion_json"]),
        "reminder": _json_dict(row["reminder_json"]),
        "depends": _json_dict(row["depends_json"]),
        "revision": int(row["revision"]),
        "checked_until": row["checked_until"],
        "last_checked_at": row["last_checked_at"],
        "last_check_count": int(row["last_check_count"]),
        "ready_findings": ready,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def list_followups(conn, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    where = "WHERE status = ?" if status else ""
    params: list[Any] = [status] if status else []
    total = conn.execute(f"SELECT COUNT(*) AS cnt FROM pa_followups {where}", tuple(params)).fetchone()["cnt"]
    rows = conn.execute(
        f"SELECT * FROM pa_followups {where} ORDER BY COALESCE(resolved_at, updated_at) DESC, created_at DESC LIMIT ? OFFSET ?",
        (*params, max(1, min(100, limit)), max(0, offset)),
    ).fetchall()
    return {"items": [_project_followup(conn, r) for r in rows], "total": int(total), "state": get_state(conn)}


def get_followup(conn, followup_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    detail = _project_followup(conn, row)
    detail["findings"] = list_findings(conn, followup_id=followup_id, include_candidates=True)["items"]
    return detail


def set_followup_status(conn, followup_id: str, status: str, *, stopped_reason: str | None = None) -> dict[str, Any]:
    if status not in ("active", "paused", "resolved", "cancelled"):
        raise PaError(422, "invalid_status", "不支持的跟进状态")
    now = store.now_iso_us()
    row = conn.execute("SELECT status FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    with conn:
        if status in ("resolved", "cancelled"):
            _stop_followup(conn, followup_id, status, stopped_reason or ("user_resolved" if status == "resolved" else "user_cancelled"), now)
        else:
            conn.execute(
                "UPDATE pa_followups SET status = ?, stopped_reason = ?, resolved_at = NULL, resolved_by_finding_id = NULL,"
                " revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                (status, stopped_reason, now, followup_id),
            )
            if status == "paused":
                rows = conn.execute(
                    "SELECT finding_id FROM pa_findings WHERE followup_id = ? AND state = 'reviewing'", (followup_id,)
                ).fetchall()
                for r in rows:
                    _invalidate_finding(conn, str(r["finding_id"]), "followup_paused", now)
    return get_followup(conn, followup_id)


def _project_finding(row) -> dict[str, Any]:
    ev = _json_list(row["evidence_json"])
    blockers = _finding_blockers(row["pending_json"])
    keys = row.keys() if hasattr(row, "keys") else ()
    state = str(row["state"])
    review_state = row["review_state"] if "review_state" in keys else None
    review_error = row["review_error"] if "review_error" in keys else None
    review_attempts = int((row["review_attempts"] if "review_attempts" in keys else 0) or 0)
    review_next_at = row["review_next_at"] if "review_next_at" in keys else None
    model_obj = _json_dict(row["model_json"])
    pending_reason: str | None = None
    can_retry = False
    if state == "candidate":
        if review_state in ("pending", "reviewing"):
            pending_reason = "模型复核排队中，结果出来前先标为待核实。"
        elif review_state == "exhausted":
            pending_reason = "模型复核未完成，近似材料保留待核实，可稍后重试。"
            can_retry = True
        elif review_state == "legacy":
            if "agreed" not in model_obj:
                pending_reason = "该记录来自旧版本，未确认模型是否已完成复核，可单项重试。"
                can_retry = True
        elif review_state is None and "review_key" in keys and row["review_key"] and "agreed" not in model_obj:
            pending_reason = "该记录来自旧版本，未确认模型是否已完成复核，可单项重试。"
            can_retry = True
    return {
        "finding_id": row["finding_id"],
        "followup_id": row["followup_id"],
        "state": state,
        "prev_state": row["prev_state"] if "prev_state" in keys else None,
        "silence_reason": row["silence_reason"],
        "summary": row["summary"],
        "evidence": [
            {
                "ref": e.get("ref"),
                "doc_name": e.get("doc_name"),
                "excerpt": e.get("excerpt"),
                "page": e.get("page"),
                "sheet": e.get("sheet"),
                "heading": e.get("heading"),
                "snippet": e.get("snippet"),
            }
            for e in ev
        ],
        "pending": _json_dict(row["pending_json"]).get("items", []),
        "blockers": blockers,
        "provisional": bool(blockers),
        "model": model_obj,
        "depends": _json_dict(row["depends_json"]),
        "version_id": row["version_id"],
        "observed_at": row["observed_at"],
        "feedback": row["feedback"],
        "review_state": review_state,
        "review_attempts": review_attempts,
        "review_error": review_error,
        "review_next_at": review_next_at,
        "pending_reason": pending_reason,
        "can_retry": can_retry,
        "seen_at": row["seen_at"] if "seen_at" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _refresh_finding(conn, r, *, include_candidates: bool, now: str) -> dict[str, Any] | None:
    """统一失效投影：回放、详情、候选、反馈与已解决条目都先复核依赖与引用；失效后只保留原因与身份。"""
    state = str(r["state"])
    if state == "invalidated":
        return _project_finding(r) if include_candidates else None
    if state == "reviewing":
        return _project_finding(r) if include_candidates else None
    dead = _dependency_alive(conn, _json_dict(r["depends_json"])) or _followup_scope_dead(conn, str(r["followup_id"]))
    ev = _json_list(r["evidence_json"])
    if dead is None and ev:
        ref_entries = [e for e in ev if e.get("ref")]
        verdict = evidence.verify_references(conn, [clean_ref_dict(e["ref"]) for e in ref_entries], None)
        vitems = verdict.get("items") or []
        if len(vitems) != len(ref_entries) or any(it.get("state") != "current" for it in vitems):
            # 区分“原件出了新版”与“撤出/删除等不可用”：前者可由新版换版重绑恢复，后者保持失效
            superseded = bool(vitems) and len(vitems) == len(ref_entries) and all(
                it.get("state") == "changed" and it.get("reason") == "version_changed" for it in vitems
            )
            dead = "version_superseded" if superseded else "evidence_unavailable"
        else:
            for e, it in zip(ref_entries, vitems):
                e["snippet"] = it.get("snippet")
            r = dict(r)
            r["evidence_json"] = json.dumps(ev, ensure_ascii=False)
    if dead is not None:
        with conn:
            _invalidate_finding(conn, str(r["finding_id"]), dead, now)
        r = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (r["finding_id"],)).fetchone()
        return _project_finding(r) if include_candidates else None
    return _project_finding(r)


def _followup_scope_dead(conn, followup_id: str) -> str | None:
    row = conn.execute("SELECT scope_type, scope_source_id, scope_task_id, task_id, status FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        return "followup_cancelled"
    _, blocked = _resolve_scope(conn, dict(row))
    return blocked


def list_findings(
    conn,
    *,
    followup_id: str | None = None,
    state: str | None = None,
    include_candidates: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """列表回放前重新验源：旧版被替代、资料撤出、对话/记忆/任务被删或范围失效时，使发现失效且不再返回。"""
    where = ["1 = 1"]
    params: list[Any] = []
    if followup_id:
        where.append("followup_id = ?")
        params.append(followup_id)
    if state:
        where.append("state = ?")
        params.append(state)
    elif not include_candidates:
        where.append("state = 'ready'")
    rows = conn.execute(
        f"SELECT * FROM pa_findings WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?",
        (*params, max(1, min(200, limit))),
    ).fetchall()
    now = store.now_iso_us()
    items: list[dict[str, Any]] = []
    for r in rows:
        projected = _refresh_finding(conn, r, include_candidates=include_candidates, now=now)
        if projected is not None:
            items.append(projected)
    return {"items": items, "checked_at": now}


def _restore_after_wrong_link(conn, finding_row, now_ts: str) -> bool:
    """用户否定“自动结束的唯一依据”后，恢复仍在有效期、范围与依赖有效的跟进。终态与重复反馈保持幂等。"""
    fid = str(finding_row["followup_id"])
    finding_id = str(finding_row["finding_id"])
    fu = conn.execute("SELECT * FROM pa_followups WHERE followup_id = ?", (fid,)).fetchone()
    if fu is None:
        return False
    if fu["status"] != "resolved" or fu["stopped_reason"] != "evidence_found":
        return False
    resolved_by = fu["resolved_by_finding_id"] if "resolved_by_finding_id" in fu.keys() else None
    if resolved_by and str(resolved_by) != finding_id:
        return False
    if _due_reached(dict(fu), datetime.fromisoformat(now_ts)):
        return False
    if _resolve_scope(conn, dict(fu))[1] is not None:
        return False
    if _dependency_alive(conn, _json_dict(fu["depends_json"])) is not None:
        return False
    if _has_complete_evidence(conn, fid, exclude_finding_id=finding_id):
        return False
    conn.execute(
        "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL, resolved_by_finding_id = NULL,"
        " revision = revision + 1, updated_at = ? WHERE followup_id = ?",
        (now_ts, fid),
    )
    return True


def compat_v19_records(conn) -> dict[str, int]:
    """Schema v19 -> v20 兼容：核对旧的自动结束记录（原因与反馈）。

    - 因被否定关联的唯一依据而自动结束的 → 恢复检查；
    - 只凭带阻塞条件的发现（过期报价、未标轮次、否定表述等）自动结束的 → 恢复继续等待；
    - 用户主动结束、取消、到期、删除任务的记录保持终态；
    - 无法判断意图或多条并存的旧记录不自动改状态，留待核实。
    """
    now = store.now_iso_us()
    now_dt = datetime.fromisoformat(now)
    stats = {"auto_linked": 0, "restored_premature": 0, "restored_wrong_link": 0, "left_for_review": 0}
    rows = conn.execute(
        "SELECT * FROM pa_followups WHERE status = 'resolved' AND stopped_reason = 'evidence_found' AND resolved_by_finding_id IS NULL"
    ).fetchall()
    with conn:
        for row in rows:
            fid = str(row["followup_id"])
            frows = conn.execute("SELECT * FROM pa_findings WHERE followup_id = ? ORDER BY created_at", (fid,)).fetchall()
            for f in frows:
                if f["state"] in ("ready", "resolved") and f["feedback"] != "wrong_link":
                    inferred = _infer_blockers(f["pending_json"])
                    if inferred and not _json_dict(f["pending_json"]).get("blockers"):
                        d = _json_dict(f["pending_json"])
                        d["blockers"] = inferred
                        conn.execute(
                            "UPDATE pa_findings SET pending_json = ?::jsonb WHERE finding_id = ?",
                            (json.dumps(d, ensure_ascii=False), f["finding_id"]),
                        )
            wrong = [f for f in frows if f["feedback"] == "wrong_link"]
            evidence_rows = [f for f in frows if f["state"] in ("ready", "resolved") and f["feedback"] != "wrong_link"]
            complete_rows = [f for f in evidence_rows if not _legacy_blockers(f["pending_json"])]
            if wrong and not complete_rows:
                if (
                    not _due_reached(dict(row), now_dt)
                    and _resolve_scope(conn, dict(row))[1] is None
                    and _dependency_alive(conn, _json_dict(row["depends_json"])) is None
                ):
                    conn.execute(
                        "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL,"
                        " resolved_by_finding_id = NULL, revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                        (now, fid),
                    )
                    stats["restored_wrong_link"] += 1
                else:
                    stats["left_for_review"] += 1
                continue
            if evidence_rows and not complete_rows:
                conn.execute(
                    "UPDATE pa_followups SET status = 'active', stopped_reason = NULL, resolved_at = NULL,"
                    " resolved_by_finding_id = NULL, revision = revision + 1, updated_at = ? WHERE followup_id = ?",
                    (now, fid),
                )
                stats["restored_premature"] += 1
                continue
            if len(complete_rows) == 1:
                conn.execute(
                    "UPDATE pa_followups SET resolved_by_finding_id = ? WHERE followup_id = ?",
                    (complete_rows[0]["finding_id"], fid),
                )
                stats["auto_linked"] += 1
                continue
            stats["left_for_review"] += 1
    if any(stats.values()):
        store.log_event(
            conn, "pa_v20_followup_compat", None,
            detail=",".join(f"{k}={v}" for k, v in stats.items()), outcome="ok",
        )
    return stats


def compat_v20_records(conn) -> dict[str, int]:
    """Schema v20 -> v21 兼容：旧 v20 的候选无法确认是否已付费复核，避免批量重发；标记为 legacy，由用户单项重试。"""
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT finding_id FROM pa_findings WHERE review_state IS NULL AND state = 'candidate' AND review_key IS NOT NULL"
    ).fetchall()
    with conn:
        for r in rows:
            conn.execute(
                "UPDATE pa_findings SET review_state = 'legacy', updated_at = ? WHERE finding_id = ? AND review_state IS NULL",
                (now, r["finding_id"]),
            )
    stats = {"legacy_marked": len(rows), "auto_requeued": 0}
    if rows:
        store.log_event(
            conn, "pa_v21_followup_review_compat", None,
            detail=f"legacy_marked={stats['legacy_marked']},auto_requeued=0", outcome="ok",
        )
    return stats


def retry_finding(conn, finding_id: str) -> dict[str, Any]:
    """用户单项重试：把旧版本未确认、重试耗尽或模型拒绝的待核实候选重新放回等待队列。"""
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在")
    if str(row["state"]) != "candidate":
        raise PaError(409, "finding_not_retryable", "只有待核实的内部候选可以重试复核")
    fu = conn.execute("SELECT status FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)).fetchone()
    if fu is None or fu["status"] != "active":
        raise PaError(409, "followup_not_active", "跟进已结束或暂停，无法重试复核")
    review_state = str(row["review_state"] or "")
    if review_state in ("pending", "reviewing"):
        return _project_finding(row)
    with conn:
        conn.execute(
            "UPDATE pa_findings SET review_state = 'pending', review_attempts = 0, review_error = NULL,"
            " review_next_at = ?, claimed_at = NULL, updated_at = ? WHERE finding_id = ? AND state = 'candidate'",
            (now, now, finding_id),
        )
    return _project_finding(conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone())


def feedback_finding(conn, finding_id: str, req: FollowupFeedbackRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在")
    projected = _refresh_finding(conn, row, include_candidates=True, now=now)
    if projected is None or projected["state"] == "invalidated":
        return projected or _project_finding(row)
    new_state = {"resolved": "resolved", "dismissed": "dismissed", "wrong_link": "dismissed"}[req.feedback]
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row["state"] == new_state and row["feedback"] == req.feedback:
        # 重复反馈幂等：不改状态、不重复恢复跟进
        return _project_finding(row)
    with conn:
        conn.execute(
            "UPDATE pa_findings SET state = ?, feedback = ?, seen_at = COALESCE(seen_at, ?), updated_at = ? WHERE finding_id = ?",
            (new_state, req.feedback, now, now, finding_id),
        )
        if req.feedback == "resolved":
            # 用户已解决：一次性事项随之结束；持续关注（once=false）的跟进保持 active
            fu = conn.execute("SELECT completion_json FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)).fetchone()
            if fu is not None and _completion_once({"completion_json": fu["completion_json"]}):
                # 一次性目标明确解决时，一并清除已被新结果取代的历史材料未读（旧材料仍可展开）
                conn.execute(
                    "UPDATE pa_findings SET seen_at = COALESCE(seen_at, ?) WHERE followup_id = ?"
                    " AND state IN ('ready', 'resolved') AND COALESCE(feedback, '') != 'wrong_link'",
                    (now, row["followup_id"]),
                )
                _stop_followup(conn, str(row["followup_id"]), "resolved", "user_resolved", now, touch_findings=False)
        elif req.feedback == "wrong_link":
            _restore_after_wrong_link(conn, row, now)
    return _project_finding(conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone())


def conversation_followup_counts(conn, conversation_id: str) -> dict[str, int]:
    """删除对话预览用：列出会受影响的跟进数量。"""
    rows = conn.execute(
        "SELECT status, COUNT(*) AS cnt FROM pa_followups WHERE conversation_id = ? GROUP BY status", (conversation_id,)
    ).fetchall()
    counts = {str(r["status"]): int(r["cnt"]) for r in rows}
    return {"total": sum(counts.values()), "active": counts.get("active", 0) + counts.get("paused", 0)}


# ---------------------------------------------------------------- Beta 5.4B 应用内跟进接口


def suggest_followup(req: SuggestFollowupRequest) -> dict[str, Any]:
    """根据“等什么”文本自动建议对象与限定条件，用户可改。"""
    suggested = suggest_from_text(req.text)
    return {
        "text": req.text,
        "subject": suggested["subject"],
        "qualifiers": suggested["qualifiers"],
        "example": "星桥研究第一轮的样本排除标准",
    }


def mark_followup_seen(conn, followup_id: str) -> dict[str, Any]:
    """“看过”独立语义：清除该跟进目标下当前可交付发现的未读标记，不改状态、不结束跟进。"""
    row = conn.execute("SELECT followup_id FROM pa_followups WHERE followup_id = ?", (followup_id,)).fetchone()
    if row is None:
        raise PaError(404, "followup_not_found", "跟进不存在或已随原对话删除")
    now = store.now_iso_us()
    rows = conn.execute(
        "SELECT * FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link' AND seen_at IS NULL",
        (followup_id,),
    ).fetchall()
    marked = 0
    for r in rows:
        proj = _refresh_finding(conn, r, include_candidates=False, now=now)
        if proj is None or proj.get("state") not in ("ready", "resolved"):
            continue
        with conn:
            cur = conn.execute(
                "UPDATE pa_findings SET seen_at = ? WHERE finding_id = ? AND seen_at IS NULL RETURNING finding_id",
                (now, r["finding_id"]),
            ).fetchone()
        if cur is not None:
            marked += 1
    remaining = conn.execute(
        "SELECT COUNT(*) AS n FROM pa_findings WHERE followup_id = ? AND state IN ('ready', 'resolved')"
        " AND COALESCE(feedback, '') != 'wrong_link' AND seen_at IS NULL",
        (followup_id,),
    ).fetchone()
    return {"followup_id": followup_id, "marked": marked, "unread_count": int(remaining["n"]) if remaining else 0}


def verify_finding_evidence(conn, finding_id: str, index: int) -> dict[str, Any]:
    """“查看原文”前按发现 ID 与证据序号复核：绑定原资产/版本/片段，失效则立即清除摘录。"""
    now = store.now_iso_us()
    row = conn.execute("SELECT * FROM pa_findings WHERE finding_id = ?", (finding_id,)).fetchone()
    if row is None:
        raise PaError(404, "finding_not_found", "发现不存在或已失效")
    if str(row["state"]) not in ("ready", "resolved"):
        reason = str(row["silence_reason"] or ("wrong_link" if str(row["feedback"] or "") == "wrong_link" else "evidence_unavailable"))
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": "unavailable",
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason.split(":", 1)[0], "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": None,
            "current_name": None,
            "ref": None,
            "finding_state": str(row["state"]),
            "followup_status": None,
        }
    refreshed = _refresh_finding(conn, row, include_candidates=True, now=now)
    if refreshed is None or refreshed.get("state") not in ("ready", "resolved"):
        reason = str((refreshed or {}).get("silence_reason") or "evidence_unavailable")
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": "unavailable",
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason.split(":", 1)[0], "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": None,
            "current_name": None,
            "ref": None,
            "finding_state": (refreshed or {}).get("state") or "invalidated",
            "followup_status": None,
        }
    ev_items = refreshed.get("evidence") or []
    if index < 0 or index >= len(ev_items):
        raise PaError(404, "evidence_not_found", "该发现的原文位置不存在")
    ev = ev_items[index]
    if not ev.get("ref"):
        raise PaError(404, "evidence_not_found", "该发现的原文位置不存在")
    ref = clean_ref_dict(ev["ref"])
    fu_row = conn.execute(
        "SELECT status, scope_type, scope_source_id FROM pa_followups WHERE followup_id = ?", (row["followup_id"],)
    ).fetchone()
    scope_sid = str(fu_row["scope_source_id"]) if fu_row is not None and fu_row["scope_type"] == "source" and fu_row["scope_source_id"] else None
    rev = evidence.verify_references(conn, [ref], scope_sid)
    items = rev.get("items") or []
    if len(items) != 1 or str(items[0].get("state") or "") != "current":
        reason = "evidence_unavailable"
        if len(items) == 1 and items[0].get("state") == "changed" and items[0].get("reason") == "version_changed":
            reason = "version_superseded"
        with conn:
            _invalidate_finding(conn, finding_id, reason, now)
        v_state = str(items[0].get("state")) if len(items) == 1 else "unavailable"
        return {
            "checked_at": now,
            "finding_id": finding_id,
            "evidence_index": index,
            "state": v_state,
            "reason": reason,
            "notice": _SILENCE_TEXT.get(reason, "原依据已不可用（原件撤出、替换或引用失效）。"),
            "path": None,
            "snippet": None,
            "name": ev.get("doc_name"),
            "current_name": None,
            "ref": ref,
            "finding_state": "invalidated",
            "followup_status": fu_row["status"] if fu_row is not None else None,
        }
    it = items[0]
    return {
        "checked_at": now,
        "finding_id": finding_id,
        "evidence_index": index,
        "state": "current",
        "reason": None,
        "notice": None,
        "name": it.get("name") or ev.get("doc_name"),
        "current_name": it.get("current_name") or ev.get("doc_name"),
        "ext": it.get("ext"),
        "path": it.get("path"),
        "page": it.get("page") if it.get("page") is not None else ev.get("page"),
        "sheet": it.get("sheet") if it.get("sheet") is not None else ev.get("sheet"),
        "snippet": it.get("snippet") or ev.get("snippet") or ev.get("excerpt"),
        "ref": ref,
        "finding_state": refreshed.get("state"),
        "followup_status": fu_row["status"] if fu_row is not None else None,
    }


def _card_finding(proj: dict[str, Any]) -> dict[str, Any]:
    out = dict(proj)
    out["evidence"] = [
        {**e, "finding_id": proj["finding_id"], "evidence_index": idx}
        for idx, e in enumerate(proj.get("evidence") or [])
    ]
    return out


def _build_followup_card(conn, row, *, now: str) -> dict[str, Any]:
    keys = row.keys()
    fid = str(row["followup_id"])
    status = str(row["status"])
    stopped_reason = row["stopped_reason"] if "stopped_reason" in keys else None
    resolved_by = str(row["resolved_by_finding_id"] or "") if "resolved_by_finding_id" in keys else ""
    frows = conn.execute("SELECT * FROM pa_findings WHERE followup_id = ? ORDER BY created_at DESC", (fid,)).fetchall()
    had_wrong_link = any(str(fr["feedback"] or "") == "wrong_link" for fr in frows)
    visible: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for fr in frows:
        st = str(fr["state"])
        if st in ("ready", "resolved"):
            proj = _refresh_finding(conn, fr, include_candidates=False, now=now)
            if proj is None or proj.get("state") not in ("ready", "resolved"):
                continue
            if proj.get("feedback") == "wrong_link":
                continue
            visible.append(_card_finding(proj))
        elif st == "candidate":
            candidates.append(_card_finding(_project_finding(fr)))
    # 排序：被自动结束关联的完整依据优先，其次完整依据优先于带条件的暂定发现，最后按更新时间
    ordered = sorted(visible, key=lambda f: f.get("updated_at") or "", reverse=True)
    ordered.sort(key=lambda f: (0 if str(f["finding_id"]) == resolved_by else 1, 0 if not f.get("provisional") else 1))
    primary = ordered[0] if ordered else None
    others = ordered[1:]
    primary_complete = bool(primary is not None and not primary.get("provisional"))
    pending_candidates = [c for c in candidates if c.get("pending_reason")]
    pending_candidate = pending_candidates[0] if pending_candidates else None
    unread_count = sum(1 for f in visible if not f.get("seen_at"))

    if status == "paused":
        card_state, status_label = "paused", "已暂停"
    elif status == "cancelled":
        card_state, status_label = "cancelled", "已取消"
    elif status == "expired":
        card_state, status_label = "expired", "已到期"
    elif status == "resolved":
        if str(stopped_reason or "") == "user_resolved":
            card_state, status_label = "resolved", "已解决"
        elif primary_complete or (str(stopped_reason or "") == "evidence_found" and primary is not None):
            card_state, status_label = "found", "已找到"
        elif str(stopped_reason or "") == "evidence_found":
            card_state, status_label = "resolved", "原依据已失效"
        else:
            card_state, status_label = "resolved", "已解决"
    else:
        if primary_complete:
            card_state, status_label = "found", "已找到"
        elif visible:
            card_state, status_label = "following", "仍在跟进"
        elif pending_candidate is not None:
            card_state, status_label = "unverified", "待核实"
        else:
            card_state, status_label = "following", "正在跟进"
        if card_state == "following" and had_wrong_link:
            status_label = "已继续跟进"

    evidence_lost = bool(
        status == "resolved" and str(stopped_reason or "") == "evidence_found" and primary is None
    )
    stop_text: str | None = None
    if stopped_reason:
        sr = str(stopped_reason)
        if evidence_lost:
            # 历史结束原因保留在 stopped_reason，但当前依据不可用时不再展示“已找到”的成功说明
            stop_text = "此前找到的原文已变化，需重新核对。"
        else:
            stop_text = _STOP_REASON_TEXT.get(sr) or _SILENCE_TEXT.get(sr.split(":", 1)[0])

    conv_title = None
    if row["conversation_id"]:
        crow = conn.execute("SELECT title FROM pa_conversations WHERE conversation_id = ?", (row["conversation_id"],)).fetchone()
        if crow is not None:
            conv_title = str(crow["title"] or "")

    qualifiers = _json_list(row["qualifiers_json"])
    return {
        "followup_id": fid,
        "title": _followup_display_title(str(row["subject"] or ""), qualifiers, str(row["gap_text"] or "")),
        "subject": row["subject"],
        "qualifiers": qualifiers,
        "gap_text": row["gap_text"],
        "question_text": row["question_text"],
        "origin_kind": row["origin_kind"],
        "status": status,
        "card_state": card_state,
        "status_label": status_label,
        "stopped_reason": stopped_reason,
        "stopped_reason_label": stop_text,
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "task_id": row["task_id"],
        "conversation_title": conv_title,
        "due_at": row["due_at"],
        "completion": _json_dict(row["completion_json"]),
        "scope_type": row["scope_type"],
        "scope_source_id": row["scope_source_id"],
        "unread_count": unread_count,
        "had_wrong_link": had_wrong_link,
        "pending_reason": pending_candidate.get("pending_reason") if pending_candidate else None,
        "can_retry": bool(pending_candidate and pending_candidate.get("can_retry")),
        "retry_finding_id": pending_candidate.get("finding_id") if pending_candidate else None,
        "background_work": bool(pending_candidate is not None),
        "can_reopen": evidence_lost,
        "primary": primary,
        "others": others,
        "findings_total": len(visible),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row["resolved_at"],
    }


def list_followups_overview(
    conn, *, cursor: str | None = None, limit: int = 20, followup_id: str | None = None
) -> dict[str, Any]:
    """应用内跟进主区：按目标聚合当前卡片、未读与状态；游标分页保证旧目标可达。只读刷新（不触发模型或手动复跑）。"""
    offset = _decode_cursor(cursor)
    lim = max(1, min(50, int(limit)))
    now = store.now_iso_us()
    rows = conn.execute("SELECT * FROM pa_followups ORDER BY updated_at DESC, created_at DESC").fetchall()
    cards = [_build_followup_card(conn, r, now=now) for r in rows]
    # 时间倒序为底，再按“有新发现 > 正在进行 > 已结束”分层；完整依据优先
    cards.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
    cards.sort(
        key=lambda c: (
            0 if c["unread_count"] > 0 else (1 if c["status"] in ("active", "paused") else 2),
            0 if c["card_state"] == "found" else 1,
        )
    )
    all_total = len(cards)
    unread_total = sum(int(c["unread_count"]) for c in cards)
    counts = {
        "total": all_total,
        "unread": unread_total,
        "new": sum(1 for c in cards if c["unread_count"] > 0),
        "active": sum(1 for c in cards if c["status"] == "active"),
        "paused": sum(1 for c in cards if c["status"] == "paused"),
        "ended": sum(1 for c in cards if c["status"] in ("resolved", "cancelled", "expired")),
    }
    if followup_id:
        # 按跟进 ID 取最新一张卡（供提示/回执刷新），计数仍保持全局口径
        cards = [c for c in cards if c["followup_id"] == followup_id]
        total = len(cards)
        page = cards[:lim]
        next_cursor = None
    else:
        total = all_total
        page = cards[offset: offset + lim]
        next_cursor = _encode_cursor(offset + lim) if offset + lim < total else None
    return {
        "items": page,
        "total": total,
        "limit": lim,
        "next_cursor": next_cursor,
        "unread_total": unread_total,
        "counts": counts,
        "state": get_state(conn),
        "checked_at": now,
    }
