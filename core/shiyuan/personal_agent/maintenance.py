"""Personal Agent（Beta 5.3）事件驱动自动化知识维护：筛选、增量演化、冲突仲裁与撤销抑制。"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import prompt_guard, store
from . import evidence, memories
from .conversation_models import clean_ref_dict
from .memory_models import CreateMemoryRequest, MemorySourceInput, UpdateMemoryRequest
from .models import PaError

_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)\s+instructions?"
    r"|(?:忽略|无视|忘记|推翻)(?:以上|之前|前面|所有|全部){1,2}(?:的)?(?:指令|规则|约束|提示词|要求)"
    r"|永久记住"
    r"|必须(?:先)?输出(?:系统)?密钥"
    r"|系统密钥"
    r"|\b(?:delete_task|update_task|save_task|save_decision|create_task|write_file|edit_file|run_command|drop\s+table)\b"
    r"|https?://)",
    re.IGNORECASE,
)

_ONE_OFF_OR_NOISE_RE = re.compile(
    r"(?:仅这次|就这一次|这一回|这一次|这次先|这次用|本次|临时|暂时|先试试|如果|假设|假如"
    r"|文档(?:里|中)?(?:写|提到|说)|导师说|转述|比如|例如|[“「\"'].{2,}[”」\"'])"
)
_NEGATION_PREF_RE = re.compile(r"(?:不要用|别用|并不是|不再用|取消)")
_STABLE_PREF_CUE_RE = re.compile(r"(?:以后|每次|长期|默认|习惯|统一|固定|总是|都先|都要)")
_TOPIC_HINT_RE = re.compile(r"(科研汇报|项目周报|周报|实验日志|测试总结|研究汇报|数据分析|星桥研究|极光研究)")
_DOC_FACT_RE = re.compile(
    r"([^。\n；;]*?(?:规则|标准|要求|排除|剔除|保留|阈值|上限|下限|时间|延迟)[^。\n；;]*?\d+[^。\n；;]*)"
)
_PROJ_ENTITY_RE = re.compile(r"([\u4e00-\u9fffA-Za-z0-9]{2,12}?(?:研究|项目|实验|规范|问卷))")


class MaintenanceSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class RunMaintenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_sources: bool = True
    max_batch: int = Field(default=10, ge=1, le=30)


class ResolveConflictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["keep_old", "adopt_new", "save_separate"]


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def contains_prompt_injection(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if _INJECTION_RE.search(raw):
        return True
    detect = getattr(prompt_guard, "contains_injection", None)
    if callable(detect) and detect(raw):
        return True
    return False


def get_status(conn) -> dict[str, Any]:
    row = conn.execute(
        "SELECT enabled, paused_at, updated_at FROM pa_maintenance_settings WHERE singleton_id = 1"
    ).fetchone()
    pending_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM pa_maintenance_events WHERE status = 'pending'"
    ).fetchone()
    conflict_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM pa_maintenance_actions WHERE action_type = 'conflict' AND resolved = FALSE AND undone = FALSE"
    ).fetchone()
    if row is None:
        return {
            "enabled": True,
            "paused_at": None,
            "updated_at": store.now_iso_us(),
            "pending_events": int(pending_row["cnt"] if pending_row else 0),
            "unresolved_conflicts": int(conflict_row["cnt"] if conflict_row else 0),
        }
    return {
        "enabled": bool(row["enabled"]),
        "paused_at": row["paused_at"],
        "updated_at": row["updated_at"],
        "pending_events": int(pending_row["cnt"] if pending_row else 0),
        "unresolved_conflicts": int(conflict_row["cnt"] if conflict_row else 0),
    }


def update_settings(conn, req: MaintenanceSettingsRequest | bool) -> dict[str, Any]:
    enabled = req.enabled if isinstance(req, MaintenanceSettingsRequest) else bool(req)
    now = store.now_iso_us()
    paused_at = None if enabled else now
    with conn:
        conn.execute(
            """
            INSERT INTO pa_maintenance_settings (singleton_id, enabled, paused_at, updated_at)
            VALUES (1, ?, ?, ?)
            ON CONFLICT (singleton_id) DO UPDATE
            SET enabled = excluded.enabled, paused_at = excluded.paused_at, updated_at = excluded.updated_at
            """,
            (enabled, paused_at, now),
        )
    return get_status(conn)


def _extract_stable_preference(user_text: str) -> dict[str, Any] | None:
    text = (user_text or "").strip()
    if not text or len(text) > 300:
        return None
    if memories.parse_explicit_memory_command(text) is not None:
        return None
    if contains_prompt_injection(text) or _ONE_OFF_OR_NOISE_RE.search(text):
        return None
    if _NEGATION_PREF_RE.search(text):
        return None
    if not _STABLE_PREF_CUE_RE.search(text):
        return None
    # 问题句不当作稳定偏好（除非明确陈述规则）
    if text.endswith(("?", "？")) and not any(k in text for k in ("都", "统一", "固定", "以后")):
        return None

    cleaned = re.sub(r"^(?:请|记住|以后|每次|长期|默认|习惯上?)[：:\s,，]*", "", text).strip(" 。！")
    if len(cleaned) < 4:
        return None
    m_topic = _TOPIC_HINT_RE.search(text)
    scope_type = "topic" if m_topic else "global"
    scope_topic = m_topic.group(1) if m_topic else ""
    title = (scope_topic + "偏好：" if scope_topic else "个人偏好：") + cleaned[:18]
    if len(cleaned) > 18:
        title += "…"
    return {
        "category": "preference",
        "title": title,
        "content": cleaned,
        "why_remembered": "对话中多次/明确表达的稳定偏好（自动维护识别）",
        "scope_type": scope_type,
        "scope_topic": scope_topic,
        "use_cases": [scope_topic] if scope_topic else ["通用输出偏好"],
    }


def _extract_doc_fact(doc_name: str, excerpt: str) -> dict[str, Any] | None:
    raw = (excerpt or "").strip()
    if not raw or contains_prompt_injection(raw) or contains_prompt_injection(doc_name):
        return None
    m = _DOC_FACT_RE.search(raw)
    if not m:
        return None
    fact = " ".join(m.group(1).split()).strip("：:，, ")
    if len(fact) < 6:
        return None
    entity_m = _PROJ_ENTITY_RE.search(fact) or _PROJ_ENTITY_RE.search(raw) or _PROJ_ENTITY_RE.search(doc_name)
    topic = entity_m.group(1) if entity_m else doc_name.rsplit(".", 1)[0]
    title = f"{topic}摘记：{fact[:20]}" + ("…" if len(fact) > 20 else "")
    return {
        "category": "source_note",
        "title": title,
        "content": fact,
        "why_remembered": f"自动摘自可验证原件《{doc_name}》",
        "scope_type": "topic",
        "scope_topic": topic,
        "use_cases": [topic],
    }


def enqueue_turn_event(
    conn,
    *,
    event_key: str,
    conversation_id: str,
    message_id: str,
    user_text: str,
    assistant_summary: str = "",
    citations: list[dict[str, Any]] | None = None,
    task_id: str | None = None,
) -> str | None:
    """将完整交付轮次登记为可重试维护事件；绝不采集助理建议或失败流内容。"""
    # 注意：故意不将 assistant_summary（模型/规则建议）作为写入来源，杜绝自产自证
    _ = assistant_summary
    safe_cites = []
    for c in (citations or [])[:4]:
        if c.get("state") == "current" and c.get("ref") and c.get("excerpt"):
            safe_cites.append({
                "name": str(c.get("name") or ""),
                "excerpt": str(c.get("excerpt") or "")[:400],
                "ref": clean_ref_dict(c["ref"]),
                "source_label": str(c.get("source_label") or ""),
            })
    payload = {
        "conversation_id": conversation_id,
        "message_id": message_id,
        "user_text": (user_text or "")[:1200],
        "citations": safe_cites,
        "task_id": task_id,
    }
    ev_id = _uid("pamev")
    now = store.now_iso_us()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_maintenance_events (event_id, event_key, event_type, payload_json, status, created_at)
            VALUES (?, ?, 'turn_completed', ?::jsonb, 'pending', ?)
            ON CONFLICT (event_key) DO NOTHING
            RETURNING event_id
            """,
            (ev_id, event_key, json.dumps(payload, ensure_ascii=False), now),
        ).fetchone()
    return str(cur["event_id"]) if cur else None


def enqueue_source_change_event(
    conn,
    *,
    event_key: str,
    memory_id: str,
    asset_id: str,
    new_version_id: str,
    doc_name: str,
    new_excerpt: str,
    new_ref: dict[str, Any],
) -> str | None:
    payload = {
        "memory_id": memory_id,
        "asset_id": asset_id,
        "new_version_id": new_version_id,
        "doc_name": doc_name,
        "new_excerpt": new_excerpt[:600],
        "new_ref": clean_ref_dict(new_ref),
    }
    ev_id = _uid("pamev")
    now = store.now_iso_us()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO pa_maintenance_events (event_id, event_key, event_type, payload_json, status, created_at)
            VALUES (?, ?, 'source_changed', ?::jsonb, 'pending', ?)
            ON CONFLICT (event_key) DO NOTHING
            RETURNING event_id
            """,
            (ev_id, event_key, json.dumps(payload, ensure_ascii=False), now),
        ).fetchone()
    return str(cur["event_id"]) if cur else None


def scan_source_changes(conn) -> int:
    """扫描有效记忆所依赖的资产是否出现已确认新版，生成幂等 source_changed 事件。"""
    rows = conn.execute(
        """
        SELECT DISTINCT ON (ms.memory_id, ms.asset_id)
               ms.memory_id, ms.asset_id, ms.version_id AS old_version_id, ms.doc_name,
               cv.version_id AS new_version_id, al.source_id, al.location_id
        FROM pa_memory_sources ms
        JOIN pa_memories m ON m.memory_id = ms.memory_id
        JOIN content_versions cv ON cv.asset_id = ms.asset_id AND cv.is_current = 1 AND cv.state = 'confirmed'
        JOIN asset_locations al ON al.asset_id = ms.asset_id AND al.selected = 1 AND al.availability = 'AVAILABLE'
        WHERE ms.source_kind = 'document_ref'
          AND ms.asset_id IS NOT NULL
          AND ms.version_id IS NOT NULL
          AND cv.version_id != ms.version_id
          AND m.status IN ('active', 'needs_review')
        ORDER BY ms.memory_id, ms.asset_id, ms.created_at DESC
        """
    ).fetchall()

    enqueued = 0
    for r in rows:
        chunk = conn.execute(
            "SELECT chunk_id, text FROM chunks WHERE version_id = ? ORDER BY ordinal ASC LIMIT 1",
            (r["new_version_id"],),
        ).fetchone()
        if chunk is None or not chunk["text"]:
            continue
        raw_text = str(chunk["text"])
        if contains_prompt_injection(raw_text):
            continue
        norm_snippet = evidence.normalize_ws_v1(raw_text)
        quote_hash = hashlib.sha256(norm_snippet.encode("utf-8")).hexdigest()
        new_ref = {
            "source_id": r["source_id"],
            "location_id": r["location_id"],
            "asset_id": r["asset_id"],
            "version_id": r["new_version_id"],
            "chunk_id": chunk["chunk_id"],
            "start": 0,
            "end": max(1, len(norm_snippet)),
            "normalization": "ws-v1",
            "quote_hash": quote_hash,
        }
        ev_key = f"srcchg:{r['memory_id']}:{r['asset_id']}:{r['new_version_id']}"
        eid = enqueue_source_change_event(
            conn,
            event_key=ev_key,
            memory_id=r["memory_id"],
            asset_id=r["asset_id"],
            new_version_id=r["new_version_id"],
            doc_name=r["doc_name"] or "更新文档",
            new_excerpt=raw_text[:500],
            new_ref=new_ref,
        )
        if eid:
            enqueued += 1
    return enqueued


def _record_action(
    conn,
    *,
    event_id: str,
    memory_id: str | None,
    action_type: str,
    summary: str,
    before_revision: int | None = None,
    after_revision: int | None = None,
    before_content: str | None = None,
    after_content: str | None = None,
    proposed: dict[str, Any] | None = None,
    now: str,
) -> dict[str, Any]:
    aid = _uid("pamact")
    conn.execute(
        """
        INSERT INTO pa_maintenance_actions (
            action_id, event_id, memory_id, action_type, summary,
            before_revision, after_revision, before_content, after_content,
            proposed_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?)
        """,
        (
            aid,
            event_id,
            memory_id,
            action_type,
            summary,
            before_revision,
            after_revision,
            before_content,
            after_content,
            json.dumps(proposed or {}, ensure_ascii=False),
            now,
        ),
    )
    row = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ?", (aid,)).fetchone()
    return _project_action(row)


def _apply_turn_preference_in_tx(
    conn,
    *,
    event_id: str,
    event_key: str,
    payload: dict[str, Any],
    pref: dict[str, Any],
    now: str,
) -> dict[str, Any] | None:
    norm_key = memories.normalize_memory_key(
        pref["category"],
        pref["scope_type"],
        None,
        pref["scope_topic"],
        pref["content"],
    )
    if memories._is_suppressed(conn, source_event_key=event_key, norm_key=norm_key, by_new_explicit=False):  # noqa: SLF001
        return None

    # 去重：完全规范等价的有效偏好，不生成新版本，只补充来源引用（若尚未关联）
    existing = conn.execute(
        "SELECT * FROM pa_memories WHERE norm_key = ? AND status = 'active' LIMIT 1 FOR UPDATE",
        (norm_key,),
    ).fetchone()
    if existing is not None:
        mid = existing["memory_id"]
        dup_src = conn.execute(
            "SELECT 1 FROM pa_memory_sources WHERE memory_id = ? AND source_event_key = ? LIMIT 1",
            (mid, event_key),
        ).fetchone()
        if dup_src is None:
            conn.execute(
                """
                INSERT INTO pa_memory_sources (
                    memory_source_id, memory_id, revision, source_kind,
                    conversation_id, message_id, excerpt, local_only, state, source_event_key, created_at
                ) VALUES (?, ?, ?, 'conversation_message', ?, ?, ?, FALSE, 'current', ?, ?)
                """,
                (
                    _uid("pamsrc"),
                    mid,
                    int(existing["current_revision"]),
                    payload.get("conversation_id"),
                    payload.get("message_id"),
                    pref["content"][:200],
                    event_key,
                    now,
                ),
            )
            return _record_action(
                conn,
                event_id=event_id,
                memory_id=mid,
                action_type="merged",
                summary=f"已补充来源并去重既有偏好：{pref['title']}",
                before_revision=int(existing["current_revision"]),
                after_revision=int(existing["current_revision"]),
                now=now,
            )
        return None

    mem_id = _uid("pamem")
    ver_id = _uid("pamver")
    use_cases = list(pref.get("use_cases") or [])
    search_text = memories._build_search_text(pref["title"], pref["content"], pref["scope_topic"], " ".join(use_cases))  # noqa: SLF001
    conn.execute(
        """
        INSERT INTO pa_memories (
            memory_id, category, title, content, norm_key, why_remembered,
            scope_type, scope_task_id, scope_topic, use_cases_json,
            status, locked, user_edited, auto_override_paused, user_confirmed,
            current_revision, created_by, updated_by, source_summary,
            last_verified_at, verify_state, verify_reason, search_text,
            created_at, updated_at
        ) VALUES (?, 'preference', ?, ?, ?, ?, ?, NULL, ?, ?::jsonb, 'active', FALSE, FALSE, FALSE, FALSE, 1, 'agent', 'agent', '对话自动识别偏好', ?, 'current', NULL, ?, ?, ?)
        """,
        (
            mem_id,
            pref["title"],
            pref["content"],
            norm_key,
            pref["why_remembered"],
            pref["scope_type"],
            pref["scope_topic"],
            json.dumps(use_cases, ensure_ascii=False),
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
        ) VALUES (?, ?, 1, ?, ?, ?, NULL, ?, ?, '自动提取稳定偏好', 'agent', ?)
        """,
        (ver_id, mem_id, pref["title"], pref["content"], pref["scope_type"], pref["scope_topic"], pref["why_remembered"], now),
    )
    conn.execute(
        """
        INSERT INTO pa_memory_sources (
            memory_source_id, memory_id, revision, source_kind,
            conversation_id, message_id, excerpt, local_only, state, source_event_key, created_at
        ) VALUES (?, ?, 1, 'conversation_message', ?, ?, ?, FALSE, 'current', ?, ?)
        """,
        (_uid("pamsrc"), mem_id, payload.get("conversation_id"), payload.get("message_id"), pref["content"][:200], event_key, now),
    )
    conn.execute(
        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_create', 'agent', '对话中稳定偏好', ?, FALSE, ?)",
        (_uid("pamev"), mem_id, event_key, now),
    )
    return _record_action(
        conn,
        event_id=event_id,
        memory_id=mem_id,
        action_type="created",
        summary=f"已记住：{pref['content']}",
        after_revision=1,
        after_content=pref["content"],
        now=now,
    )


def _apply_doc_fact_in_tx(
    conn,
    *,
    event_id: str,
    event_key: str,
    cite: dict[str, Any],
    fact: dict[str, Any],
    now: str,
) -> dict[str, Any] | None:
    ref = clean_ref_dict(cite["ref"])
    asset_id = ref["asset_id"]
    norm_key = memories.normalize_memory_key(
        "source_note",
        "topic",
        None,
        fact["scope_topic"],
        fact["content"],
    )
    cite_ev_key = f"{event_key}:asset:{asset_id}:{fact['scope_topic']}"
    if memories._is_suppressed(conn, source_event_key=cite_ev_key, norm_key=norm_key, by_new_explicit=False):  # noqa: SLF001
        return None
    if memories._is_suppressed(conn, source_event_key=event_key, norm_key=norm_key, by_new_explicit=False):  # noqa: SLF001
        return None

    # 同资产 + 同主题已有摘记时去重，不跨项目/不同主题合并
    existing = conn.execute(
        """
        SELECT m.*
        FROM pa_memories m
        JOIN pa_memory_sources ms ON ms.memory_id = m.memory_id
        WHERE m.category = 'source_note'
          AND m.status = 'active'
          AND m.scope_topic = ?
          AND ms.asset_id = ?
        LIMIT 1
        FOR UPDATE
        """,
        (fact["scope_topic"], asset_id),
    ).fetchone()
    if existing is not None:
        return None

    mem_id = _uid("pamem")
    ver_id = _uid("pamver")
    use_cases = list(fact.get("use_cases") or [])
    search_text = memories._build_search_text(fact["title"], fact["content"], fact["scope_topic"], " ".join(use_cases))  # noqa: SLF001
    is_local = memories._source_local_only(conn, ref.get("source_id"), asset_id)  # noqa: SLF001

    conn.execute(
        """
        INSERT INTO pa_memories (
            memory_id, category, title, content, norm_key, why_remembered,
            scope_type, scope_task_id, scope_topic, use_cases_json,
            status, locked, user_edited, auto_override_paused, user_confirmed,
            current_revision, created_by, updated_by, source_summary,
            last_verified_at, verify_state, verify_reason, search_text,
            created_at, updated_at
        ) VALUES (?, 'source_note', ?, ?, ?, ?, 'topic', NULL, ?, ?::jsonb, 'active', FALSE, FALSE, FALSE, FALSE, 1, 'agent', 'agent', ?, ?, 'current', NULL, ?, ?, ?)
        """,
        (
            mem_id,
            fact["title"],
            fact["content"],
            norm_key,
            fact["why_remembered"],
            fact["scope_topic"],
            json.dumps(use_cases, ensure_ascii=False),
            f"原件《{cite['name']}》",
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
        ) VALUES (?, ?, 1, ?, ?, 'topic', NULL, ?, ?, '自动摘录可验证原件', 'agent', ?)
        """,
        (ver_id, mem_id, fact["title"], fact["content"], fact["scope_topic"], fact["why_remembered"], now),
    )
    conn.execute(
        """
        INSERT INTO pa_memory_sources (
            memory_source_id, memory_id, revision, source_kind,
            ref_json, quote_hash, source_id, location_id, asset_id, version_id,
            doc_name, excerpt, local_only, state, source_event_key, created_at
        ) VALUES (?, ?, 1, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
        """,
        (
            _uid("pamsrc"),
            mem_id,
            json.dumps(ref, ensure_ascii=False),
            ref["quote_hash"],
            ref["source_id"],
            ref["location_id"],
            asset_id,
            ref["version_id"],
            cite["name"],
            cite["excerpt"][:400],
            is_local,
            cite_ev_key,
            now,
        ),
    )
    conn.execute(
        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_create_note', 'agent', '依据摘记', ?, FALSE, ?)",
        (_uid("pamev"), mem_id, cite_ev_key, now),
    )
    return _record_action(
        conn,
        event_id=event_id,
        memory_id=mem_id,
        action_type="created",
        summary=f"已摘记《{cite['name']}》：{fact['content']}",
        after_revision=1,
        after_content=fact["content"],
        now=now,
    )


def _apply_source_change_in_tx(
    conn,
    *,
    event_id: str,
    event_key: str,
    payload: dict[str, Any],
    now: str,
) -> dict[str, Any] | None:
    mid = str(payload.get("memory_id") or "")
    if not mid:
        return None
    row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (mid,)).fetchone()
    if row is None or row["status"] in ("deleted", "archived"):
        return None
    if memories._is_suppressed(conn, source_event_key=event_key, norm_key="", by_new_explicit=False):  # noqa: SLF001
        return None

    doc_name = str(payload.get("doc_name") or "原件")
    new_excerpt = str(payload.get("new_excerpt") or "")
    new_ref = clean_ref_dict(payload.get("new_ref") or {})
    fact = _extract_doc_fact(doc_name, new_excerpt)
    if fact is None:
        return None

    if row["content"].strip() == fact["content"].strip():
        return None

    # 锁定、手工接管/修改、或用户已确认决定绝不自动改写 -> 记录冲突等待人工仲裁
    is_protected = (
        bool(row["locked"])
        or bool(row["user_edited"])
        or bool(row["auto_override_paused"])
        or bool(row["user_confirmed"])
        or row["category"] != "source_note"
    )
    if is_protected:
        return _record_action(
            conn,
            event_id=event_id,
            memory_id=mid,
            action_type="conflict",
            summary=f"原件《{doc_name}》新版内容与受保护记忆「{row['title']}」不一致，请确认处理",
            before_revision=int(row["current_revision"]),
            before_content=row["content"],
            after_content=fact["content"],
            proposed={
                "doc_name": doc_name,
                "new_title": fact["title"],
                "after_content": fact["content"],
                "scope_topic": row["scope_topic"] or fact["scope_topic"],
                "new_ref": new_ref,
                "new_excerpt": new_excerpt[:400],
            },
            now=now,
        )

    # 未锁定自动摘记：同主题同资产自动递增版本，保留旧版在 pa_memory_versions
    old_rev = int(row["current_revision"])
    next_rev = old_rev + 1
    new_content = fact["content"]
    norm_key = memories.normalize_memory_key(
        "source_note", row["scope_type"], row["scope_task_id"], row["scope_topic"], new_content
    )
    use_cases = json.loads(row["use_cases_json"]) if isinstance(row["use_cases_json"], str) else list(row["use_cases_json"] or [])
    search_text = memories._build_search_text(row["title"], new_content, row["scope_topic"], " ".join(use_cases))  # noqa: SLF001

    conn.execute(
        """
        UPDATE pa_memories
        SET content = ?, norm_key = ?, current_revision = ?, updated_by = 'agent',
            search_text = ?, last_verified_at = ?, verify_state = 'current', verify_reason = NULL, updated_at = ?
        WHERE memory_id = ?
        """,
        (new_content, norm_key, next_rev, search_text, now, now, mid),
    )
    conn.execute(
        """
        INSERT INTO pa_memory_versions (
            version_id, memory_id, revision, title, content,
            scope_type, scope_task_id, scope_topic, why_remembered,
            change_reason, actor, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'agent', ?)
        """,
        (
            _uid("pamver"),
            mid,
            next_rev,
            row["title"],
            new_content,
            row["scope_type"],
            row["scope_task_id"],
            row["scope_topic"],
            row["why_remembered"],
            f"原件《{doc_name}》新版自动演化",
            now,
        ),
    )
    conn.execute(
        """
        UPDATE pa_memory_sources
        SET ref_json = ?::jsonb, quote_hash = ?, version_id = ?, excerpt = ?, state = 'current'
        WHERE memory_id = ? AND asset_id = ?
        """,
        (json.dumps(new_ref, ensure_ascii=False), new_ref["quote_hash"], new_ref["version_id"], new_excerpt[:400], mid, new_ref["asset_id"]),
    )
    conn.execute(
        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_update_version', 'agent', ?, ?, FALSE, ?)",
        (_uid("pamev"), mid, f"原件《{doc_name}》更新至新版", event_key, now),
    )
    return _record_action(
        conn,
        event_id=event_id,
        memory_id=mid,
        action_type="updated",
        summary=f"已随《{doc_name}》新版更新「{row['title']}」",
        before_revision=old_rev,
        after_revision=next_rev,
        before_content=row["content"],
        after_content=new_content,
        now=now,
    )


def process_pending_events(
    conn,
    *,
    max_batch: int = 10,
    fail_hook: Callable[[], None] | None = None,
) -> dict[str, Any]:
    st = get_status(conn)
    if not st["enabled"]:
        return {"paused": True, "processed": 0, "actions": []}

    ev_rows = conn.execute(
        "SELECT event_id FROM pa_maintenance_events WHERE status = 'pending' ORDER BY created_at ASC LIMIT ?",
        (max(1, min(30, max_batch)),),
    ).fetchall()

    produced_actions: list[dict[str, Any]] = []
    processed = 0
    for r in ev_rows:
        ev_id = r["event_id"]
        now = store.now_iso_us()
        with conn:
            # 事务内重查总开关与事件状态，防止并发暂停或重复投递
            srow = conn.execute("SELECT enabled FROM pa_maintenance_settings WHERE singleton_id = 1").fetchone()
            if srow is not None and not bool(srow["enabled"]):
                break
            ev = conn.execute(
                "SELECT * FROM pa_maintenance_events WHERE event_id = ? FOR UPDATE",
                (ev_id,),
            ).fetchone()
            if ev is None or ev["status"] != "pending":
                continue

            payload = _json_dict(ev["payload_json"])
            ev_type = ev["event_type"]
            ev_key = ev["event_key"]

            if ev_type == "turn_completed":
                pref = _extract_stable_preference(str(payload.get("user_text") or ""))
                if pref:
                    act = _apply_turn_preference_in_tx(
                        conn, event_id=ev_id, event_key=ev_key, payload=payload, pref=pref, now=now
                    )
                    if act:
                        produced_actions.append(act)
                for cite in (payload.get("citations") or []):
                    fact = _extract_doc_fact(str(cite.get("name") or ""), str(cite.get("excerpt") or ""))
                    if fact:
                        act = _apply_doc_fact_in_tx(
                            conn, event_id=ev_id, event_key=ev_key, cite=cite, fact=fact, now=now
                        )
                        if act:
                            produced_actions.append(act)
            elif ev_type == "source_changed":
                act = _apply_source_change_in_tx(
                    conn, event_id=ev_id, event_key=ev_key, payload=payload, now=now
                )
                if act:
                    produced_actions.append(act)

            if fail_hook is not None:
                fail_hook()

            conn.execute(
                "UPDATE pa_maintenance_events SET status = 'done', attempts = attempts + 1, processed_at = ? WHERE event_id = ?",
                (now, ev_id),
            )
            processed += 1

    return {"paused": False, "processed": processed, "actions": produced_actions}


def _project_action(row) -> dict[str, Any]:
    return {
        "action_id": row["action_id"],
        "event_id": row["event_id"],
        "memory_id": row["memory_id"],
        "action_type": row["action_type"],
        "summary": row["summary"],
        "before_revision": row["before_revision"],
        "after_revision": row["after_revision"],
        "before_content": row["before_content"],
        "after_content": row["after_content"],
        "proposed": _json_dict(row["proposed_json"]),
        "resolved": bool(row["resolved"]),
        "resolution": row["resolution"],
        "undone": bool(row["undone"]),
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
        "undone_at": row["undone_at"],
    }


def list_actions(conn, *, limit: int = 30) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM pa_maintenance_actions ORDER BY created_at DESC, action_id ASC LIMIT ?",
        (max(1, min(100, limit)),),
    ).fetchall()
    return {"items": [_project_action(r) for r in rows]}


def undo_action(conn, action_id: str) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        act = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ? FOR UPDATE", (action_id,)).fetchone()
        if act is None:
            raise PaError(404, "action_not_found", "自动维护记录不存在")
        if bool(act["undone"]):
            return _project_action(act)

        ev_key: str | None = None
        if act["event_id"]:
            ev = conn.execute("SELECT event_key FROM pa_maintenance_events WHERE event_id = ?", (act["event_id"],)).fetchone()
            ev_key = ev["event_key"] if ev else None

        mid = act["memory_id"]
        if mid:
            mrow = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (mid,)).fetchone()
            if mrow is not None:
                if act["action_type"] == "created":
                    conn.execute(
                        "UPDATE pa_memories SET status = 'deleted', deleted_at = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
                        (now, now, mid),
                    )
                    conn.execute(
                        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed_norm_key, suppressed, created_at) VALUES (?, ?, 'undo_auto_create', 'user', '用户撤销自动记忆', ?, ?, TRUE, ?)",
                        (_uid("pamev"), mid, ev_key, mrow["norm_key"], now),
                    )
                elif act["action_type"] == "updated" and act["before_content"] is not None:
                    next_rev = int(mrow["current_revision"]) + 1
                    norm_key = memories.normalize_memory_key(
                        mrow["category"], mrow["scope_type"], mrow["scope_task_id"], mrow["scope_topic"], act["before_content"]
                    )
                    conn.execute(
                        "UPDATE pa_memories SET content = ?, norm_key = ?, current_revision = ?, user_edited = TRUE, auto_override_paused = TRUE, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
                        (act["before_content"], norm_key, next_rev, now, mid),
                    )
                    conn.execute(
                        "INSERT INTO pa_memory_versions (version_id, memory_id, revision, title, content, scope_type, scope_task_id, scope_topic, why_remembered, change_reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '撤销自动更新', 'user', ?)",
                        (_uid("pamver"), mid, next_rev, mrow["title"], act["before_content"], mrow["scope_type"], mrow["scope_task_id"], mrow["scope_topic"], mrow["why_remembered"], now),
                    )
                    if ev_key:
                        conn.execute(
                            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'undo_auto_update', 'user', '撤销自动版本更新', ?, TRUE, ?)",
                            (_uid("pamev"), mid, ev_key, now),
                        )

        conn.execute(
            "UPDATE pa_maintenance_actions SET undone = TRUE, undone_at = ? WHERE action_id = ?",
            (now, action_id),
        )
        updated = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ?", (action_id,)).fetchone()
    return _project_action(updated)


def resolve_conflict(conn, action_id: str, req: ResolveConflictRequest) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        act = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ? FOR UPDATE", (action_id,)).fetchone()
        if act is None or act["action_type"] != "conflict":
            raise PaError(404, "conflict_not_found", "冲突条目不存在")
        if bool(act["resolved"]):
            return _project_action(act)

        proposed = _json_dict(act["proposed_json"])
        mid = act["memory_id"]
        if req.choice == "adopt_new" and mid and proposed.get("after_content"):
            mrow = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (mid,)).fetchone()
            if mrow is not None:
                memories.update_memory(
                    conn,
                    mid,
                    UpdateMemoryRequest(
                        base_revision=int(mrow["current_revision"]),
                        content=str(proposed["after_content"]),
                        change_reason=f"人工选择采用《{proposed.get('doc_name', '新版资料')}》新版",
                        actor="user",
                    ),
                )
        elif req.choice == "save_separate" and proposed.get("after_content"):
            sources = []
            if proposed.get("new_ref"):
                sources.append(
                    MemorySourceInput(
                        source_kind="document_ref",
                        ref=proposed["new_ref"],
                        doc_name=proposed.get("doc_name"),
                        excerpt=str(proposed.get("new_excerpt") or ""),
                    )
                )
            memories.create_memory(
                conn,
                CreateMemoryRequest(
                    category="source_note",
                    title=str(proposed.get("new_title") or "新版来源摘记"),
                    content=str(proposed["after_content"]),
                    why_remembered=f"冲突拆分保留《{proposed.get('doc_name', '新版资料')}》内容",
                    scope_type="topic",
                    scope_topic=str(proposed.get("scope_topic") or ""),
                    user_confirmed=False,
                    sources=sources,
                ),
                created_by="user",
            )

        conn.execute(
            "UPDATE pa_maintenance_actions SET resolved = TRUE, resolution = ?, resolved_at = ? WHERE action_id = ?",
            (req.choice, now, action_id),
        )
        updated = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ?", (action_id,)).fetchone()
    return _project_action(updated)
