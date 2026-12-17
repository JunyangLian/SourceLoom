"""Personal Agent（Beta 5.2）用户可管理个人记忆存储、版本演化、作用域召回与遗忘保护。"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from .. import privacy_gate, store
from . import evidence
from .conversation_models import clean_ref_dict
from .memory_models import (
    ArchiveMemoryRequest,
    ConfirmMemoryRequest,
    CreateMemoryRequest,
    LockMemoryRequest,
    MemorySourceInput,
    PurgeMemoryRequest,
    RestoreMemoryRequest,
    UpdateMemoryRequest,
)
from .models import PaError

_CATEGORY_LABELS = {
    "preference": "个人偏好",
    "task_decision": "项目进展与决定",
    "source_note": "资料摘记",
    "entity_link": "经验与关联",
}

_STATUS_LABELS = {
    "candidate": "待确认",
    "active": "有效",
    "needs_review": "待复核",
    "archived": "已停用",
    "deleted": "回收站",
}

_REMEMBER_PREFIX_RE = re.compile(
    r"^\s*(?:请)?(?:帮我)?记住[：:\s,，]+(.+?)\s*$",
    re.DOTALL,
)
_FORGET_PREFIX_RE = re.compile(
    r"^\s*(?:请)?(?:帮我)?(?:忘掉|忘记|别再记住|取消记住|删除记忆)[：:\s,，]*(.+?)\s*$",
    re.DOTALL,
)
_FORGET_SUFFIX_RE = re.compile(r"(?:这条)?(?:偏好|记忆|记录|规则)$")

_ZH_STOP_2 = {
    "这个", "那个", "什么", "怎么", "哪些", "一下", "一下吧", "进展", "材料", "资料",
    "研究", "项目", "问题", "记住", "忘掉", "请帮", "帮我", "关于", "目前", "现在",
}


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except (TypeError, ValueError):
            return []
    return []


def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def normalize_memory_text(text: str) -> str:
    return " ".join(re.sub(r"[，。！？、；：“”\"'（）()【】\[\]\s]+", " ", (text or "").strip().lower()).split())


def normalize_memory_key(
    category: str,
    scope_type: str,
    scope_task_id: str | None,
    scope_topic: str,
    content: str,
) -> str:
    topic_norm = normalize_memory_text(scope_topic)
    content_norm = normalize_memory_text(content)
    return f"{category}|{scope_type}|{scope_task_id or ''}|{topic_norm}|{content_norm}"


def _build_search_text(*parts: str) -> str:
    """构造仅用于 PA 私有检索的中英文分词/2-3gram 文本。"""
    tokens: list[str] = []
    for part in parts:
        raw = (part or "").strip()
        if not raw:
            continue
        tokens.append(raw)
        for m in re.finditer(r"[a-zA-Z0-9_\-]+", raw.lower()):
            tokens.append(m.group(0))
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", raw):
            tokens.append(seg)
            for i in range(len(seg) - 1):
                tokens.append(seg[i : i + 2])
            for i in range(len(seg) - 2):
                tokens.append(seg[i : i + 3])
    # 去重保序并限长
    dedup = list(dict.fromkeys(tokens))
    return " ".join(dedup)[:4000]


def _extract_match_terms(text: str) -> tuple[set[str], set[str]]:
    en: set[str] = set()
    zh: set[str] = set()
    low = (text or "").strip().lower()
    for m in re.finditer(r"[a-z0-9][a-z0-9_\-]{1,}", low):
        en.add(m.group(0))
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", low):
        if seg not in _ZH_STOP_2:
            zh.add(seg)
        for i in range(len(seg) - 1):
            g = seg[i : i + 2]
            if g not in _ZH_STOP_2:
                zh.add(g)
    return en, zh


def parse_explicit_memory_command(text: str) -> dict[str, str] | None:
    stripped = (text or "").strip()
    if not stripped:
        return None
    m_rem = _REMEMBER_PREFIX_RE.match(stripped)
    if m_rem:
        body = m_rem.group(1).strip()
        if body:
            return {"action": "remember", "body": body}
    m_fgt = _FORGET_PREFIX_RE.match(stripped)
    if m_fgt:
        target = _FORGET_SUFFIX_RE.sub("", m_fgt.group(1).strip()).strip("：:，,。！？ ")
        if target:
            return {"action": "forget", "target": target}
    return None


def _source_local_only(conn, source_id: str | None, asset_id: str | None) -> bool:
    if source_id and privacy_gate.source_has_local_only_project(conn, source_id):
        return True
    if asset_id and asset_id in privacy_gate.local_only_asset_ids(conn, [asset_id]):
        return True
    return False


def _verify_memory_sources(conn, src_rows: list[Any]) -> tuple[list[dict[str, Any]], str, str | None, bool]:
    """实时核验每条记忆关联的原文/会话来源状态。"""
    doc_refs: list[dict[str, Any]] = []
    doc_idx: dict[tuple[Any, ...], dict[str, Any]] = {}
    has_doc = False
    has_local_only = False

    for r in src_rows:
        if bool(r["local_only"]):
            has_local_only = True
        if r["source_kind"] == "document_ref":
            has_doc = True
            ref = _json_dict(r["ref_json"])
            if ref:
                cleaned = clean_ref_dict(ref)
                doc_refs.append(cleaned)
                if _source_local_only(conn, cleaned.get("source_id"), cleaned.get("asset_id")):
                    has_local_only = True

    if doc_refs:
        with evidence.readonly_snapshot(conn):
            rev = evidence.verify_references(conn, doc_refs, None)
        verified = rev.get("items") or []
        for v in verified:
            vr = clean_ref_dict(v.get("ref") or {})
            key = (
                vr.get("location_id"),
                vr.get("asset_id"),
                vr.get("version_id"),
                vr.get("chunk_id"),
                vr.get("start"),
                vr.get("end"),
            )
            doc_idx[key] = v

    projected: list[dict[str, Any]] = []
    any_doc_invalid = False
    first_reason: str | None = None
    dead_conv_link = False

    for r in src_rows:
        kind = str(r["source_kind"])
        ref = _json_dict(r["ref_json"])
        state = str(r["state"] or "current")
        reason: str | None = None
        doc_name = r["doc_name"]

        if kind == "document_ref" and ref:
            vr = clean_ref_dict(ref)
            key = (
                vr.get("location_id"),
                vr.get("asset_id"),
                vr.get("version_id"),
                vr.get("chunk_id"),
                vr.get("start"),
                vr.get("end"),
            )
            v = doc_idx.get(key)
            if v:
                state = str(v.get("state") or "unavailable")
                reason = v.get("reason")
                doc_name = v.get("current_name") or v.get("name") or doc_name
            else:
                state = "unavailable"
                reason = "verify_missing"
            if state != "current":
                any_doc_invalid = True
                if not first_reason:
                    first_reason = reason or "source_changed"
        elif kind == "conversation_message" and r["conversation_id"]:
            crow = conn.execute(
                "SELECT 1 FROM pa_conversations WHERE conversation_id = ?",
                (r["conversation_id"],),
            ).fetchone()
            if crow is None:
                state = "unavailable"
                reason = "conversation_deleted"
                dead_conv_link = True

        projected.append(
            {
                "memory_source_id": r["memory_source_id"],
                "revision": int(r["revision"]),
                "source_kind": kind,
                "conversation_id": r["conversation_id"] if state != "unavailable" or kind != "conversation_message" else None,
                "message_id": r["message_id"] if state != "unavailable" or kind != "conversation_message" else None,
                "task_id": r["task_id"],
                "task_revision": r["task_revision"],
                "decision_id": r["decision_id"],
                "ref": ref if (kind != "document_ref" or state == "current") else None,
                "doc_name": doc_name,
                "excerpt": r["excerpt"] if (kind != "document_ref" or state == "current") else "",
                "local_only": bool(r["local_only"]) or _source_local_only(conn, r["source_id"], r["asset_id"]),
                "state": state,
                "reason": reason,
                "created_at": r["created_at"],
            }
        )

    if has_doc and any_doc_invalid:
        return projected, "unavailable", first_reason, has_local_only
    if dead_conv_link and not has_doc:
        return projected, "unlinked", "conversation_deleted", has_local_only
    return projected, "current", None, has_local_only


def _scope_label(row, conn) -> str:
    st = str(row["scope_type"] or "topic")
    if st == "global":
        return "全局适用"
    if st == "task" and row["scope_task_id"]:
        trow = conn.execute(
            "SELECT c.goal FROM pa_tasks t"
            " JOIN pa_checkpoints c ON c.task_id = t.task_id AND c.revision = t.revision"
            " WHERE t.task_id = ?",
            (row["scope_task_id"],),
        ).fetchone()
        return f"仅限任务：{trow['goal']}" if trow else f"任务 {row['scope_task_id']}"
    topic = str(row["scope_topic"] or "").strip()
    return f"限定主题：{topic}" if topic else "限定场景"


def _project_summary(conn, row) -> dict[str, Any]:
    return {
        "memory_id": row["memory_id"],
        "category": row["category"],
        "category_label": _CATEGORY_LABELS.get(row["category"], row["category"]),
        "title": row["title"],
        "content": row["content"],
        "why_remembered": row["why_remembered"],
        "scope_type": row["scope_type"],
        "scope_task_id": row["scope_task_id"],
        "scope_topic": row["scope_topic"],
        "scope_label": _scope_label(row, conn),
        "use_cases": _json_list(row["use_cases_json"]),
        "status": row["status"],
        "status_label": _STATUS_LABELS.get(row["status"], row["status"]),
        "locked": bool(row["locked"]),
        "user_edited": bool(row["user_edited"]),
        "auto_override_paused": bool(row["auto_override_paused"]),
        "user_confirmed": bool(row["user_confirmed"]),
        "current_revision": int(row["current_revision"]),
        "created_by": row["created_by"],
        "updated_by": row["updated_by"],
        "source_summary": row["source_summary"],
        "last_verified_at": row["last_verified_at"],
        "verify_state": row["verify_state"],
        "verify_reason": row["verify_reason"],
        "deleted_at": row["deleted_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _require_memory(conn, memory_id: str):
    row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (memory_id,)).fetchone()
    if row is None:
        raise PaError(404, "memory_not_found", "记忆条目不存在或已彻底删除")
    return row


def _build_source_summary(sources: list[MemorySourceInput]) -> str:
    parts: list[str] = []
    for s in sources:
        if s.source_kind == "document_ref" and s.doc_name:
            parts.append(f"原件《{s.doc_name}》")
        elif s.source_kind == "decision":
            parts.append("用户已确认决定")
        elif s.source_kind == "task_revision":
            parts.append(f"任务第 {s.task_revision or 1} 版")
        elif s.source_kind == "conversation_message":
            parts.append("对话消息")
        else:
            parts.append("用户显式输入")
    return "、".join(dict.fromkeys(parts)) if parts else "用户主动保存"


def _is_suppressed(conn, *, source_event_key: str | None, norm_key: str, by_new_explicit: bool = False) -> bool:
    if source_event_key:
        hit = conn.execute(
            "SELECT 1 FROM pa_memory_events WHERE source_event_key = ? AND suppressed = TRUE LIMIT 1",
            (source_event_key,),
        ).fetchone()
        if hit is not None:
            return True
    if not by_new_explicit and norm_key:
        hit = conn.execute(
            "SELECT 1 FROM pa_memory_events WHERE suppressed_norm_key = ? AND suppressed = TRUE LIMIT 1",
            (norm_key,),
        ).fetchone()
        if hit is not None:
            return True
    return False


def create_memory(conn, raw: CreateMemoryRequest | dict[str, Any], *, created_by: str = "user") -> dict[str, Any]:
    req = raw if isinstance(raw, CreateMemoryRequest) else CreateMemoryRequest.model_validate(raw)
    if req.idempotency_key:
        existing_ev = conn.execute(
            "SELECT memory_id FROM pa_memory_events WHERE idempotency_key = ?",
            (req.idempotency_key,),
        ).fetchone()
        if existing_ev is not None:
            row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (existing_ev["memory_id"],)).fetchone()
            if row is not None:
                return get_memory(conn, row["memory_id"])

    now = store.now_iso_us()
    mem_id = _uid("pamem")
    ver_id = _uid("pamver")
    use_cases = [str(u).strip() for u in req.use_cases if str(u).strip()]
    scope_topic = (req.scope_topic or "").strip()
    if req.scope_type == "topic" and not scope_topic and use_cases:
        scope_topic = " ".join(use_cases)
    norm_key = normalize_memory_key(req.category, req.scope_type, req.scope_task_id, scope_topic, req.content)
    search_text = _build_search_text(req.title, req.content, scope_topic, " ".join(use_cases))
    sources = req.sources or [MemorySourceInput(source_kind="user_input", excerpt=req.content[:240])]
    source_summary = _build_source_summary(sources)

    with conn:
        if req.scope_task_id:
            trow = conn.execute("SELECT task_id FROM pa_tasks WHERE task_id = ?", (req.scope_task_id,)).fetchone()
            if trow is None:
                raise PaError(404, "task_not_found", "关联任务不存在")

        conn.execute(
            """
            INSERT INTO pa_memories (
                memory_id, category, title, content, norm_key, why_remembered,
                scope_type, scope_task_id, scope_topic, use_cases_json,
                status, locked, user_edited, auto_override_paused, user_confirmed,
                current_revision, created_by, updated_by, source_summary,
                last_verified_at, verify_state, verify_reason, search_text,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, 'active', ?, FALSE, FALSE, ?, 1, ?, ?, ?, ?, 'current', NULL, ?, ?, ?)
            """,
            (
                mem_id,
                req.category,
                req.title.strip(),
                req.content.strip(),
                norm_key,
                req.why_remembered.strip() or "用户明确要求记住",
                req.scope_type,
                req.scope_task_id,
                scope_topic,
                json.dumps(use_cases, ensure_ascii=False),
                bool(req.locked),
                bool(req.user_confirmed),
                created_by,
                created_by,
                source_summary,
                now,
                search_text,
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO pa_memory_versions (
                version_id, memory_id, revision, title, content,
                scope_type, scope_task_id, scope_topic, why_remembered,
                change_reason, actor, created_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ver_id,
                mem_id,
                req.title.strip(),
                req.content.strip(),
                req.scope_type,
                req.scope_task_id,
                scope_topic,
                req.why_remembered.strip() or "用户明确要求记住",
                "初始记录",
                created_by,
                now,
            ),
        )
        for s in sources:
            ref = clean_ref_dict(s.ref) if s.ref else None
            src_id = ref.get("source_id") if ref else None
            asset_id = ref.get("asset_id") if ref else None
            is_local_only = _source_local_only(conn, src_id, asset_id)
            conn.execute(
                """
                INSERT INTO pa_memory_sources (
                    memory_source_id, memory_id, revision, source_kind,
                    conversation_id, message_id, task_id, task_revision, decision_id,
                    ref_json, quote_hash, source_id, location_id, asset_id, version_id,
                    doc_name, excerpt, local_only, state, source_event_key, created_at
                ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
                """,
                (
                    _uid("pamsrc"),
                    mem_id,
                    s.source_kind,
                    s.conversation_id,
                    s.message_id,
                    s.task_id,
                    s.task_revision,
                    s.decision_id,
                    json.dumps(ref, ensure_ascii=False) if ref else None,
                    ref.get("quote_hash") if ref else None,
                    src_id,
                    ref.get("location_id") if ref else None,
                    asset_id,
                    ref.get("version_id") if ref else None,
                    s.doc_name,
                    (s.excerpt or "")[:1200],
                    is_local_only,
                    s.source_event_key,
                    now,
                ),
            )
        conn.execute(
            """
            INSERT INTO pa_memory_events (
                event_id, memory_id, event_type, actor, reason,
                idempotency_key, source_event_key, suppressed_norm_key, suppressed, created_at
            ) VALUES (?, ?, 'create', ?, ?, ?, ?, NULL, FALSE, ?)
            """,
            (
                _uid("pamev"),
                mem_id,
                created_by,
                req.why_remembered.strip() or "创建记忆",
                req.idempotency_key,
                sources[0].source_event_key if sources else None,
                now,
            ),
        )
    return get_memory(conn, mem_id)


def _sync_live_verification(conn, row) -> tuple[Any, list[dict[str, Any]], bool]:
    src_rows = conn.execute(
        "SELECT * FROM pa_memory_sources WHERE memory_id = ? ORDER BY created_at DESC",
        (row["memory_id"],),
    ).fetchall()
    projected_sources, verify_state, verify_reason, has_local_only = _verify_memory_sources(conn, src_rows)

    now = store.now_iso_us()
    next_status = str(row["status"])
    # 锁定绝不能绕过原文失效校验：仅靠原文支撑的 source_note 失效后自动降级为 needs_review（不升格为用户决定）
    if verify_state == "unavailable" and row["category"] == "source_note":
        if next_status in ("active", "candidate"):
            next_status = "needs_review"

    if (
        next_status != row["status"]
        or verify_state != row["verify_state"]
        or verify_reason != row["verify_reason"]
    ):
        with conn:
            conn.execute(
                """
                UPDATE pa_memories
                SET status = ?, verify_state = ?, verify_reason = ?, last_verified_at = ?
                WHERE memory_id = ?
                """,
                (next_status, verify_state, verify_reason, now, row["memory_id"]),
            )
            if verify_state != row["verify_state"]:
                conn.execute(
                    """
                    INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at)
                    VALUES (?, ?, 'verify_changed', 'system', ?, ?)
                    """,
                    (_uid("pamev"), row["memory_id"], f"{verify_state}:{verify_reason or ''}", now),
                )
        row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (row["memory_id"],)).fetchone()
    return row, projected_sources, has_local_only


def get_memory(conn, memory_id: str) -> dict[str, Any]:
    row = _require_memory(conn, memory_id)
    row, projected_sources, has_local_only = _sync_live_verification(conn, row)
    ver_rows = conn.execute(
        "SELECT * FROM pa_memory_versions WHERE memory_id = ? ORDER BY revision DESC",
        (memory_id,),
    ).fetchall()
    versions = [
        {
            "version_id": v["version_id"],
            "revision": int(v["revision"]),
            "title": v["title"],
            "content": v["content"],
            "scope_type": v["scope_type"],
            "scope_task_id": v["scope_task_id"],
            "scope_topic": v["scope_topic"],
            "why_remembered": v["why_remembered"],
            "change_reason": v["change_reason"],
            "actor": v["actor"],
            "created_at": v["created_at"],
        }
        for v in ver_rows
    ]
    diff = None
    if len(versions) >= 2:
        newest, prev_v = versions[0], versions[1]
        diff = {
            "from_revision": prev_v["revision"],
            "to_revision": newest["revision"],
            "before": prev_v["content"],
            "after": newest["content"],
            "title_changed": prev_v["title"] != newest["title"],
        }
    elif len(versions) == 1:
        diff = {
            "from_revision": 1,
            "to_revision": 1,
            "before": versions[0]["content"],
            "after": versions[0]["content"],
            "title_changed": False,
        }

    ev_rows = conn.execute(
        "SELECT event_id, event_type, actor, reason, created_at FROM pa_memory_events WHERE memory_id = ? ORDER BY created_at DESC LIMIT 30",
        (memory_id,),
    ).fetchall()
    rel_rows = conn.execute(
        "SELECT * FROM pa_memory_relations WHERE from_memory_id = ? OR to_memory_id = ?",
        (memory_id, memory_id),
    ).fetchall()

    res = _project_summary(conn, row)
    res["has_local_only"] = has_local_only
    res["sources"] = projected_sources
    res["versions"] = versions
    res["diff"] = diff
    res["events"] = [dict(e) for e in ev_rows]
    res["relations"] = [dict(rel) for rel in rel_rows]
    return res


def list_memories(
    conn,
    *,
    q: str = "",
    category: str | None = None,
    status: str | None = None,
    topic: str | None = None,
    source_kind: str | None = None,
    include_deleted: bool = False,
    limit: int = 30,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []

    if status:
        clauses.append("m.status = ?")
        params.append(status)
    elif not include_deleted:
        clauses.append("m.status != 'deleted'")

    if category:
        clauses.append("m.category = ?")
        params.append(category)

    if topic and topic.strip():
        tpat = f"%{topic.strip()}%"
        clauses.append("(m.scope_topic ILIKE ? OR m.title ILIKE ? OR m.content ILIKE ?)")
        params.extend([tpat, tpat, tpat])

    if source_kind:
        clauses.append(
            "EXISTS (SELECT 1 FROM pa_memory_sources ms WHERE ms.memory_id = m.memory_id AND ms.source_kind = ?)"
        )
        params.append(source_kind)

    q_clean = (q or "").strip()
    if q_clean:
        pat = f"%{q_clean}%"
        search_terms = _build_search_text(q_clean)
        clauses.append(
            "(m.tsv @@ plainto_tsquery('simple', ?) OR m.title ILIKE ? OR m.content ILIKE ? OR m.search_text ILIKE ?)"
        )
        params.extend([search_terms, pat, pat, pat])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total_row = conn.execute(
        f"SELECT COUNT(*) AS cnt FROM pa_memories m {where_sql}",
        tuple(params),
    ).fetchone()
    total = int(total_row["cnt"]) if total_row else 0

    rows = conn.execute(
        f"SELECT m.* FROM pa_memories m {where_sql} ORDER BY m.updated_at DESC, m.memory_id ASC LIMIT ? OFFSET ?",
        tuple([*params, max(1, min(100, limit)), max(0, offset)]),
    ).fetchall()
    return {
        "items": [_project_summary(conn, r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def update_memory(conn, memory_id: str, raw: UpdateMemoryRequest | dict[str, Any]) -> dict[str, Any]:
    req = raw if isinstance(raw, UpdateMemoryRequest) else UpdateMemoryRequest.model_validate(raw)
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        if row["status"] == "deleted":
            raise PaError(409, "memory_deleted", "回收站中的记忆不能直接编辑，请先恢复")
        if req.actor == "agent" and (bool(row["locked"]) or bool(row["auto_override_paused"])):
            raise PaError(409, "memory_locked", "该记忆已锁定或由用户接管，禁止自动覆盖")
        if req.base_revision != int(row["current_revision"]):
            raise PaError(
                409,
                "revision_conflict",
                "该记忆已在其他窗口更新，请合并最新版后保存",
                extra={"latest": _project_summary(conn, row)},
            )

        next_rev = int(row["current_revision"]) + 1
        title = req.title.strip() if req.title is not None else row["title"]
        content = req.content.strip() if req.content is not None else row["content"]
        why = req.why_remembered.strip() if req.why_remembered is not None else row["why_remembered"]
        scope_type = req.scope_type if req.scope_type is not None else row["scope_type"]
        scope_task_id = req.scope_task_id if "scope_task_id" in req.model_fields_set else row["scope_task_id"]
        scope_topic = req.scope_topic.strip() if req.scope_topic is not None else row["scope_topic"]
        use_cases = (
            [str(u).strip() for u in req.use_cases if str(u).strip()]
            if req.use_cases is not None
            else _json_list(row["use_cases_json"])
        )
        user_edited = True if req.actor == "user" else bool(row["user_edited"])
        if req.resume_auto_override is not None:
            auto_paused = not bool(req.resume_auto_override)
        else:
            auto_paused = True if req.actor == "user" else bool(row["auto_override_paused"])

        norm_key = normalize_memory_key(row["category"], scope_type, scope_task_id, scope_topic, content)
        search_text = _build_search_text(title, content, scope_topic, " ".join(use_cases))

        conn.execute(
            """
            UPDATE pa_memories
            SET title = ?, content = ?, norm_key = ?, why_remembered = ?,
                scope_type = ?, scope_task_id = ?, scope_topic = ?, use_cases_json = ?::jsonb,
                user_edited = ?, auto_override_paused = ?, current_revision = ?,
                updated_by = ?, search_text = ?, updated_at = ?
            WHERE memory_id = ?
            """,
            (
                title,
                content,
                norm_key,
                why,
                scope_type,
                scope_task_id,
                scope_topic,
                json.dumps(use_cases, ensure_ascii=False),
                user_edited,
                auto_paused,
                next_rev,
                req.actor,
                search_text,
                now,
                memory_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO pa_memory_versions (
                version_id, memory_id, revision, title, content,
                scope_type, scope_task_id, scope_topic, why_remembered,
                change_reason, actor, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _uid("pamver"),
                memory_id,
                next_rev,
                title,
                content,
                scope_type,
                scope_task_id,
                scope_topic,
                why,
                req.change_reason.strip() or ("用户编辑" if req.actor == "user" else "自动更新"),
                req.actor,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, idempotency_key, created_at)
            VALUES (?, ?, 'update', ?, ?, ?, ?)
            """,
            (_uid("pamev"), memory_id, req.actor, req.change_reason.strip() or "编辑记忆", req.idempotency_key, now),
        )
    return get_memory(conn, memory_id)


def set_lock(conn, memory_id: str, req: LockMemoryRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        if req.base_revision is not None and req.base_revision != int(row["current_revision"]):
            raise PaError(409, "revision_conflict", "版本已更新，请刷新后重试", extra={"latest": _project_summary(conn, row)})
        auto_paused = (
            bool(req.auto_override_paused)
            if req.auto_override_paused is not None
            else (True if req.locked else bool(row["user_edited"]))
        )
        conn.execute(
            "UPDATE pa_memories SET locked = ?, auto_override_paused = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
            (bool(req.locked), auto_paused, now, memory_id),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, ?, 'user', ?, ?)",
            (_uid("pamev"), memory_id, "lock" if req.locked else "unlock", "用户锁定防自动改写" if req.locked else "用户解除锁定", now),
        )
    return get_memory(conn, memory_id)


def confirm_memory(conn, memory_id: str, req: ConfirmMemoryRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        if row["status"] == "deleted":
            raise PaError(409, "memory_deleted", "请先从回收站恢复记忆")
        next_status = "active" if req.confirm else "archived"
        conn.execute(
            "UPDATE pa_memories SET status = ?, user_confirmed = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
            (next_status, bool(req.confirm), now, memory_id),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, ?, 'user', ?, ?)",
            (_uid("pamev"), memory_id, "confirm" if req.confirm else "reject", "用户确认有效" if req.confirm else "用户拒绝候选", now),
        )
    return get_memory(conn, memory_id)


def archive_memory(conn, memory_id: str, req: ArchiveMemoryRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        if row["status"] == "deleted":
            raise PaError(409, "memory_deleted", "请先从回收站恢复记忆")
        next_status = "archived" if req.archived else "active"
        conn.execute(
            "UPDATE pa_memories SET status = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
            (next_status, now, memory_id),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, ?, 'user', ?, ?)",
            (_uid("pamev"), memory_id, "archive" if req.archived else "unarchive", "用户归档停用" if req.archived else "用户重新启用", now),
        )
    return get_memory(conn, memory_id)


def soft_delete_memory(conn, memory_id: str, *, actor: str = "user", reason: str = "移入回收站") -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        conn.execute(
            "UPDATE pa_memories SET status = 'deleted', deleted_at = ?, updated_by = ?, updated_at = ? WHERE memory_id = ?",
            (now, actor, now, memory_id),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, 'delete', ?, ?, ?)",
            (_uid("pamev"), memory_id, actor, reason, now),
        )
    return get_memory(conn, memory_id)


def restore_memory(conn, memory_id: str, req: RestoreMemoryRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        if req.target_revision is not None:
            vrow = conn.execute(
                "SELECT * FROM pa_memory_versions WHERE memory_id = ? AND revision = ?",
                (memory_id, req.target_revision),
            ).fetchone()
            if vrow is None:
                raise PaError(404, "version_not_found", f"历史版本第 {req.target_revision} 版不存在")
            next_rev = int(row["current_revision"]) + 1
            norm_key = normalize_memory_key(
                row["category"], vrow["scope_type"], vrow["scope_task_id"], vrow["scope_topic"], vrow["content"]
            )
            use_cases = _json_list(row["use_cases_json"])
            search_text = _build_search_text(vrow["title"], vrow["content"], vrow["scope_topic"], " ".join(use_cases))
            conn.execute(
                """
                UPDATE pa_memories
                SET title = ?, content = ?, norm_key = ?, scope_type = ?, scope_task_id = ?, scope_topic = ?,
                    why_remembered = ?, current_revision = ?, user_edited = TRUE, auto_override_paused = TRUE,
                    updated_by = 'user', search_text = ?, updated_at = ?
                WHERE memory_id = ?
                """,
                (
                    vrow["title"],
                    vrow["content"],
                    norm_key,
                    vrow["scope_type"],
                    vrow["scope_task_id"],
                    vrow["scope_topic"],
                    vrow["why_remembered"],
                    next_rev,
                    search_text,
                    now,
                    memory_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO pa_memory_versions (
                    version_id, memory_id, revision, title, content,
                    scope_type, scope_task_id, scope_topic, why_remembered,
                    change_reason, actor, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', ?)
                """,
                (
                    _uid("pamver"),
                    memory_id,
                    next_rev,
                    vrow["title"],
                    vrow["content"],
                    vrow["scope_type"],
                    vrow["scope_task_id"],
                    vrow["scope_topic"],
                    vrow["why_remembered"],
                    req.reason.strip() or f"恢复到第 {req.target_revision} 版",
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, 'restore_version', 'user', ?, ?)",
                (_uid("pamev"), memory_id, req.reason.strip() or f"从第 {req.target_revision} 版恢复", now),
            )
        else:
            # 从回收站恢复前先重验来源
            src_rows = conn.execute("SELECT * FROM pa_memory_sources WHERE memory_id = ?", (memory_id,)).fetchall()
            _, verify_state, verify_reason, _ = _verify_memory_sources(conn, src_rows)
            next_status = "active"
            if verify_state == "unavailable" and row["category"] == "source_note":
                next_status = "needs_review"
            conn.execute(
                """
                UPDATE pa_memories
                SET status = ?, deleted_at = NULL, verify_state = ?, verify_reason = ?, last_verified_at = ?,
                    updated_by = 'user', updated_at = ?
                WHERE memory_id = ?
                """,
                (next_status, verify_state, verify_reason, now, now, memory_id),
            )
            conn.execute(
                "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, 'restore_trash', 'user', ?, ?)",
                (_uid("pamev"), memory_id, req.reason.strip() or "从回收站恢复", now),
            )
    return get_memory(conn, memory_id)


def purge_memory(conn, memory_id: str, req: PurgeMemoryRequest) -> dict[str, Any]:
    if not req.confirm:
        raise PaError(400, "confirm_required", "彻底删除将永久清理正文与版本历史，请先确认")
    now = store.now_iso_us()
    with conn:
        row = _require_memory(conn, memory_id)
        src_keys = [
            str(r["source_event_key"])
            for r in conn.execute(
                "SELECT DISTINCT source_event_key FROM pa_memory_sources WHERE memory_id = ? AND source_event_key IS NOT NULL",
                (memory_id,),
            ).fetchall()
            if r["source_event_key"]
        ]
        norm_key = str(row["norm_key"] or "")
        # CASCADE 自动清除 pa_memory_versions、pa_memory_sources、pa_memory_relations 及 pa_memories.tsv
        conn.execute("DELETE FROM pa_memories WHERE memory_id = ?", (memory_id,))
        conn.execute(
            """
            INSERT INTO pa_memory_events (
                event_id, memory_id, event_type, actor, reason,
                source_event_key, suppressed_norm_key, suppressed, created_at
            ) VALUES (?, ?, 'purge', 'user', '用户彻底删除（无正文记录）', ?, ?, TRUE, ?)
            """,
            (_uid("pamev"), memory_id, src_keys[0] if src_keys else None, norm_key, now),
        )
        for sk in src_keys[1:]:
            conn.execute(
                """
                INSERT INTO pa_memory_events (
                    event_id, memory_id, event_type, actor, reason,
                    source_event_key, suppressed_norm_key, suppressed, created_at
                ) VALUES (?, ?, 'purge_suppress_key', 'user', '补充来源防复活标记', ?, ?, TRUE, ?)
                """,
                (_uid("pamev"), memory_id, sk, norm_key, now),
            )
    return {"memory_id": memory_id, "purged": True}


def create_from_explicit_instruction(
    conn,
    *,
    conversation_id: str,
    message_id: str,
    text: str,
    task_id: str | None = None,
    source_event_key: str | None = None,
) -> dict[str, Any]:
    cmd = parse_explicit_memory_command(text)
    body = cmd["body"] if (cmd and cmd["action"] == "remember") else (text or "").strip()
    if not body:
        raise PaError(400, "empty_memory", "记忆内容不能为空")

    category = "task_decision" if task_id else "preference"
    scope_type = "task" if task_id else "global"
    title = body[:24] + ("…" if len(body) > 24 else "")
    norm_key = normalize_memory_key(category, scope_type, task_id, "", body)
    ev_key = source_event_key or f"explicit:{conversation_id}:{message_id}"

    # 检查来源事件是否已被彻底删除/忘掉抑制（防重放复活）
    if _is_suppressed(conn, source_event_key=ev_key, norm_key=norm_key, by_new_explicit=True):
        return {"suppressed": True, "memory": None, "reason": "该来源记录已彻底删除，不会自动重建"}

    # 检查是否已有完全一致的有效记忆
    existing = conn.execute(
        "SELECT * FROM pa_memories WHERE norm_key = ? AND status IN ('active', 'candidate') LIMIT 1",
        (norm_key,),
    ).fetchone()
    if existing is not None:
        return {"suppressed": False, "memory": get_memory(conn, existing["memory_id"]), "deduped": True}

    created = create_memory(
        conn,
        CreateMemoryRequest(
            category=category,
            title=title,
            content=body,
            why_remembered="用户在对话中明确要求记住",
            scope_type=scope_type,
            scope_task_id=task_id,
            scope_topic="",
            use_cases=["跨对话显式记忆"] if not task_id else ["任务内显式记录"],
            user_confirmed=True,
            sources=[
                MemorySourceInput(
                    source_kind="conversation_message",
                    conversation_id=conversation_id,
                    message_id=message_id,
                    task_id=task_id,
                    excerpt=body[:240],
                    source_event_key=ev_key,
                )
            ],
        ),
        created_by="user",
    )
    return {"suppressed": False, "memory": created, "deduped": False}


def forget_by_instruction(
    conn,
    *,
    conversation_id: str,
    message_id: str,
    target_text: str,
) -> dict[str, Any]:
    cmd = parse_explicit_memory_command(target_text)
    target = cmd["target"] if (cmd and cmd["action"] == "forget") else (target_text or "").strip()
    target = _FORGET_SUFFIX_RE.sub("", target).strip("：:，,。！？ ")
    q_en, q_zh = _extract_match_terms(target)

    rows = conn.execute(
        "SELECT * FROM pa_memories WHERE status IN ('active', 'candidate', 'needs_review') ORDER BY updated_at DESC"
    ).fetchall()
    scored: list[tuple[int, Any]] = []
    norm_target = normalize_memory_text(target)
    for r in rows:
        hay = f"{r['title']} {r['content']} {r['scope_topic']}".lower()
        score = 0
        if norm_target and norm_target in normalize_memory_text(hay):
            score += 20
        m_en, m_zh = _extract_match_terms(hay)
        score += len(q_en & m_en) * 4 + len(q_zh & m_zh) * 3
        if score > 0:
            scored.append((score, r))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["updated_at"]))
    if not scored:
        return {"status": "not_found", "target": target, "deleted": [], "candidates": []}

    top_score = scored[0][0]
    close_hits = [r for sc, r in scored if sc == top_score or sc >= max(6, top_score - 2)]
    if len(close_hits) > 1 and scored[0][0] < 20:
        return {
            "status": "ambiguous",
            "target": target,
            "deleted": [],
            "candidates": [_project_summary(conn, r) for r in close_hits[:5]],
        }

    chosen = close_hits[0]
    now = store.now_iso_us()
    with conn:
        src_keys = [
            str(r["source_event_key"])
            for r in conn.execute(
                "SELECT DISTINCT source_event_key FROM pa_memory_sources WHERE memory_id = ? AND source_event_key IS NOT NULL",
                (chosen["memory_id"],),
            ).fetchall()
            if r["source_event_key"]
        ]
        conn.execute(
            "UPDATE pa_memories SET status = 'deleted', deleted_at = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
            (now, now, chosen["memory_id"]),
        )
        conn.execute(
            """
            INSERT INTO pa_memory_events (
                event_id, memory_id, event_type, actor, reason,
                source_event_key, suppressed_norm_key, suppressed, created_at
            ) VALUES (?, ?, 'forget', 'user', ?, ?, ?, TRUE, ?)
            """,
            (
                _uid("pamev"),
                chosen["memory_id"],
                f"用户指令忘掉：{target[:80]}",
                src_keys[0] if src_keys else f"explicit:{conversation_id}:{message_id}",
                chosen["norm_key"],
                now,
            ),
        )
    return {
        "status": "forgotten",
        "target": target,
        "deleted": [_project_summary(conn, chosen)],
        "candidates": [],
    }


def recall_memories(
    conn,
    *,
    query: str,
    task_id: str | None = None,
    max_items: int = 5,
    max_chars: int = 1200,
) -> dict[str, Any]:
    """按主题/任务范围/时效与来源复核召回最多 N 条个人记忆（M1..M5），无关记忆绝不进模型。"""
    rows = conn.execute(
        "SELECT * FROM pa_memories WHERE status = 'active' ORDER BY user_confirmed DESC, updated_at DESC"
    ).fetchall()
    q_en, q_zh = _extract_match_terms(query)
    q_low = (query or "").lower()
    asks_decision = any(k in q_low for k in ("做过什么决定", "决定", "拍板", "选定", "定下"))
    asks_report_or_style = any(k in q_low for k in ("汇报", "整理", "怎么", "格式", "输出", "建议", "研究"))

    candidates: list[tuple[int, Any, list[dict[str, Any]], str, bool]] = []
    for row in rows:
        st = str(row["scope_type"] or "topic")
        # 1) 作用域强过滤
        if st == "task":
            if not task_id or row["scope_task_id"] != task_id:
                continue
        elif st == "topic":
            topic_en, topic_zh = _extract_match_terms(
                f"{row['scope_topic']} {row['title']} {' '.join(_json_list(row['use_cases_json']))}"
            )
            overlap_topic = len(q_en & topic_en) + len(q_zh & topic_zh)
            # 若记忆关联特定项目/任务，且查询中未命中主题词则跳过（除非 task_id 恰好匹配）
            task_match = bool(task_id and row["scope_task_id"] == task_id)
            if overlap_topic == 0 and not task_match:
                continue

        # 2) 相关性打分
        score = 0
        mem_en, mem_zh = _extract_match_terms(f"{row['title']} {row['content']} {row['scope_topic']}")
        overlap_all = len(q_en & mem_en) * 3 + len(q_zh & mem_zh) * 2
        score += overlap_all
        if st == "global":
            if row["category"] == "preference" and (asks_report_or_style or overlap_all > 0):
                score += 6
            elif asks_decision and row["category"] == "task_decision":
                score += 6
            else:
                # 若与当前查询完全无语义交集且非汇报/偏好表达，仅在全局通用规则（如小数位数等无冲突时）慎重考虑；
                # 仅当查询包含泛用总结词或交集 > 0 时纳入
                if overlap_all == 0 and not asks_report_or_style:
                    continue
        elif overlap_all == 0 and not (task_id and row["scope_task_id"] == task_id):
            continue

        if asks_decision and row["category"] == "task_decision":
            score += 8
        if row["scope_task_id"] and task_id and row["scope_task_id"] == task_id:
            score += 6

        if score <= 0:
            continue

        # 3) 实时核验来源（锁定不绕过失效校验）
        checked_row, proj_sources, has_local_only = _sync_live_verification(conn, row)
        if checked_row["status"] != "active":
            # doc-only source_note 已被降级为 needs_review，不再参与事实/记忆召回
            continue

        candidates.append((score, checked_row, proj_sources, str(checked_row["verify_state"]), has_local_only))

    candidates.sort(key=lambda item: (-item[0], -int(bool(item[1]["user_confirmed"])), item[1]["updated_at"]))

    selected: list[dict[str, Any]] = []
    used_chars = 0
    any_local_only = False
    for _, row, proj_sources, vstate, local_only in candidates:
        if len(selected) >= max_items:
            break
        block_len = len(row["title"]) + len(row["content"])
        if selected and used_chars + block_len > max_chars:
            continue
        used_chars += block_len
        if local_only:
            any_local_only = True

        m_idx = len(selected) + 1
        warning: str | None = None
        if vstate != "current":
            warning = "原依据已变化或撤出，但该记录为用户独立确认决定"
        selected.append(
            {
                "id": f"M{m_idx}",
                "memory_id": row["memory_id"],
                "category": row["category"],
                "category_label": _CATEGORY_LABELS.get(row["category"], row["category"]),
                "title": row["title"],
                "content": row["content"],
                "why_remembered": row["why_remembered"],
                "scope_type": row["scope_type"],
                "scope_label": _scope_label(row, conn),
                "source_summary": row["source_summary"],
                "user_confirmed": bool(row["user_confirmed"]),
                "locked": bool(row["locked"]),
                "verify_state": vstate,
                "source_warning": warning,
                "local_only": local_only,
                "sources": proj_sources,
            }
        )

    return {
        "items": selected,
        "has_local_only": any_local_only,
        "total_chars": used_chars,
    }


def preview_conversation_delete(conn, conversation_id: str) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT DISTINCT m.*
        FROM pa_memories m
        JOIN pa_memory_sources ms ON ms.memory_id = m.memory_id
        WHERE ms.conversation_id = ? AND m.status != 'deleted'
        ORDER BY m.updated_at DESC
        """,
        (conversation_id,),
    ).fetchall()
    derived_auto: list[dict[str, Any]] = []
    standalone_user: list[dict[str, Any]] = []

    for r in rows:
        other_src = conn.execute(
            "SELECT 1 FROM pa_memory_sources WHERE memory_id = ? AND (conversation_id IS NULL OR conversation_id != ?) LIMIT 1",
            (r["memory_id"], conversation_id),
        ).fetchone()
        summary = _project_summary(conn, r)
        is_user_standalone = bool(r["user_confirmed"]) or r["created_by"] == "user" or other_src is not None
        if is_user_standalone:
            standalone_user.append(summary)
        else:
            derived_auto.append(summary)

    return {
        "conversation_id": conversation_id,
        "derived_auto_count": len(derived_auto),
        "standalone_user_count": len(standalone_user),
        "derived_auto": derived_auto,
        "standalone_user": standalone_user,
    }


def handle_conversation_deleted(
    conn,
    conversation_id: str,
    *,
    delete_standalone: bool = False,
) -> dict[str, int]:
    """删除对话时联动处理关联记忆：停用仅依赖该对话的自动派生项，按选项保留或移除独立用户项。"""
    preview = preview_conversation_delete(conn, conversation_id)
    now = store.now_iso_us()
    archived_count = 0
    removed_standalone = 0

    with conn:
        for item in preview["derived_auto"]:
            mid = item["memory_id"]
            conn.execute(
                "UPDATE pa_memories SET status = 'archived', search_text = '', verify_state = 'unlinked', verify_reason = 'conversation_deleted', updated_at = ? WHERE memory_id = ?",
                (now, mid),
            )
            conn.execute(
                "UPDATE pa_memory_sources SET state = 'unavailable', conversation_id = NULL, message_id = NULL WHERE memory_id = ? AND conversation_id = ?",
                (mid, conversation_id),
            )
            conn.execute(
                "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, 'conv_deleted_archive', 'system', '来源对话已删除，自动派生记忆停用', ?)",
                (_uid("pamev"), mid, now),
            )
            archived_count += 1

        for item in preview["standalone_user"]:
            mid = item["memory_id"]
            conn.execute(
                "UPDATE pa_memory_sources SET state = 'unavailable', conversation_id = NULL, message_id = NULL WHERE memory_id = ? AND conversation_id = ?",
                (mid, conversation_id),
            )
            if delete_standalone:
                conn.execute(
                    "UPDATE pa_memories SET status = 'deleted', deleted_at = ?, verify_state = 'unlinked', verify_reason = 'conversation_deleted', updated_at = ? WHERE memory_id = ?",
                    (now, now, mid),
                )
                conn.execute(
                    "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at) VALUES (?, ?, 'conv_deleted_remove', 'user', '随对话删除移入回收站', ?)",
                    (_uid("pamev"), mid, now),
                )
                removed_standalone += 1
            else:
                conn.execute(
                    "UPDATE pa_memories SET verify_state = CASE WHEN source_summary = '对话消息' THEN 'unlinked' ELSE verify_state END, verify_reason = 'conversation_deleted', updated_at = ? WHERE memory_id = ?",
                    (now, mid),
                )

    return {"archived_auto": archived_count, "removed_standalone": removed_standalone}
