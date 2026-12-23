"""Personal Agent（Beta 5.2）用户可管理个人记忆存储、版本演化、作用域召回与遗忘保护。"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Callable

from .. import privacy_gate, store
from . import evidence, rule_matcher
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

SUPPRESSION_DIGEST_PREFIX = "sha256:v1:"


def compute_suppression_digest(norm_key: str) -> str:
    """将规范化记忆键转为不可逆摘要，避免彻删/遗忘/撤销后在事件表中残留原文。"""
    raw = (norm_key or "").strip()
    if not raw:
        return ""
    if raw.startswith(SUPPRESSION_DIGEST_PREFIX) and len(raw) == len(SUPPRESSION_DIGEST_PREFIX) + 64:
        return raw
    return f"{SUPPRESSION_DIGEST_PREFIX}{hashlib.sha256(raw.encode('utf-8')).hexdigest()}"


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
    """实时核验每条记忆的现行关联来源；历史被替代来源（superseded）保留追溯而不污染新版核验态。"""
    doc_refs: list[dict[str, Any]] = []
    doc_idx: dict[tuple[Any, ...], dict[str, Any]] = {}
    has_active_doc = False
    has_local_only = False

    for r in src_rows:
        if bool(r["local_only"]):
            has_local_only = True
        if r["source_kind"] == "document_ref":
            ref = _json_dict(r["ref_json"])
            if ref:
                cleaned = clean_ref_dict(ref)
                if _source_local_only(conn, cleaned.get("source_id"), cleaned.get("asset_id")):
                    has_local_only = True
                if str(r["state"] or "current") != "superseded":
                    has_active_doc = True
                    doc_refs.append(cleaned)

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
    any_doc_unavailable = False
    any_doc_changed = False
    first_unavail_reason: str | None = None
    first_changed_reason: str | None = None
    dead_conv_link = False
    unavailable_asset_ids: set[str] = set()

    for r in src_rows:
        kind = str(r["source_kind"])
        ref = _json_dict(r["ref_json"])
        state = str(r["state"] or "current")
        reason: str | None = r["reason"] if "reason" in r.keys() else None
        doc_name = r["doc_name"]
        path: str | None = None
        ext: str | None = None
        page: int | None = None
        sheet: str | None = None
        current_preview: dict[str, Any] | None = None
        is_historical = False

        if kind == "document_ref" and state == "superseded":
            is_historical = True
            reason = "superseded_by_newer_version"
        elif kind == "document_ref" and ref:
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
                if state in ("current", "pending"):
                    path = v.get("path")
                    ext = v.get("ext")
                    page = v.get("page")
                    sheet = v.get("sheet")
                elif state == "changed":
                    ext = v.get("ext")
                    current_preview = v.get("current_preview")
            else:
                state = "unavailable"
                reason = "verify_missing"

            if state == "unavailable":
                any_doc_unavailable = True
                if vr.get("asset_id"):
                    unavailable_asset_ids.add(str(vr["asset_id"]))
                if not first_unavail_reason:
                    first_unavail_reason = reason or "source_changed"
            elif state == "changed":
                any_doc_changed = True
                if not first_changed_reason:
                    first_changed_reason = reason or "version_changed"
        elif kind == "conversation_message" and r["conversation_id"]:
            crow = conn.execute(
                "SELECT 1 FROM pa_conversations WHERE conversation_id = ?",
                (r["conversation_id"],),
            ).fetchone()
            if crow is None:
                state = "unavailable"
                reason = "conversation_deleted"
                dead_conv_link = True

        can_expose_ref = kind != "document_ref" or (not is_historical and state in ("current", "pending"))
        asset_hidden = bool(kind == "document_ref" and r["asset_id"] and str(r["asset_id"]) in unavailable_asset_ids)
        can_expose_excerpt = kind != "document_ref" or (
            not asset_hidden and (is_historical or state in ("current", "pending"))
        )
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
                "ref": ref if can_expose_ref else None,
                "doc_name": doc_name,
                "excerpt": r["excerpt"] if can_expose_excerpt else "",
                "path": path,
                "ext": ext,
                "page": page,
                "sheet": sheet,
                "current_preview": current_preview,
                "is_historical": is_historical,
                "local_only": bool(r["local_only"]) or _source_local_only(conn, r["source_id"], r["asset_id"]),
                "state": state,
                "reason": reason,
                "created_at": r["created_at"],
            }
        )

    if has_active_doc and any_doc_unavailable:
        return projected, "unavailable", first_unavail_reason, has_local_only
    if has_active_doc and any_doc_changed:
        return projected, "changed", first_changed_reason, has_local_only
    if dead_conv_link and not has_active_doc:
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


def _row_has(row, key: str) -> bool:
    try:
        return key in row.keys()
    except Exception:  # noqa: BLE001
        return False


def _project_summary(conn, row) -> dict[str, Any]:
    return {
        "memory_id": row["memory_id"],
        "category": row["category"],
        "memory_layer": str(row["memory_layer"] or "project_memory") if _row_has(row, "memory_layer") else "project_memory",
        "superseded_by": row["superseded_by"] if _row_has(row, "superseded_by") else None,
        "last_recalled_at": (
            str(row["last_recalled_at"]) if _row_has(row, "last_recalled_at") and row["last_recalled_at"] else None
        ),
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
        digest = compute_suppression_digest(norm_key)
        hit = conn.execute(
            "SELECT 1 FROM pa_memory_events WHERE suppressed_norm_key IN (?, ?) AND suppressed = TRUE LIMIT 1",
            (digest, norm_key),
        ).fetchone()
        if hit is not None:
            return True
    return False


def _has_source_heading_col(conn) -> bool:
    row = conn.execute(
        "SELECT 1 FROM information_schema.columns"
        " WHERE table_schema = current_schema() AND table_name = 'pa_memory_sources' AND column_name = 'heading_context' LIMIT 1"
    ).fetchone()
    return row is not None


def _trim_superseded_decisions(conn, new_memory_id: str, now: str) -> dict[str, Any]:
    """新确认的项目决定与同范围旧未锁定决定冲突时，旧决定标记 superseded_by 并写审计；锁定项只提示冲突。"""
    new_row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (new_memory_id,)).fetchone()
    if new_row is None:
        return {"superseded": [], "conflicts": []}
    new_en, new_zh = _extract_match_terms(f"{new_row['title']} {new_row['content']}")
    new_topic = str(new_row["scope_topic"] or "").strip()
    new_task = str(new_row["scope_task_id"] or "").strip()
    rows = conn.execute(
        "SELECT * FROM pa_memories WHERE memory_id != ? AND status = 'active' AND category = 'task_decision'"
        " AND COALESCE(superseded_by, '') = '' AND scope_type = ? ORDER BY updated_at DESC",
        (new_memory_id, new_row["scope_type"]),
    ).fetchall()
    superseded: list[str] = []
    conflicts: list[str] = []
    for old in rows:
        old_topic = str(old["scope_topic"] or "").strip()
        old_task = str(old["scope_task_id"] or "").strip()
        same_scope = (
            (bool(new_task) and new_task == old_task)
            or (bool(new_topic) and new_topic == old_topic)
        )
        if not same_scope:
            continue
        old_en, old_zh = _extract_match_terms(f"{old['title']} {old['content']}")
        overlap = len(new_en & old_en) + len(new_zh & old_zh)
        if overlap < 2:
            continue
        if bool(old["locked"]):
            conflicts.append(str(old["memory_id"]))
            conn.execute(
                "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at)"
                " VALUES (?, ?, 'conflict_pending', 'system', ?, ?)",
                (_uid("pamev"), new_memory_id, f"与已锁定决定 {old['memory_id']} 冲突，需用户确认", now),
            )
            continue
        conn.execute(
            "UPDATE pa_memories SET superseded_by = ?, updated_at = ? WHERE memory_id = ?",
            (new_memory_id, now, old["memory_id"]),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at)"
            " VALUES (?, ?, 'superseded', 'system', ?, ?)",
            (_uid("pamev"), old["memory_id"], f"被新决定 {new_memory_id} 替代", now),
        )
        superseded.append(str(old["memory_id"]))
    return {"superseded": superseded, "conflicts": conflicts}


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
                memory_id, category, memory_layer, title, content, norm_key, why_remembered,
                scope_type, scope_task_id, scope_topic, use_cases_json,
                status, locked, user_edited, auto_override_paused, user_confirmed,
                current_revision, created_by, updated_by, source_summary,
                last_verified_at, verify_state, verify_reason, search_text,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, 'active', ?, FALSE, FALSE, ?, 1, ?, ?, ?, ?, 'current', NULL, ?, ?, ?)
            """,
            (
                mem_id,
                req.category,
                req.memory_layer,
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
        has_heading_col = _has_source_heading_col(conn)
        for s in sources:
            ref = clean_ref_dict(s.ref) if s.ref else None
            src_id = ref.get("source_id") if ref else None
            asset_id = ref.get("asset_id") if ref else None
            is_local_only = _source_local_only(conn, src_id, asset_id)
            heading_ctx = ""
            if has_heading_col and ref and asset_id and ref.get("version_id") and ref.get("chunk_id"):
                ver_chunks = conn.execute(
                    "SELECT chunk_id, ordinal, page, sheet, char_start, char_end, text FROM chunks WHERE version_id = ? AND asset_id = ? ORDER BY ordinal ASC",
                    (ref.get("version_id"), asset_id),
                ).fetchall()
                heading_ctx = rule_matcher.resolve_heading_context_for_ref(
                    [dict(ch) for ch in ver_chunks],
                    chunk_id=str(ref.get("chunk_id") or ""),
                    span_start=int(ref.get("start") or 0),
                    rule_text=req.content,
                )
            cols = [
                "memory_source_id", "memory_id", "revision", "source_kind",
                "conversation_id", "message_id", "task_id", "task_revision", "decision_id",
                "ref_json", "quote_hash", "source_id", "location_id", "asset_id", "version_id",
                "doc_name", "excerpt",
            ]
            vals: list[Any] = [
                _uid("pamsrc"), mem_id, s.source_kind,
                s.conversation_id, s.message_id, s.task_id, s.task_revision, s.decision_id,
                json.dumps(ref, ensure_ascii=False) if ref else None,
                ref.get("quote_hash") if ref else None,
                src_id, ref.get("location_id") if ref else None,
                asset_id, ref.get("version_id") if ref else None,
                s.doc_name, (s.excerpt or "")[:1200],
            ]
            if has_heading_col:
                cols.append("heading_context")
                vals.append(heading_ctx)
            cols.extend(["local_only", "state", "source_event_key", "created_at"])
            vals.extend([is_local_only, s.source_event_key, now])
            phs = ["?::jsonb" if c == "ref_json" else ("1" if c == "revision" else ("'current'" if c == "state" else "?")) for c in cols]
            conn.execute(
                f"INSERT INTO pa_memory_sources ({', '.join(cols)}) VALUES ({', '.join(phs)})",
                tuple(vals),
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
                "创建记忆",
                req.idempotency_key,
                sources[0].source_event_key if sources else None,
                now,
            ),
        )
        if req.category == "task_decision" and req.user_confirmed:
            _trim_superseded_decisions(conn, mem_id, now)
    return get_memory(conn, mem_id)


_PRESERVED_RULE_REASONS = {
    "no_matching_rule",
    "ambiguous_rule_candidates",
    "direction_changed",
    "cohort_mismatch",
    "unit_missing_or_incompatible",
    "incomplete_scan",
    "unparseable_tracked_rule",
    "action_reversed",
    "metric_scope_changed",
    "object_changed",
    "file_modified_unindexed",
    "indexing_incomplete",
}


def _sync_live_verification(conn, row) -> tuple[Any, list[dict[str, Any]], bool]:
    src_rows = conn.execute(
        "SELECT * FROM pa_memory_sources WHERE memory_id = ? ORDER BY revision DESC, created_at DESC",
        (row["memory_id"],),
    ).fetchall()
    projected_sources, verify_state, verify_reason, has_local_only = _verify_memory_sources(conn, src_rows)

    now = store.now_iso_us()
    next_status = str(row["status"])
    eff_reason = verify_reason
    # 锁定绝不能绕过原文失效校验：仅靠原文支撑的 source_note 失效后自动降级为 needs_review（不升格为用户决定）
    if verify_state in ("unavailable", "changed") and row["category"] == "source_note":
        if next_status in ("active", "candidate"):
            next_status = "needs_review"
    if verify_state == "changed" and row["verify_reason"] in _PRESERVED_RULE_REASONS:
        eff_reason = row["verify_reason"]

    if (
        next_status != row["status"]
        or verify_state != row["verify_state"]
        or eff_reason != row["verify_reason"]
    ):
        with conn:
            conn.execute(
                """
                UPDATE pa_memories
                SET status = ?, verify_state = ?, verify_reason = ?, last_verified_at = ?
                WHERE memory_id = ?
                """,
                (next_status, verify_state, eff_reason, now, row["memory_id"]),
            )
            if verify_state != row["verify_state"]:
                conn.execute(
                    """
                    INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, created_at)
                    VALUES (?, ?, 'verify_changed', 'system', ?, ?)
                    """,
                    (_uid("pamev"), row["memory_id"], f"{verify_state}:{eff_reason or ''}", now),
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
    layer: str | None = None,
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

    if layer:
        clauses.append("m.memory_layer = ?")
        params.append(layer)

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
        memory_layer = (
            req.memory_layer if req.memory_layer is not None
            else (str(row["memory_layer"]) if _row_has(row, "memory_layer") and row["memory_layer"] else "project_memory")
        )

        conn.execute(
            """
            UPDATE pa_memories
            SET title = ?, content = ?, norm_key = ?, why_remembered = ?, memory_layer = ?,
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
                memory_layer,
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
            (_uid("pamev"), memory_id, req.actor, "用户编辑记忆" if req.actor == "user" else "自动更新记忆", req.idempotency_key, now),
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
        if req.confirm and str(row["category"]) == "task_decision":
            _trim_superseded_decisions(conn, memory_id, now)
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


def _escape_like_literal(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _scrub_assistant_message_memory(
    msg_row,
    memory_id: str,
) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str]:
    orig_mems = _json_list(msg_row["memories_json"]) if "memories_json" in msg_row.keys() else []
    orig_created = _json_list(msg_row["created_memories_json"]) if "created_memories_json" in msg_row.keys() else []
    orig_maint = _json_list(msg_row["maintenance_json"]) if "maintenance_json" in msg_row.keys() else []
    orig_blocks = _json_list(msg_row["blocks_json"])

    mems = [m for m in orig_mems if str((m or {}).get("memory_id") or "") != memory_id]
    created_mems = [m for m in orig_created if str((m or {}).get("memory_id") or "") != memory_id]
    maint_acts = [a for a in orig_maint if str((a or {}).get("memory_id") or "") != memory_id]
    purged_used = any(
        isinstance(m, dict)
        and str(m.get("memory_id") or "") == memory_id
        and bool(m.get("used"))
        for m in orig_mems
    )

    new_blocks: list[dict[str, Any]] = []
    blocks_changed = False
    model_blocks_removed = False
    for blk in orig_blocks:
        if not isinstance(blk, dict):
            continue
        subtype = blk.get("block_subtype")
        label = str(blk.get("label") or "")
        if purged_used and blk.get("kind") in {"suggestion", "inference"}:
            blocks_changed = True
            model_blocks_removed = True
            continue
        if (
            blk.get("kind") == "notice"
            and (
                label.startswith("历史决定存在冲突")
                or (label.startswith("历史决定") and "未注明批次" in str(blk.get("content") or ""))
            )
        ):
            blocks_changed = True
            model_blocks_removed = True
            continue
        if subtype == "recalled_memories" or label.startswith("个人记忆"):
            blocks_changed = True
            if mems:
                mem_lines = [
                    f"[{m['id']}] {m['title']}：{m['content']}（{m.get('scope_label', '')}"
                    + (f"；{m['source_warning']}" if m.get("source_warning") else f"；来源：{m.get('source_summary', '')}")
                    + "）"
                    for m in mems
                ]
                blk_copy = dict(blk)
                blk_copy["block_subtype"] = "recalled_memories"
                blk_copy["memory_ids"] = [m["memory_id"] for m in mems]
                blk_copy["content"] = "\n".join(mem_lines)
                new_blocks.append(blk_copy)
        elif subtype == "memory_created" or label == "已记住到我的记忆":
            blk_mid = blk.get("memory_id")
            if blk_mid and blk_mid != memory_id and any(m.get("memory_id") == blk_mid for m in created_mems):
                new_blocks.append(blk)
            elif created_mems:
                blocks_changed = True
                first = created_mems[0]
                blk_copy = dict(blk)
                blk_copy["block_subtype"] = "memory_created"
                blk_copy["memory_id"] = first["memory_id"]
                blk_copy["content"] = (
                    f"已记住：{first['content']}（适用范围：{first.get('scope_label', '')}；"
                    "可在“我的记忆”中编辑、锁定或撤销）"
                )
                new_blocks.append(blk_copy)
            else:
                blocks_changed = True
                blk_copy = dict(blk)
                blk_copy["block_subtype"] = "memory_created"
                blk_copy.pop("memory_id", None)
                blk_copy["content"] = "该条个人记忆已彻底删除。"
                new_blocks.append(blk_copy)
        else:
            new_blocks.append(blk)

    if model_blocks_removed:
        blocks_changed = True
        new_blocks.append({
            "kind": "notice",
            "label": "相关记忆已删除",
            "content": "相关记忆已彻底删除，原模型建议已移除，请以原文依据为准。",
            "citations": [],
        })

    changed = (
        len(mems) != len(orig_mems)
        or len(created_mems) != len(orig_created)
        or len(maint_acts) != len(orig_maint)
        or blocks_changed
    )
    new_content = "\n".join(str(b.get("content") or "") for b in new_blocks if b.get("content"))
    if not new_content and changed:
        new_content = "该条个人记忆已彻底删除。"
    elif not changed:
        new_content = str(msg_row["content"] or "")
    return changed, mems, created_mems, maint_acts, new_blocks, new_content


def cleanup_purged_memory_derivatives(
    conn,
    *,
    memory_id: str,
    norm_key: str = "",
    category: str = "",
    extra_source_event_keys: list[str] | None = None,
    insert_purge_event: bool = False,
    now: str | None = None,
    fail_hook: Callable[[], None] | None = None,
) -> dict[str, int]:
    """在单事务内按统一锁序彻底清除记忆的维护动作、队列正文、消息缓存与明文抑制键。"""
    ts = now or store.now_iso_us()

    # 1) 收集关联事件、资产、来源事件键与消息 ID（锁表前定位只读键集）
    mem_row_pre = conn.execute(
        "SELECT norm_key, category FROM pa_memories WHERE memory_id = ?",
        (memory_id,),
    ).fetchone()
    eff_norm_key = str((mem_row_pre["norm_key"] if mem_row_pre else None) or norm_key or "")
    eff_category = str((mem_row_pre["category"] if mem_row_pre else None) or category or "")

    src_rows_pre = conn.execute(
        "SELECT source_event_key, asset_id, conversation_id, message_id FROM pa_memory_sources WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()
    ev_rows_pre = conn.execute(
        "SELECT source_event_key, suppressed_norm_key FROM pa_memory_events WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()
    act_rows_pre = conn.execute(
        "SELECT action_id, event_id FROM pa_maintenance_actions WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()

    src_keys: list[str] = []
    seen_sk: set[str] = set()
    for candidate_sk in [
        *(r["source_event_key"] for r in src_rows_pre),
        *(r["source_event_key"] for r in ev_rows_pre),
        *(extra_source_event_keys or []),
    ]:
        if candidate_sk and str(candidate_sk) not in seen_sk:
            seen_sk.add(str(candidate_sk))
            src_keys.append(str(candidate_sk))

    if not eff_norm_key:
        for r in ev_rows_pre:
            if r["suppressed_norm_key"]:
                eff_norm_key = str(r["suppressed_norm_key"])
                break
    digest = compute_suppression_digest(eff_norm_key)

    asset_ids = {str(r["asset_id"]) for r in src_rows_pre if r["asset_id"]}
    conv_msg_pairs = {
        (str(r["conversation_id"]), str(r["message_id"]))
        for r in src_rows_pre
        if r["conversation_id"] and r["message_id"]
    }
    direct_ev_ids = {str(r["event_id"]) for r in act_rows_pre if r["event_id"]}

    candidate_ev_ids: set[str] = set(direct_ev_ids)
    for row in conn.execute(
        "SELECT event_id FROM pa_maintenance_events WHERE payload_json->>'memory_id' = ?",
        (memory_id,),
    ).fetchall():
        candidate_ev_ids.add(str(row["event_id"]))
    if src_keys:
        for row in conn.execute(
            "SELECT event_id FROM pa_maintenance_events WHERE event_key = ANY(?)",
            (src_keys,),
        ).fetchall():
            candidate_ev_ids.add(str(row["event_id"]))
    for cid, umid in conv_msg_pairs:
        for row in conn.execute(
            "SELECT event_id FROM pa_maintenance_events WHERE event_type = 'turn_completed'"
            " AND payload_json->>'conversation_id' = ? AND payload_json->>'message_id' = ?",
            (cid, umid),
        ).fetchall():
            candidate_ev_ids.add(str(row["event_id"]))

    ev_id_list = sorted(candidate_ev_ids)

    like_pat = f"%{_escape_like_literal(memory_id)}%"
    mem_match_json = json.dumps([{"memory_id": memory_id}], ensure_ascii=False)
    msg_rows_pre = conn.execute(
        """
        SELECT message_id
        FROM pa_messages
        WHERE role = 'assistant'
          AND (
            memories_json @> ?::jsonb
            OR created_memories_json @> ?::jsonb
            OR maintenance_json @> ?::jsonb
            OR blocks_json::text LIKE ? ESCAPE '\\'
          )
        ORDER BY message_id ASC
        """,
        (mem_match_json, mem_match_json, mem_match_json, like_pat),
    ).fetchall()
    msg_id_list = [str(r["message_id"]) for r in msg_rows_pre]

    # 2) 按固定锁序获取行锁：maintenance_events -> memories -> maintenance_actions -> messages
    locked_events = (
        conn.execute(
            "SELECT * FROM pa_maintenance_events WHERE event_id = ANY(?) ORDER BY event_id ASC FOR UPDATE",
            (ev_id_list,),
        ).fetchall()
        if ev_id_list
        else []
    )
    mem_locked = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (memory_id,)).fetchone()
    if mem_locked is not None:
        eff_norm_key = str(mem_locked["norm_key"] or eff_norm_key)
        eff_category = str(mem_locked["category"] or eff_category)
        digest = compute_suppression_digest(eff_norm_key)

    locked_actions = conn.execute(
        "SELECT * FROM pa_maintenance_actions WHERE memory_id = ? ORDER BY action_id ASC FOR UPDATE",
        (memory_id,),
    ).fetchall()
    locked_messages = (
        conn.execute(
            "SELECT * FROM pa_messages WHERE message_id = ANY(?) AND role = 'assistant' ORDER BY message_id ASC FOR UPDATE",
            (msg_id_list,),
        ).fetchall()
        if msg_id_list
        else []
    )

    # 3) 清理 pa_maintenance_actions 衍生正文并标为 purged
    cleaned_actions = 0
    if locked_actions:
        conn.execute(
            """
            UPDATE pa_maintenance_actions
            SET summary = '已彻底删除的记忆记录',
                before_content = NULL,
                after_content = NULL,
                proposed_json = '{}'::jsonb,
                undone = TRUE,
                resolved = TRUE,
                resolution = 'purged',
                undone_at = COALESCE(undone_at, ?),
                resolved_at = COALESCE(resolved_at, ?)
            WHERE memory_id = ?
            """,
            (ts, ts, memory_id),
        )
        cleaned_actions = len(locked_actions)

    # 4) 清理 pa_maintenance_events 队列负载：已完成事件释放正文；待处理事件只剔除已删项工作
    cleaned_events = 0
    for ev in locked_events:
        payload = _json_dict(ev["payload_json"])
        ev_type = str(ev["event_type"])
        ev_status = str(ev["status"])
        if ev_type == "source_changed":
            target_mid = str(payload.get("memory_id") or "")
            if target_mid == memory_id or str(ev["event_id"]) in direct_ev_ids:
                new_payload = {"memory_id": memory_id, "purged": True}
                next_status = "skipped" if ev_status == "pending" else ev_status
                conn.execute(
                    "UPDATE pa_maintenance_events SET status = ?, payload_json = ?::jsonb, processed_at = COALESCE(processed_at, ?) WHERE event_id = ?",
                    (next_status, json.dumps(new_payload, ensure_ascii=False), ts, ev["event_id"]),
                )
                cleaned_events += 1
        elif ev_type == "turn_completed":
            if ev_status != "pending":
                stripped_payload = {
                    "conversation_id": payload.get("conversation_id"),
                    "message_id": payload.get("message_id"),
                    "task_id": payload.get("task_id"),
                    "released": True,
                }
                if payload != stripped_payload:
                    conn.execute(
                        "UPDATE pa_maintenance_events SET payload_json = ?::jsonb WHERE event_id = ?",
                        (json.dumps(stripped_payload, ensure_ascii=False), ev["event_id"]),
                    )
                    cleaned_events += 1
            else:
                new_payload = dict(payload)
                changed_p = False
                if eff_category in ("preference", "") and new_payload.get("user_text"):
                    new_payload["user_text"] = ""
                    changed_p = True
                if eff_category in ("source_note", "") and asset_ids and isinstance(new_payload.get("citations"), list):
                    kept_cites = [
                        c
                        for c in new_payload["citations"]
                        if str(((c or {}).get("ref") or {}).get("asset_id") or "") not in asset_ids
                    ]
                    if len(kept_cites) != len(new_payload["citations"]):
                        new_payload["citations"] = kept_cites
                        changed_p = True
                if not str(new_payload.get("user_text") or "").strip() and not (new_payload.get("citations") or []):
                    stripped_payload = {
                        "conversation_id": payload.get("conversation_id"),
                        "message_id": payload.get("message_id"),
                        "task_id": payload.get("task_id"),
                        "purged": True,
                    }
                    conn.execute(
                        "UPDATE pa_maintenance_events SET status = 'skipped', payload_json = ?::jsonb, processed_at = COALESCE(processed_at, ?) WHERE event_id = ?",
                        (json.dumps(stripped_payload, ensure_ascii=False), ts, ev["event_id"]),
                    )
                    cleaned_events += 1
                elif changed_p:
                    conn.execute(
                        "UPDATE pa_maintenance_events SET payload_json = ?::jsonb WHERE event_id = ?",
                        (json.dumps(new_payload, ensure_ascii=False), ev["event_id"]),
                    )
                    cleaned_events += 1

    # 5) 清理 pa_messages（仅限 assistant 派生缓存、记忆卡片与摘要；绝不改写 role='user'）
    cleaned_messages = 0
    for mr in locked_messages:
        changed, mems, created_mems, maint_acts, new_blocks, new_content = _scrub_assistant_message_memory(mr, memory_id)
        if changed:
            conn.execute(
                """
                UPDATE pa_messages
                SET content = ?, blocks_json = ?::jsonb, memories_json = ?::jsonb,
                    created_memories_json = ?::jsonb, maintenance_json = ?::jsonb, updated_at = ?
                WHERE message_id = ?
                """,
                (
                    new_content,
                    json.dumps(new_blocks, ensure_ascii=False),
                    json.dumps(mems, ensure_ascii=False),
                    json.dumps(created_mems, ensure_ascii=False),
                    json.dumps(maint_acts, ensure_ascii=False),
                    ts,
                    mr["message_id"],
                ),
            )
            cleaned_messages += 1

    # 6) 消除 pa_memory_events 中既有正文理由/明文抑制键，并写入摘要型防复活标记
    legacy_events = conn.execute(
        "SELECT event_id, suppressed_norm_key FROM pa_memory_events WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()
    for lev in legacy_events:
        raw_snk = str(lev["suppressed_norm_key"] or "")
        hashed_snk = compute_suppression_digest(raw_snk) if raw_snk else None
        conn.execute(
            "UPDATE pa_memory_events SET reason = '已彻底删除（无正文记录）', suppressed_norm_key = ? WHERE event_id = ?",
            (hashed_snk, lev["event_id"]),
        )

    if mem_locked is not None:
        conn.execute("DELETE FROM pa_memories WHERE memory_id = ?", (memory_id,))

    if insert_purge_event:
        conn.execute(
            """
            INSERT INTO pa_memory_events (
                event_id, memory_id, event_type, actor, reason,
                source_event_key, suppressed_norm_key, suppressed, created_at
            ) VALUES (?, ?, 'purge', 'user', '用户彻底删除（无正文记录）', ?, ?, TRUE, ?)
            """,
            (_uid("pamev"), memory_id, src_keys[0] if src_keys else None, digest, ts),
        )
        for sk in src_keys[1:]:
            conn.execute(
                """
                INSERT INTO pa_memory_events (
                    event_id, memory_id, event_type, actor, reason,
                    source_event_key, suppressed_norm_key, suppressed, created_at
                ) VALUES (?, ?, 'purge_suppress_key', 'user', '补充来源防复活标记', ?, ?, TRUE, ?)
                """,
                (_uid("pamev"), memory_id, sk, digest, ts),
            )

    if fail_hook is not None:
        fail_hook()

    return {
        "cleaned_actions": cleaned_actions,
        "cleaned_events": cleaned_events,
        "cleaned_messages": cleaned_messages,
    }


def purge_memory(
    conn,
    memory_id: str,
    req: PurgeMemoryRequest,
    *,
    fail_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    if not req.confirm:
        raise PaError(400, "confirm_required", "彻底删除将永久清理正文与版本历史，请先确认")
    now = store.now_iso_us()
    with conn:
        _require_memory(conn, memory_id)
        counts = cleanup_purged_memory_derivatives(
            conn,
            memory_id=memory_id,
            insert_purge_event=True,
            now=now,
            fail_hook=fail_hook,
        )
    return {"memory_id": memory_id, "purged": True, **counts}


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
                "用户指令忘掉（无正文记录）",
                src_keys[0] if src_keys else f"explicit:{conversation_id}:{message_id}",
                compute_suppression_digest(str(chosen["norm_key"] or "")),
                now,
            ),
        )
    return {
        "status": "forgotten",
        "target": target,
        "deleted": [_project_summary(conn, chosen)],
        "candidates": [],
    }


def memory_allowed_in_source(conn, memory_id: str, source_id: str | None) -> bool:
    """本轮限定知识库时：纯文档衍生的记忆不得跨库召回；独立用户偏好/决定与文档事实分开处理。"""
    if not source_id:
        return True
    rows = conn.execute(
        "SELECT source_kind, source_id, ref_json FROM pa_memory_sources WHERE memory_id = ?",
        (memory_id,),
    ).fetchall()
    if not rows:
        return True
    doc_sources: list[str] = []
    has_independent_source = False
    for r in rows:
        kind = str(r["source_kind"] or "")
        sid = str(r["source_id"] or "")
        if not sid and r["ref_json"]:
            try:
                ref = json.loads(r["ref_json"]) if isinstance(r["ref_json"], str) else r["ref_json"]
            except (TypeError, ValueError):
                ref = None
            if isinstance(ref, dict):
                sid = str(ref.get("source_id") or "")
        if kind == "document_ref" or sid:
            doc_sources.append(sid)
        else:
            has_independent_source = True
    if not doc_sources:
        return True
    if source_id in doc_sources:
        return True
    return has_independent_source


def recall_memories(
    conn,
    *,
    query: str,
    task_id: str | None = None,
    max_items: int = 5,
    max_chars: int = 1200,
    source_id: str | None = None,
) -> dict[str, Any]:
    """按主题/任务范围/时效与来源复核召回最多 N 条个人记忆（M1..M5），无关记忆绝不进模型。"""
    rows = conn.execute(
        "SELECT * FROM pa_memories WHERE status = 'active' AND COALESCE(superseded_by, '') = ''"
        " ORDER BY user_confirmed DESC, updated_at DESC"
    ).fetchall()
    q_en, q_zh = _extract_match_terms(query)
    q_low = (query or "").lower()
    asks_decision = any(k in q_low for k in ("做过什么决定", "决定", "拍板", "选定", "定下"))
    asks_report_or_style = any(k in q_low for k in ("汇报", "整理", "怎么", "格式", "输出", "建议", "研究"))

    candidates: list[tuple[int, Any, list[dict[str, Any]], str, bool]] = []
    for row in rows:
        st = str(row["scope_type"] or "topic")
        if source_id and not memory_allowed_in_source(conn, row["memory_id"], source_id):
            continue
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
                "revision": int(row["current_revision"]),
                "category": row["category"],
                "category_label": _CATEGORY_LABELS.get(row["category"], row["category"]),
                "memory_layer": str(row["memory_layer"] or "project_memory") if _row_has(row, "memory_layer") else "project_memory",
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


_LAYER_LABELS = {
    "user": "用户偏好",
    "project_memory": "项目记忆",
}


def compact_memory_line(item: dict[str, Any]) -> str:
    """渐进披露：仅一行紧凑索引（编号/层级/确认态/范围/标题/短摘要），细节由 recall_memory 按需拉取。"""
    code = str(item.get("id") or "M?")
    layer = str(item.get("memory_layer") or "project_memory")
    layer_label = _LAYER_LABELS.get(layer, layer)
    confirmed = "已确认" if item.get("user_confirmed") else "未确认"
    scope = str(item.get("scope_label") or "")
    title = " ".join(str(item.get("title") or "").split())[:40]
    content = " ".join(str(item.get("content") or "").split())
    summary = content[:36] + ("…" if len(content) > 36 else "")
    return f"[{code}] ({layer_label}·{confirmed}·{scope}) {title} — {summary}"


def compact_memory_index(items: list[dict[str, Any]] | None) -> list[str]:
    return [compact_memory_line(m) for m in (items or []) if isinstance(m, dict)]


def render_memories_markdown(
    conn,
    *,
    task_id: str | None = None,
    layer: str | None = None,
) -> dict[str, Any]:
    """实时渲染人类可读的 Markdown 记忆总览（USER.md / MEMORY.md 风格）。"""
    clauses = ["status != 'deleted'"]
    params: list[Any] = []
    if task_id:
        clauses.append("scope_task_id = ?")
        params.append(task_id)
    if layer:
        clauses.append("memory_layer = ?")
        params.append(layer)
    rows = conn.execute(
        f"SELECT * FROM pa_memories WHERE {' AND '.join(clauses)} ORDER BY memory_layer ASC, updated_at DESC",
        tuple(params),
    ).fetchall()
    lines: list[str] = [
        "# 拾源个人记忆总览",
        "",
        f"> 生成时间：{store.now_iso()} · 共 {len(rows)} 条（不含回收站）",
        "",
    ]
    counts = {"user": 0, "project_memory": 0, "superseded": 0}
    sections = [
        ("user", "USER.md · 用户偏好"),
        ("project_memory", "MEMORY.md · 项目记忆"),
    ]
    by_layer: dict[str, list[Any]] = {"user": [], "project_memory": []}
    superseded_rows: list[Any] = []
    for r in rows:
        layer_key = str(r["memory_layer"] or "project_memory") if _row_has(r, "memory_layer") else "project_memory"
        if _row_has(r, "superseded_by") and r["superseded_by"]:
            superseded_rows.append(r)
            counts["superseded"] += 1
            continue
        by_layer.setdefault(layer_key, []).append(r)
    for layer_key, heading in sections:
        entries = by_layer.get(layer_key) or []
        counts[layer_key] = len(entries)
        lines.append(f"## {heading}")
        lines.append("")
        if not entries:
            lines.append("- （暂无）")
        for r in entries:
            confirmed = "用户已确认" if r["user_confirmed"] else "未确认"
            locked = " · 已锁定" if r["locked"] else ""
            source = f" · 来源：{r['source_summary']}" if r["source_summary"] else ""
            scope = _scope_label(r, conn)
            lines.append(
                f"- `{r['memory_id']}`（{r['status']} · {confirmed}{locked} · 第 {int(r['current_revision'])} 版 · {scope}{source}）"
                f" **{r['title']}** — {' '.join(str(r['content'] or '').split())}"
            )
        lines.append("")
    if superseded_rows:
        lines.append("## 已替代历史")
        lines.append("")
        for r in superseded_rows:
            lines.append(
                f"- `{r['memory_id']}`（已被 `{r['superseded_by']}` 替代 · 第 {int(r['current_revision'])} 版）"
                f" **{r['title']}** — {' '.join(str(r['content'] or '').split())}"
            )
        lines.append("")
    return {
        "markdown": "\n".join(lines).strip() + "\n",
        "generated_at": store.now_iso(),
        "counts": counts,
    }


def refresh_recalled_items(
    conn,
    items: list[dict[str, Any]] | None,
    *,
    source_id: str | None = None,
) -> dict[str, Any]:
    """在模型调用前后重新核验已召回记忆；返回最新投影、变更编号与被剔除编号。

    - 仅保留仍为 active 且来源核验通过的条目；
    - 修订、正文、范围、确认状态、核验状态、local_only 等任一变化都标记为 changed；
    - 不修改数据库内已有消息，只供本轮决定是否继续采用模型输出。
    """
    fresh_items: list[dict[str, Any]] = []
    changed_ids: list[str] = []
    dropped_ids: list[str] = []
    any_local_only = False
    for item in items or []:
        code = str(item.get("id") or "")
        mid = str(item.get("memory_id") or "")
        if source_id and not memory_allowed_in_source(conn, mid, source_id):
            dropped_ids.append(code)
            continue
        row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (mid,)).fetchone()
        if row is None:
            dropped_ids.append(code)
            continue
        checked_row, proj_sources, local_only = _sync_live_verification(conn, row)
        if str(checked_row["status"]) != "active":
            dropped_ids.append(code)
            continue
        vstate = str(checked_row["verify_state"] or "current")
        warning = None
        if vstate != "current":
            warning = "原依据已变化或撤出，但该记录为用户独立确认决定"
        fresh = {
            "id": code,
            "memory_id": mid,
            "revision": int(checked_row["current_revision"]),
            "category": checked_row["category"],
            "category_label": _CATEGORY_LABELS.get(checked_row["category"], checked_row["category"]),
            "memory_layer": str(checked_row["memory_layer"] or "project_memory") if _row_has(checked_row, "memory_layer") else "project_memory",
            "title": checked_row["title"],
            "content": checked_row["content"],
            "why_remembered": checked_row["why_remembered"],
            "scope_type": checked_row["scope_type"],
            "scope_label": _scope_label(checked_row, conn),
            "source_summary": checked_row["source_summary"],
            "user_confirmed": bool(checked_row["user_confirmed"]),
            "locked": bool(checked_row["locked"]),
            "verify_state": vstate,
            "source_warning": warning,
            "local_only": bool(local_only),
            "sources": proj_sources,
        }
        compare_keys = (
            "title", "content", "category", "scope_type", "scope_label", "source_summary",
            "user_confirmed", "locked", "verify_state", "local_only", "revision",
        )
        if item.get("revision") is not None:
            changed = any(item.get(k) != fresh.get(k) for k in compare_keys)
        else:
            changed = any(
                k in item and item.get(k) != fresh.get(k)
                for k in ("title", "content", "category", "scope_type", "scope_label", "user_confirmed", "locked", "verify_state", "local_only")
            )
        if changed:
            changed_ids.append(code)
        if item.get("used"):
            fresh["used"] = True
        if local_only:
            any_local_only = True
        fresh_items.append(fresh)
    return {
        "items": fresh_items,
        "changed_ids": changed_ids,
        "dropped_ids": dropped_ids,
        "has_local_only": any_local_only,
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

    from . import followups as _followups  # noqa: PLC0415 - 避免与 maintenance 的模块级循环依赖

    return {
        "conversation_id": conversation_id,
        "derived_auto_count": len(derived_auto),
        "standalone_user_count": len(standalone_user),
        "derived_auto": derived_auto,
        "standalone_user": standalone_user,
        # 删除对话会级联删除其跟进与发现，预览需列出受影响数量
        "followups": _followups.conversation_followup_counts(conn, conversation_id),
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
