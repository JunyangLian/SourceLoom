"""Personal Agent（Beta 2）任务与检查点持久化、乐观并发与请求幂等控制。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .. import store
from . import evidence
from .models import CreateTaskRequest, PaError, ReviewRequest, UpdateTaskRequest


def _request_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _create_payload_digest(req: CreateTaskRequest) -> str:
    return _request_hash({
        "op": "create",
        "source_id": req.source_id,
        "goal": req.goal,
        "hard_constraints": req.hard_constraints,
        "progress": req.progress,
        "next_step": req.next_step,
        "max_chars": req.max_chars,
        "references": [evidence.ref_identity(r.model_dump()) for r in req.references],
    })


def _update_payload_digest(task_id: str, req: UpdateTaskRequest) -> str:
    return _request_hash({
        "op": "update",
        "task_id": task_id,
        "base_revision": req.base_revision,
        "goal": req.goal,
        "hard_constraints": req.hard_constraints,
        "progress": req.progress,
        "next_step": req.next_step,
        "max_chars": req.max_chars,
        "references": [evidence.ref_identity(r.model_dump()) for r in req.references],
    })


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_tasks(conn, *, q: str = "", limit: int = 20, offset: int = 0) -> dict[str, Any]:
    """分页返回最近任务摘要，不触发全文或上下文核验。"""
    clean_q = (q or "").strip()
    params: list[Any] = []
    where = ""
    if clean_q:
        where = "WHERE c.goal ILIKE ? ESCAPE '\\'"
        params.append(f"%{_escape_like(clean_q)}%")

    total = conn.execute(
        "SELECT COUNT(*) FROM pa_tasks t"
        " JOIN pa_checkpoints c ON c.task_id = t.task_id AND c.revision = t.revision"
        f" {where}",
        params,
    ).fetchone()[0]

    rows = conn.execute(
        "SELECT t.task_id, t.source_id, t.source_label, t.revision, t.created_at, t.updated_at,"
        " c.goal, c.next_step, c.progress, c.saved_at, jsonb_array_length(c.evidence_refs) AS ref_count"
        " FROM pa_tasks t"
        " JOIN pa_checkpoints c ON c.task_id = t.task_id AND c.revision = t.revision"
        f" {where}"
        " ORDER BY t.updated_at DESC, t.task_id ASC"
        " LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()

    items = []
    for r in rows:
        next_step = r["next_step"] or ""
        items.append({
            "task_id": r["task_id"],
            "source_id": r["source_id"],
            "source_label": r["source_label"] or ("全部知识库" if r["source_id"] is None else "原知识库已移除"),
            "revision": int(r["revision"]),
            "goal": r["goal"],
            "next_step_summary": next_step[:120] + ("…" if len(next_step) > 120 else ""),
            "has_progress": bool((r["progress"] or "").strip()),
            "ref_count": int(r["ref_count"] or 0),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "saved_at": r["saved_at"],
        })
    return {"items": items, "total": int(total), "limit": limit, "offset": offset}


def _check_existing_request(conn, request_id: str, expected_hash: str, *, task_id: str | None = None) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT task_id, revision, request_hash, saved_at FROM pa_checkpoints WHERE request_id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != expected_hash or (task_id is not None and row["task_id"] != task_id):
        # 禁止回显他人任务或冲突提交的内容
        raise PaError(409, "request_id_reused", "该请求编号已用于其他保存内容，请刷新后重试")
    task_row = conn.execute(
        "SELECT updated_at FROM pa_tasks WHERE task_id = ?", (row["task_id"],)
    ).fetchone()
    return {
        "task_id": row["task_id"],
        "revision": int(row["revision"]),
        "updated_at": task_row["updated_at"] if task_row else row["saved_at"],
        "deduplicated": True,
    }


def create_task(conn, req: CreateTaskRequest) -> dict[str, Any]:
    req_hash = _create_payload_digest(req)
    replay = _check_existing_request(conn, req.request_id, req_hash)
    if replay is not None:
        return replay

    source_label, scope_issue = evidence.resolve_scope(conn, req.source_id)
    if scope_issue is not None:
        raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})

    allowed_new_keys: set[tuple[Any, ...]] = set()
    if req.references:
        allowed_new_keys = evidence.collect_allowed_new_keys(
            conn,
            task_source_id=req.source_id,
            goal=req.goal,
            hard_constraints=req.hard_constraints,
            max_chars=req.max_chars,
        )

    task_id = store.new_id("pa")
    now = store.now_iso_us()
    try:
        with conn:
            source_label, scope_issue = evidence.resolve_scope(conn, req.source_id)
            if scope_issue is not None:
                raise PaError(409, "scope_unavailable", scope_issue["message"], {"scope_issue": scope_issue})
            refs = evidence.validate_refs_for_save(
                conn,
                task_source_id=req.source_id,
                incoming_refs=req.references,
                prev_refs=[],
                allowed_new_keys=allowed_new_keys,
            )
            conn.execute(
                "INSERT INTO pa_tasks (task_id, source_id, source_label, revision, created_at, updated_at)"
                " VALUES (?, ?, ?, 1, ?, ?)",
                (task_id, req.source_id, source_label, now, now),
            )
            conn.execute(
                "INSERT INTO pa_checkpoints (task_id, revision, request_id, request_hash,"
                " goal, hard_constraints, progress, next_step, evidence_refs, saved_at)"
                " VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    req.request_id,
                    req_hash,
                    req.goal,
                    Jsonb(req.hard_constraints),
                    req.progress,
                    req.next_step,
                    Jsonb(refs),
                    now,
                ),
            )
    except psycopg.errors.UniqueViolation as exc:
        replay = _check_existing_request(conn, req.request_id, req_hash)
        if replay is not None:
            return replay
        raise PaError(409, "request_id_reused", "该请求编号已用于其他保存内容") from exc

    return {"task_id": task_id, "revision": 1, "updated_at": now}


def get_task(conn, task_id: str) -> dict[str, Any]:
    with evidence.readonly_snapshot(conn):
        task_row = conn.execute(
            "SELECT task_id, source_id, source_label, revision, created_at, updated_at"
            " FROM pa_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if task_row is None:
            raise PaError(404, "task_not_found", "任务不存在或已删除")

        cp_row = conn.execute(
            "SELECT task_id, revision, goal, hard_constraints, progress, next_step, evidence_refs, saved_at"
            " FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
            (task_id, task_row["revision"]),
        ).fetchone()
        if cp_row is None:
            raise PaError(404, "task_not_found", "任务检查点不存在")

        refs = list(cp_row["evidence_refs"] or [])
        review = evidence.verify_references(conn, refs, task_row["source_id"])
        live_label = review["source_label"] if review["scope_issue"] is None else (
            task_row["source_label"] or "原知识库不可用"
        )
        return {
            "task": {
                "task_id": task_row["task_id"],
                "source_id": task_row["source_id"],
                "source_label": live_label,
                "revision": int(task_row["revision"]),
                "created_at": task_row["created_at"],
                "updated_at": task_row["updated_at"],
            },
            "checkpoint": {
                "task_id": cp_row["task_id"],
                "revision": int(cp_row["revision"]),
                "goal": cp_row["goal"],
                "hard_constraints": list(cp_row["hard_constraints"] or []),
                "progress": cp_row["progress"],
                "next_step": cp_row["next_step"],
                "evidence_refs": refs,
                "saved_at": cp_row["saved_at"],
            },
            "review": review,
        }


def update_task(conn, task_id: str, req: UpdateTaskRequest) -> dict[str, Any]:
    req_hash = _update_payload_digest(task_id, req)
    replay = _check_existing_request(conn, req.request_id, req_hash, task_id=task_id)
    if replay is not None:
        return replay

    snap_task = conn.execute(
        "SELECT task_id, source_id, source_label, revision FROM pa_tasks WHERE task_id = ?",
        (task_id,),
    ).fetchone()
    if snap_task is None:
        raise PaError(404, "task_not_found", "任务不存在或已删除")
    if int(snap_task["revision"]) != req.base_revision:
        raise PaError(
            409,
            "revision_conflict",
            "任务已在其他窗口更新，请查看最新记录或另存为新任务。",
            {"current_revision": int(snap_task["revision"])},
        )

    snap_cp = conn.execute(
        "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
        (task_id, snap_task["revision"]),
    ).fetchone()
    snap_prev_refs = list((snap_cp["evidence_refs"] if snap_cp else None) or [])
    snap_prev_keys = {evidence.ref_identity(r) for r in snap_prev_refs}
    has_new_refs = any(evidence.ref_identity(r.model_dump()) not in snap_prev_keys for r in req.references)

    allowed_new_keys: set[tuple[Any, ...]] = set()
    if has_new_refs:
        prev_assets = [r["asset_id"] for r in snap_prev_refs if r.get("asset_id")]
        allowed_new_keys = evidence.collect_allowed_new_keys(
            conn,
            task_source_id=snap_task["source_id"],
            goal=req.goal,
            hard_constraints=req.hard_constraints,
            max_chars=req.max_chars,
            focus_asset_ids=prev_assets,
        )

    now = store.now_iso_us()
    try:
        with conn:
            locked = conn.execute(
                "SELECT task_id, source_id, source_label, revision FROM pa_tasks WHERE task_id = ? FOR UPDATE",
                (task_id,),
            ).fetchone()
            if locked is None:
                raise PaError(404, "task_not_found", "任务不存在或已删除")
            if int(locked["revision"]) != req.base_revision:
                raise PaError(
                    409,
                    "revision_conflict",
                    "任务已在其他窗口更新，请查看最新记录或另存为新任务。",
                    {"current_revision": int(locked["revision"])},
                )
            prev_cp = conn.execute(
                "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
                (task_id, locked["revision"]),
            ).fetchone()
            prev_refs = list((prev_cp["evidence_refs"] if prev_cp else None) or [])
            refs = evidence.validate_refs_for_save(
                conn,
                task_source_id=locked["source_id"],
                incoming_refs=req.references,
                prev_refs=prev_refs,
                allowed_new_keys=allowed_new_keys,
            )
            new_rev = int(locked["revision"]) + 1
            live_label, scope_issue = evidence.resolve_scope(conn, locked["source_id"])
            updated_label = live_label if scope_issue is None else locked["source_label"]

            conn.execute(
                "INSERT INTO pa_checkpoints (task_id, revision, request_id, request_hash,"
                " goal, hard_constraints, progress, next_step, evidence_refs, saved_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    new_rev,
                    req.request_id,
                    req_hash,
                    req.goal,
                    Jsonb(req.hard_constraints),
                    req.progress,
                    req.next_step,
                    Jsonb(refs),
                    now,
                ),
            )
            conn.execute(
                "UPDATE pa_tasks SET revision = ?, source_label = ?, updated_at = ? WHERE task_id = ?",
                (new_rev, updated_label, now, task_id),
            )
    except psycopg.errors.UniqueViolation as exc:
        replay = _check_existing_request(conn, req.request_id, req_hash, task_id=task_id)
        if replay is not None:
            return replay
        raise PaError(409, "request_id_reused", "该请求编号已用于其他保存内容") from exc

    return {"task_id": task_id, "revision": new_rev, "updated_at": now}


def task_history(conn, task_id: str, *, limit: int = 20, offset: int = 0) -> dict[str, Any]:
    task = conn.execute(
        "SELECT task_id FROM pa_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    if task is None:
        raise PaError(404, "task_not_found", "任务不存在或已删除")

    total = conn.execute(
        "SELECT COUNT(*) FROM pa_checkpoints WHERE task_id = ?", (task_id,)
    ).fetchone()[0]
    rows = conn.execute(
        "SELECT revision, goal, hard_constraints, progress, next_step, evidence_refs, saved_at"
        " FROM pa_checkpoints WHERE task_id = ?"
        " ORDER BY revision DESC LIMIT ? OFFSET ?",
        (task_id, limit, offset),
    ).fetchall()
    items = [
        {
            "revision": int(r["revision"]),
            "goal": r["goal"],
            "hard_constraints": list(r["hard_constraints"] or []),
            "progress": r["progress"],
            "next_step": r["next_step"],
            "evidence_refs": list(r["evidence_refs"] or []),
            "saved_at": r["saved_at"],
        }
        for r in rows
    ]
    return {"task_id": task_id, "items": items, "total": int(total), "limit": limit, "offset": offset}


def review_selection(conn, req: ReviewRequest) -> dict[str, Any]:
    """只读复核当前待复制或待保存的引用列表，不创建或修改检查点。"""
    with evidence.readonly_snapshot(conn):
        source_id = req.source_id
        current_revision: int | None = None
        stale_revision = False

        if req.task_id is not None:
            row = conn.execute(
                "SELECT task_id, source_id, revision FROM pa_tasks WHERE task_id = ?",
                (req.task_id,),
            ).fetchone()
            if row is None:
                raise PaError(404, "task_not_found", "任务不存在或已删除")
            if source_id is not None and source_id != row["source_id"]:
                raise PaError(400, "invalid_input", "已保存任务的知识库范围不可更改")
            source_id = row["source_id"]
            current_revision = int(row["revision"])
            if req.base_revision is not None and req.base_revision != current_revision:
                stale_revision = True

        raw_refs = [r.model_dump() for r in req.references]
        if req.task_id is not None:
            cp = conn.execute(
                "SELECT evidence_refs FROM pa_checkpoints WHERE task_id = ? AND revision = ?",
                (req.task_id, req.base_revision or current_revision),
            ).fetchone()
            saved_meta = {
                evidence.ref_identity(r): r for r in list((cp["evidence_refs"] if cp else None) or [])
            }
            for raw in raw_refs:
                prev = saved_meta.get(evidence.ref_identity(raw))
                if prev:
                    raw.setdefault("name", prev.get("name"))
                    raw.setdefault("page", prev.get("page"))
                    raw.setdefault("sheet", prev.get("sheet"))

        res = evidence.verify_references(conn, raw_refs, source_id)
        res["task_id"] = req.task_id
        res["current_revision"] = current_revision
        res["stale_revision"] = stale_revision
        return res


def delete_task(conn, task_id: str, revision: int) -> dict[str, Any]:
    with conn:
        row = conn.execute(
            "SELECT revision FROM pa_tasks WHERE task_id = ? FOR UPDATE",
            (task_id,),
        ).fetchone()
        if row is None:
            raise PaError(404, "task_not_found", "任务不存在或已删除")
        if int(row["revision"]) != revision:
            raise PaError(
                409,
                "revision_conflict",
                "任务已在其他窗口更新，请查看最新记录后再删除。",
                {"current_revision": int(row["revision"])},
            )
        conn.execute("DELETE FROM pa_tasks WHERE task_id = ?", (task_id,))
        # 来源任务删除即结束其跟进：停止后续检索与送模，旧发现失效（同事务）
        from . import followups as _followups  # noqa: PLC0415 - 避免模块级循环依赖

        _followups.handle_task_deleted(conn, task_id)
    return {"deleted": True}
