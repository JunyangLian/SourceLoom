"""Personal Agent 会话存储、活动轮次锁、消息持久化与幂等生命周期（v0.13 拆分自 conversations.py）。"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .. import store
from . import evidence, memories
from .conversation_models import (
    CreateConversationRequest,
    TurnRequest,
    UpdateConversationRequest,
    clean_ref_dict,
    summarize_title,
)
from .models import PaError

# 进行中的流式轮次注册表：供同进程 cancel 与崩溃孤立请求回收辨识
_ACTIVE_LOCK = threading.Lock()
_ACTIVE_TURNS: dict[tuple[str, str], threading.Event] = {}
# 待确认的 plan_first 计划（仅进程内有效；重启后孤立 running 请求会被回收为 error）
_PENDING_PLANS: dict[tuple[str, str], dict[str, Any]] = {}


def put_pending_plan(conversation_id: str, request_id: str, plan: dict[str, Any]) -> None:
    with _ACTIVE_LOCK:
        _PENDING_PLANS[(conversation_id, request_id)] = plan


def pop_pending_plan(conversation_id: str, request_id: str) -> dict[str, Any] | None:
    with _ACTIVE_LOCK:
        return _PENDING_PLANS.pop((conversation_id, request_id), None)


def peek_pending_plan(conversation_id: str, request_id: str) -> dict[str, Any] | None:
    with _ACTIVE_LOCK:
        return _PENDING_PLANS.get((conversation_id, request_id))


def _request_digest(conversation_id: str, req: TurnRequest) -> str:
    payload = {
        "conversation_id": conversation_id,
        "text": req.text,
        "task_id": req.task_id,
        "base_revision": req.base_revision,
        "reply_to_message_id": req.reply_to_message_id,
        "execution_mode": getattr(req, "execution_mode", "auto"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, list) else []
        except ValueError:
            return []
    return []


def _json_dict(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
    return None


# --- M2：过程与核验轨迹（只记录可读业务摘要，严禁绝对路径/SQL/堆栈/密钥） ---
_PATH_RE = re.compile(
    r"(?i)(?:[a-z]:[\\/][^\s\"'<>|，。；、]*|/(?:users|home|private|var|tmp|etc|opt)/[^\s\"'<>|，。；、]*)"
)
_SECRET_RE = re.compile(r"(?i)\b(?:sk|pk|rk|ghp|gho|ghs|xox[baprs])[-_][a-z0-9_-]{6,}\b")
_SQL_RE = re.compile(
    r"(?i)\b(?:select\s+.+?\s+from|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+table|alter\s+table)\b"
)
_STACK_RE = re.compile(r"Traceback \(most recent call last\)|File \"[^\"]+\", line \d+")
_STEP_KEYS = {
    "kind", "tool", "status", "summary", "hits", "elapsed_ms", "query",
    "docs", "memory_code", "memory_state", "title", "reason",
}


def _scrub_trace_text(raw: Any, *, max_len: int = 240) -> str:
    text = " ".join(str(raw or "").replace("\r", " ").replace("\n", " ").split())
    text = _PATH_RE.sub("<路径已隐藏>", text)
    text = _SECRET_RE.sub("<密钥已隐藏>", text)
    text = _STACK_RE.sub("<错误栈已隐藏>", text)
    if _SQL_RE.search(text):
        text = "<内部语句已隐藏>"
    return text[:max_len]


def _trace_basename(raw: Any) -> str:
    text = str(raw or "").replace("\\", "/").rstrip("/")
    return _scrub_trace_text(text.split("/")[-1], max_len=120)


def sanitize_trace_payload(
    *,
    steps: Any,
    excluded_sources: Any,
    verification: Any,
    usage: Any,
) -> dict[str, Any]:
    clean_steps: list[dict[str, Any]] = []
    for raw_step in list(steps or [])[:24]:
        if not isinstance(raw_step, dict):
            continue
        step: dict[str, Any] = {
            "kind": _scrub_trace_text(raw_step.get("kind"), max_len=24) or "step",
            "tool": _scrub_trace_text(raw_step.get("tool"), max_len=40),
            "status": _scrub_trace_text(raw_step.get("status"), max_len=24) or "ok",
            "summary": _scrub_trace_text(raw_step.get("summary"), max_len=180),
            "hits": max(0, int(raw_step.get("hits") or 0)),
            "elapsed_ms": max(0, int(raw_step.get("elapsed_ms") or 0)),
        }
        for key in ("query", "title", "reason"):
            if raw_step.get(key):
                step[key] = _scrub_trace_text(raw_step.get(key), max_len=160)
        if raw_step.get("docs"):
            docs = [
                _trace_basename(d) for d in list(raw_step.get("docs") or [])[:8]
                if str(d or "").strip()
            ]
            if docs:
                step["docs"] = docs
        if raw_step.get("memory_code"):
            code = _scrub_trace_text(raw_step.get("memory_code"), max_len=16)
            if re.fullmatch(r"M\d+", code):
                step["memory_code"] = code
        state = str(raw_step.get("memory_state") or "")
        if state in {"recalled", "used", "skipped"}:
            step["memory_state"] = state
        clean_steps.append(step)

    clean_excluded: list[dict[str, Any]] = []
    for raw in list(excluded_sources or [])[:24]:
        if not isinstance(raw, dict):
            continue
        clean_excluded.append({
            "name": _trace_basename(raw.get("name")) or "未命名资料",
            "state": _scrub_trace_text(raw.get("state"), max_len=24) or "unavailable",
            "reason": _scrub_trace_text(raw.get("reason"), max_len=160),
            "notice": _scrub_trace_text(raw.get("notice"), max_len=160) or "不作为现行依据",
        })

    v_raw = verification if isinstance(verification, dict) else {}
    issues = []
    for issue in list(v_raw.get("issues") or [])[:12]:
        if isinstance(issue, dict):
            issues.append({
                "kind": _scrub_trace_text(issue.get("kind"), max_len=40),
                "detail": _scrub_trace_text(issue.get("detail"), max_len=180),
            })
        elif issue:
            issues.append({"kind": "issue", "detail": _scrub_trace_text(issue, max_len=180)})
    clean_verification = {
        "passed": max(0, int(v_raw.get("passed") or 0)),
        "blocked": max(0, int(v_raw.get("blocked") or 0)),
        "repair_attempted": bool(v_raw.get("repair_attempted")),
        "issues": issues,
    }

    u_raw = usage if isinstance(usage, dict) else {}
    by_model = []
    for item in list(u_raw.get("by_model") or [])[:8]:
        if not isinstance(item, dict):
            continue
        by_model.append({
            "model": _scrub_trace_text(item.get("model"), max_len=80),
            "tier": "fast" if item.get("tier") == "fast" else "main",
            "calls": max(0, int(item.get("calls") or 0)),
            "input_tokens": max(0, int(item.get("input_tokens") or 0)),
            "output_tokens": max(0, int(item.get("output_tokens") or 0)),
            "estimated_cost": float(item.get("estimated_cost") or 0.0),
        })
    clean_usage = {
        "calls": max(0, int(u_raw.get("calls") or 0)),
        "input_tokens": max(0, int(u_raw.get("input_tokens") or 0)),
        "output_tokens": max(0, int(u_raw.get("output_tokens") or 0)),
        "estimated_cost": float(u_raw.get("estimated_cost") or 0.0),
        "models_used": [
            _scrub_trace_text(m, max_len=80) for m in list(u_raw.get("models_used") or [])[:8]
        ],
        "by_model": by_model,
    }
    return {
        "steps": clean_steps,
        "excluded_sources": clean_excluded,
        "verification": clean_verification,
        "usage": clean_usage,
    }


def _trace_summary_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    steps = payload.get("steps") or []
    docs: set[str] = set()
    for step in steps:
        for doc in step.get("docs") or []:
            if doc:
                docs.add(str(doc))
    excluded = payload.get("excluded_sources") or []
    memories = [
        s for s in steps
        if s.get("kind") == "memory" or s.get("memory_code")
    ]
    used_memories = [s for s in memories if s.get("memory_state") == "used"]
    verification = payload.get("verification") or {}
    passed = int(verification.get("passed") or 0)
    blocked = int(verification.get("blocked") or 0)
    return {
        "doc_count": len(docs),
        "steps_count": len(steps),
        "excluded_count": len(excluded),
        "excluded_draft_count": sum(
            1 for e in excluded if str(e.get("state") or "") in {"draft", "draft_or_unconfirmed", "revoked", "other_batch"}
        ),
        "memory_recalled_count": len(memories),
        "memory_used_count": len(used_memories),
        "verified_passed": passed,
        "verified_blocked": blocked,
        "verified_total": passed + blocked,
        "has_blocked": blocked > 0,
    }


def persist_turn_trace(
    conn,
    *,
    conversation_id: str,
    message_id: str | None,
    request_id: str,
    execution_mode: str,
    steps: Any,
    excluded_sources: Any,
    verification: Any,
    usage: Any,
) -> dict[str, Any]:
    """幂等写入单轮轨迹；同一 (conversation_id, request_id) 重放不重复插行。"""
    payload = sanitize_trace_payload(
        steps=steps, excluded_sources=excluded_sources,
        verification=verification, usage=usage,
    )
    trace_id = store.new_id("patrace")
    with conn:
        conn.execute(
            "INSERT INTO pa_turn_traces"
            " (trace_id, conversation_id, message_id, request_id, execution_mode,"
            "  steps_json, excluded_sources_json, verification_json, usage_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (conversation_id, request_id) DO NOTHING",
            (
                trace_id, conversation_id, message_id, request_id,
                _scrub_trace_text(execution_mode, max_len=24) or "direct",
                json.dumps(payload["steps"], ensure_ascii=False),
                json.dumps(payload["excluded_sources"], ensure_ascii=False),
                json.dumps(payload["verification"], ensure_ascii=False),
                json.dumps(payload["usage"], ensure_ascii=False),
            ),
        )
    row = conn.execute(
        "SELECT * FROM pa_turn_traces WHERE conversation_id = ? AND request_id = ?",
        (conversation_id, request_id),
    ).fetchone()
    return trace_detail_from_row(row)


def trace_detail_from_row(row) -> dict[str, Any]:
    payload = sanitize_trace_payload(
        steps=_json_list(row["steps_json"]),
        excluded_sources=_json_list(row["excluded_sources_json"]),
        verification=_json_dict(row["verification_json"]) or {},
        usage=_json_dict(row["usage_json"]) or {},
    )
    summary = _trace_summary_from_payload(payload)
    return {
        "trace_id": row["trace_id"],
        "conversation_id": row["conversation_id"],
        "message_id": row["message_id"],
        "request_id": row["request_id"],
        "execution_mode": row["execution_mode"],
        "steps": payload["steps"],
        "excluded_sources": payload["excluded_sources"],
        "verification": payload["verification"],
        "usage": payload["usage"],
        "trace_summary": {"trace_id": row["trace_id"], "execution_mode": row["execution_mode"], **summary},
        "created_at": str(row["created_at"]),
    }


def traces_by_message_ids(
    conn, conversation_id: str, message_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not message_ids:
        return {}
    rows = conn.execute(
        "SELECT * FROM pa_turn_traces WHERE conversation_id = ? AND message_id = ANY(?)",
        (conversation_id, message_ids),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        detail = trace_detail_from_row(row)
        if row["message_id"]:
            out[str(row["message_id"])] = detail["trace_summary"]
    return out


def get_message_trace(conn, conversation_id: str, message_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM pa_turn_traces WHERE conversation_id = ? AND message_id = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (conversation_id, message_id),
    ).fetchone()
    if row is None:
        raise PaError(404, "trace_not_found", "未找到该回答的过程轨迹")
    return trace_detail_from_row(row)


def recover_orphaned_turns(conn, *, conversation_id: str | None = None) -> int:
    """将不在本进程活动表中的遗留 running 请求转为安全终态，防止重启后死锁新轮次。"""
    params: list[Any] = []
    where = "WHERE status = 'running'"
    if conversation_id is not None:
        where += " AND conversation_id = ?"
        params.append(conversation_id)
    rows = conn.execute(
        f"SELECT request_id, conversation_id, cancel_requested FROM pa_turn_requests {where}",
        params,
    ).fetchall()
    if not rows:
        return 0
    with _ACTIVE_LOCK:
        active_keys = set(_ACTIVE_TURNS.keys())
    now = store.now_iso_us()
    fixed = 0
    for r in rows:
        key = (r["conversation_id"], r["request_id"])
        if key in active_keys:
            continue
        new_status = "cancelled" if r["cancel_requested"] else "error"
        err_code = "cancelled" if r["cancel_requested"] else "interrupted_by_restart"
        err_msg = "该轮次已取消" if r["cancel_requested"] else "服务重启或连接中断，未完成生成"
        with conn:
            conn.execute(
                "UPDATE pa_turn_requests SET status = ?, error_code = ?, error_message = ?, updated_at = ?"
                " WHERE request_id = ? AND status = 'running'",
                (new_status, err_code, err_msg, now, r["request_id"]),
            )
        fixed += 1
    return fixed


# ---------------------------------------------------------------- 会话 CRUD

def _project_conversation(conn, row) -> dict[str, Any]:
    task_goal = None
    task_rev = None
    task_source_id = None
    task_source_label = None
    if row["linked_task_id"]:
        trow = conn.execute(
            "SELECT t.task_id, t.source_id, t.source_label, t.revision, c.goal"
            " FROM pa_tasks t"
            " JOIN pa_checkpoints c ON c.task_id = t.task_id AND c.revision = t.revision"
            " WHERE t.task_id = ?",
            (row["linked_task_id"],),
        ).fetchone()
        if trow is not None:
            task_goal = trow["goal"]
            task_rev = int(trow["revision"])
            task_source_id = trow["source_id"]
            task_source_label = trow["source_label"]
    msg_count = conn.execute(
        "SELECT COUNT(*) FROM pa_messages WHERE conversation_id = ?",
        (row["conversation_id"],),
    ).fetchone()[0]
    return {
        "conversation_id": row["conversation_id"],
        "title": row["title"],
        "pinned": bool(row["pinned"]),
        "pinned_at": row["pinned_at"],
        "linked_task_id": row["linked_task_id"],
        "linked_task": (
            {
                "task_id": row["linked_task_id"],
                "goal": task_goal,
                "revision": task_rev,
                "source_id": task_source_id,
                "source_label": task_source_label or "全部知识库",
            }
            if task_goal is not None
            else None
        ),
        "source_id": row["source_id"],
        "message_count": int(msg_count or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_message_at": row["last_message_at"],
    }


def _require_conversation(conn, conversation_id: str):
    row = conn.execute(
        "SELECT * FROM pa_conversations WHERE conversation_id = ? AND status = 'active'",
        (conversation_id,),
    ).fetchone()
    if row is None:
        raise PaError(404, "conversation_not_found", "对话不存在或已删除")
    return row


def create_conversation(conn, req: CreateConversationRequest) -> dict[str, Any]:
    task_id = req.task_id
    if task_id is not None:
        trow = conn.execute("SELECT task_id FROM pa_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if trow is None:
            raise PaError(404, "task_not_found", "关联任务不存在或已删除")
    if req.source_id is not None:
        _, scope_issue = evidence.resolve_scope(conn, req.source_id)
        if scope_issue is not None:
            raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

    cid = store.new_id("paconv")
    now = store.now_iso_us()
    title = summarize_title(req.title or "新对话", max_len=60)
    with conn:
        conn.execute(
            "INSERT INTO pa_conversations"
            " (conversation_id, title, pinned, pinned_at, linked_task_id, source_id, status, created_at, updated_at)"
            " VALUES (?, ?, FALSE, NULL, ?, ?, 'active', ?, ?)",
            (cid, title, task_id, req.source_id, now, now),
        )
        row = _require_conversation(conn, cid)
        return _project_conversation(conn, row)


def list_conversations(
    conn,
    *,
    q: str = "",
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    clean_q = (q or "").strip()
    clauses = ["status = 'active'"]
    params: list[Any] = []
    if clean_q:
        clauses.append("title ILIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(clean_q)}%")
    where = "WHERE " + " AND ".join(clauses)

    total = conn.execute(f"SELECT COUNT(*) FROM pa_conversations {where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM pa_conversations {where}"
        " ORDER BY pinned DESC, COALESCE(last_message_at, updated_at) DESC, conversation_id ASC"
        " LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return {
        "items": [_project_conversation(conn, r) for r in rows],
        "total": int(total or 0),
        "limit": limit,
        "offset": offset,
    }


def update_conversation(conn, conversation_id: str, req: UpdateConversationRequest) -> dict[str, Any]:
    with conn:
        row = _require_conversation(conn, conversation_id)
        now = store.now_iso_us()
        title = row["title"]
        pinned = bool(row["pinned"])
        pinned_at = row["pinned_at"]
        linked_task_id = row["linked_task_id"]

        if "title" in req.model_fields_set and req.title is not None:
            title = summarize_title(req.title, max_len=80)
        if "pinned" in req.model_fields_set and req.pinned is not None:
            pinned = bool(req.pinned)
            pinned_at = now if pinned else None
        if "task_id" in req.model_fields_set:
            if req.task_id is None:
                linked_task_id = None
            else:
                trow = conn.execute(
                    "SELECT task_id FROM pa_tasks WHERE task_id = ?",
                    (req.task_id,),
                ).fetchone()
                if trow is None:
                    raise PaError(404, "task_not_found", "关联任务不存在或已删除")
                linked_task_id = req.task_id

        conn.execute(
            "UPDATE pa_conversations SET title = ?, pinned = ?, pinned_at = ?, linked_task_id = ?, updated_at = ?"
            " WHERE conversation_id = ?",
            (title, pinned, pinned_at, linked_task_id, now, conversation_id),
        )
        updated = _require_conversation(conn, conversation_id)
        return _project_conversation(conn, updated)


def delete_conversation(
    conn,
    conversation_id: str,
    *,
    delete_standalone_memories: bool = False,
) -> dict[str, Any]:
    with conn:
        _require_conversation(conn, conversation_id)
    # 通知活动轮次停止，不带锁等待或抛错
    with _ACTIVE_LOCK:
        for (cid, _), ev in list(_ACTIVE_TURNS.items()):
            if cid == conversation_id:
                ev.set()
    mem_impact = memories.handle_conversation_deleted(
        conn,
        conversation_id,
        delete_standalone=delete_standalone_memories,
    )
    with conn:
        now = store.now_iso_us()
        conn.execute(
            "UPDATE pa_turn_requests SET cancel_requested = TRUE, status = CASE WHEN status = 'running' THEN 'cancelled' ELSE status END, updated_at = ?"
            " WHERE conversation_id = ?",
            (now, conversation_id),
        )
        conn.execute("DELETE FROM pa_conversations WHERE conversation_id = ?", (conversation_id,))
    return {"conversation_id": conversation_id, "deleted": True, **mem_impact}


# ---------------------------------------------------------------- 引用与消息投影 + 失效重核

def _project_citation_row(row, *, include_excerpt: bool = True) -> dict[str, Any]:
    ref = clean_ref_dict({
        "source_id": row["source_id"],
        "location_id": row["location_id"],
        "asset_id": row["asset_id"],
        "version_id": row["version_id"],
        "chunk_id": row["chunk_id"],
        "start": row["span_start"],
        "end": row["span_end"],
        "normalization": row["normalization"],
        "quote_hash": row["quote_hash"],
    })
    state = str(row["state"] or "unavailable")
    also_in = _json_list(row["also_in_json"])
    is_cur = state == "current" and include_excerpt
    return {
        "n": int(row["n"]),
        "origin": row["origin"],
        "source_id": row["source_id"],
        "source_label": row["source_label"],
        "name": row["doc_name"],
        "ext": row["ext"],
        "page": row["page"],
        "sheet": row["sheet"],
        "excerpt": row["excerpt"] if is_cur else "",
        "state": state,
        "notice": "来源已变化，重新查找" if state != "current" else None,
        "reason": row["reason"],
        "also_in": also_in if is_cur else [],
        "model_selected": bool(row["model_selected"]) if is_cur else False,
        "ref": ref,
    }


def cancel_turn(conn, conversation_id: str, request_id: str) -> dict[str, Any]:
    """可重复调用的取消入口：即使连续取消或断流重连也不报错或触发二次生成。"""
    _require_conversation(conn, conversation_id)
    with _ACTIVE_LOCK:
        ev = _ACTIVE_TURNS.get((conversation_id, request_id))
        if ev is not None:
            ev.set()

    now = store.now_iso_us()
    with conn:
        row = conn.execute(
            "SELECT status, cancel_requested FROM pa_turn_requests WHERE request_id = ? AND conversation_id = ?",
            (request_id, conversation_id),
        ).fetchone()
        if row is None:
            return {
                "conversation_id": conversation_id,
                "request_id": request_id,
                "status": "cancelled",
                "cancel_requested": True,
                "already_finished": True,
            }
        cur_status = str(row["status"])
        if cur_status == "running":
            next_status = "cancelled" if ev is None else "running"
            conn.execute(
                "UPDATE pa_turn_requests SET cancel_requested = TRUE, status = ?, updated_at = ?"
                " WHERE request_id = ? AND conversation_id = ?",
                (next_status, now, request_id, conversation_id),
            )
            return {
                "conversation_id": conversation_id,
                "request_id": request_id,
                "status": next_status,
                "cancel_requested": True,
                "already_finished": False,
            }
        return {
            "conversation_id": conversation_id,
            "request_id": request_id,
            "status": cur_status,
            "cancel_requested": bool(row["cancel_requested"]),
            "already_finished": True,
        }


def _next_msg_seq(conn, conversation_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS m FROM pa_messages WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    return int(row["m"] or 0) + 1


def _persist_assistant_message(
    conn,
    *,
    conversation_id: str,
    request_id: str,
    reply_to_message_id: str | None,
    user_message_id: str,
    status: str,
    mode: str,
    scope: dict[str, Any],
    content: str,
    blocks: list[dict[str, Any]],
    gaps: list[str],
    clarification: dict[str, Any] | None,
    dependency_refs: list[dict[str, Any]],
    invalidated: list[dict[str, Any]],
    citations: list[dict[str, Any]],
    stats: dict[str, Any],
    recalled_memories: list[dict[str, Any]] | None = None,
    created_memories: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now = store.now_iso_us()
    mid = store.new_id("pamsg")
    mem_list = list(recalled_memories or [])
    created_list = list(created_memories or [])
    with conn:
        seq = _next_msg_seq(conn, conversation_id)
        conn.execute(
            "INSERT INTO pa_messages"
            " (message_id, conversation_id, seq, role, request_id, reply_to_message_id, status, mode,"
            "  scope_json, content, blocks_json, gaps_json, clarification_json, dependency_refs_json,"
            "  invalidated_json, memories_json, created_memories_json, model_calls, retrieval_calls, elapsed_ms, created_at, updated_at)"
            " VALUES (?, ?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                mid,
                conversation_id,
                seq,
                request_id,
                reply_to_message_id,
                status,
                mode,
                Jsonb(scope),
                content,
                Jsonb(blocks),
                Jsonb(gaps),
                Jsonb(clarification) if clarification is not None else None,
                Jsonb(dependency_refs),
                Jsonb(invalidated),
                Jsonb(mem_list),
                Jsonb(created_list),
                int(stats.get("model_calls") or 0),
                int(stats.get("retrieval_calls") or 0),
                int(stats.get("elapsed_ms") or 0),
                now,
                now,
            ),
        )
        for idx, cit in enumerate(citations, start=1):
            c_ref = clean_ref_dict(cit["ref"])
            conn.execute(
                "INSERT INTO pa_message_citations"
                " (citation_id, conversation_id, message_id, n, source_id, source_label, origin,"
                "  location_id, asset_id, version_id, chunk_id, span_start, span_end, normalization,"
                "  quote_hash, doc_name, ext, page, sheet, excerpt, state, reason, also_in_json, model_selected, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    store.new_id("pacit"),
                    conversation_id,
                    mid,
                    idx,
                    c_ref["source_id"],
                    cit.get("source_label") or "",
                    cit.get("origin") or "found",
                    c_ref["location_id"],
                    c_ref["asset_id"],
                    c_ref["version_id"],
                    c_ref["chunk_id"],
                    c_ref["start"],
                    c_ref["end"],
                    c_ref["normalization"],
                    c_ref["quote_hash"],
                    cit["name"],
                    cit.get("ext") or "",
                    cit.get("page"),
                    cit.get("sheet"),
                    cit.get("snippet") or cit.get("excerpt") or "",
                    cit.get("state") or "current",
                    cit.get("reason"),
                    Jsonb(cit.get("also_in") or []),
                    bool(cit.get("model_selected", False)),
                    now,
                ),
            )
        turn_status = "cancelled" if status == "cancelled" else ("error" if status == "error" else "completed")
        conn.execute(
            "UPDATE pa_turn_requests SET status = ?, assistant_message_id = ?, updated_at = ? WHERE request_id = ?",
            (turn_status, mid, now, request_id),
        )
        conn.execute(
            "UPDATE pa_conversations SET last_message_at = ?, updated_at = ? WHERE conversation_id = ?",
            (now, now, conversation_id),
        )
        msg_row = conn.execute("SELECT * FROM pa_messages WHERE message_id = ?", (mid,)).fetchone()
        cite_rows = conn.execute(
            "SELECT * FROM pa_message_citations WHERE message_id = ? ORDER BY n ASC", (mid,)
        ).fetchall()
    return {
        "message_id": msg_row["message_id"],
        "conversation_id": msg_row["conversation_id"],
        "seq": int(msg_row["seq"]),
        "role": msg_row["role"],
        "request_id": msg_row["request_id"],
        "reply_to_message_id": msg_row["reply_to_message_id"],
        "status": msg_row["status"],
        "mode": msg_row["mode"],
        "scope": scope,
        "content": content,
        "blocks": blocks,
        "gaps": gaps,
        "clarification": clarification,
        "citations": [_project_citation_row(cr) for cr in cite_rows],
        "invalidated_citations": invalidated,
        "memories": mem_list,
        "used_memory_ids": [
            m["memory_id"] for m in mem_list
            if isinstance(m, dict) and m.get("used") and m.get("memory_id")
        ],
        "created_memories": created_list,
        "maintenance_actions": [],
        "stats": stats,
        "created_at": msg_row["created_at"],
        "updated_at": msg_row["updated_at"],
    }


def prepare_or_replay_turn(
    conn,
    conversation_id: str,
    req: TurnRequest,
) -> tuple[str, dict[str, Any]]:
    """事务内校验幂等与同会话单活动轮次约束；若为已完成幂等重放则直接返回消息。"""
    recover_orphaned_turns(conn, conversation_id=conversation_id)
    req_hash = _request_digest(conversation_id, req)
    now = store.now_iso_us()

    try:
        with conn:
            conv = _require_conversation(conn, conversation_id)
            if req.task_id is not None:
                trow = conn.execute(
                    "SELECT task_id, revision FROM pa_tasks WHERE task_id = ?",
                    (req.task_id,),
                ).fetchone()
                if trow is None:
                    raise PaError(404, "task_not_found", "指定任务不存在或已删除")
                if req.base_revision is not None and int(trow["revision"]) != req.base_revision:
                    raise PaError(
                        409,
                        "revision_conflict",
                        "任务已在其他窗口更新至新版本，请刷新后重试。",
                        {"current_revision": int(trow["revision"])},
                    )
            if req.reply_to_message_id is not None:
                rrow = conn.execute(
                    "SELECT message_id FROM pa_messages WHERE conversation_id = ? AND message_id = ?",
                    (conversation_id, req.reply_to_message_id),
                ).fetchone()
                if rrow is None:
                    raise PaError(404, "message_not_found", "引用的同会话消息不存在")

            existing = conn.execute(
                "SELECT * FROM pa_turn_requests WHERE request_id = ?",
                (req.request_id,),
            ).fetchone()
            if existing is not None:
                if existing["conversation_id"] != conversation_id or existing["request_hash"] != req_hash:
                    raise PaError(409, "request_id_reused", "该请求编号已用于其他提问，请刷新后重试")
                if existing["status"] == "running":
                    raise PaError(409, "turn_in_progress", "该问题仍在处理中，请稍候")
                if existing["assistant_message_id"]:
                    return "replay", {
                        "assistant_message_id": existing["assistant_message_id"],
                        "status": existing["status"],
                    }
                return "replay_error", {
                    "code": existing["error_code"] or "check_failed",
                    "message": existing["error_message"] or "上次请求未完成，请换新请求重试",
                }

            active_other = conn.execute(
                "SELECT request_id FROM pa_turn_requests WHERE conversation_id = ? AND status = 'running'",
                (conversation_id,),
            ).fetchone()
            if active_other is not None:
                raise PaError(409, "conversation_busy", "当前对话已有正在进行的回答，请先停止或等待完成后再提问")

            if conv["title"] == "新对话":
                conn.execute(
                    "UPDATE pa_conversations SET title = ?, updated_at = ? WHERE conversation_id = ?",
                    (summarize_title(req.text), now, conversation_id),
                )

            user_mid = store.new_id("pamsg")
            user_seq = _next_msg_seq(conn, conversation_id)
            conn.execute(
                "INSERT INTO pa_messages"
                " (message_id, conversation_id, seq, role, request_id, reply_to_message_id, status,"
                "  mode, scope_json, content, created_at, updated_at)"
                " VALUES (?, ?, ?, 'user', ?, ?, 'completed', 'local', '{}', ?, ?, ?)",
                (user_mid, conversation_id, user_seq, req.request_id, req.reply_to_message_id, req.text, now, now),
            )
            conn.execute(
                "INSERT INTO pa_turn_requests"
                " (request_id, conversation_id, request_hash, status, user_message_id, created_at, updated_at)"
                " VALUES (?, ?, ?, 'running', ?, ?, ?)",
                (req.request_id, conversation_id, req_hash, user_mid, now, now),
            )
            return "started", {
                "user_message_id": user_mid,
                "linked_task_id": conv["linked_task_id"],
                "conv_source_id": conv["source_id"],
            }
    except psycopg.errors.UniqueViolation as exc:
        existing = conn.execute(
            "SELECT * FROM pa_turn_requests WHERE request_id = ?",
            (req.request_id,),
        ).fetchone()
        if existing is not None:
            if existing["conversation_id"] != conversation_id or existing["request_hash"] != req_hash:
                raise PaError(409, "request_id_reused", "该请求编号已用于其他提问，请刷新后重试") from exc
            if existing["status"] == "running":
                raise PaError(409, "turn_in_progress", "该问题仍在处理中，请稍候") from exc
            if existing["assistant_message_id"]:
                return "replay", {
                    "assistant_message_id": existing["assistant_message_id"],
                    "status": existing["status"],
                }
        raise PaError(409, "conversation_busy", "当前对话已有正在进行的回答，请先停止或等待完成后再提问") from exc


def _project_pool_citation(it: dict[str, Any]) -> dict[str, Any]:
    return {
        "n": int(it["n"]),
        "origin": it.get("origin") or "found",
        "source_id": it["source_id"],
        "source_label": it.get("source_label") or "",
        "name": it["name"],
        "ext": it.get("ext") or "",
        "page": it.get("page"),
        "sheet": it.get("sheet"),
        "excerpt": it.get("snippet") or it.get("excerpt") or "",
        "state": "current",
        "notice": None,
        "reason": None,
        "also_in": it.get("also_in") or [],
        "model_selected": False,
        "ref": clean_ref_dict(it["ref"]),
    }
