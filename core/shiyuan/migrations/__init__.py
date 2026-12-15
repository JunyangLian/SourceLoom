"""PostgreSQL 版本化增量迁移框架（v0.8.1 Stage 0）。

设计原则：
- 只做增量演进（ADD TABLE / ADD COLUMN IF NOT EXISTS / CREATE INDEX IF NOT EXISTS），
  永不破坏旧版用户数据；
- 每次迁移写入 `schema_migrations(version, name, checksum, applied_at)`，幂等可重跑；
- 单个迁移在独立事务中执行，失败自动回滚，不留下半迁移状态；
- 跨应用版本首次启动时自动记录 `app_upgraded` 维护事件。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str
    hook: Callable | None = None


_BOOTSTRAP_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    checksum   TEXT NOT NULL,
    applied_at TEXT NOT NULL
);
"""

_MIGRATION_0009_SQL = """
CREATE TABLE IF NOT EXISTS cognitive_jobs (
    job_id          TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,
    project_id      TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
    idempotency_key TEXT UNIQUE,
    payload_json    JSONB NOT NULL DEFAULT '{}'::jsonb,
    status          TEXT NOT NULL DEFAULT 'queued',
    priority        INTEGER NOT NULL DEFAULT 50,
    attempts        INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL DEFAULT 3,
    budget_cap_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_json     JSONB,
    error           TEXT,
    run_after       TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_by       TEXT,
    locked_at       TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_cog_jobs_sched
    ON cognitive_jobs(status, run_after, priority DESC);
CREATE INDEX IF NOT EXISTS idx_cog_jobs_project
    ON cognitive_jobs(project_id, status);

CREATE TABLE IF NOT EXISTS cognitive_usage_ledger (
    usage_id        TEXT PRIMARY KEY,
    job_id          TEXT REFERENCES cognitive_jobs(job_id) ON DELETE SET NULL,
    project_id      TEXT,
    action          TEXT NOT NULL,
    provider        TEXT NOT NULL,
    model           TEXT,
    input_tokens    INTEGER NOT NULL DEFAULT 0,
    output_tokens   INTEGER NOT NULL DEFAULT 0,
    web_queries     INTEGER NOT NULL DEFAULT 0,
    estimated_cost  DOUBLE PRECISION NOT NULL DEFAULT 0,
    redacted        BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_cog_usage_day
    ON cognitive_usage_ledger(created_at, project_id);
"""

_MIGRATION_0010_SQL = """
CREATE TABLE IF NOT EXISTS task_contexts (
    task_id          TEXT PRIMARY KEY,
    project_id       TEXT,
    source_id        TEXT,
    goal             TEXT NOT NULL,
    hard_constraints JSONB NOT NULL DEFAULT '[]'::jsonb,
    max_chars        INTEGER NOT NULL,
    mcp_enabled      BOOLEAN NOT NULL DEFAULT FALSE,
    revision         INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_contexts_scope
    ON task_contexts(source_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS task_decisions (
    decision_id      TEXT PRIMARY KEY,
    task_id          TEXT NOT NULL REFERENCES task_contexts(task_id) ON DELETE CASCADE,
    task_revision    INTEGER NOT NULL,
    goal             TEXT NOT NULL,
    decision         TEXT NOT NULL,
    rationale        TEXT NOT NULL,
    next_step        TEXT NOT NULL,
    evidence_refs    JSONB NOT NULL,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_decisions_task
    ON task_decisions(task_id, created_at DESC);
"""


_MIGRATION_0011_SQL = """
CREATE TABLE IF NOT EXISTS smart_search_sessions (
    session_id TEXT PRIMARY KEY,
    source_id TEXT,
    turns JSONB NOT NULL DEFAULT '[]'::jsonb,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_smart_recent ON smart_search_sessions(updated_at DESC);
"""


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=9,
        name="0009_v0_8_1_foundation",
        sql=_MIGRATION_0009_SQL,
    ),
    Migration(version=10, name="0010_saved_tasks", sql=_MIGRATION_0010_SQL),
    Migration(version=11, name="0011_smart_search", sql=_MIGRATION_0011_SQL),
)


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.strip().encode("utf-8")).hexdigest()[:16]


def current_version(conn) -> int:
    conn.executescript(_BOOTSTRAP_SQL)
    row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
    return int(row["v"]) if row is not None else 0


def applied_versions(conn) -> list[dict]:
    conn.executescript(_BOOTSTRAP_SQL)
    rows = conn.execute(
        "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version"
    ).fetchall()
    return [dict(row) for row in rows]


def apply_all(conn) -> list[int]:
    """按版本号顺序幂等执行所有未应用的迁移；返回本次新应用的版本号列表。"""
    from .. import store

    conn.executescript(_BOOTSTRAP_SQL)
    existing = {
        int(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    newly_applied: list[int] = []
    for migration in sorted(MIGRATIONS, key=lambda item: item.version):
        if migration.version in existing:
            continue
        with conn:
            conn.executescript(migration.sql)
            if migration.hook is not None:
                migration.hook(conn)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum, applied_at)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT (version) DO NOTHING",
                (migration.version, migration.name, _checksum(migration.sql), store.now_iso()),
            )
            store.log_event(
                conn, "schema_migrated", None,
                detail=f"v{migration.version}:{migration.name}", outcome="ok",
            )
        newly_applied.append(migration.version)
    return newly_applied


def record_app_version(conn, version: str) -> str | None:
    """记录当前应用版本；若与上次版本不同则写入升级事件并返回旧版本号。"""
    from .. import store

    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'app_version'"
    ).fetchone()
    previous = row["value"] if row is not None else None
    if previous != version:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('app_version', ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (version,),
        )
        if previous:
            store.log_event(
                conn, "app_upgraded", None,
                detail=f"{previous} -> {version}", outcome="ok",
            )
    return previous
