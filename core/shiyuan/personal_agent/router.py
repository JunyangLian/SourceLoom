"""Personal Agent（Beta 2）FastAPI 路由。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from .. import db
from . import compare, conversations, decisions, evidence, followups, maintenance, memories, resume, tasks
from .conversation_models import CreateConversationRequest, TurnRequest, UpdateConversationRequest
from .followups import (
    CreateFollowupRequest,
    FollowupFeedbackRequest,
    FollowupSettingsRequest,
    SuggestFollowupRequest,
)
from .maintenance import MaintenanceSettingsRequest, ResolveConflictRequest, RunMaintenanceRequest
from .memory_models import (
    ArchiveMemoryRequest,
    ConfirmMemoryRequest,
    CreateMemoryRequest,
    LockMemoryRequest,
    PurgeMemoryRequest,
    RestoreMemoryRequest,
    UpdateMemoryRequest,
)
from .models import (
    CandidatesRequest,
    CompareRequest,
    CreateTaskRequest,
    DecisionCreateRequest,
    DecisionEvaluateRequest,
    PaError,
    ReviewRequest,
    UpdateTaskRequest,
)
from .resume_models import ResumeRequest


def _run(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except PaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 不向前端回传 SQL、完整磁盘路径或异常堆栈
        raise HTTPException(
            status_code=500,
            detail={"code": "check_failed", "message": "本地核心暂时无法完成核验，请稍后重试"},
        ) from exc


def build_router(get_conn) -> APIRouter:
    router = APIRouter(prefix="/api/personal-agent", tags=["personal-agent"])

    @router.get("/tasks")
    def list_tasks(
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(tasks.list_tasks, conn, q=q, limit=limit, offset=offset)

    @router.post("/candidates")
    def candidates(payload: CandidatesRequest, conn=Depends(get_conn)) -> dict:
        return _run(evidence.collect_candidates, conn, payload)

    @router.post("/tasks", status_code=201)
    def create_task(payload: CreateTaskRequest, conn=Depends(get_conn)) -> dict:
        return _run(tasks.create_task, conn, payload)

    @router.get("/tasks/{task_id}")
    def get_task(task_id: str, conn=Depends(get_conn)) -> dict:
        return _run(tasks.get_task, conn, task_id)

    @router.put("/tasks/{task_id}")
    def update_task(task_id: str, payload: UpdateTaskRequest, conn=Depends(get_conn)) -> dict:
        return _run(tasks.update_task, conn, task_id, payload)

    @router.get("/tasks/{task_id}/history")
    def task_history(
        task_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(tasks.task_history, conn, task_id, limit=limit, offset=offset)

    @router.post("/review")
    def review(payload: ReviewRequest, conn=Depends(get_conn)) -> dict:
        return _run(tasks.review_selection, conn, payload)

    @router.post("/resume")
    def resume_work(payload: ResumeRequest, conn=Depends(get_conn)) -> dict:
        return _run(resume.resume_task, conn, payload)

    @router.post("/compare")
    def compare_excerpts(payload: CompareRequest, conn=Depends(get_conn)) -> dict:
        return _run(compare.compare_references, conn, payload)

    @router.post("/decisions/evaluate")
    def evaluate_decision(payload: DecisionEvaluateRequest, conn=Depends(get_conn)) -> dict:
        return _run(decisions.evaluate_decision, conn, payload)

    @router.post("/decisions", status_code=201)
    def save_decision(payload: DecisionCreateRequest, conn=Depends(get_conn)) -> dict:
        return _run(decisions.save_decision, conn, payload)

    @router.get("/tasks/{task_id}/decisions")
    def list_decisions(
        task_id: str,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(decisions.list_decisions, conn, task_id, limit=limit, offset=offset)

    @router.delete("/tasks/{task_id}")
    def delete_task(
        task_id: str,
        revision: int = Query(ge=1),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(tasks.delete_task, conn, task_id, revision)

    # ------------------------------------------------------------ Beta 5.1 多对话与流式查证
    @router.post("/conversations", status_code=201)
    def create_conversation(payload: CreateConversationRequest, conn=Depends(get_conn)) -> dict:
        return _run(conversations.create_conversation, conn, payload)

    @router.get("/conversations")
    def list_conversations(
        q: str = Query(default="", max_length=120),
        limit: int = Query(default=30, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(conversations.list_conversations, conn, q=q, limit=limit, offset=offset)

    @router.patch("/conversations/{conversation_id}")
    def update_conversation(
        conversation_id: str,
        payload: UpdateConversationRequest,
        conn=Depends(get_conn),
    ) -> dict:
        return _run(conversations.update_conversation, conn, conversation_id, payload)

    @router.get("/conversations/{conversation_id}/delete-preview")
    def preview_delete_conversation(conversation_id: str, conn=Depends(get_conn)) -> dict:
        return _run(memories.preview_conversation_delete, conn, conversation_id)

    @router.delete("/conversations/{conversation_id}")
    def delete_conversation(
        conversation_id: str,
        delete_standalone_memories: bool = Query(default=False),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(
            conversations.delete_conversation,
            conn,
            conversation_id,
            delete_standalone_memories=delete_standalone_memories,
        )

    @router.get("/conversations/{conversation_id}/messages")
    def list_conversation_messages(
        conversation_id: str,
        cursor: str | None = Query(default=None, max_length=64),
        limit: int = Query(default=30, ge=1, le=100),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(conversations.list_messages, conn, conversation_id, cursor=cursor, limit=limit)

    @router.post("/conversations/{conversation_id}/turns")
    def post_conversation_turn(
        conversation_id: str,
        payload: TurnRequest,
        conn=Depends(get_conn),
    ) -> StreamingResponse:
        # 先在 HTTP 层校验 404/409 并建立幂等/活动轮次占坑，确保冲突立即返回正确状态码
        prep_kind, prep_data = _run(conversations.prepare_or_replay_turn, conn, conversation_id, payload)

        def events():
            raw_conn = getattr(conn, "_conn", conn)
            closed = bool(getattr(raw_conn, "closed", False))
            stream_conn = db.connect() if closed else conn
            try:
                for event in conversations.stream_prepared_turn(
                    stream_conn,
                    conversation_id,
                    payload,
                    prep_kind=prep_kind,
                    prep_data=prep_data,
                ):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            finally:
                if closed:
                    stream_conn.close()

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/conversations/{conversation_id}/turns/{request_id}/cancel")
    def cancel_conversation_turn(
        conversation_id: str,
        request_id: str,
        conn=Depends(get_conn),
    ) -> dict:
        return _run(conversations.cancel_turn, conn, conversation_id, request_id)

    @router.post("/conversations/{conversation_id}/messages/{message_id}/citations/{n}/review")
    def review_conversation_citation(
        conversation_id: str,
        message_id: str,
        n: int,
        conn=Depends(get_conn),
    ) -> dict:
        return _run(conversations.review_citation, conn, conversation_id, message_id, n)

    # ------------------------------------------------------------ Beta 5.2 用户可管理个人记忆
    @router.get("/memories")
    def list_memories_route(
        q: str = Query(default="", max_length=160),
        category: str | None = Query(default=None, max_length=32),
        status: str | None = Query(default=None, max_length=32),
        topic: str | None = Query(default=None, max_length=120),
        source_kind: str | None = Query(default=None, max_length=40),
        include_deleted: bool = Query(default=False),
        limit: int = Query(default=30, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(
            memories.list_memories,
            conn,
            q=q,
            category=category,
            status=status,
            topic=topic,
            source_kind=source_kind,
            include_deleted=include_deleted,
            limit=limit,
            offset=offset,
        )

    @router.post("/memories", status_code=201)
    def create_memory_route(payload: CreateMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.create_memory, conn, payload)

    @router.get("/memories/{memory_id}")
    def get_memory_route(memory_id: str, conn=Depends(get_conn)) -> dict:
        return _run(memories.get_memory, conn, memory_id)

    @router.patch("/memories/{memory_id}")
    def update_memory_route(memory_id: str, payload: UpdateMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.update_memory, conn, memory_id, payload)

    @router.post("/memories/{memory_id}/lock")
    def lock_memory_route(memory_id: str, payload: LockMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.set_lock, conn, memory_id, payload)

    @router.post("/memories/{memory_id}/confirm")
    def confirm_memory_route(memory_id: str, payload: ConfirmMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.confirm_memory, conn, memory_id, payload)

    @router.post("/memories/{memory_id}/archive")
    def archive_memory_route(memory_id: str, payload: ArchiveMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.archive_memory, conn, memory_id, payload)

    @router.delete("/memories/{memory_id}")
    def delete_memory_route(memory_id: str, conn=Depends(get_conn)) -> dict:
        return _run(memories.soft_delete_memory, conn, memory_id)

    @router.post("/memories/{memory_id}/restore")
    def restore_memory_route(memory_id: str, payload: RestoreMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.restore_memory, conn, memory_id, payload)

    @router.post("/memories/{memory_id}/purge")
    def purge_memory_route(memory_id: str, payload: PurgeMemoryRequest, conn=Depends(get_conn)) -> dict:
        return _run(memories.purge_memory, conn, memory_id, payload)

    # ------------------------------------------------------------ Beta 5.3 自动维护与冲突仲裁
    @router.get("/maintenance/status")
    def maintenance_status_route(conn=Depends(get_conn)) -> dict:
        return _run(maintenance.get_status, conn)

    @router.patch("/maintenance/settings")
    def maintenance_settings_route(payload: MaintenanceSettingsRequest, conn=Depends(get_conn)) -> dict:
        return _run(maintenance.update_settings, conn, payload)

    @router.post("/maintenance/run")
    def maintenance_run_route(payload: RunMaintenanceRequest, conn=Depends(get_conn)) -> dict:
        def _op(c):
            scanned = maintenance.scan_source_changes(c) if payload.scan_sources else 0
            res = maintenance.process_pending_events(c, max_batch=payload.max_batch)
            return {"scanned_source_changes": scanned, **res}

        return _run(_op, conn)

    @router.get("/maintenance/actions")
    def maintenance_actions_route(
        limit: int = Query(default=30, ge=1, le=100),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(maintenance.list_actions, conn, limit=limit)

    @router.post("/maintenance/actions/{action_id}/undo")
    def maintenance_undo_route(action_id: str, conn=Depends(get_conn)) -> dict:
        return _run(maintenance.undo_action, conn, action_id)

    @router.post("/maintenance/actions/{action_id}/resolve")
    def maintenance_resolve_route(
        action_id: str,
        payload: ResolveConflictRequest,
        conn=Depends(get_conn),
    ) -> dict:
        return _run(maintenance.resolve_conflict, conn, action_id, payload)

    # ------------------------------------------------------------ Beta 5.4A 主动跟进：静默发现（后端最小接口）
    @router.get("/followups/status")
    def followups_status_route(conn=Depends(get_conn)) -> dict:
        return _run(followups.status, conn)

    @router.patch("/followups/settings")
    def followups_settings_route(payload: FollowupSettingsRequest, conn=Depends(get_conn)) -> dict:
        return _run(followups.update_settings, conn, payload)

    @router.post("/followups/run")
    def followups_run_route(conn=Depends(get_conn)) -> dict:
        """手动触发一轮后台核对（测试页复跑用）；与后台任务走同一入口。"""
        return _run(followups.run_once, conn)

    @router.post("/followups/suggest")
    def followups_suggest_route(payload: SuggestFollowupRequest, conn=Depends(get_conn)) -> dict:
        return _run(followups.suggest_followup, payload)

    @router.get("/followups/overview")
    def followups_overview_route(
        cursor: str | None = Query(default=None, max_length=160),
        limit: int = Query(default=20, ge=1, le=50),
        followup_id: str | None = Query(default=None, max_length=64),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(followups.list_followups_overview, conn, cursor=cursor, limit=limit, followup_id=followup_id)

    @router.get("/followups")
    def followups_list_route(
        status: str | None = Query(default=None, max_length=20),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(followups.list_followups, conn, status=status, limit=limit, offset=offset)

    @router.post("/followups", status_code=201)
    def followups_create_route(payload: CreateFollowupRequest, conn=Depends(get_conn)) -> dict:
        return _run(followups.create_followup, conn, payload)

    @router.get("/followups/{followup_id}")
    def followups_get_route(followup_id: str, conn=Depends(get_conn)) -> dict:
        return _run(followups.get_followup, conn, followup_id)

    @router.post("/followups/{followup_id}/seen")
    def followups_seen_route(followup_id: str, conn=Depends(get_conn)) -> dict:
        return _run(followups.mark_followup_seen, conn, followup_id)

    @router.post("/followups/{followup_id}/{action}")
    def followups_action_route(followup_id: str, action: str, conn=Depends(get_conn)) -> dict:
        if action not in ("pause", "resume", "resolve"):
            raise HTTPException(status_code=422, detail={"code": "invalid_action", "message": "不支持的跟进操作"})
        return _run(followups.set_followup_status, conn, followup_id, {"pause": "paused", "resume": "active", "resolve": "resolved"}[action])

    @router.delete("/followups/{followup_id}")
    def followups_cancel_route(followup_id: str, conn=Depends(get_conn)) -> dict:
        return _run(followups.set_followup_status, conn, followup_id, "cancelled")

    @router.get("/findings")
    def findings_list_route(
        followup_id: str | None = Query(default=None, max_length=64),
        state: str | None = Query(default=None, max_length=20),
        include_candidates: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        conn=Depends(get_conn),
    ) -> dict:
        return _run(
            followups.list_findings,
            conn,
            followup_id=followup_id,
            state=state,
            include_candidates=include_candidates,
            limit=limit,
        )

    @router.post("/findings/{finding_id}/feedback")
    def findings_feedback_route(finding_id: str, payload: FollowupFeedbackRequest, conn=Depends(get_conn)) -> dict:
        return _run(followups.feedback_finding, conn, finding_id, payload)

    @router.post("/findings/{finding_id}/retry")
    def findings_retry_route(finding_id: str, conn=Depends(get_conn)) -> dict:
        return _run(followups.retry_finding, conn, finding_id)

    @router.post("/findings/{finding_id}/evidence/{index}/verify")
    def findings_evidence_verify_route(finding_id: str, index: int, conn=Depends(get_conn)) -> dict:
        return _run(followups.verify_finding_evidence, conn, finding_id, index)

    return router
