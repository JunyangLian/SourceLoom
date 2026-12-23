"""Personal Agent（Beta 5.1 / v0.13 架构瘦身）多对话门面与流式轮次协调器。

具体实现按职责拆分至：
- conversation_store：会话 CRUD、活动轮次锁、消息持久化与幂等生命周期；
- conversation_retrieval：单轮范围解析、查询抽取、跨库只读检索与本地边界推断；
- conversation_delivery：历史决定/现行规则分两问组装与受控模型合成核验；
- conversation_reverify：消息/引用/记忆实时失效复核与上下文加载。
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, Iterator

from psycopg.types.json import Jsonb

from .. import store
from . import agent_loop, evidence, grounding, maintenance, memories, resume, resume_model, tasks, understanding
from .conversation_delivery import (
    _CURRENT_RULE_QUESTION_RE,
    _assemble_turn_blocks,
    _handle_explicit_memory_command,
    _HISTORY_QUESTION_RE,
    _compact_compare,
    _decision_delivery_blocks,
    _format_recalled_memory_lines,
    _resolve_decision_revisions,
    _synthesize_conversation_model,
)
from .conversation_models import (
    MAX_CONVERSATION_CITATIONS,
    MAX_HISTORY_TURNS,
    ConfirmTurnRequest,
    CreateConversationRequest,
    TurnRequest,
    UpdateConversationRequest,
    clean_ref_dict,
    summarize_title,
)
from .conversation_retrieval import (
    _BOUNDARY_Q_RE,
    _COMPARATIVE_RULE_RE,
    _CONTAINER_ONLY_TRIGGER_RE,
    _EXPLICIT_LIB_SCOPE_RE,
    _HISTORY_NOISE_TAIL_RE,
    _LIB_CONTAINER_WORD_RE,
    _LIB_MULTI_COORD_RE,
    _PROGRESS_INTENT_RE,
    _QUERY_OBJECT_CUE_RE,
    _RECALL_OR_FOLLOWUP_RE,
    _ambiguous_material_clarification,
    _check_topic_switch,
    _classify_scope_clause,
    _extract_conversation_queries,
    _infer_boundary_local,
    _parse_turn_scope_restriction,
    _retrieve_cross_library,
    _strip_explicit_scope_prefix,
    _subject_tokens,
)
from .conversation_reverify import (
    _check_message_memories,
    _load_existing_turn_message,
    _load_recent_valid_context,
    _reverify_and_project_message,
    _sync_memory_blocks,
    list_messages,
    review_citation,
)
from .conversation_store import (
    _ACTIVE_LOCK,
    _ACTIVE_TURNS,
    _escape_like,
    _json_dict,
    _json_list,
    _next_msg_seq,
    _persist_assistant_message,
    _project_citation_row,
    _project_conversation,
    _project_pool_citation,
    _request_digest,
    _require_conversation,
    cancel_turn,
    create_conversation,
    delete_conversation,
    list_conversations,
    persist_turn_trace,
    pop_pending_plan,
    prepare_or_replay_turn,
    put_pending_plan,
    recover_orphaned_turns,
    update_conversation,
)
from .models import PaError

__all__ = [
    "MAX_CONVERSATION_CITATIONS",
    "MAX_HISTORY_TURNS",
    "CreateConversationRequest",
    "TurnRequest",
    "UpdateConversationRequest",
    "recover_orphaned_turns",
    "create_conversation",
    "list_conversations",
    "update_conversation",
    "delete_conversation",
    "list_messages",
    "review_citation",
    "cancel_turn",
    "prepare_or_replay_turn",
    "run_turn_events",
    "confirm_turn_events",
    "stream_prepared_turn",
]

def run_turn_events(
    conn,
    conversation_id: str,
    req: TurnRequest,
    *,
    budget: resume_model.ResumeBudget | None = None,
) -> Iterator[dict[str, Any]]:
    """执行一次对话轮次并以 SSE 事件字典序列输出（HTTP 请求外无数据库长事务）。"""
    prep_kind, prep_data = prepare_or_replay_turn(conn, conversation_id, req)
    yield from stream_prepared_turn(
        conn,
        conversation_id,
        req,
        prep_kind=prep_kind,
        prep_data=prep_data,
        budget=budget,
    )


def confirm_turn_events(
    conn,
    conversation_id: str,
    request_id: str,
    payload: ConfirmTurnRequest,
) -> Iterator[dict[str, Any]]:
    """确认或取消待执行的 plan_first 计划，并继续原请求的流式执行。"""
    pending = pop_pending_plan(conversation_id, request_id)
    if pending is None:
        raise PaError(404, "plan_not_found", "待确认计划不存在或已过期，请重新发起提问")
    req: TurnRequest = pending["req"]
    prep_kind = pending["prep_kind"]
    prep_data = pending["prep_data"]
    if not payload.confirmed or payload.override_mode == "cancel":
        seq = 0

        def _ev(event_type: str, **extra: Any) -> dict[str, Any]:
            nonlocal seq
            seq += 1
            return {
                "seq": seq,
                "event": event_type,
                "conversation_id": conversation_id,
                "request_id": request_id,
                **extra,
            }

        yield _ev("started", user_message_id=prep_data.get("user_message_id"), replayed=True)
        msg = _persist_assistant_message(
            conn,
            conversation_id=conversation_id,
            request_id=request_id,
            reply_to_message_id=req.reply_to_message_id,
            user_message_id=str(prep_data.get("user_message_id") or ""),
            status="cancelled",
            mode="local",
            scope={"source_id": None, "source_label": "已取消计划"},
            content="已取消本次计划执行。",
            blocks=[],
            gaps=[],
            clarification=None,
            dependency_refs=[],
            invalidated=[],
            citations=[],
            stats={"model_calls": 0, "retrieval_calls": 0, "elapsed_ms": 0},
        )
        yield _ev("cancelled", message=msg)
        yield _ev("done", message=msg, replayed=False)
        return
    yield from stream_prepared_turn(
        conn,
        conversation_id,
        req,
        prep_kind=prep_kind,
        prep_data=prep_data,
        plan_confirmed=True,
        override_mode=payload.override_mode,
    )


def stream_prepared_turn(
    conn,
    conversation_id: str,
    req: TurnRequest,
    *,
    prep_kind: str,
    prep_data: dict[str, Any],
    budget: resume_model.ResumeBudget | None = None,
    plan_confirmed: bool = False,
    override_mode: str | None = None,
) -> Iterator[dict[str, Any]]:
    """流式执行已通过 prepare_or_replay_turn 校验的对话轮次。"""
    if budget is not None:
        ctrl = budget
    elif agent_loop.loop_active(req):
        ctrl = agent_loop.make_budget()
    else:
        ctrl = resume_model.ResumeBudget()
    seq = 0

    def _ev(event_type: str, **extra: Any) -> dict[str, Any]:
        nonlocal seq
        seq += 1
        return {
            "seq": seq,
            "event": event_type,
            "conversation_id": conversation_id,
            "request_id": req.request_id,
            **extra,
        }

    if prep_kind == "replay":
        replayed = _load_existing_turn_message(conn, conversation_id, prep_data["assistant_message_id"])
        yield _ev("started", replayed=True)
        for idx, b in enumerate(replayed["blocks"]):
            yield _ev("block", index=idx, block=b)
        if replayed["citations"] or replayed["invalidated_citations"]:
            yield _ev(
                "evidence",
                citations=replayed["citations"],
                invalidated_citations=replayed["invalidated_citations"],
            )
        yield _ev("done", message=replayed, replayed=True)
        return

    if prep_kind == "replay_error":
        yield _ev("started", replayed=True)
        yield _ev("error", code=prep_data["code"], message=prep_data["message"])
        return

    user_message_id = prep_data["user_message_id"]

    # plan_first：先输出 plan_preview 并暂停，等待 /confirm 再继续执行
    if req.execution_mode == "plan_first" and not plan_confirmed and override_mode != "direct":
        yield _ev("started", user_message_id=user_message_id)
        with evidence.readonly_snapshot(conn):
            plan_source_id, plan_scope_label, _ = _parse_turn_scope_restriction(conn, req.text)
        plan = agent_loop.build_plan_preview(
            conn,
            message=req.text,
            scope_label=plan_scope_label,
            turn_source_id=plan_source_id,
            request_id=req.request_id,
        )
        put_pending_plan(conversation_id, req.request_id, {
            "req": req,
            "prep_kind": prep_kind,
            "prep_data": prep_data,
            "plan": plan,
        })
        yield _ev("plan_preview", plan=plan)
        return

    cancel_flag = threading.Event()
    with _ACTIVE_LOCK:
        _ACTIVE_TURNS[(conversation_id, req.request_id)] = cancel_flag

    def _is_cancelled() -> bool:
        if cancel_flag.is_set():
            return True
        row = conn.execute(
            "SELECT cancel_requested FROM pa_turn_requests WHERE request_id = ?",
            (req.request_id,),
        ).fetchone()
        return bool(row and row["cancel_requested"])

    yield _ev("started", user_message_id=user_message_id)

    try:
        # 0) 优先处理显式“记住……” / “忘掉……”个人记忆指令
        cmd_msg = _handle_explicit_memory_command(
            conn,
            conversation_id=conversation_id,
            req=req,
            user_message_id=user_message_id,
            linked_task_id=prep_data.get("linked_task_id"),
            ctrl=ctrl,
        )
        if cmd_msg is not None:
            for idx, b in enumerate(cmd_msg["blocks"]):
                yield _ev("block", index=idx, block=b)
            yield _ev("done", message=cmd_msg)
            return

        # 1) 在只读快照内读取单轮范围限定、可选任务与同会话历史；不在只读事务内写库
        early_clar: dict[str, Any] | None = None
        early_scope_err: tuple[str, dict[str, Any]] | None = None
        turn_source_id: str | None = None
        scope_display = "全部知识库"
        active_labels: list[str] = []
        resolved_task_id = req.task_id or prep_data.get("linked_task_id")
        task_goal = ""
        task_progress = ""
        task_next_step = ""
        task_constraints: list[str] = []
        saved_valid_refs: list[dict[str, Any]] = []
        saved_invalidated: list[dict[str, Any]] = []
        decisions_list: list[dict[str, Any]] = []
        task_applied = False
        recent_history: list[dict[str, str]] = []
        topic_hints: list[str] = []
        followup_refs: list[dict[str, Any]] = []
        user_seq = 1

        with evidence.readonly_snapshot(conn):
            user_row = conn.execute(
                "SELECT seq FROM pa_messages WHERE message_id = ?",
                (user_message_id,),
            ).fetchone()
            user_seq = int(user_row["seq"]) if user_row else 1
            active_labels = [
                str(r["label"] or Path(r["root_uri"]).name).strip()
                for r in conn.execute("SELECT label, root_uri FROM sources WHERE state = 'active'").fetchall()
                if (r["label"] or r["root_uri"])
            ]

            turn_source_id, scope_display, scope_clar = _parse_turn_scope_restriction(conn, req.text)
            if scope_clar is not None:
                early_clar = {
                    "scope": {"source_id": None, "source_label": "待澄清范围"},
                    "content": scope_clar["message"],
                    "blocks": [{"kind": "notice", "label": "范围澄清", "content": scope_clar["message"], "citations": []}],
                    "clarification": scope_clar,
                }
            elif turn_source_id is not None:
                scope_display, scope_issue = evidence.resolve_scope(conn, turn_source_id)
                if scope_issue is not None:
                    early_scope_err = (scope_display, scope_issue)

            # 可选任务上下文识别（绝不因任务歧义阻塞普通资料查询；切换主题自动丢弃无关旧任务约束）
            if early_clar is None and early_scope_err is None:
                if resolved_task_id is None and _PROGRESS_INTENT_RE.search(req.text):
                    all_tasks, scan_complete = resume._list_all_tasks(conn)  # noqa: SLF001
                    if all_tasks:
                        matched_id, page_items, cand_total, match_note = resume._match_tasks(  # noqa: SLF001
                            all_tasks,
                            req.text,
                            scan_complete=scan_complete,
                            candidate_offset=0,
                            candidate_q=None,
                        )
                        if matched_id is not None:
                            resolved_task_id = matched_id
                        elif cand_total >= 2 and page_items and turn_source_id is None:
                            clar_obj = {
                                "kind": "choose_task",
                                "message": match_note,
                                "original_message": req.text,
                                "candidates": page_items,
                                "candidate_total": cand_total,
                            }
                            early_clar = {
                                "scope": {"source_id": turn_source_id, "source_label": scope_display},
                                "content": match_note,
                                "blocks": [{"kind": "notice", "label": "请选择任务", "content": match_note, "citations": []}],
                                "clarification": clar_obj,
                            }

            if early_clar is None and early_scope_err is None and resolved_task_id is not None:
                detail = tasks.get_task(conn, resolved_task_id)
                t_meta = detail["task"]
                cp = detail["checkpoint"]
                t_goal = str(cp["goal"] or "")
                t_next = str(cp.get("next_step") or "")
                t_hc = list(cp.get("hard_constraints") or [])
                explicit_task = req.task_id is not None
                if explicit_task or not _check_topic_switch(req.text, t_goal, t_hc, t_next):
                    task_applied = True
                    task_goal = t_goal
                    task_progress = str(cp.get("progress") or "")
                    task_next_step = t_next
                    task_constraints = t_hc
                    task_source_label = t_meta.get("source_label") or "全部知识库"
                    decisions_list, _ = resume._load_decisions_safe(conn, resolved_task_id)  # noqa: SLF001

                    rev = detail["review"]
                    for it in rev.get("items") or []:
                        r_clean = clean_ref_dict(it["ref"])
                        r_name = Path(str(it.get("current_name") or it.get("name") or r_clean["location_id"])).name
                        if it.get("state") == "current" and rev.get("scope_issue") is None and it.get("snippet"):
                            if turn_source_id is None or r_clean["source_id"] == turn_source_id:
                                saved_valid_refs.append({
                                    "origin": "saved",
                                    "name": r_name,
                                    "ext": it.get("ext") or "",
                                    "source_id": r_clean["source_id"],
                                    "source_label": task_source_label,
                                    "page": it.get("page"),
                                    "sheet": it.get("sheet"),
                                    "snippet": str(it["snippet"])[:280],
                                    "ref": r_clean,
                                    "also_in": [],
                                })
                        else:
                            saved_invalidated.append({
                                "origin": "saved",
                                "name": r_name,
                                "state": str(it.get("state") or "unavailable"),
                                "reason": it.get("reason"),
                                "notice": "来源已变化，重新查找",
                                "ref": r_clean,
                            })

            if early_clar is None and early_scope_err is None:
                recent_history, topic_hints, followup_refs = _load_recent_valid_context(
                    conn,
                    conversation_id,
                    exclude_request_id=req.request_id,
                    reply_to_message_id=req.reply_to_message_id,
                    turn_source_id=turn_source_id,
                    user_seq=user_seq,
                )
                if early_clar is None:
                    early_clar = _ambiguous_material_clarification(
                        message=req.text,
                        recent_history=recent_history,
                        followup_refs=followup_refs,
                        saved_valid_refs=saved_valid_refs,
                        reply_to_message_id=req.reply_to_message_id,
                    )

        if early_clar is not None:
            clar_msg = _persist_assistant_message(
                conn,
                conversation_id=conversation_id,
                request_id=req.request_id,
                reply_to_message_id=req.reply_to_message_id,
                user_message_id=user_message_id,
                status="needs_clarification",
                mode="local",
                scope=early_clar["scope"],
                content=early_clar["content"],
                blocks=early_clar["blocks"],
                gaps=[],
                clarification=early_clar["clarification"],
                dependency_refs=[],
                invalidated=[],
                citations=[],
                stats={"model_calls": 0, "retrieval_calls": 0, "elapsed_ms": ctrl.elapsed_ms()},
            )
            yield _ev("done", message=clar_msg)
            return

        if early_scope_err is not None:
            err_disp, err_issue = early_scope_err
            err_msg = _persist_assistant_message(
                conn,
                conversation_id=conversation_id,
                request_id=req.request_id,
                reply_to_message_id=req.reply_to_message_id,
                user_message_id=user_message_id,
                status="error",
                mode="local",
                scope={"source_id": turn_source_id, "source_label": err_disp, "scope_issue": err_issue},
                content=err_issue["message"],
                blocks=[{"kind": "notice", "label": "范围不可用", "content": err_issue["message"], "citations": []}],
                gaps=[err_issue["message"]],
                clarification=None,
                dependency_refs=[],
                invalidated=[],
                citations=[],
                stats={"model_calls": 0, "retrieval_calls": 0, "elapsed_ms": ctrl.elapsed_ms()},
            )
            yield _ev("error", code="scope_unavailable", message=err_issue["message"], message_record=err_msg)
            return

        if _is_cancelled():
            cancel_msg = _persist_assistant_message(
                conn,
                conversation_id=conversation_id,
                request_id=req.request_id,
                reply_to_message_id=req.reply_to_message_id,
                user_message_id=user_message_id,
                status="cancelled",
                mode="local",
                scope={"source_id": turn_source_id, "source_label": scope_display},
                content="已取消本轮生成。",
                blocks=[],
                gaps=[],
                clarification=None,
                dependency_refs=[],
                invalidated=[],
                citations=[],
                stats={"model_calls": 0, "retrieval_calls": 0, "elapsed_ms": ctrl.elapsed_ms()},
            )
            yield _ev("cancelled", message=cancel_msg)
            return

        yield _ev("progress", stage="retrieving", message="正在跨库检索相关资料…")

        intent = understanding.classify_intent(req.text)
        # 1.5) 个人记忆作用域召回（M1..M5）；异常时清晰降级提示“本次未使用个人记忆”而不影响原文检索
        recalled_memories: list[dict[str, Any]] = []
        memory_has_local_only = False
        memory_notice: str | None = None
        direct_memory_cue = bool(re.search(r"(?:记忆|偏好|习惯|此前|之前|上次|决定|记得|忘掉|记住)", req.text or ""))
        if not (intent.get("direct_lookup") and not direct_memory_cue):
            try:
                mem_recall = memories.recall_memories(
                    conn,
                    query=req.text,
                    task_id=resolved_task_id,
                    max_items=5,
                    max_chars=1200,
                    source_id=turn_source_id,
                )
                recalled_memories = mem_recall.get("items") or []
                memory_has_local_only = bool(mem_recall.get("has_local_only"))
            except Exception:
                memory_notice = "本次未使用个人记忆（记忆服务暂不可用，当前回答仅基于资料与任务记录）"
        if recalled_memories:
            try:
                _mem_pre1 = memories.refresh_recalled_items(conn, recalled_memories, source_id=turn_source_id)
                recalled_memories = _mem_pre1["items"]
                if _mem_pre1.get("has_local_only"):
                    memory_has_local_only = True
            except Exception:
                # 外发权限与最新内容无法确认：丢弃旧记忆列表并整轮本地降级
                recalled_memories = []
                memory_has_local_only = True
                if not memory_notice:
                    memory_notice = "本次未使用个人记忆（记忆复核暂不可用，外发权限无法确认，已按本地模式处理）"

        # 2) 构建检索查询并在必要时请求 Step 1 模型改写短查询（不在事务内调模型）
        kw_query = understanding.keyword_query(
            req.text,
            history_hints=topic_hints,
            labels=active_labels,
        )
        local_queries = _extract_conversation_queries(
            message=req.text,
            goal=task_goal,
            next_step=task_next_step,
            hard_constraints=task_constraints,
            history_topics=topic_hints,
            library_labels=active_labels,
        )
        step1_auth: dict[str, Any] = {"allowed": False, "reason": None}
        planned_queries: list[str] = []
        if ctrl.can_call_model() and not _is_cancelled() and not memory_has_local_only:
            with evidence.readonly_snapshot(conn):
                step1_auth = resume_model.authorize_resume_model(
                    conn,
                    source_id=turn_source_id,
                    asset_ids=[r["ref"]["asset_id"] for r in saved_valid_refs + followup_refs],
                    tier="fast",
                )
            if step1_auth.get("allowed"):
                model_qs, _, _ = resume_model.plan_queries(
                    conn,
                    auth=step1_auth,
                    budget=ctrl,
                    message=req.text,
                    goal=task_goal or req.text,
                    next_step=task_next_step,
                    hard_constraints=task_constraints,
                    saved_doc_names=[r["name"] for r in saved_valid_refs],
                    gaps=[],
                )
                if model_qs:
                    planned_queries.extend(q_item["q"] for q_item in model_qs)

        query_queue: list[str] = []
        seen_q: set[str] = set()
        for q in [*(local_queries[:1]), kw_query, *planned_queries, *local_queries[1:]]:
            if not q:
                continue
            kf = q.casefold()
            if kf not in seen_q:
                seen_q.add(kf)
                query_queue.append(q)

        # 主题锚点：若本轮明显指代上一轮边界，则继承最近有效主题词，但绝不跨出 turn_source_id
        label_set = set(active_labels)
        anchor_texts = [req.text, task_goal, task_next_step, *task_constraints]
        if _RECALL_OR_FOLLOWUP_RE.search(req.text) or _BOUNDARY_Q_RE.search(req.text):
            anchor_texts.extend(topic_hints)
        relevance_anchors = resume_model.extract_anchor_profile(anchor_texts)
        related_terms = understanding.fallback_relation_terms(req.text, labels=active_labels)
        subj_tokens = _subject_tokens(task_goal or req.text, extra_stop=label_set)
        if not subj_tokens and (_RECALL_OR_FOLLOWUP_RE.search(req.text) or _BOUNDARY_Q_RE.search(req.text)) and topic_hints:
            subj_tokens = _subject_tokens(topic_hints[0], extra_stop=label_set)

        saved_idents = {evidence.ref_identity(r["ref"]) for r in saved_valid_refs}
        found_items: list[dict[str, Any]] = []
        queries_tried: list[str] = []
        missed_queries: list[str] = []
        found_idents: set[tuple[Any, ...]] = set(saved_idents)

        def _append_found(items: list[dict[str, Any]]) -> int:
            added = 0
            for it in items:
                ident = evidence.ref_identity(it["ref"])
                if ident in found_idents:
                    continue
                found_idents.add(ident)
                found_items.append(it)
                added += 1
            return added

        def _remaining_retrievals() -> int:
            return max(0, int(ctrl.max_retrieval_calls) - int(ctrl.retrieval_calls))

        # 第一次检索：只花一条最贴近当前问题的查询，避免近义查询耗尽预算
        if query_queue and _remaining_retrievals() > 0 and ctrl.remaining_work_s() > 0.3 and not _is_cancelled():
            items1, tried1, missed1 = _retrieve_cross_library(
                conn,
                queries=query_queue[:1],
                turn_source_id=turn_source_id,
                relevance_anchors=relevance_anchors,
                subject_tokens=subj_tokens,
                saved_identities=found_idents,
                budget=ctrl,
                max_calls=1,
                related_terms=related_terms,
            )
            queries_tried.extend(tried1)
            missed_queries.extend(missed1)
            _append_found(items1)

        # 直接依据缺失时，第二条预算优先补缺（换一条本地查询再找主问题证据）
        gap_retry_used = False
        if (
            not found_items
            and len(query_queue) > 1
            and _remaining_retrievals() > 0
            and ctrl.remaining_work_s() > 0.3
            and not _is_cancelled()
        ):
            items2, tried2, missed2 = _retrieve_cross_library(
                conn,
                queries=query_queue[1:2],
                turn_source_id=turn_source_id,
                relevance_anchors=relevance_anchors,
                subject_tokens=subj_tokens,
                saved_identities=found_idents,
                budget=ctrl,
                max_calls=1,
                related_terms=related_terms,
            )
            queries_tried.extend(tried2)
            missed_queries.extend(missed2)
            _append_found(items2)
            gap_retry_used = True

        # 复杂问题且已有直接命中时，预留的第二条预算用于一条高价值关联线索（历史决定/方法限制/待确认）
        if (
            not gap_retry_used
            and not intent.get("direct_lookup")
            and _remaining_retrievals() > 0
            and ctrl.remaining_work_s() > 0.3
            and not _is_cancelled()
        ):
            if intent.get("complex"):
                supplement_q = understanding.build_supplement_query(
                    message=req.text,
                    intent=intent,
                    evidence_pool=found_items,
                    recalled_memories=recalled_memories,
                    labels=active_labels,
                )
                tried_keys = {q.casefold() for q in queries_tried}
                if supplement_q and supplement_q.casefold() not in tried_keys:
                    items3, tried3, _missed3 = _retrieve_cross_library(
                        conn,
                        queries=[supplement_q],
                        turn_source_id=turn_source_id,
                        relevance_anchors=relevance_anchors,
                        subject_tokens=subj_tokens,
                        saved_identities=found_idents,
                        budget=ctrl,
                        max_calls=1,
                        related_terms=related_terms,
                    )
                    queries_tried.extend(tried3)
                    _append_found(items3)
            elif (
                found_items
                and len(found_items) < 2
                and len(understanding.keyword_query_tokens(req.text, labels=active_labels)) >= 2
            ):
                # 直接依据较少时用一条短本地查询补充同一问题的其他原文分片，避免只拿到长文首段
                tried_keys = {q.casefold() for q in queries_tried}
                extra_candidates = [
                    q for q in [*local_queries[1:], kw_query, *planned_queries]
                    if q and q.casefold() not in tried_keys
                ]
                extra_candidates.sort(key=lambda q: (len(q) > 8, len(q)))
                if extra_candidates:
                    items3, tried3, _missed3 = _retrieve_cross_library(
                        conn,
                        queries=[extra_candidates[0]],
                        turn_source_id=turn_source_id,
                        relevance_anchors=relevance_anchors,
                        subject_tokens=subj_tokens,
                        saved_identities=found_idents,
                        budget=ctrl,
                        max_calls=1,
                        related_terms=related_terms,
                    )
                    queries_tried.extend(tried3)
                    _append_found(items3)

        # 合并本轮有效证据池：新查获材料 +（若本轮未直接命中且不越界时的同会话近期边界原文 + 已绑定有效材料）
        combined_raw: list[dict[str, Any]] = [*found_items]
        seen_pool_idents = {evidence.ref_identity(it["ref"]) for it in combined_raw}
        for ref_list in (followup_refs if (_BOUNDARY_Q_RE.search(req.text) or _RECALL_OR_FOLLOWUP_RE.search(req.text)) else [], saved_valid_refs):
            for it in ref_list:
                ident = evidence.ref_identity(it["ref"])
                if ident not in seen_pool_idents and (turn_source_id is None or it["source_id"] == turn_source_id):
                    seen_pool_idents.add(ident)
                    combined_raw.append(it)
        evidence_pool: list[dict[str, Any]] = []
        for idx, it in enumerate(combined_raw[:MAX_CONVERSATION_CITATIONS], start=1):
            evidence_pool.append({**it, "id": f"E{idx}", "n": idx})

        # Step 2 前对所有拟送入模型与交付的证据做实时快照重核
        sent_refs = [clean_ref_dict(it["ref"]) for it in evidence_pool]
        if sent_refs:
            with evidence.readonly_snapshot(conn):
                pre_rev = evidence.verify_references(conn, sent_refs, turn_source_id)
            pre_items = pre_rev.get("items") or []
            filtered_pool: list[dict[str, Any]] = []
            for entry, v_it in zip(evidence_pool, pre_items):
                if v_it.get("state") == "current" and v_it.get("snippet") and pre_rev.get("scope_issue") is None:
                    filtered_pool.append({**entry, "snippet": str(v_it["snippet"])[:280]})
                else:
                    saved_invalidated.append({
                        "origin": entry["origin"],
                        "name": entry["name"],
                        "state": str(v_it.get("state") or "unavailable"),
                        "reason": v_it.get("reason") or "unavailable",
                        "notice": "来源已变化，重新查找",
                        "ref": entry["ref"],
                    })
            evidence_pool = [{**it, "id": f"E{i}", "n": i} for i, it in enumerate(filtered_pool, start=1)]
            sent_refs = [clean_ref_dict(it["ref"]) for it in evidence_pool]

        if _is_cancelled():
            cancel_msg = _persist_assistant_message(
                conn,
                conversation_id=conversation_id,
                request_id=req.request_id,
                reply_to_message_id=req.reply_to_message_id,
                user_message_id=user_message_id,
                status="cancelled",
                mode="local",
                scope={"source_id": turn_source_id, "source_label": scope_display},
                content="已取消本轮生成。",
                blocks=[],
                gaps=[],
                clarification=None,
                dependency_refs=[],
                invalidated=[],
                citations=[],
                stats={"model_calls": ctrl.model_calls, "retrieval_calls": ctrl.retrieval_calls, "elapsed_ms": ctrl.elapsed_ms()},
            )
            yield _ev("cancelled", message=cancel_msg)
            return

        yield _ev("progress", stage="synthesizing", message=f"已定位 {len(evidence_pool)} 条有效原文，正在整理依据…")
        if evidence_pool or saved_invalidated:
            yield _ev(
                "evidence",
                citations=[_project_pool_citation(it) for it in evidence_pool],
                invalidated_citations=saved_invalidated,
            )

        # 3) 构建事实块、可选推断块与受控模型调用（全程不在事务内调模型）
        gaps: list[str] = []
        if not evidence_pool:
            if turn_source_id is not None:
                gaps.append(f"在限定范围“{scope_display}”内未找到与本轮问题直接匹配的现行有效依据。")
            elif missed_queries:
                gaps.append(f"按「{'、'.join(missed_queries[:2])}」暂未在已入库资料中找到更多匹配片段。")

        model_res: dict[str, Any] | None = None
        model_note: str | None = None
        if recalled_memories:
            try:
                _mem_pre2 = memories.refresh_recalled_items(conn, recalled_memories, source_id=turn_source_id)
                recalled_memories = _mem_pre2["items"]
                if _mem_pre2.get("has_local_only"):
                    memory_has_local_only = True
                if _mem_pre2.get("changed_ids") or _mem_pre2.get("dropped_ids"):
                    recalled_memories = _mem_pre2["items"]
            except Exception:
                recalled_memories = []
                memory_has_local_only = True
                if not memory_notice:
                    memory_notice = "本次未使用个人记忆（记忆复核暂不可用，外发权限无法确认，已按本地模式处理）"
        loop_meta: dict[str, Any] | None = None
        if ctrl.can_call_model() and not memory_has_local_only:
            with evidence.readonly_snapshot(conn):
                step2_auth = resume_model.authorize_resume_model(
                    conn,
                    source_id=turn_source_id,
                    asset_ids=[r["asset_id"] for r in sent_refs],
                )
            if step2_auth.get("allowed"):
                task_sum = (
                    f"目标：{task_goal}；已记进度：{task_progress or '无'}；原定下一步：{task_next_step or '无'}"
                    if task_applied
                    else ""
                )
                if agent_loop.loop_active(req):
                    loop_meta = agent_loop.run(
                        conn,
                        auth=step2_auth,
                        budget=ctrl,
                        message=req.text,
                        scope_label=scope_display,
                        turn_source_id=turn_source_id,
                        task_id=resolved_task_id,
                        evidence_pool=evidence_pool,
                        recalled_memories=recalled_memories,
                        task_constraints=task_constraints,
                        excluded_sources=[
                            {"name": it.get("name"), "state": it.get("state"),
                             "reason": it.get("reason")}
                            for it in saved_invalidated
                        ],
                    )
                    if loop_meta.get("ok"):
                        model_res = loop_meta["final"]
                        evidence_pool = loop_meta.get("evidence_pool") or evidence_pool
                        recalled_memories = loop_meta.get("recalled_memories") or recalled_memories
                        sent_refs = [clean_ref_dict(it["ref"]) for it in evidence_pool]
                    else:
                        model_note = "多步查证未完成，已回退本地依据。"
                else:
                    model_res, model_note = _synthesize_conversation_model(
                        conn,
                        auth=step2_auth,
                        budget=ctrl,
                        message=req.text,
                        recent_history=recent_history,
                        task_summary=task_sum,
                        scope_label=scope_display,
                        evidence_pool=evidence_pool,
                        gaps=gaps,
                        recalled_memories=recalled_memories,
                    )
            elif step2_auth.get("reason"):
                model_note = step2_auth["reason"]

        # 4) 交付前最终实时核验：任一已送入模型片段在生成期间变化/撤出，或请求取消 -> 立即丢弃模型输出并退回本地
        final_mode = "local"
        final_citations: list[dict[str, Any]] = []
        if sent_refs:
            with evidence.readonly_snapshot(conn):
                final_rev = evidence.verify_references(conn, sent_refs, turn_source_id)
            final_items = final_rev.get("items") or []
            drifted = final_rev.get("scope_issue") is not None or len(final_items) != len(sent_refs)
            cited_set = set((model_res or {}).get("selected_ids") or [])
            valid_after: list[dict[str, Any]] = []
            for entry, v_it in zip(evidence_pool, final_items):
                v_state = str(v_it.get("state") or "unavailable")
                v_ref = clean_ref_dict(v_it["ref"])
                if (
                    v_state == "current"
                    and final_rev.get("scope_issue") is None
                    and v_it.get("snippet")
                    and (v_ref["version_id"], v_ref["quote_hash"]) == (entry["ref"]["version_id"], entry["ref"]["quote_hash"])
                ):
                    valid_after.append({
                        **entry,
                        "snippet": str(v_it["snippet"])[:280],
                        "excerpt": str(v_it["snippet"])[:280],
                        "state": "current",
                        "reason": None,
                        "model_selected": bool(model_res is not None and entry["id"] in cited_set),
                    })
                else:
                    drifted = True
                    saved_invalidated.append({
                        "origin": entry["origin"],
                        "name": entry["name"],
                        "state": v_state,
                        "reason": v_it.get("reason") or "unavailable",
                        "notice": "来源已变化，重新查找",
                        "ref": entry["ref"],
                    })

            if drifted and model_res is not None:
                model_res = None
                model_note = "生成期间所依赖的原文来源状态发生变化，已自动放弃旧建议并退回仍有效的本地依据。"
                for item in valid_after:
                    item["model_selected"] = False
            elif model_res is not None:
                final_valid_ids = {item["id"] for item in valid_after}
                if not cited_set.issubset(final_valid_ids):
                    model_res = None
                    model_note = "生成引用校验未通过，已退回有效本地依据。"
                    for item in valid_after:
                        item["model_selected"] = False

            for idx, item in enumerate(valid_after, start=1):
                item["n"] = idx
                item["id"] = f"E{idx}"
                final_citations.append(item)

        # 4.5) 交付前复核本轮召回/采用的记忆：生成期间被编辑、删除、撤出来源或收紧授权 -> 丢弃模型输出并只保留仍有效内容
        memory_drift_final = False
        if recalled_memories:
            try:
                _mem_post = memories.refresh_recalled_items(conn, recalled_memories, source_id=turn_source_id)
                if _mem_post.get("changed_ids") or _mem_post.get("dropped_ids"):
                    memory_drift_final = True
                if _mem_post.get("has_local_only") and not memory_has_local_only:
                    memory_drift_final = True
                if _mem_post.get("has_local_only"):
                    memory_has_local_only = True
                recalled_memories = _mem_post["items"]
            except Exception:
                # 复核失败时不保留旧记忆：清空卡片、派生建议与持久化内容，并丢弃模型输出
                recalled_memories = []
                memory_drift_final = True
                memory_has_local_only = True
                if not memory_notice:
                    memory_notice = "本次未使用个人记忆（交付前记忆复核失败，外发权限无法确认，已按本地模式处理）"
        if memory_drift_final and model_res is not None:
            model_res = None
            model_note = "生成期间相关记忆已更新或删除，已自动放弃旧回答并退回本地仍有依据的结果。"
            for item in final_citations:
                item["model_selected"] = False
        used_codes = set((model_res or {}).get("used_memory_ids") or [])
        for m in recalled_memories:
            m["used"] = bool(m.get("id") in used_codes)

        if _is_cancelled():
            cancel_msg = _persist_assistant_message(
                conn,
                conversation_id=conversation_id,
                request_id=req.request_id,
                reply_to_message_id=req.reply_to_message_id,
                user_message_id=user_message_id,
                status="cancelled",
                mode="local",
                scope={"source_id": turn_source_id, "source_label": scope_display},
                content="已取消本轮生成。",
                blocks=[],
                gaps=[],
                clarification=None,
                dependency_refs=[],
                invalidated=[],
                citations=[],
                stats={"model_calls": ctrl.model_calls, "retrieval_calls": ctrl.retrieval_calls, "elapsed_ms": ctrl.elapsed_ms()},
            )
            yield _ev("cancelled", message=cancel_msg)
            return

        # 5) 组装结构化响应块（严格分离 个人记忆 M1..M5 / 已记进度 / 原文事实 / 逻辑推断 / 下一步建议）
        blocks, final_mode, gaps, summary_content, dependency_refs = _assemble_turn_blocks(
            req_text=req.text,
            intent=intent,
            turn_source_id=turn_source_id,
            scope_display=scope_display,
            task_applied=task_applied,
            task_goal=task_goal,
            task_progress=task_progress,
            task_next_step=task_next_step,
            resolved_task_id=resolved_task_id,
            recalled_memories=recalled_memories,
            memory_notice=memory_notice,
            final_citations=final_citations,
            saved_invalidated=saved_invalidated,
            model_res=model_res,
            model_note=model_note,
            gaps=gaps,
        )

        stats_obj = {
            "model_calls": ctrl.model_calls,
            "retrieval_calls": ctrl.retrieval_calls,
            "elapsed_ms": ctrl.elapsed_ms(),
        }
        usage_summary = ctrl.usage_summary()
        persisted = _persist_assistant_message(
            conn,
            conversation_id=conversation_id,
            request_id=req.request_id,
            reply_to_message_id=req.reply_to_message_id,
            user_message_id=user_message_id,
            status="completed",
            mode=final_mode,
            scope={"source_id": turn_source_id, "source_label": scope_display},
            content=summary_content,
            blocks=blocks,
            gaps=gaps,
            clarification=None,
            dependency_refs=dependency_refs,
            invalidated=saved_invalidated,
            citations=final_citations,
            stats=stats_obj,
            recalled_memories=recalled_memories,
        )
        persisted["usage_summary"] = usage_summary
        if loop_meta is not None:
            persisted["loop_trace"] = {
                "steps": loop_meta.get("steps") or [],
                "excluded_sources": loop_meta.get("excluded_sources") or [],
                "verification": loop_meta.get("verification") or {},
                "reason": loop_meta.get("reason"),
            }

        # M2：过程与核验轨迹（脱敏后落库 + 实时 trace_step 事件 + 消息轻量摘要）
        trace_steps: list[dict[str, Any]] = []
        if loop_meta is not None:
            trace_steps = list(loop_meta.get("steps") or [])
        else:
            doc_names = [
                str(c.get("name")) for c in final_citations if c.get("name")
            ]
            trace_steps.append({
                "kind": "retrieval", "tool": "search_kb", "status": "ok",
                "summary": f"检索命中 {len(final_citations)} 条有效原文",
                "hits": len(final_citations), "elapsed_ms": 0, "docs": doc_names,
            })
            for mem in recalled_memories:
                code = str(mem.get("id") or "")
                if not code:
                    continue
                trace_steps.append({
                    "kind": "memory", "tool": "recall_memory", "status": "ok",
                    "summary": str(mem.get("title") or mem.get("content") or "个人记忆")[:80],
                    "hits": 1, "elapsed_ms": 0,
                    "memory_code": code,
                    "memory_state": "used" if mem.get("used") else "recalled",
                })
            claims_n = len((model_res or {}).get("claims") or [])
            trace_steps.append({
                "kind": "verification", "tool": "verification",
                "status": "passed" if model_res is not None else "local",
                "summary": (
                    f"核验通过 {claims_n} 条" if model_res is not None
                    else "本地确定性交付（未调用模型或已回退）"
                ),
                "hits": claims_n, "elapsed_ms": 0,
            })
        trace_excluded = [
            {
                "name": it.get("name"),
                "state": it.get("state"),
                "reason": it.get("reason"),
                "notice": it.get("notice") or "不作为现行依据",
            }
            for it in saved_invalidated
        ]
        if loop_meta is not None:
            trace_excluded.extend(list(loop_meta.get("excluded_sources") or []))
        if loop_meta is not None and loop_meta.get("ok"):
            trace_verification = dict(loop_meta.get("verification") or {})
        elif loop_meta is not None:
            fallback_verification = dict(loop_meta.get("verification") or {})
            issues = [
                {
                    "kind": str(item.get("kind") or "verification"),
                    "detail": str(item.get("detail") or "")[:200],
                    **({"clause": str(item["clause"])[:120]} if item.get("clause") else {}),
                }
                for item in (fallback_verification.get("issues") or [])[:8]
                if isinstance(item, dict)
            ]
            if not issues:
                issues = [{
                    "kind": "fallback",
                    "detail": str(loop_meta.get("reason") or "verification_failed")[:200],
                }]
            trace_verification = {
                "passed": int(fallback_verification.get("passed") or 0),
                "blocked": int(fallback_verification.get("blocked") or 0) or 1,
                "repair_attempted": bool(fallback_verification.get("repair_attempted")),
                "issues": issues,
            }
        else:
            claims_n = len((model_res or {}).get("claims") or [])
            trace_verification = {
                "passed": claims_n if model_res is not None else 0,
                "blocked": 0, "repair_attempted": False, "issues": [],
            }
        trace_detail = persist_turn_trace(
            conn,
            conversation_id=conversation_id,
            message_id=persisted["message_id"],
            request_id=req.request_id,
            execution_mode=req.execution_mode,
            steps=trace_steps,
            excluded_sources=trace_excluded,
            verification=trace_verification,
            usage=usage_summary,
        )
        persisted["trace_summary"] = trace_detail["trace_summary"]
        for step in trace_detail["steps"]:
            yield _ev("trace_step", step=step)

        # Beta 5.3：仅针对完整交付且非显式记忆命令的轮次触发有界自动维护
        try:
            turn_ev_id = maintenance.enqueue_turn_event(
                conn,
                event_key=f"turn:{conversation_id}:{req.request_id}",
                conversation_id=conversation_id,
                message_id=user_message_id,
                user_text=req.text,
                assistant_summary="",
                citations=final_citations,
                task_id=resolved_task_id,
            )
            maintenance.scan_source_changes(conn)
            mres = maintenance.process_pending_events(conn, max_batch=5)
            maint_actions = [
                a
                for a in (mres.get("actions") or [])
                if not turn_ev_id or a.get("event_id") == turn_ev_id
            ]
            if maint_actions:
                with conn:
                    conn.execute(
                        "UPDATE pa_messages SET maintenance_json = ? WHERE message_id = ?",
                        (Jsonb(maint_actions), persisted["message_id"]),
                    )
                persisted["maintenance_actions"] = maint_actions
        except Exception:
            pass

        # 仅在完整交付并核验后逐块推送 SSE，确保客户端看到的是真核验后结果
        if final_citations or saved_invalidated:
            yield _ev("evidence", citations=persisted["citations"], invalidated_citations=saved_invalidated)
        for idx, b in enumerate(persisted["blocks"]):
            yield _ev("block", index=idx, block=b)
        yield _ev("done", message=persisted, usage_summary=usage_summary)

    except PaError:
        raise
    except Exception as exc:
        now = store.now_iso_us()
        with conn:
            conn.execute(
                "UPDATE pa_turn_requests SET status = 'error', error_code = 'turn_failed', error_message = ?, updated_at = ?"
                " WHERE request_id = ?",
                ("本轮核验或整理未完成，请重试。", now, req.request_id),
            )
        yield _ev("error", code="turn_failed", message=f"本轮整理未能完成：{type(exc).__name__}")
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_TURNS.pop((conversation_id, req.request_id), None)
