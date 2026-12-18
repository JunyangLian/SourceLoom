"""Personal Agent（Beta 5.3）事件驱动自动化知识维护：筛选、规则对齐演化、冲突仲裁与彻底清理。"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from .. import prompt_guard, store
from . import evidence, memories, rule_matcher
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


def _doc_fact_hash(event_key: str, asset_id: str, rule_signature: str) -> str:
    digest = hashlib.sha256(f"{event_key}|{asset_id}|{rule_signature}".encode("utf-8")).hexdigest()[:24]
    return f"docfact:{digest}"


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
        "SELECT COUNT(*) AS cnt FROM pa_maintenance_actions"
        " WHERE action_type = 'conflict' AND resolved = FALSE AND undone = FALSE"
        " AND COALESCE(resolution, '') != 'purged'"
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


def _extract_doc_facts(doc_name: str, excerpt: str) -> list[dict[str, Any]]:
    raw = (excerpt or "").strip()
    if not raw or contains_prompt_injection(raw) or contains_prompt_injection(doc_name):
        return []
    heading_ctx = ""
    facts: list[dict[str, Any]] = []
    seen_sigs: set[str] = set()
    for line in raw.splitlines():
        sline = line.strip()
        if not sline:
            continue
        if sline.startswith("#") and "：" not in sline and ":" not in sline:
            heading_ctx = sline.lstrip("# ").strip()
            continue
        for clause in re.split(r"[。；;]+", sline):
            parsed = rule_matcher.parse_rule_clause(
                clause,
                heading_context=heading_ctx,
                doc_name=doc_name,
            )
            if parsed is None or contains_prompt_injection(parsed.rule_text):
                continue
            if parsed.rule_signature in seen_sigs:
                continue
            seen_sigs.add(parsed.rule_signature)
            topic = parsed.project_entity or doc_name.rsplit(".", 1)[0]
            fact_txt = parsed.rule_text
            title = f"{topic}摘记：{fact_txt[:20]}" + ("…" if len(fact_txt) > 20 else "")
            facts.append(
                {
                    "category": "source_note",
                    "title": title,
                    "content": fact_txt,
                    "why_remembered": f"自动摘自可验证原件《{doc_name}》",
                    "scope_type": "topic",
                    "scope_topic": topic,
                    "use_cases": [topic],
                    "rule_signature": parsed.rule_signature,
                    "parsed_rule": parsed,
                }
            )
    return facts


def _extract_doc_fact(doc_name: str, excerpt: str) -> dict[str, Any] | None:
    facts = _extract_doc_facts(doc_name, excerpt)
    return facts[0] if facts else None


def _build_chunk_ref(
    *,
    source_id: str,
    location_id: str,
    asset_id: str,
    version_id: str,
    chunk_id: str,
    norm_chunk_text: str,
    start: int,
    end: int,
) -> tuple[dict[str, Any], str]:
    snippet = norm_chunk_text[start:end]
    quote_hash = evidence.compute_quote_hash(snippet)
    ref = clean_ref_dict(
        {
            "source_id": source_id,
            "location_id": location_id,
            "asset_id": asset_id,
            "version_id": version_id,
            "chunk_id": chunk_id,
            "start": start,
            "end": end,
            "normalization": evidence.NORMALIZATION,
            "quote_hash": quote_hash,
        }
    )
    return ref, snippet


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
    _ = assistant_summary
    safe_cites = []
    for c in (citations or [])[:4]:
        if c.get("state") == "current" and c.get("ref") and c.get("excerpt"):
            safe_cites.append(
                {
                    "name": str(c.get("name") or ""),
                    "excerpt": str(c.get("excerpt") or "")[:400],
                    "ref": clean_ref_dict(c["ref"]),
                    "source_label": str(c.get("source_label") or ""),
                }
            )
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
    old_version_id: str | None = None,
    location_id: str | None = None,
    source_id: str | None = None,
    new_excerpt: str = "",
    new_ref: dict[str, Any] | None = None,
) -> str | None:
    payload: dict[str, Any] = {
        "memory_id": memory_id,
        "asset_id": asset_id,
        "old_version_id": old_version_id,
        "new_version_id": new_version_id,
        "location_id": location_id,
        "source_id": source_id,
        "doc_name": doc_name,
    }
    if new_excerpt:
        payload["new_excerpt"] = new_excerpt[:600]
    if new_ref:
        payload["new_ref"] = clean_ref_dict(new_ref)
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
    """扫描有效记忆的现行关联资产是否出现已确认新版，生成轻量幂等 source_changed 事件。"""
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
          AND ms.state != 'superseded'
          AND ms.asset_id IS NOT NULL
          AND ms.version_id IS NOT NULL
          AND cv.version_id != ms.version_id
          AND m.status IN ('active', 'needs_review')
        ORDER BY ms.memory_id, ms.asset_id, ms.revision DESC, ms.created_at DESC
        """
    ).fetchall()

    enqueued = 0
    for r in rows:
        ev_key = f"srcchg:{r['memory_id']}:{r['asset_id']}:{r['new_version_id']}"
        eid = enqueue_source_change_event(
            conn,
            event_key=ev_key,
            memory_id=r["memory_id"],
            asset_id=r["asset_id"],
            old_version_id=r["old_version_id"],
            new_version_id=r["new_version_id"],
            location_id=r["location_id"],
            source_id=r["source_id"],
            doc_name=r["doc_name"] or "更新文档",
        )
        if eid:
            enqueued += 1
    return enqueued


def _record_action(
    conn,
    *,
    event_id: str | None,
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
        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_create', 'agent', '自动提取偏好', ?, FALSE, ?)",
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
    fact_sig = str(fact.get("rule_signature") or "")
    cite_ev_key = _doc_fact_hash(event_key, asset_id, fact_sig or norm_key)
    if memories._is_suppressed(conn, source_event_key=cite_ev_key, norm_key=norm_key, by_new_explicit=False):  # noqa: SLF001
        return None
    if memories._is_suppressed(conn, source_event_key=event_key, norm_key=norm_key, by_new_explicit=False):  # noqa: SLF001
        return None

    # 同一资产内按“规则语义签名 + 主题”去重：同一文档的不同规则（如回收上限 vs 排除阈值）允许并存
    existing_rows = conn.execute(
        """
        SELECT memory_id, content, scope_topic, norm_key
        FROM pa_memories m
        WHERE m.category = 'source_note'
          AND m.status IN ('active', 'needs_review')
          AND EXISTS (
              SELECT 1 FROM pa_memory_sources ms
              WHERE ms.memory_id = m.memory_id AND ms.asset_id = ?
          )
        FOR UPDATE
        """,
        (asset_id,),
    ).fetchall()
    for ex in existing_rows:
        if ex["norm_key"] == norm_key:
            return None
        if fact_sig:
            ex_parsed = rule_matcher.parse_rule_clause(
                str(ex["content"] or ""),
                doc_name=str(cite.get("name") or ""),
                scope_topic=str(ex["scope_topic"] or ""),
            )
            if ex_parsed is not None and ex_parsed.rule_signature == fact_sig and ex["scope_topic"] == fact["scope_topic"]:
                return None

    # 将 ref 精确定位到该条规则在分片内的 span（而不是整块摘录前缀），并持久化所属标题路径
    stored_ref = dict(ref)
    stored_excerpt = str(cite.get("excerpt") or "")[:400]
    ver_chunks = _load_chunks_for_version(conn, version_id=str(ref["version_id"]), asset_id=asset_id)
    chunk_text = next((str(ch.get("text") or "") for ch in ver_chunks if str(ch.get("chunk_id") or "") == str(ref["chunk_id"])), "")
    if chunk_text:
        anchored, _ = evidence.locate_snippet_detail(chunk_text, fact["content"])
        if anchored is not None:
            s_idx, e_idx, slice_txt = anchored
            stored_ref = clean_ref_dict(
                {
                    **ref,
                    "start": s_idx,
                    "end": e_idx,
                    "normalization": evidence.NORMALIZATION,
                    "quote_hash": evidence.compute_quote_hash(slice_txt),
                }
            )
            stored_excerpt = slice_txt[:400]
    heading_ctx = rule_matcher.resolve_heading_context_for_ref(
        ver_chunks,
        chunk_id=str(stored_ref.get("chunk_id") or ""),
        span_start=int(stored_ref.get("start") or 0),
        rule_text=fact["content"],
    )

    mem_id = _uid("pamem")
    ver_id = _uid("pamver")
    use_cases = list(fact.get("use_cases") or [])
    search_text = memories._build_search_text(fact["title"], fact["content"], fact["scope_topic"], " ".join(use_cases))  # noqa: SLF001
    is_local = memories._source_local_only(conn, stored_ref.get("source_id"), asset_id)  # noqa: SLF001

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
            doc_name, excerpt, heading_context, local_only, state, source_event_key, created_at
        ) VALUES (?, ?, 1, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
        """,
        (
            _uid("pamsrc"),
            mem_id,
            json.dumps(stored_ref, ensure_ascii=False),
            stored_ref["quote_hash"],
            stored_ref["source_id"],
            stored_ref["location_id"],
            asset_id,
            stored_ref["version_id"],
            cite["name"],
            stored_excerpt,
            heading_ctx,
            is_local,
            cite_ev_key,
            now,
        ),
    )
    conn.execute(
        "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_create_note', 'agent', '自动依据摘记', ?, FALSE, ?)",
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


def _load_chunks_for_version(conn, *, version_id: str, asset_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT chunk_id, ordinal, page, sheet, char_start, char_end, text"
        " FROM chunks WHERE version_id = ? AND asset_id = ? ORDER BY ordinal ASC",
        (version_id, asset_id),
    ).fetchall()
    return [dict(r) for r in rows]


def _load_tracked_for_memory(
    conn,
    *,
    mem_row,
    old_version_id: str | None,
    asset_id: str,
    doc_name: str,
    old_ref: dict[str, Any] | None,
    old_excerpt: str,
    old_heading_context: str = "",
    override_content: str | None = None,
) -> rule_matcher.ParsedRule | None:
    old_chunks: list[dict[str, Any]] = []
    if old_version_id:
        old_chunks = _load_chunks_for_version(conn, version_id=old_version_id, asset_id=asset_id)
    content = str(override_content if override_content is not None else mem_row["content"])
    return rule_matcher.reconstruct_tracked_rule(
        content,
        old_chunks=old_chunks,
        old_ref=old_ref,
        doc_name=doc_name,
        scope_topic=str(mem_row["scope_topic"] or ""),
        excerpt=old_excerpt,
        heading_context=old_heading_context,
        allow_paraphrase=(mem_row["category"] != "source_note" or bool(mem_row["user_confirmed"])),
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
    asset_id = str(payload.get("asset_id") or "")
    new_ver_id = str(payload.get("new_version_id") or "")
    if not mid or not asset_id or not new_ver_id:
        return None

    row = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (mid,)).fetchone()
    if row is None or row["status"] in ("deleted", "archived"):
        return None
    if memories._is_suppressed(conn, source_event_key=event_key, norm_key="", by_new_explicit=False):  # noqa: SLF001
        return None

    # 并发重查：确认资产当前已确认版本仍是事件对应的 new_ver_id，且位置有效并已完成索引
    cv_row = conn.execute(
        "SELECT version_id, mtime_ns FROM content_versions WHERE asset_id = ? AND is_current = 1 AND state = 'confirmed' LIMIT 1",
        (asset_id,),
    ).fetchone()
    al_row = conn.execute(
        "SELECT source_id, location_id, mtime_ns, path FROM asset_locations"
        " WHERE asset_id = ? AND selected = 1 AND availability = 'AVAILABLE' LIMIT 1",
        (asset_id,),
    ).fetchone()

    src_row = conn.execute(
        "SELECT * FROM pa_memory_sources WHERE memory_id = ? AND asset_id = ? AND source_kind = 'document_ref' AND state != 'superseded'"
        " ORDER BY revision DESC, created_at DESC LIMIT 1",
        (mid, asset_id),
    ).fetchone()
    doc_name = str(payload.get("doc_name") or (src_row["doc_name"] if src_row else None) or "原件")
    old_ref = _json_dict(src_row["ref_json"]) if src_row else None
    old_ver_id = str((src_row["version_id"] if src_row else None) or payload.get("old_version_id") or "")
    old_excerpt = str((src_row["excerpt"] if src_row else "") or "")

    if cv_row is None or al_row is None:
        return None
    if str(cv_row["version_id"]) != new_ver_id:
        # 文档已升级到更新版本（例如 v2 -> v3）：丢弃迟到的旧版事件
        return None
    if int(al_row["mtime_ns"]) > int(cv_row["mtime_ns"]):
        if row["category"] == "source_note":
            conn.execute(
                "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = 'file_modified_unindexed', updated_at = ? WHERE memory_id = ?",
                (now, mid),
            )
        return None

    new_chunks = _load_chunks_for_version(conn, version_id=new_ver_id, asset_id=asset_id)
    if not new_chunks:
        if row["category"] == "source_note":
            conn.execute(
                "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = 'indexing_incomplete', updated_at = ? WHERE memory_id = ?",
                (now, mid),
            )
        return None

    tracked = _load_tracked_for_memory(
        conn,
        mem_row=row,
        old_version_id=old_ver_id or None,
        asset_id=asset_id,
        doc_name=doc_name,
        old_ref=old_ref,
        old_excerpt=old_excerpt,
        old_heading_context=str((src_row["heading_context"] if src_row else "") or ""),
    )
    candidates, scan_complete = rule_matcher.extract_rules_from_chunks(
        new_chunks,
        doc_name=doc_name,
        is_injection_fn=contains_prompt_injection,
    )
    decision = rule_matcher.match_tracked_rule(tracked, candidates, scan_complete=scan_complete)

    is_protected = (
        bool(row["locked"])
        or bool(row["user_edited"])
        or bool(row["auto_override_paused"])
        or bool(row["user_confirmed"])
        or row["category"] != "source_note"
    )

    if decision.outcome in ("unchanged", "unique_update"):
        assert decision.matched is not None
        matched = decision.matched
        new_ref, matched_excerpt = _build_chunk_ref(
            source_id=str(al_row["source_id"]),
            location_id=str(al_row["location_id"]),
            asset_id=asset_id,
            version_id=new_ver_id,
            chunk_id=matched.chunk_id,
            norm_chunk_text=matched.norm_chunk_text,
            start=matched.span_start,
            end=matched.span_end,
        )
        ver_check = evidence.verify_references(conn, [new_ref], None)
        v_items = ver_check.get("items") or []
        if not v_items or v_items[0].get("state") not in ("current", "pending"):
            if row["category"] == "source_note":
                conn.execute(
                    "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = 'chunk_missing', updated_at = ? WHERE memory_id = ?",
                    (now, mid),
                )
            return None

        if decision.outcome == "unchanged" or (
            not is_protected and row["content"].strip() == matched.rule_text.strip()
        ):
            cur_rev = int(row["current_revision"])
            conn.execute(
                "UPDATE pa_memory_sources SET state = 'superseded' WHERE memory_id = ? AND asset_id = ? AND state != 'superseded'",
                (mid, asset_id),
            )
            conn.execute(
                """
                INSERT INTO pa_memory_sources (
                    memory_source_id, memory_id, revision, source_kind,
                    ref_json, quote_hash, source_id, location_id, asset_id, version_id,
                    doc_name, excerpt, heading_context, local_only, state, source_event_key, created_at
                ) VALUES (?, ?, ?, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
                """,
                (
                    _uid("pamsrc"),
                    mid,
                    cur_rev,
                    json.dumps(new_ref, ensure_ascii=False),
                    new_ref["quote_hash"],
                    new_ref["source_id"],
                    new_ref["location_id"],
                    asset_id,
                    new_ver_id,
                    doc_name,
                    matched_excerpt[:400],
                    matched.heading_context,
                    memories._source_local_only(conn, new_ref["source_id"], asset_id),  # noqa: SLF001
                    event_key,
                    now,
                ),
            )
            next_status = "active" if row["category"] == "source_note" and row["status"] == "needs_review" else row["status"]
            conn.execute(
                "UPDATE pa_memories SET status = ?, last_verified_at = ?, verify_state = 'current', verify_reason = NULL, updated_at = ? WHERE memory_id = ?",
                (next_status, now, now, mid),
            )
            return None

        topic = str(row["scope_topic"] or matched.project_entity or doc_name.rsplit(".", 1)[0])
        new_content = matched.rule_text
        derived_title = f"{topic}摘记：{new_content[:20]}" + ("…" if len(new_content) > 20 else "")
        next_title = derived_title if (row["category"] == "source_note" and not bool(row["user_edited"])) else str(row["title"])

        if is_protected:
            if row["content"].strip() == new_content.strip():
                return None
            # 同一记忆/资产存在更早未仲裁冲突时标记被新版替代，防止陈旧提案误应用
            conn.execute(
                "UPDATE pa_maintenance_actions SET resolved = TRUE, resolution = 'superseded_by_newer_version', resolved_at = ?"
                " WHERE memory_id = ? AND action_type = 'conflict' AND resolved = FALSE AND undone = FALSE",
                (now, mid),
            )
            return _record_action(
                conn,
                event_id=event_id,
                memory_id=mid,
                action_type="conflict",
                summary=f"原件《{doc_name}》新版内容与受保护记忆「{row['title']}」不一致，请确认处理",
                before_revision=int(row["current_revision"]),
                before_content=row["content"],
                after_content=new_content,
                proposed={
                    "doc_name": doc_name,
                    "new_title": derived_title,
                    "after_content": new_content,
                    "scope_topic": topic,
                    "new_ref": new_ref,
                    "new_version_id": new_ver_id,
                    "new_excerpt": matched_excerpt[:400],
                    "heading_context": matched.heading_context,
                    "match_reason": decision.explanation,
                },
                now=now,
            )

        # 未锁定自动摘记：同一记忆 ID 新增一版，保留历史版本与旧版来源，刷新标题与检索字段
        old_rev = int(row["current_revision"])
        next_rev = old_rev + 1
        norm_key = memories.normalize_memory_key(
            "source_note", row["scope_type"], row["scope_task_id"], row["scope_topic"], new_content
        )
        use_cases = (
            json.loads(row["use_cases_json"])
            if isinstance(row["use_cases_json"], str)
            else list(row["use_cases_json"] or [])
        )
        search_text = memories._build_search_text(next_title, new_content, row["scope_topic"], " ".join(use_cases))  # noqa: SLF001

        conn.execute(
            """
            UPDATE pa_memories
            SET title = ?, content = ?, norm_key = ?, status = 'active', current_revision = ?, updated_by = 'agent',
                search_text = ?, last_verified_at = ?, verify_state = 'current', verify_reason = NULL, updated_at = ?
            WHERE memory_id = ?
            """,
            (next_title, new_content, norm_key, next_rev, search_text, now, now, mid),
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
                next_title,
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
            "UPDATE pa_memory_sources SET state = 'superseded' WHERE memory_id = ? AND asset_id = ? AND state != 'superseded'",
            (mid, asset_id),
        )
        conn.execute(
            """
            INSERT INTO pa_memory_sources (
                memory_source_id, memory_id, revision, source_kind,
                ref_json, quote_hash, source_id, location_id, asset_id, version_id,
                doc_name, excerpt, heading_context, local_only, state, source_event_key, created_at
            ) VALUES (?, ?, ?, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
            """,
            (
                _uid("pamsrc"),
                mid,
                next_rev,
                json.dumps(new_ref, ensure_ascii=False),
                new_ref["quote_hash"],
                new_ref["source_id"],
                new_ref["location_id"],
                asset_id,
                new_ver_id,
                doc_name,
                matched_excerpt[:400],
                matched.heading_context,
                memories._source_local_only(conn, new_ref["source_id"], asset_id),  # noqa: SLF001
                event_key,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed, created_at) VALUES (?, ?, 'auto_update_version', 'agent', '原件新版自动演化', ?, FALSE, ?)",
            (_uid("pamev"), mid, event_key, now),
        )
        return _record_action(
            conn,
            event_id=event_id,
            memory_id=mid,
            action_type="updated",
            summary=f"已随《{doc_name}》新版更新「{next_title}」",
            before_revision=old_rev,
            after_revision=next_rev,
            before_content=row["content"],
            after_content=new_content,
            now=now,
        )

    # 未找到 / 存在多条歧义候选 / 证据不足：保守维持旧正文与修订号，标记待复核并退出有效召回
    conn.execute(
        "UPDATE pa_maintenance_actions SET resolved = TRUE, resolution = 'superseded_by_newer_version', resolved_at = ?"
        " WHERE memory_id = ? AND action_type = 'conflict' AND resolved = FALSE AND undone = FALSE",
        (now, mid),
    )
    if row["category"] == "source_note":
        conn.execute(
            "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = ?, last_verified_at = ?, updated_at = ? WHERE memory_id = ?",
            (decision.reason, now, now, mid),
        )
    else:
        conn.execute(
            "UPDATE pa_memories SET verify_state = 'changed', verify_reason = ?, last_verified_at = ?, updated_at = ? WHERE memory_id = ?",
            (decision.reason, now, now, mid),
        )
    return _record_action(
        conn,
        event_id=event_id,
        memory_id=mid,
        action_type="skipped",
        summary=f"原件《{doc_name}》新版未自动改写「{row['title']}」：{decision.explanation}",
        before_revision=int(row["current_revision"]),
        proposed={
            "doc_name": doc_name,
            "reason": decision.reason,
            "candidates": decision.candidates,
        },
        now=now,
    )


def _strip_completed_event_payload(payload: dict[str, Any], ev_type: str) -> dict[str, Any]:
    if ev_type == "turn_completed":
        return {
            "conversation_id": payload.get("conversation_id"),
            "message_id": payload.get("message_id"),
            "task_id": payload.get("task_id"),
            "released": True,
        }
    return {
        "memory_id": payload.get("memory_id"),
        "asset_id": payload.get("asset_id"),
        "new_version_id": payload.get("new_version_id"),
        "released": True,
    }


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
                    for fact in _extract_doc_facts(str(cite.get("name") or ""), str(cite.get("excerpt") or "")):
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

            released_payload = _strip_completed_event_payload(payload, ev_type)
            conn.execute(
                "UPDATE pa_maintenance_events SET status = 'done', payload_json = ?::jsonb, attempts = attempts + 1, processed_at = ? WHERE event_id = ?",
                (json.dumps(released_payload, ensure_ascii=False), now, ev_id),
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
        "SELECT * FROM pa_maintenance_actions WHERE COALESCE(resolution, '') != 'purged' ORDER BY created_at DESC, action_id ASC LIMIT ?",
        (max(1, min(100, limit)),),
    ).fetchall()
    return {"items": [_project_action(r) for r in rows]}


def undo_action(conn, action_id: str) -> dict[str, Any]:
    now = store.now_iso_us()
    with conn:
        act_pre = conn.execute("SELECT memory_id, resolution FROM pa_maintenance_actions WHERE action_id = ?", (action_id,)).fetchone()
        if act_pre is None:
            raise PaError(404, "action_not_found", "自动维护记录不存在")
        if act_pre["resolution"] == "purged":
            raise PaError(409, "memory_purged", "对应记忆已彻底删除，历史操作不可再恢复或撤销")

        mrow = (
            conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (act_pre["memory_id"],)).fetchone()
            if act_pre["memory_id"]
            else None
        )
        act = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ? FOR UPDATE", (action_id,)).fetchone()
        if act is None:
            raise PaError(404, "action_not_found", "自动维护记录不存在")
        if act["resolution"] == "purged":
            raise PaError(409, "memory_purged", "对应记忆已彻底删除，历史操作不可再恢复或撤销")
        if bool(act["undone"]):
            return _project_action(act)

        ev_key: str | None = None
        if act["event_id"]:
            ev = conn.execute("SELECT event_key FROM pa_maintenance_events WHERE event_id = ?", (act["event_id"],)).fetchone()
            ev_key = ev["event_key"] if ev else None

        mid = act["memory_id"]
        if mid:
            if mrow is None or mrow["status"] == "deleted":
                raise PaError(409, "memory_purged", "对应记忆已删除或不存在，无法执行撤销")

            if act["action_type"] == "created":
                digest = memories.compute_suppression_digest(str(mrow["norm_key"] or ""))
                conn.execute(
                    "UPDATE pa_memories SET status = 'deleted', deleted_at = ?, updated_by = 'user', updated_at = ? WHERE memory_id = ?",
                    (now, now, mid),
                )
                conn.execute(
                    "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed_norm_key, suppressed, created_at) VALUES (?, ?, 'undo_auto_create', 'user', '用户撤销自动记忆', ?, ?, TRUE, ?)",
                    (_uid("pamev"), mid, ev_key, digest, now),
                )
            elif act["action_type"] == "updated" and act["before_content"] is not None:
                if act["after_revision"] is not None and int(mrow["current_revision"]) != int(act["after_revision"]):
                    raise PaError(
                        409,
                        "revision_conflict",
                        "该记忆后续已有新的编辑，请刷新最新内容后手动处理",
                        extra={"latest": memories._project_summary(conn, mrow)},  # noqa: SLF001
                    )
                next_rev = int(mrow["current_revision"]) + 1
                before_text = str(act["before_content"])
                norm_key = memories.normalize_memory_key(
                    mrow["category"], mrow["scope_type"], mrow["scope_task_id"], mrow["scope_topic"], before_text
                )
                use_cases = (
                    json.loads(mrow["use_cases_json"])
                    if isinstance(mrow["use_cases_json"], str)
                    else list(mrow["use_cases_json"] or [])
                )
                search_text = memories._build_search_text(mrow["title"], before_text, mrow["scope_topic"], " ".join(use_cases))  # noqa: SLF001
                conn.execute(
                    "UPDATE pa_memories SET content = ?, norm_key = ?, current_revision = ?, user_edited = TRUE, auto_override_paused = TRUE, updated_by = 'user', search_text = ?, updated_at = ? WHERE memory_id = ?",
                    (before_text, norm_key, next_rev, search_text, now, mid),
                )
                conn.execute(
                    "INSERT INTO pa_memory_versions (version_id, memory_id, revision, title, content, scope_type, scope_task_id, scope_topic, why_remembered, change_reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '撤销自动更新', 'user', ?)",
                    (_uid("pamver"), mid, next_rev, mrow["title"], before_text, mrow["scope_type"], mrow["scope_task_id"], mrow["scope_topic"], mrow["why_remembered"], now),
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
        act_pre = conn.execute("SELECT memory_id, action_type, resolution FROM pa_maintenance_actions WHERE action_id = ?", (action_id,)).fetchone()
        if act_pre is None or act_pre["action_type"] != "conflict":
            raise PaError(404, "conflict_not_found", "冲突条目不存在")
        if act_pre["resolution"] == "purged":
            raise PaError(409, "memory_purged", "对应记忆已彻底删除，冲突记录不可再仲裁")

        mrow = (
            conn.execute("SELECT * FROM pa_memories WHERE memory_id = ? FOR UPDATE", (act_pre["memory_id"],)).fetchone()
            if act_pre["memory_id"]
            else None
        )
        act = conn.execute("SELECT * FROM pa_maintenance_actions WHERE action_id = ? FOR UPDATE", (action_id,)).fetchone()
        if act is None or act["action_type"] != "conflict":
            raise PaError(404, "conflict_not_found", "冲突条目不存在")
        if act["resolution"] == "purged":
            raise PaError(409, "memory_purged", "对应记忆已彻底删除，冲突记录不可再仲裁")
        if act["resolution"] == "superseded_by_newer_version":
            raise PaError(409, "source_version_stale", "原件已继续更新至更高版本，请重新执行“检查来源更新”后处理")
        if bool(act["resolved"]):
            return _project_action(act)

        proposed = _json_dict(act["proposed_json"])
        mid = act["memory_id"]
        if mid and (mrow is None or mrow["status"] == "deleted"):
            raise PaError(409, "memory_purged", "对应记忆已被删除或清理，无法继续仲裁")

        if req.choice in ("adopt_new", "save_separate") and proposed.get("new_ref"):
            vcheck = evidence.verify_references(conn, [clean_ref_dict(proposed["new_ref"])], None)
            vitems = vcheck.get("items") or []
            if not vitems or vitems[0].get("state") not in ("current", "pending"):
                conn.execute(
                    "UPDATE pa_maintenance_actions SET resolved = TRUE, resolution = 'superseded_by_newer_version', resolved_at = ? WHERE action_id = ?",
                    (now, action_id),
                )
                raise PaError(409, "source_version_stale", "原件已继续更新至更高版本，请重新执行“检查来源更新”后处理")

        if req.choice == "adopt_new" and mid and proposed.get("after_content"):
            assert mrow is not None
            if act["before_revision"] is not None and int(mrow["current_revision"]) != int(act["before_revision"]):
                raise PaError(
                    409,
                    "revision_conflict",
                    "你在冲突产生后已修改过这条记忆，请刷新最新内容后再决定",
                    extra={"latest": memories._project_summary(conn, mrow)},  # noqa: SLF001
                )
            updated_mem = memories.update_memory(
                conn,
                mid,
                UpdateMemoryRequest(
                    base_revision=int(mrow["current_revision"]),
                    content=str(proposed["after_content"]),
                    change_reason=f"人工选择采用《{proposed.get('doc_name', '新版资料')}》新版",
                    actor="user",
                ),
            )
            if proposed.get("new_ref"):
                new_ref = clean_ref_dict(proposed["new_ref"])
                asset_id = new_ref["asset_id"]
                conn.execute(
                    "UPDATE pa_memory_sources SET state = 'superseded' WHERE memory_id = ? AND asset_id = ? AND state != 'superseded'",
                    (mid, asset_id),
                )
                conn.execute(
                    """
                    INSERT INTO pa_memory_sources (
                        memory_source_id, memory_id, revision, source_kind,
                        ref_json, quote_hash, source_id, location_id, asset_id, version_id,
                        doc_name, excerpt, heading_context, local_only, state, source_event_key, created_at
                    ) VALUES (?, ?, ?, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)
                    """,
                    (
                        _uid("pamsrc"),
                        mid,
                        int(updated_mem["current_revision"]),
                        json.dumps(new_ref, ensure_ascii=False),
                        new_ref["quote_hash"],
                        new_ref["source_id"],
                        new_ref["location_id"],
                        asset_id,
                        new_ref["version_id"],
                        proposed.get("doc_name"),
                        str(proposed.get("new_excerpt") or "")[:400],
                        str(proposed.get("heading_context") or ""),
                        memories._source_local_only(conn, new_ref["source_id"], asset_id),  # noqa: SLF001
                        f"resolve:{action_id}",
                        now,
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


def run_v17_upgrade_repair(conn) -> dict[str, int]:
    """Schema v16 -> v17 幂等存量修复：清理已彻删衍生残留、迁移明文抑制键、核验历史误改摘记。"""
    now = store.now_iso_us()
    stats = {
        "hashed_suppression_keys": 0,
        "purged_memories_cleaned": 0,
        "released_queue_events": 0,
        "reverified_notes": 0,
        "repaired_misupdated_notes": 0,
        "flagged_needs_review_notes": 0,
        "unattributable_actions": 0,
    }

    # 1) 迁移旧明文 suppressed_norm_key -> sha256:v1:<hex>，并清除遗留原因文本
    ev_rows = conn.execute(
        "SELECT event_id, suppressed_norm_key, event_type, reason FROM pa_memory_events"
        " WHERE suppressed = TRUE OR event_type IN ('purge', 'purge_suppress_key', 'forget', 'undo_auto_create')"
    ).fetchall()
    for er in ev_rows:
        raw_snk = str(er["suppressed_norm_key"] or "")
        hashed = memories.compute_suppression_digest(raw_snk) if raw_snk else None
        needs_reason_clean = er["event_type"] in ("purge", "purge_suppress_key", "forget") and "：" in str(er["reason"] or "")
        if (hashed and hashed != raw_snk) or needs_reason_clean:
            conn.execute(
                "UPDATE pa_memory_events SET suppressed_norm_key = ?, reason = CASE WHEN ? THEN '已清理历史记录' ELSE reason END WHERE event_id = ?",
                (hashed, needs_reason_clean, er["event_id"]),
            )
            if hashed and hashed != raw_snk:
                stats["hashed_suppression_keys"] += 1

    # 2) 按 purge 记录及孤立 action 回溯并清除已彻删记忆的衍生残留
    purged_mids: set[str] = set()
    for r in conn.execute(
        "SELECT DISTINCT memory_id FROM pa_memory_events WHERE event_type IN ('purge', 'purge_suppress_key') AND memory_id IS NOT NULL"
    ).fetchall():
        purged_mids.add(str(r["memory_id"]))
    for r in conn.execute(
        "SELECT DISTINCT a.memory_id FROM pa_maintenance_actions a"
        " LEFT JOIN pa_memories m ON m.memory_id = a.memory_id"
        " WHERE a.memory_id IS NOT NULL AND m.memory_id IS NULL"
    ).fetchall():
        purged_mids.add(str(r["memory_id"]))

    for mid in sorted(purged_mids):
        exists = conn.execute("SELECT 1 FROM pa_memories WHERE memory_id = ?", (mid,)).fetchone()
        if exists is not None:
            continue
        memories.cleanup_purged_memory_derivatives(
            conn,
            memory_id=mid,
            insert_purge_event=False,
            now=now,
        )
        stats["purged_memories_cleaned"] += 1

    unattr_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM pa_maintenance_actions WHERE memory_id IS NULL AND COALESCE(resolution, '') != 'purged'"
    ).fetchone()
    stats["unattributable_actions"] = int(unattr_row["cnt"] if unattr_row else 0)

    # 3) 释放已完成但仍保留正文负载的历史维护队列事件
    for ev in conn.execute("SELECT event_id, event_type, payload_json FROM pa_maintenance_events WHERE status != 'pending'").fetchall():
        payload = _json_dict(ev["payload_json"])
        if payload.get("user_text") or payload.get("citations") or payload.get("new_excerpt"):
            stripped = _strip_completed_event_payload(payload, str(ev["event_type"]))
            conn.execute(
                "UPDATE pa_maintenance_events SET payload_json = ?::jsonb WHERE event_id = ?",
                (json.dumps(stripped, ensure_ascii=False), ev["event_id"]),
            )
            stats["released_queue_events"] += 1

    # 4) 核验 v0.10.0 自动升级过的未锁定 source_note：纠错或转待复核（绝不改动用户决定）
    auto_updated_rows = conn.execute(
        """
        SELECT * FROM pa_memories
        WHERE category = 'source_note'
          AND status IN ('active', 'needs_review')
          AND current_revision >= 2
          AND locked = FALSE
          AND user_edited = FALSE
          AND auto_override_paused = FALSE
          AND user_confirmed = FALSE
        ORDER BY updated_at ASC
        """
    ).fetchall()
    for row in auto_updated_rows:
        mid = str(row["memory_id"])
        v1 = conn.execute(
            "SELECT content FROM pa_memory_versions WHERE memory_id = ? AND revision = 1",
            (mid,),
        ).fetchone()
        if v1 is None:
            continue
        cur_src = conn.execute(
            "SELECT * FROM pa_memory_sources WHERE memory_id = ? AND source_kind = 'document_ref' ORDER BY revision DESC, created_at DESC LIMIT 1",
            (mid,),
        ).fetchone()
        v1_src = conn.execute(
            "SELECT * FROM pa_memory_sources WHERE memory_id = ? AND source_kind = 'document_ref' ORDER BY revision ASC, created_at ASC LIMIT 1",
            (mid,),
        ).fetchone()
        src_for_asset = cur_src or v1_src
        if src_for_asset is None or not src_for_asset["asset_id"]:
            continue

        asset_id = str(src_for_asset["asset_id"])
        cv = conn.execute(
            "SELECT version_id, mtime_ns FROM content_versions WHERE asset_id = ? AND is_current = 1 AND state = 'confirmed' LIMIT 1",
            (asset_id,),
        ).fetchone()
        al = conn.execute(
            "SELECT source_id, location_id, mtime_ns FROM asset_locations WHERE asset_id = ? AND selected = 1 AND availability = 'AVAILABLE' LIMIT 1",
            (asset_id,),
        ).fetchone()
        if cv is None or al is None:
            continue
        if int(al["mtime_ns"]) > int(cv["mtime_ns"]):
            conn.execute(
                "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = 'file_modified_unindexed', updated_at = ? WHERE memory_id = ?",
                (now, mid),
            )
            stats["flagged_needs_review_notes"] += 1
            continue

        cur_ver_id = str(cv["version_id"])
        new_chunks = _load_chunks_for_version(conn, version_id=cur_ver_id, asset_id=asset_id)
        if not new_chunks:
            continue

        doc_name = str(src_for_asset["doc_name"] or "原件")
        old_ver_id = str((v1_src["version_id"] if v1_src else None) or "")
        old_ref = _json_dict(v1_src["ref_json"]) if v1_src else None
        tracked = _load_tracked_for_memory(
            conn,
            mem_row=row,
            old_version_id=old_ver_id or None,
            asset_id=asset_id,
            doc_name=doc_name,
            old_ref=old_ref,
            old_excerpt=str((v1_src["excerpt"] if v1_src else "") or ""),
            override_content=str(v1["content"]),
        )
        candidates, scan_complete = rule_matcher.extract_rules_from_chunks(
            new_chunks,
            doc_name=doc_name,
            is_injection_fn=contains_prompt_injection,
        )
        decision = rule_matcher.match_tracked_rule(tracked, candidates, scan_complete=scan_complete)
        stats["reverified_notes"] += 1

        if decision.outcome in ("unchanged", "unique_update") and decision.matched is not None:
            matched = decision.matched
            if row["content"].strip() != matched.rule_text.strip():
                new_ref, matched_excerpt = _build_chunk_ref(
                    source_id=str(al["source_id"]),
                    location_id=str(al["location_id"]),
                    asset_id=asset_id,
                    version_id=cur_ver_id,
                    chunk_id=matched.chunk_id,
                    norm_chunk_text=matched.norm_chunk_text,
                    start=matched.span_start,
                    end=matched.span_end,
                )
                next_rev = int(row["current_revision"]) + 1
                topic = str(row["scope_topic"] or matched.project_entity or doc_name.rsplit(".", 1)[0])
                next_title = f"{topic}摘记：{matched.rule_text[:20]}" + ("…" if len(matched.rule_text) > 20 else "")
                norm_key = memories.normalize_memory_key(
                    "source_note", row["scope_type"], row["scope_task_id"], row["scope_topic"], matched.rule_text
                )
                use_cases = memories._json_list(row["use_cases_json"])  # noqa: SLF001
                search_text = memories._build_search_text(next_title, matched.rule_text, row["scope_topic"], " ".join(use_cases))  # noqa: SLF001
                conn.execute(
                    "UPDATE pa_memories SET title = ?, content = ?, norm_key = ?, status = 'active', current_revision = ?, updated_by = 'agent', search_text = ?, last_verified_at = ?, verify_state = 'current', verify_reason = NULL, updated_at = ? WHERE memory_id = ?",
                    (next_title, matched.rule_text, norm_key, next_rev, search_text, now, now, mid),
                )
                conn.execute(
                    "INSERT INTO pa_memory_versions (version_id, memory_id, revision, title, content, scope_type, scope_task_id, scope_topic, why_remembered, change_reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'v17迁移重新对齐原规则', 'agent', ?)",
                    (_uid("pamver"), mid, next_rev, next_title, matched.rule_text, row["scope_type"], row["scope_task_id"], row["scope_topic"], row["why_remembered"], now),
                )
                conn.execute(
                    "UPDATE pa_memory_sources SET state = 'superseded' WHERE memory_id = ? AND asset_id = ? AND state != 'superseded'",
                    (mid, asset_id),
                )
                conn.execute(
                    "INSERT INTO pa_memory_sources (memory_source_id, memory_id, revision, source_kind, ref_json, quote_hash, source_id, location_id, asset_id, version_id, doc_name, excerpt, local_only, state, source_event_key, created_at) VALUES (?, ?, ?, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?)",
                    (
                        _uid("pamsrc"),
                        mid,
                        next_rev,
                        json.dumps(new_ref, ensure_ascii=False),
                        new_ref["quote_hash"],
                        new_ref["source_id"],
                        new_ref["location_id"],
                        asset_id,
                        cur_ver_id,
                        doc_name,
                        matched_excerpt[:400],
                        memories._source_local_only(conn, new_ref["source_id"], asset_id),  # noqa: SLF001
                        f"v17repair:{mid}:{cur_ver_id}",
                        now,
                    ),
                )
                stats["repaired_misupdated_notes"] += 1
        elif decision.outcome in ("no_match", "ambiguous", "insufficient_evidence"):
            # 若历史上误升级到错误的规则（v1 != current），无法继续按 current 信任 -> 恢复待复核态
            conn.execute(
                "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = ?, last_verified_at = ?, updated_at = ? WHERE memory_id = ?",
                (decision.reason, now, now, mid),
            )
            stats["flagged_needs_review_notes"] += 1

    store.log_event(
        conn,
        "pa_v17_repair",
        None,
        detail=(
            f"hashed={stats['hashed_suppression_keys']},purged={stats['purged_memories_cleaned']},"
            f"queue={stats['released_queue_events']},reverified={stats['reverified_notes']},"
            f"repaired={stats['repaired_misupdated_notes']},needs_review={stats['flagged_needs_review_notes']},"
            f"unattr={stats['unattributable_actions']}"
        ),
        outcome="ok",
    )
    return stats


def revalidate_pending_conflicts(conn) -> dict[str, int]:
    """Schema v17 -> v18 幂等重核：用当前规则匹配器复核未仲裁冲突提案。

    动作反转、指标范围或适用对象变化的提案在新规则下不得再被“采用新版”，
    改为已失效并让对应摘记进入待复核；用户已锁定的原值与原引用保持不变。
    """
    now = store.now_iso_us()
    stats = {"rechecked": 0, "invalidated": 0}
    rows = conn.execute(
        """
        SELECT a.action_id, a.memory_id, a.before_content, a.proposed_json
        FROM pa_maintenance_actions a
        JOIN pa_memories m ON m.memory_id = a.memory_id
        WHERE a.action_type = 'conflict' AND a.resolved = FALSE AND a.undone = FALSE
          AND COALESCE(a.resolution, '') != 'purged'
          AND m.status IN ('active', 'needs_review')
        ORDER BY a.created_at ASC
        """
    ).fetchall()
    for r in rows:
        proposed = _json_dict(r["proposed_json"])
        new_ref = proposed.get("new_ref") or {}
        new_ver_id = str(proposed.get("new_version_id") or new_ref.get("version_id") or "")
        asset_id = str(new_ref.get("asset_id") or "")
        if not new_ver_id or not asset_id:
            continue
        stats["rechecked"] += 1
        cv = conn.execute(
            "SELECT version_id FROM content_versions WHERE asset_id = ? AND is_current = 1 AND state = 'confirmed' LIMIT 1",
            (asset_id,),
        ).fetchone()
        # 已被更高版本替代的提案沿用现有 source_version_stale 拒绝逻辑，不在此重复处理
        if cv is None or str(cv["version_id"]) != new_ver_id:
            continue
        new_chunks = _load_chunks_for_version(conn, version_id=new_ver_id, asset_id=asset_id)
        if not new_chunks:
            continue
        mem = conn.execute("SELECT * FROM pa_memories WHERE memory_id = ?", (r["memory_id"],)).fetchone()
        if mem is None or mem["status"] in ("deleted", "archived"):
            continue
        src_row = conn.execute(
            "SELECT * FROM pa_memory_sources WHERE memory_id = ? AND asset_id = ? AND source_kind = 'document_ref'"
            " AND state != 'superseded' ORDER BY revision DESC, created_at DESC LIMIT 1",
            (mem["memory_id"], asset_id),
        ).fetchone()
        doc_name = str(proposed.get("doc_name") or (src_row["doc_name"] if src_row else None) or "原件")
        tracked = _load_tracked_for_memory(
            conn,
            mem_row=mem,
            old_version_id=str(src_row["version_id"]) if src_row else None,
            asset_id=asset_id,
            doc_name=doc_name,
            old_ref=_json_dict(src_row["ref_json"]) if src_row else None,
            old_excerpt=str(src_row["excerpt"] if src_row else ""),
            old_heading_context=str((src_row["heading_context"] if src_row else "") or ""),
        )
        candidates, scan_complete = rule_matcher.extract_rules_from_chunks(
            new_chunks, doc_name=doc_name, is_injection_fn=contains_prompt_injection
        )
        decision = rule_matcher.match_tracked_rule(tracked, candidates, scan_complete=scan_complete)
        if decision.outcome in ("unchanged", "unique_update"):
            continue
        conn.execute(
            "UPDATE pa_maintenance_actions SET resolved = TRUE, resolution = 'invalidated_by_rule_recheck', resolved_at = ?"
            " WHERE action_id = ? AND resolved = FALSE",
            (now, r["action_id"]),
        )
        if mem["category"] == "source_note":
            conn.execute(
                "UPDATE pa_memories SET status = 'needs_review', verify_state = 'changed', verify_reason = ?,"
                " last_verified_at = ?, updated_at = ? WHERE memory_id = ?",
                (decision.reason, now, now, mem["memory_id"]),
            )
        else:
            conn.execute(
                "UPDATE pa_memories SET verify_state = 'changed', verify_reason = ?, last_verified_at = ?, updated_at = ?"
                " WHERE memory_id = ?",
                (decision.reason, now, now, mem["memory_id"]),
            )
        stats["invalidated"] += 1
    if stats["rechecked"]:
        store.log_event(
            conn, "pa_v18_conflict_recheck", None,
            detail=f"rechecked={stats['rechecked']},invalidated={stats['invalidated']}", outcome="ok",
        )
    return stats
