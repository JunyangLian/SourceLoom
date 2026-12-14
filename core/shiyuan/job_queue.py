"""基于 PostgreSQL 的持久化异步任务队列（v0.8.1 Stage 0）。

取代认知层与重型后台任务的裸守护线程，提供：
- 幂等入队（`idempotency_key` 去重，避免重复执行与重复扣费）；
- 并发安全抢占（`FOR UPDATE SKIP LOCKED`）；
- 状态机（`queued -> running -> succeeded | failed | cancelled | paused_budget`）；
- 指数退避重试与最大重试上限；
- 进程异常崩溃重启后自动回收卡死的 `running` 任务。
"""

from __future__ import annotations

import json
import os
import socket
import uuid
from typing import Any

ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}
ALL_STATUSES = {"queued", "running", "succeeded", "failed", "cancelled", "paused_budget"}


def _default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _row_to_dict(row) -> dict:
    if row is None:
        return {}
    data = dict(row)
    for key in ("payload_json", "budget_cap_json", "result_json"):
        value = data.get(key)
        if isinstance(value, str):
            try:
                data[key] = json.loads(value)
            except ValueError:
                pass
    for key in ("run_after", "locked_at", "created_at", "updated_at", "finished_at"):
        value = data.get(key)
        if value is not None and hasattr(value, "isoformat"):
            data[key] = value.isoformat()
    return data


def enqueue(conn, kind: str, payload: dict[str, Any] | None = None, *,
            project_id: str | None = None,
            idempotency_key: str | None = None,
            priority: int = 50,
            max_attempts: int = 3,
            budget_cap: dict[str, Any] | None = None,
            delay_seconds: int = 0) -> dict:
    """幂等入队：若相同 idempotency_key 已存在则返回原任务记录。"""
    clean_kind = (kind or "").strip()
    if not clean_kind:
        raise ValueError("任务类型 kind 不能为空")
    max_attempts = max(1, min(int(max_attempts), 10))
    priority = max(0, min(int(priority), 100))
    delay_seconds = max(0, int(delay_seconds))
    job_id = "job_" + uuid.uuid4().hex[:16]
    payload_str = json.dumps(payload or {}, ensure_ascii=False)
    budget_str = json.dumps(budget_cap or {}, ensure_ascii=False)

    if idempotency_key:
        existing = conn.execute(
            "SELECT * FROM cognitive_jobs WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            result = _row_to_dict(existing)
            result["deduplicated"] = True
            return result

    row = conn.execute(
        "INSERT INTO cognitive_jobs"
        " (job_id, kind, project_id, idempotency_key, payload_json, status,"
        "  priority, attempts, max_attempts, budget_cap_json, run_after)"
        " VALUES (?, ?, ?, ?, ?::jsonb, 'queued', ?, 0, ?, ?::jsonb,"
        "  now() + (? * INTERVAL '1 second'))"
        " ON CONFLICT (idempotency_key) DO NOTHING"
        " RETURNING *",
        (job_id, clean_kind, project_id, idempotency_key, payload_str,
         priority, max_attempts, budget_str, delay_seconds),
    ).fetchone()
    if row is None and idempotency_key:
        existing = conn.execute(
            "SELECT * FROM cognitive_jobs WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        result = _row_to_dict(existing)
        result["deduplicated"] = True
        return result
    result = _row_to_dict(row)
    result["deduplicated"] = False
    return result


def claim_next(conn, *, kinds: list[str] | None = None,
               worker_id: str | None = None) -> dict | None:
    """使用 SKIP LOCKED 抢占一条到期可执行任务并置为 running。"""
    worker = worker_id or _default_worker_id()
    with conn:
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            candidate = conn.execute(
                f"SELECT job_id FROM cognitive_jobs"
                f" WHERE status = 'queued' AND run_after <= now()"
                f" AND kind IN ({placeholders})"
                f" ORDER BY priority DESC, created_at ASC"
                f" LIMIT 1 FOR UPDATE SKIP LOCKED",
                list(kinds),
            ).fetchone()
        else:
            candidate = conn.execute(
                "SELECT job_id FROM cognitive_jobs"
                " WHERE status = 'queued' AND run_after <= now()"
                " ORDER BY priority DESC, created_at ASC"
                " LIMIT 1 FOR UPDATE SKIP LOCKED"
            ).fetchone()
        if candidate is None:
            return None
        row = conn.execute(
            "UPDATE cognitive_jobs"
            " SET status = 'running', attempts = attempts + 1,"
            "     locked_by = ?, locked_at = now(), updated_at = now()"
            " WHERE job_id = ?"
            " RETURNING *",
            (worker, candidate["job_id"]),
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def mark_succeeded(conn, job_id: str, result: dict[str, Any] | None = None) -> dict | None:
    row = conn.execute(
        "UPDATE cognitive_jobs"
        " SET status = 'succeeded', result_json = ?::jsonb, error = NULL,"
        "     locked_by = NULL, locked_at = NULL,"
        "     updated_at = now(), finished_at = now()"
        " WHERE job_id = ? AND status = 'running'"
        " RETURNING *",
        (json.dumps(result or {}, ensure_ascii=False), job_id),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def mark_failed(conn, job_id: str, error: str, *,
                retryable: bool = True,
                backoff_base_seconds: int = 15) -> dict | None:
    """标记失败；若可重试且未达 max_attempts，自动指数退避重新入队。"""
    current = conn.execute(
        "SELECT attempts, max_attempts, status FROM cognitive_jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if current is None or current["status"] == "cancelled":
        return None
    attempts = int(current["attempts"])
    max_attempts = int(current["max_attempts"])
    message = str(error or "unknown error")[:1000]
    if retryable and attempts < max_attempts:
        delay = min(3600, max(1, backoff_base_seconds) * (2 ** max(0, attempts - 1)))
        row = conn.execute(
            "UPDATE cognitive_jobs"
            " SET status = 'queued', error = ?, locked_by = NULL, locked_at = NULL,"
            "     run_after = now() + (? * INTERVAL '1 second'), updated_at = now()"
            " WHERE job_id = ?"
            " RETURNING *",
            (message, delay, job_id),
        ).fetchone()
    else:
        row = conn.execute(
            "UPDATE cognitive_jobs"
            " SET status = 'failed', error = ?, locked_by = NULL, locked_at = NULL,"
            "     updated_at = now(), finished_at = now()"
            " WHERE job_id = ?"
            " RETURNING *",
            (message, job_id),
        ).fetchone()
    return _row_to_dict(row) if row is not None else None


def mark_paused_budget(conn, job_id: str, reason: str) -> dict | None:
    row = conn.execute(
        "UPDATE cognitive_jobs"
        " SET status = 'paused_budget', error = ?, locked_by = NULL, locked_at = NULL,"
        "     updated_at = now()"
        " WHERE job_id = ? AND status IN ('queued', 'running')"
        " RETURNING *",
        (str(reason or "budget exceeded")[:500], job_id),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def cancel(conn, job_id: str, reason: str = "cancelled by user") -> dict | None:
    row = conn.execute(
        "UPDATE cognitive_jobs"
        " SET status = 'cancelled', error = ?, locked_by = NULL, locked_at = NULL,"
        "     updated_at = now(), finished_at = now()"
        " WHERE job_id = ? AND status IN ('queued', 'running', 'paused_budget')"
        " RETURNING *",
        (str(reason)[:500], job_id),
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def recover_stale_running(conn, *, stale_seconds: int = 300) -> int:
    """核心重启或超时后，把遗留的 running 任务重新置回 queued（或超限置 failed）。"""
    stale_seconds = max(0, int(stale_seconds))
    requeued = conn.execute(
        "UPDATE cognitive_jobs"
        " SET status = CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END,"
        "     error = COALESCE(error, 'recovered after interrupted worker'),"
        "     locked_by = NULL, locked_at = NULL,"
        "     run_after = now(), updated_at = now(),"
        "     finished_at = CASE WHEN attempts < max_attempts THEN NULL ELSE now() END"
        " WHERE status = 'running'"
        " AND (locked_at IS NULL OR locked_at <= now() - (? * INTERVAL '1 second'))",
        (stale_seconds,),
    ).rowcount
    return int(requeued or 0)


def get_job(conn, job_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM cognitive_jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    return _row_to_dict(row) if row is not None else None


def list_jobs(conn, *, project_id: str | None = None,
              status: str | None = None, kind: str | None = None,
              limit: int = 50) -> dict:
    clauses: list[str] = []
    params: list[Any] = []
    if project_id:
        clauses.append("project_id = ?")
        params.append(project_id)
    if status:
        if status not in ALL_STATUSES:
            raise ValueError(f"未知任务状态：{status}")
        clauses.append("status = ?")
        params.append(status)
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    limit = max(1, min(int(limit), 200))
    params.append(limit)
    rows = conn.execute(
        f"SELECT * FROM cognitive_jobs{where} ORDER BY created_at DESC LIMIT ?",
        params,
    ).fetchall()
    return {"items": [_row_to_dict(row) for row in rows]}
