"""Personal Agent 历史消息/引用/记忆实时复核与上下文加载（v0.13 拆分自 conversations.py）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from .. import store
from . import evidence, memories, resume
from .conversation_delivery import _format_recalled_memory_lines
from .conversation_models import MAX_HISTORY_TURNS, clean_ref_dict
from .conversation_retrieval import _strip_explicit_scope_prefix
from .conversation_store import (
    _json_dict,
    _json_list,
    _project_citation_row,
    _project_conversation,
    _require_conversation,
    recover_orphaned_turns,
    traces_by_message_ids,
)
from .models import PaError

def _check_message_memories(conn, stored_mems: list[Any]) -> dict[str, Any]:
    """核验历史消息中缓存的召回记忆是否仍为同一有效修订；供投影、上下文与重放共用。"""
    items = [m for m in (stored_mems or []) if isinstance(m, dict)]
    if not items:
        return {"valid": [], "stale_any": False, "stale_used": False}
    ids = list({str(m.get("memory_id") or "") for m in items if m.get("memory_id")})
    rows = {}
    if ids:
        for r in conn.execute("SELECT * FROM pa_memories WHERE memory_id = ANY(?)", (ids,)).fetchall():
            rows[str(r["memory_id"])] = r
    valid: list[dict[str, Any]] = []
    stale_any = False
    stale_used = False
    for item in items:
        mid = str(item.get("memory_id") or "")
        row = rows.get(mid)
        if row is None or str(row["status"]) != "active":
            stale_any = True
            if item.get("used"):
                stale_used = True
            continue
        try:
            checked_row, _, checked_local_only = memories._sync_live_verification(conn, row)  # noqa: SLF001
        except Exception:
            # 复核异常时保守视为失效（fail-closed），避免缓存正文继续透出
            stale_any = True
            if item.get("used"):
                stale_used = True
            continue
        if str(checked_row["status"]) != "active":
            stale_any = True
            if item.get("used"):
                stale_used = True
            continue
        changed = False
        if item.get("revision") is not None and int(item.get("revision")) != int(checked_row["current_revision"]):
            changed = True
        if item.get("content") is not None and str(item.get("content")) != str(checked_row["content"]):
            changed = True
        if item.get("title") is not None and str(item.get("title")) != str(checked_row["title"]):
            changed = True
        if item.get("verify_state") is not None and str(item.get("verify_state")) != str(checked_row["verify_state"]):
            changed = True
        if item.get("user_confirmed") is not None and bool(item.get("user_confirmed")) != bool(checked_row["user_confirmed"]):
            changed = True
        if item.get("scope_type") is not None and str(item.get("scope_type")) != str(checked_row["scope_type"]):
            changed = True
        if item.get("category") is not None and str(item.get("category")) != str(checked_row["category"]):
            changed = True
        if item.get("local_only") is not None and bool(item.get("local_only")) != bool(checked_local_only):
            changed = True
        if changed:
            stale_any = True
            if item.get("used"):
                stale_used = True
            continue
        valid.append(item)
    return {"valid": valid, "stale_any": stale_any, "stale_used": stale_used}


def _sync_memory_blocks(blocks: list[dict[str, Any]], mems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按仍有效的记忆重建或移除 recalled_memories 展示块，不保留已删/已改写的旧卡片正文。"""
    out: list[dict[str, Any]] = []
    inserted = False
    for blk in blocks:
        if not isinstance(blk, dict):
            continue
        subtype = blk.get("block_subtype")
        label = str(blk.get("label") or "")
        if subtype == "recalled_memories" or label.startswith("个人记忆"):
            if mems and not inserted:
                copy = dict(blk)
                copy["block_subtype"] = "recalled_memories"
                copy["memory_ids"] = [m["memory_id"] for m in mems]
                copy["content"] = "\n".join(_format_recalled_memory_lines(mems))
                out.append(copy)
                inserted = True
            continue
        out.append(blk)
    if mems and not inserted:
        out.insert(0, {
            "kind": "progress",
            "block_subtype": "recalled_memories",
            "memory_ids": [m["memory_id"] for m in mems],
            "label": "个人记忆（跨会话参考，点击可查详情）",
            "content": "\n".join(_format_recalled_memory_lines(mems)),
            "citations": [],
        })
    return out


def _reverify_and_project_message(conn, msg_row, cite_rows: list[Any]) -> dict[str, Any]:
    blocks = _json_list(msg_row["blocks_json"])
    gaps = _json_list(msg_row["gaps_json"])
    invalidated = _json_list(msg_row["invalidated_json"])
    scope = _json_dict(msg_row["scope_json"]) or {"source_id": None, "source_label": "全部知识库"}
    dep_refs = _json_list(msg_row["dependency_refs_json"])
    msg_status = str(msg_row["status"])
    msg_mode = str(msg_row["mode"] or "local")
    projected_content = str(msg_row["content"] or "")
    row_keys_all = set(msg_row.keys())
    stored_memories = _json_list(msg_row["memories_json"]) if "memories_json" in row_keys_all else []

    # 记忆依赖复核：被编辑/删除/撤出的记忆不得继续以旧卡片、冲突提示或旧模型建议出现
    if msg_row["role"] == "assistant" and stored_memories:
        mem_chk = _check_message_memories(conn, stored_memories)
        if mem_chk["stale_any"]:
            now_mem = store.now_iso_us()
            stored_memories = mem_chk["valid"]
            blocks = _sync_memory_blocks(blocks, stored_memories)
            stale_decision_notice = any(
                isinstance(b, dict)
                and b.get("kind") == "notice"
                and str(b.get("label") or "").startswith("历史决定存在冲突")
                for b in blocks
            )
            if mem_chk["stale_used"] or stale_decision_notice:
                blocks = [
                    b for b in blocks
                    if not (
                        isinstance(b, dict)
                        and (
                            b.get("kind") in {"suggestion", "inference"}
                            or (
                                b.get("kind") == "notice"
                                and str(b.get("label") or "").startswith("历史决定存在冲突")
                            )
                        )
                    )
                ]
                gaps = []
                if not any(isinstance(b, dict) and b.get("label") == "相关记忆已变化" for b in blocks):
                    blocks.append({
                        "kind": "notice",
                        "label": "相关记忆已变化",
                        "content": "相关记忆已更新或删除，原模型建议已失效，请以原文依据为准。",
                        "citations": [],
                    })
                msg_mode = "local"
            else:
                # 若未标 used 但 notice 文本中引用了已失效记忆正文，同样移除以避免残留
                blocks = [
                    b for b in blocks
                    if not (
                        isinstance(b, dict)
                        and b.get("kind") == "notice"
                        and str(b.get("label") or "").startswith("历史决定")
                        and "未注明批次" in str(b.get("content") or "")
                    )
                ]
            new_content = "\n".join(str(b.get("content") or "") for b in blocks if isinstance(b, dict) and b.get("content"))
            if not new_content:
                new_content = "相关记忆已变化，原回答已失效，请重新提问。"
            projected_content = new_content
            with conn:
                conn.execute(
                    "UPDATE pa_messages SET mode = ?, content = ?, blocks_json = ?, memories_json = ?, gaps_json = ?, updated_at = ?"
                    " WHERE message_id = ?",
                    (msg_mode, new_content, Jsonb(blocks), Jsonb(stored_memories), Jsonb(gaps), now_mem, msg_row["message_id"]),
                )

    # 仅对已完成的助手消息的现行引用/依赖做实时核验；若任一依赖已非 current，撤回失效文本
    projected_citations: list[dict[str, Any]] = []
    if msg_row["role"] == "assistant" and msg_status == "completed" and (cite_rows or dep_refs):
        refs_to_check: list[dict[str, Any]] = []
        idx_map: dict[tuple[Any, ...], int] = {}
        for r in dep_refs:
            cr = clean_ref_dict(r)
            ident = evidence.ref_identity(cr)
            if ident not in idx_map:
                idx_map[ident] = len(refs_to_check)
                refs_to_check.append(cr)
        for cr_row in cite_rows:
            if cr_row["state"] != "current":
                continue
            cr = clean_ref_dict({
                "source_id": cr_row["source_id"],
                "location_id": cr_row["location_id"],
                "asset_id": cr_row["asset_id"],
                "version_id": cr_row["version_id"],
                "chunk_id": cr_row["chunk_id"],
                "start": cr_row["span_start"],
                "end": cr_row["span_end"],
                "normalization": cr_row["normalization"],
                "quote_hash": cr_row["quote_hash"],
            })
            ident = evidence.ref_identity(cr)
            if ident not in idx_map:
                idx_map[ident] = len(refs_to_check)
                refs_to_check.append(cr)

        if refs_to_check:
            rev = evidence.verify_references(conn, refs_to_check, scope.get("source_id"))
            items = rev.get("items") or []
            scope_broken = rev.get("scope_issue") is not None
            dep_drifted = scope_broken or len(items) != len(refs_to_check)
            by_ident: dict[tuple[Any, ...], dict[str, Any]] = {}
            for sent_ref, v_item in zip(refs_to_check, items):
                by_ident[evidence.ref_identity(sent_ref)] = v_item

            for r in dep_refs:
                v_it = by_ident.get(evidence.ref_identity(clean_ref_dict(r)))
                if not v_it or v_it.get("state") != "current":
                    dep_drifted = True

            now = store.now_iso_us()
            cite_drifted = False
            for cr_row in cite_rows:
                ident = evidence.ref_identity(clean_ref_dict({
                    "source_id": cr_row["source_id"],
                    "location_id": cr_row["location_id"],
                    "asset_id": cr_row["asset_id"],
                    "version_id": cr_row["version_id"],
                    "chunk_id": cr_row["chunk_id"],
                    "start": cr_row["span_start"],
                    "end": cr_row["span_end"],
                    "normalization": cr_row["normalization"],
                    "quote_hash": cr_row["quote_hash"],
                }))
                v_it = by_ident.get(ident)
                new_state = str((v_it or {}).get("state") or ("unavailable" if scope_broken else cr_row["state"]))
                if cr_row["state"] == "current" and new_state != "current":
                    cite_drifted = True
                    reason = (v_it or {}).get("reason") or "unavailable"
                    with conn:
                        conn.execute(
                            "UPDATE pa_message_citations SET state = ?, reason = ?, excerpt = '', model_selected = FALSE"
                            " WHERE citation_id = ?",
                            (new_state, reason, cr_row["citation_id"]),
                        )
                    invalidated.append({
                        "n": int(cr_row["n"]),
                        "name": cr_row["doc_name"],
                        "state": new_state,
                        "reason": reason,
                        "notice": "来源已变化，重新查找",
                    })
                    d_copy = dict(cr_row)
                    d_copy["state"] = new_state
                    d_copy["reason"] = reason
                    d_copy["excerpt"] = ""
                    d_copy["model_selected"] = False
                    projected_citations.append(_project_citation_row(d_copy, include_excerpt=False))
                else:
                    projected_citations.append(_project_citation_row(cr_row))

            if dep_drifted or cite_drifted:
                msg_status = "invalidated"
                safe_blocks = [
                    b for b in blocks if b.get("kind") in {"progress"}
                ]
                safe_blocks.append({
                    "kind": "notice",
                    "label": "来源已变化",
                    "content": "来源已变化，重新查找以获取最新有效依据。",
                    "citations": [],
                })
                blocks = safe_blocks
                gaps = []
                safe_content = "来源已变化，重新查找以获取最新有效依据。"
                projected_content = safe_content
                with conn:
                    conn.execute(
                        "UPDATE pa_messages SET status = 'invalidated', mode = 'local', content = ?,"
                        " blocks_json = ?, gaps_json = ?, invalidated_json = ?, updated_at = ?"
                        " WHERE message_id = ?",
                        (safe_content, Jsonb(blocks), Jsonb([]), Jsonb(invalidated), now, msg_row["message_id"]),
                    )
                    conn.execute(
                        "UPDATE pa_message_citations SET model_selected = FALSE WHERE message_id = ?",
                        (msg_row["message_id"],),
                    )
                for c in projected_citations:
                    c["model_selected"] = False
                msg_mode = "local"
            else:
                pass
        else:
            projected_citations = [_project_citation_row(c) for c in cite_rows]
    else:
        projected_citations = [_project_citation_row(c) for c in cite_rows]
        if msg_status == "invalidated":
            blocks = [
                b for b in blocks if b.get("kind") in {"progress", "notice"}
            ] or [{
                "kind": "notice",
                "label": "来源已变化",
                "content": "来源已变化，重新查找以获取最新有效依据。",
                "citations": [],
            }]
            gaps = []

    row_keys = set(msg_row.keys())
    return {
        "message_id": msg_row["message_id"],
        "conversation_id": msg_row["conversation_id"],
        "seq": int(msg_row["seq"]),
        "role": msg_row["role"],
        "request_id": msg_row["request_id"],
        "reply_to_message_id": msg_row["reply_to_message_id"],
        "status": msg_status,
        "mode": msg_mode,
        "scope": scope,
        "content": projected_content,
        "blocks": blocks,
        "gaps": gaps,
        "clarification": _json_dict(msg_row["clarification_json"]),
        "citations": projected_citations,
        "invalidated_citations": invalidated,
        "memories": stored_memories,
        "used_memory_ids": [
            m["memory_id"] for m in stored_memories
            if isinstance(m, dict) and m.get("used") and m.get("memory_id")
        ],
        "created_memories": _json_list(msg_row["created_memories_json"]) if "created_memories_json" in row_keys else [],
        "maintenance_actions": [
            a for a in (_json_list(msg_row["maintenance_json"]) if "maintenance_json" in row_keys else [])
            if isinstance(a, dict) and a.get("resolution") != "purged"
        ],
        "stats": {
            "model_calls": int(msg_row["model_calls"] or 0),
            "retrieval_calls": int(msg_row["retrieval_calls"] or 0),
            "elapsed_ms": int(msg_row["elapsed_ms"] or 0),
        },
        "created_at": msg_row["created_at"],
        "updated_at": msg_row["updated_at"],
    }


def list_messages(
    conn,
    conversation_id: str,
    *,
    cursor: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    recover_orphaned_turns(conn, conversation_id=conversation_id)
    conv_row = _require_conversation(conn, conversation_id)
    conv_proj = _project_conversation(conn, conv_row)

    params: list[Any] = [conversation_id]
    cursor_clause = ""
    if cursor is not None and str(cursor).strip():
        try:
            cur_seq = int(str(cursor).strip())
        except ValueError as exc:
            raise PaError(400, "invalid_cursor", "无效的消息游标") from exc
        cursor_clause = " AND seq < ?"
        params.append(cur_seq)

    rows = conn.execute(
        f"SELECT * FROM pa_messages WHERE conversation_id = ?{cursor_clause}"
        " ORDER BY seq DESC LIMIT ?",
        [*params, limit + 1],
    ).fetchall()

    has_more = len(rows) > limit
    page_rows = list(reversed(rows[:limit]))
    mids = [r["message_id"] for r in page_rows]
    cites_by_mid: dict[str, list[Any]] = {mid: [] for mid in mids}
    if mids:
        crows = conn.execute(
            "SELECT * FROM pa_message_citations WHERE message_id = ANY(?)"
            " ORDER BY message_id, n ASC",
            (mids,),
        ).fetchall()
        for cr in crows:
            cites_by_mid.setdefault(cr["message_id"], []).append(cr)

    items = [
        _reverify_and_project_message(conn, mr, cites_by_mid.get(mr["message_id"], []))
        for mr in page_rows
    ]
    trace_summaries = traces_by_message_ids(
        conn, conversation_id,
        [str(mr["message_id"]) for mr in page_rows if mr["role"] == "assistant"],
    )
    for item in items:
        if item.get("role") == "assistant":
            summary = trace_summaries.get(str(item.get("message_id")))
            if summary is not None:
                item["trace_summary"] = summary
    next_cursor = str(page_rows[0]["seq"]) if has_more and page_rows else None
    return {
        "conversation": conv_proj,
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }


def review_citation(
    conn,
    conversation_id: str,
    message_id: str,
    n: int,
) -> dict[str, Any]:
    """在打开原文前按消息所属作用域与归属关系做实时核验；失效则即时撤回该消息的旧内容。"""
    _require_conversation(conn, conversation_id)
    msg_row = conn.execute(
        "SELECT * FROM pa_messages WHERE conversation_id = ? AND message_id = ?",
        (conversation_id, message_id),
    ).fetchone()
    if msg_row is None:
        raise PaError(404, "citation_not_found", "未找到对应的消息记录")

    crow = conn.execute(
        "SELECT * FROM pa_message_citations WHERE conversation_id = ? AND message_id = ? AND n = ?",
        (conversation_id, message_id, n),
    ).fetchone()
    if crow is None:
        raise PaError(404, "citation_not_found", "未找到对应的原文引用")

    scope = _json_dict(msg_row["scope_json"]) or {"source_id": None}
    ref = clean_ref_dict({
        "source_id": crow["source_id"],
        "location_id": crow["location_id"],
        "asset_id": crow["asset_id"],
        "version_id": crow["version_id"],
        "chunk_id": crow["chunk_id"],
        "start": crow["span_start"],
        "end": crow["span_end"],
        "normalization": crow["normalization"],
        "quote_hash": crow["quote_hash"],
    })
    rev = evidence.verify_references(conn, [ref], scope.get("source_id"))
    items = rev.get("items") or []
    if len(items) != 1:
        return {
            "checked_at": rev["checked_at"],
            "state": "unavailable",
            "reason": "check_failed",
            "notice": "来源已变化，重新查找",
            "path": None,
            "snippet": None,
            "ref": ref,
        }

    v_item = items[0]
    v_state = str(v_item.get("state") or "unavailable")
    if v_state != "current":
        all_cites = conn.execute(
            "SELECT * FROM pa_message_citations WHERE message_id = ? ORDER BY n ASC",
            (message_id,),
        ).fetchall()
        _reverify_and_project_message(conn, msg_row, all_cites)
        return {
            "checked_at": rev["checked_at"],
            "state": v_state,
            "reason": v_item.get("reason") or "unavailable",
            "notice": "来源已变化，重新查找",
            "name": crow["doc_name"],
            "current_name": v_item.get("current_name"),
            "path": None,
            "snippet": None,
            "ref": ref,
        }

    return {
        "checked_at": rev["checked_at"],
        "state": "current",
        "reason": None,
        "notice": None,
        "name": v_item.get("name") or crow["doc_name"],
        "current_name": v_item.get("current_name") or crow["doc_name"],
        "ext": v_item.get("ext") or crow["ext"],
        "path": v_item.get("path"),
        "page": v_item.get("page"),
        "sheet": v_item.get("sheet"),
        "snippet": v_item.get("snippet") or crow["excerpt"],
        "ref": ref,
    }


def _load_existing_turn_message(conn, conversation_id: str, assistant_message_id: str) -> dict[str, Any]:
    msg_row = conn.execute(
        "SELECT * FROM pa_messages WHERE conversation_id = ? AND message_id = ?",
        (conversation_id, assistant_message_id),
    ).fetchone()
    if msg_row is None:
        raise PaError(404, "message_not_found", "幂等记录关联消息已不存在")
    crows = conn.execute(
        "SELECT * FROM pa_message_citations WHERE message_id = ? ORDER BY n ASC",
        (assistant_message_id,),
    ).fetchall()
    msg = _reverify_and_project_message(conn, msg_row, crows)
    summary = traces_by_message_ids(conn, conversation_id, [assistant_message_id]).get(
        str(assistant_message_id)
    )
    if summary is not None:
        msg["trace_summary"] = summary
    return msg


def _load_recent_valid_context(
    conn,
    conversation_id: str,
    *,
    exclude_request_id: str,
    reply_to_message_id: str | None,
    turn_source_id: str | None,
    user_seq: int,
) -> tuple[list[dict[str, str]], list[str], list[dict[str, Any]]]:
    """仅读取本会话近期完整未失效轮次及显式指代消息（不跨会话、不带入中断/失效内容）。"""
    rows = conn.execute(
        "SELECT message_id, seq, role, status, content, scope_json, blocks_json, memories_json, updated_at"
        " FROM pa_messages"
        " WHERE conversation_id = ? AND seq < ? AND status = 'completed' AND (request_id IS NULL OR request_id != ?)"
        " ORDER BY seq DESC LIMIT 12",
        (conversation_id, user_seq, exclude_request_id),
    ).fetchall()

    selected_rows = list(reversed(rows[: MAX_HISTORY_TURNS * 2]))
    if reply_to_message_id:
        ref_row = conn.execute(
            "SELECT message_id, seq, role, status, content, scope_json, blocks_json, memories_json, updated_at"
            " FROM pa_messages WHERE conversation_id = ? AND message_id = ? AND status = 'completed'",
            (conversation_id, reply_to_message_id),
        ).fetchone()
        if ref_row is not None and all(r["message_id"] != ref_row["message_id"] for r in selected_rows):
            selected_rows.insert(0, ref_row)

    recent_history: list[dict[str, str]] = []
    topic_hints: list[str] = []
    followup_refs: list[dict[str, Any]] = []

    assistant_ids = [r["message_id"] for r in selected_rows if r["role"] == "assistant"]
    cites_map: dict[str, list[Any]] = {}
    if assistant_ids:
        for cr in conn.execute(
            "SELECT * FROM pa_message_citations WHERE message_id = ANY(?) ORDER BY n ASC",
            (assistant_ids,),
        ).fetchall():
            cites_map.setdefault(cr["message_id"], []).append(cr)

    for r in selected_rows:
        if r["role"] == "user":
            txt = (r["content"] or "").strip()
            if txt:
                recent_history.append({"role": "user", "content": txt})
                clean_q = resume._strip_resume_filler(_strip_explicit_scope_prefix(txt))
                if len(clean_q) >= 2:
                    topic_hints.append(clean_q)
        else:
            # 历史消息依赖的记忆已被删除/改写，或当前轮限定的知识库排除了其来源时，
            # 不把旧模型回答带入后续上下文，避免文档衍生记忆经历史绕回。
            stored_mem_list = _json_list(r["memories_json"]) if "memories_json" in r.keys() else []
            if stored_mem_list:
                mem_chk = _check_message_memories(conn, stored_mem_list)
                if mem_chk["stale_any"]:
                    continue
                if turn_source_id and any(
                    isinstance(m, dict)
                    and m.get("memory_id")
                    and not memories.memory_allowed_in_source(conn, str(m["memory_id"]), turn_source_id)
                    for m in stored_mem_list
                ):
                    continue
            # 确认引用未全部失效且不跨显式收窄作用域才提取历史上下文
            crows = cites_map.get(r["message_id"], [])
            if crows:
                refs = [
                    clean_ref_dict({
                        "source_id": cr["source_id"],
                        "location_id": cr["location_id"],
                        "asset_id": cr["asset_id"],
                        "version_id": cr["version_id"],
                        "chunk_id": cr["chunk_id"],
                        "start": cr["span_start"],
                        "end": cr["span_end"],
                        "normalization": cr["normalization"],
                        "quote_hash": cr["quote_hash"],
                    })
                    for cr in crows
                ]
                ver = evidence.verify_references(conn, refs, turn_source_id)
                v_items = ver.get("items") or []
                if any(it.get("state") != "current" for it in v_items):
                    continue
                if r["message_id"] == reply_to_message_id or not followup_refs:
                    for cr, v_it in zip(crows, v_items):
                        if v_it.get("state") == "current" and v_it.get("snippet"):
                            followup_refs.append({
                                "origin": cr["origin"],
                                "name": Path(str(v_it.get("current_name") or cr["doc_name"])).name,
                                "ext": v_it.get("ext") or cr["ext"],
                                "source_id": cr["source_id"],
                                "source_label": cr["source_label"],
                                "page": v_it.get("page"),
                                "sheet": v_it.get("sheet"),
                                "snippet": str(v_it["snippet"])[:280],
                                "ref": clean_ref_dict(v_it["ref"]),
                                "also_in": _json_list(cr["also_in_json"]),
                            })
            blocks = _json_list(r["blocks_json"])
            summary_parts = [
                str(b.get("content") or "")
                for b in blocks
                if b.get("kind") in {"fact", "suggestion"} and b.get("content")
            ]
            non_mem_parts = [
                str(b.get("content") or "")
                for b in blocks
                if b.get("block_subtype") not in {"recalled_memories", "memory_created"}
                and not str(b.get("label") or "").startswith("个人记忆")
                and b.get("label") != "已记住到我的记忆"
                and b.get("content")
            ]
            txt = "；".join(summary_parts) or "；".join(non_mem_parts)
            if txt:
                recent_history.append({"role": "assistant", "content": txt[:260]})

    return recent_history, topic_hints[:4], followup_refs
