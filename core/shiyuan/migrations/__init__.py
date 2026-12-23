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


_MIGRATION_0012_SQL = """
CREATE TABLE IF NOT EXISTS pa_tasks (
    task_id          TEXT PRIMARY KEY,
    source_id        TEXT,
    source_label     TEXT NOT NULL DEFAULT '',
    revision         INTEGER NOT NULL CHECK (revision >= 1),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pa_tasks_recent
    ON pa_tasks(updated_at DESC, task_id);

CREATE TABLE IF NOT EXISTS pa_checkpoints (
    task_id          TEXT NOT NULL REFERENCES pa_tasks(task_id) ON DELETE CASCADE,
    revision         INTEGER NOT NULL CHECK (revision >= 1),
    request_id       TEXT NOT NULL UNIQUE,
    request_hash     TEXT NOT NULL,
    goal             TEXT NOT NULL,
    hard_constraints JSONB NOT NULL DEFAULT '[]'::jsonb,
    progress         TEXT NOT NULL DEFAULT '',
    next_step        TEXT NOT NULL DEFAULT '',
    evidence_refs    JSONB NOT NULL DEFAULT '[]'::jsonb,
    saved_at         TEXT NOT NULL,
    PRIMARY KEY (task_id, revision),
    CHECK (jsonb_typeof(hard_constraints) = 'array'),
    CHECK (jsonb_typeof(evidence_refs) = 'array')
);
"""


_MIGRATION_0013_SQL = """
CREATE TABLE IF NOT EXISTS pa_decisions (
    decision_id      TEXT PRIMARY KEY,
    task_id          TEXT NOT NULL,
    task_revision    INTEGER NOT NULL CHECK (task_revision >= 1),
    request_id       TEXT NOT NULL UNIQUE,
    request_hash     TEXT NOT NULL,
    question         TEXT NOT NULL,
    options_json     JSONB NOT NULL DEFAULT '[]'::jsonb,
    constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    bindings_json    JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluation_json  JSONB NOT NULL DEFAULT '{}'::jsonb,
    rule_version     TEXT NOT NULL,
    fingerprint      TEXT NOT NULL,
    choice           TEXT NOT NULL CHECK (choice IN ('A', 'B', 'defer')),
    rationale        TEXT NOT NULL DEFAULT '',
    next_step        TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    FOREIGN KEY (task_id, task_revision) REFERENCES pa_checkpoints(task_id, revision) ON DELETE CASCADE,
    CHECK (jsonb_typeof(options_json) = 'array'),
    CHECK (jsonb_typeof(constraints_json) = 'array'),
    CHECK (jsonb_typeof(bindings_json) = 'array'),
    CHECK (jsonb_typeof(evaluation_json) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_pa_decisions_task
    ON pa_decisions(task_id, created_at DESC, decision_id);
"""


_MIGRATION_0014_SQL = """
CREATE TABLE IF NOT EXISTS pa_conversations (
    conversation_id TEXT PRIMARY KEY,
    title           TEXT NOT NULL DEFAULT '新对话',
    pinned          BOOLEAN NOT NULL DEFAULT FALSE,
    pinned_at       TEXT,
    linked_task_id  TEXT REFERENCES pa_tasks(task_id) ON DELETE SET NULL,
    source_id       TEXT,
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    last_message_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pa_conv_order
    ON pa_conversations(pinned DESC, updated_at DESC, conversation_id ASC);

CREATE TABLE IF NOT EXISTS pa_turn_requests (
    request_id           TEXT PRIMARY KEY,
    conversation_id      TEXT NOT NULL REFERENCES pa_conversations(conversation_id) ON DELETE CASCADE,
    request_hash         TEXT NOT NULL,
    status               TEXT NOT NULL CHECK (status IN ('running', 'completed', 'cancelled', 'error')),
    user_message_id      TEXT,
    assistant_message_id TEXT,
    error_code           TEXT,
    error_message        TEXT,
    cancel_requested     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_turn_one_running
    ON pa_turn_requests(conversation_id) WHERE status = 'running';
CREATE INDEX IF NOT EXISTS idx_pa_turn_conv_created
    ON pa_turn_requests(conversation_id, created_at DESC);

CREATE TABLE IF NOT EXISTS pa_messages (
    message_id           TEXT PRIMARY KEY,
    conversation_id      TEXT NOT NULL REFERENCES pa_conversations(conversation_id) ON DELETE CASCADE,
    seq                  INTEGER NOT NULL,
    role                 TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    request_id           TEXT,
    reply_to_message_id  TEXT,
    status               TEXT NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'needs_clarification', 'cancelled', 'error', 'invalidated')),
    mode                 TEXT NOT NULL DEFAULT 'local',
    scope_json           JSONB NOT NULL DEFAULT '{}'::jsonb,
    content              TEXT NOT NULL DEFAULT '',
    blocks_json          JSONB NOT NULL DEFAULT '[]'::jsonb,
    gaps_json            JSONB NOT NULL DEFAULT '[]'::jsonb,
    clarification_json   JSONB,
    dependency_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    invalidated_json     JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_calls          INTEGER NOT NULL DEFAULT 0,
    retrieval_calls      INTEGER NOT NULL DEFAULT 0,
    elapsed_ms           INTEGER NOT NULL DEFAULT 0,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    UNIQUE (conversation_id, seq),
    CHECK (jsonb_typeof(blocks_json) = 'array'),
    CHECK (jsonb_typeof(gaps_json) = 'array'),
    CHECK (jsonb_typeof(dependency_refs_json) = 'array'),
    CHECK (jsonb_typeof(invalidated_json) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_pa_messages_conv_seq
    ON pa_messages(conversation_id, seq DESC);

CREATE TABLE IF NOT EXISTS pa_message_citations (
    citation_id     TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES pa_conversations(conversation_id) ON DELETE CASCADE,
    message_id      TEXT NOT NULL REFERENCES pa_messages(message_id) ON DELETE CASCADE,
    n               INTEGER NOT NULL,
    source_id       TEXT,
    source_label    TEXT NOT NULL DEFAULT '',
    origin          TEXT NOT NULL DEFAULT 'found',
    location_id     TEXT NOT NULL,
    asset_id        TEXT NOT NULL,
    version_id      TEXT NOT NULL,
    chunk_id        TEXT NOT NULL,
    span_start      INTEGER NOT NULL,
    span_end        INTEGER NOT NULL,
    normalization   TEXT NOT NULL DEFAULT 'ws-v1',
    quote_hash      TEXT NOT NULL,
    doc_name        TEXT NOT NULL,
    ext             TEXT NOT NULL DEFAULT '',
    page            INTEGER,
    sheet           TEXT,
    excerpt         TEXT NOT NULL DEFAULT '',
    state           TEXT NOT NULL DEFAULT 'current',
    reason          TEXT,
    also_in_json    JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_selected  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TEXT NOT NULL,
    UNIQUE (message_id, n),
    CHECK (jsonb_typeof(also_in_json) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_pa_citations_msg
    ON pa_message_citations(message_id, n);
"""

_MIGRATION_0015_SQL = """
ALTER TABLE pa_messages
    ADD COLUMN IF NOT EXISTS memories_json JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE pa_messages
    ADD COLUMN IF NOT EXISTS created_memories_json JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS pa_memories (
    memory_id            TEXT PRIMARY KEY,
    category             TEXT NOT NULL CHECK (category IN ('preference', 'task_decision', 'source_note', 'entity_link')),
    title                TEXT NOT NULL,
    content              TEXT NOT NULL,
    norm_key             TEXT NOT NULL DEFAULT '',
    why_remembered       TEXT NOT NULL DEFAULT '',
    scope_type           TEXT NOT NULL DEFAULT 'topic' CHECK (scope_type IN ('global', 'task', 'topic')),
    scope_task_id        TEXT REFERENCES pa_tasks(task_id) ON DELETE SET NULL,
    scope_topic          TEXT NOT NULL DEFAULT '',
    use_cases_json       JSONB NOT NULL DEFAULT '[]'::jsonb,
    status               TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('candidate', 'active', 'needs_review', 'archived', 'deleted')),
    locked               BOOLEAN NOT NULL DEFAULT FALSE,
    user_edited          BOOLEAN NOT NULL DEFAULT FALSE,
    auto_override_paused BOOLEAN NOT NULL DEFAULT FALSE,
    user_confirmed       BOOLEAN NOT NULL DEFAULT FALSE,
    current_revision     INTEGER NOT NULL DEFAULT 1,
    created_by           TEXT NOT NULL DEFAULT 'user',
    updated_by           TEXT NOT NULL DEFAULT 'user',
    source_summary       TEXT NOT NULL DEFAULT '',
    last_verified_at     TEXT,
    verify_state         TEXT NOT NULL DEFAULT 'current',
    verify_reason        TEXT,
    search_text          TEXT NOT NULL DEFAULT '',
    tsv                  TSVECTOR GENERATED ALWAYS AS (
        to_tsvector(
            'simple',
            coalesce(title, '') || ' ' || coalesce(content, '') || ' ' || coalesce(scope_topic, '') || ' ' || coalesce(search_text, '')
        )
    ) STORED,
    deleted_at           TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    CHECK (jsonb_typeof(use_cases_json) = 'array')
);
CREATE INDEX IF NOT EXISTS idx_pa_memories_status_updated
    ON pa_memories(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pa_memories_scope_task
    ON pa_memories(scope_task_id) WHERE scope_task_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pa_memories_norm
    ON pa_memories(norm_key);
CREATE INDEX IF NOT EXISTS idx_pa_memories_tsv
    ON pa_memories USING GIN (tsv);

CREATE TABLE IF NOT EXISTS pa_memory_versions (
    version_id     TEXT PRIMARY KEY,
    memory_id      TEXT NOT NULL REFERENCES pa_memories(memory_id) ON DELETE CASCADE,
    revision       INTEGER NOT NULL,
    title          TEXT NOT NULL,
    content        TEXT NOT NULL,
    scope_type     TEXT NOT NULL,
    scope_task_id  TEXT,
    scope_topic    TEXT NOT NULL DEFAULT '',
    why_remembered TEXT NOT NULL DEFAULT '',
    change_reason  TEXT NOT NULL DEFAULT '',
    actor          TEXT NOT NULL DEFAULT 'user',
    created_at     TEXT NOT NULL,
    UNIQUE (memory_id, revision)
);
CREATE INDEX IF NOT EXISTS idx_pa_memory_versions_mem
    ON pa_memory_versions(memory_id, revision DESC);

CREATE TABLE IF NOT EXISTS pa_memory_sources (
    memory_source_id TEXT PRIMARY KEY,
    memory_id        TEXT NOT NULL REFERENCES pa_memories(memory_id) ON DELETE CASCADE,
    revision         INTEGER NOT NULL,
    source_kind      TEXT NOT NULL CHECK (source_kind IN ('user_input', 'conversation_message', 'task_revision', 'decision', 'document_ref')),
    conversation_id  TEXT,
    message_id       TEXT,
    task_id          TEXT,
    task_revision    INTEGER,
    decision_id      TEXT,
    ref_json         JSONB,
    quote_hash       TEXT,
    source_id        TEXT,
    location_id      TEXT,
    asset_id         TEXT,
    version_id       TEXT,
    doc_name         TEXT,
    excerpt          TEXT NOT NULL DEFAULT '',
    local_only       BOOLEAN NOT NULL DEFAULT FALSE,
    state            TEXT NOT NULL DEFAULT 'current',
    source_event_key TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pa_memory_sources_mem
    ON pa_memory_sources(memory_id, revision DESC);
CREATE INDEX IF NOT EXISTS idx_pa_memory_sources_conv
    ON pa_memory_sources(conversation_id) WHERE conversation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pa_memory_sources_asset
    ON pa_memory_sources(asset_id) WHERE asset_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pa_memory_events (
    event_id            TEXT PRIMARY KEY,
    memory_id           TEXT NOT NULL,
    event_type          TEXT NOT NULL,
    actor               TEXT NOT NULL DEFAULT 'user',
    reason              TEXT NOT NULL DEFAULT '',
    idempotency_key     TEXT,
    source_event_key    TEXT,
    suppressed_norm_key TEXT,
    suppressed          BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_mem_event_idem
    ON pa_memory_events(idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pa_mem_event_src_key
    ON pa_memory_events(source_event_key) WHERE suppressed = TRUE;
CREATE INDEX IF NOT EXISTS idx_pa_mem_event_norm_suppressed
    ON pa_memory_events(suppressed_norm_key) WHERE suppressed = TRUE;
CREATE INDEX IF NOT EXISTS idx_pa_mem_event_mem
    ON pa_memory_events(memory_id, created_at DESC);

CREATE TABLE IF NOT EXISTS pa_memory_relations (
    relation_id    TEXT PRIMARY KEY,
    from_memory_id TEXT NOT NULL REFERENCES pa_memories(memory_id) ON DELETE CASCADE,
    to_memory_id   TEXT NOT NULL REFERENCES pa_memories(memory_id) ON DELETE CASCADE,
    relation_type  TEXT NOT NULL CHECK (relation_type IN ('related_project', 'supersedes', 'conflicts_with')),
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    UNIQUE (from_memory_id, to_memory_id, relation_type)
);
"""

_MIGRATION_0016_SQL = """
ALTER TABLE pa_messages
    ADD COLUMN IF NOT EXISTS maintenance_json JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE TABLE IF NOT EXISTS pa_maintenance_settings (
    singleton_id INTEGER PRIMARY KEY DEFAULT 1 CHECK (singleton_id = 1),
    enabled      BOOLEAN NOT NULL DEFAULT TRUE,
    paused_at    TEXT,
    updated_at   TEXT NOT NULL
);
INSERT INTO pa_maintenance_settings (singleton_id, enabled, paused_at, updated_at)
VALUES (1, TRUE, NULL, '2026-12-17T00:00:00+00:00')
ON CONFLICT (singleton_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS pa_maintenance_events (
    event_id     TEXT PRIMARY KEY,
    event_key    TEXT NOT NULL UNIQUE,
    event_type   TEXT NOT NULL CHECK (event_type IN ('turn_completed', 'source_changed')),
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status       TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'done', 'skipped', 'failed')),
    attempts     INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    last_error   TEXT,
    created_at   TEXT NOT NULL,
    processed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pa_maint_events_status
    ON pa_maintenance_events(status, created_at ASC);

CREATE TABLE IF NOT EXISTS pa_maintenance_actions (
    action_id       TEXT PRIMARY KEY,
    event_id        TEXT REFERENCES pa_maintenance_events(event_id) ON DELETE SET NULL,
    memory_id       TEXT,
    action_type     TEXT NOT NULL
        CHECK (action_type IN ('created', 'updated', 'merged', 'conflict', 'deactivated', 'skipped')),
    summary         TEXT NOT NULL,
    before_revision INTEGER,
    after_revision  INTEGER,
    before_content  TEXT,
    after_content   TEXT,
    proposed_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    resolved        BOOLEAN NOT NULL DEFAULT FALSE,
    resolution      TEXT,
    undone          BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TEXT NOT NULL,
    resolved_at     TEXT,
    undone_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_pa_maint_actions_created
    ON pa_maintenance_actions(created_at DESC);
"""

_MIGRATION_0017_SQL = """
ALTER TABLE pa_memory_sources ADD COLUMN IF NOT EXISTS heading_context TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_pa_maint_actions_mem
    ON pa_maintenance_actions(memory_id) WHERE memory_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pa_maint_actions_event
    ON pa_maintenance_actions(event_id) WHERE event_id IS NOT NULL;
"""


def _migrate_v17_hook(conn) -> None:
    from ..personal_agent import maintenance

    maintenance.run_v17_upgrade_repair(conn)


_MIGRATION_0018_SQL = """
CREATE TABLE IF NOT EXISTS pa_followup_state (
    singleton_id  INTEGER PRIMARY KEY DEFAULT 1 CHECK (singleton_id = 1),
    enabled       BOOLEAN NOT NULL DEFAULT TRUE,
    baseline_at   TEXT,
    paused_at     TEXT,
    last_run_at   TEXT,
    last_error    TEXT,
    updated_at    TEXT NOT NULL
);
INSERT INTO pa_followup_state (singleton_id, enabled, baseline_at, paused_at, last_run_at, last_error, updated_at)
VALUES (1, TRUE, NULL, NULL, NULL, NULL, '2026-12-17T00:00:00+00:00')
ON CONFLICT (singleton_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS pa_followups (
    followup_id        TEXT PRIMARY KEY,
    conversation_id    TEXT REFERENCES pa_conversations(conversation_id) ON DELETE CASCADE,
    message_id         TEXT,
    task_id            TEXT,
    origin_kind        TEXT NOT NULL DEFAULT 'conversation_gap'
        CHECK (origin_kind IN ('conversation_gap', 'deferred_decision', 'task')),
    gap_text           TEXT NOT NULL,
    question_text      TEXT NOT NULL DEFAULT '',
    subject            TEXT NOT NULL,
    qualifiers_json    JSONB NOT NULL DEFAULT '[]'::jsonb,
    scope_type         TEXT NOT NULL DEFAULT 'all' CHECK (scope_type IN ('task', 'source', 'all')),
    scope_source_id    TEXT,
    scope_task_id      TEXT,
    source_object_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    start_ref_json     JSONB,
    due_at             TEXT,
    status             TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'resolved', 'cancelled')),
    completion_json    JSONB NOT NULL DEFAULT '{}'::jsonb,
    reminder_json      JSONB NOT NULL DEFAULT '{}'::jsonb,
    depends_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key    TEXT UNIQUE,
    checked_until      TEXT,
    last_checked_at    TEXT,
    last_check_count   INTEGER NOT NULL DEFAULT 0,
    revision           INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    resolved_at        TEXT,
    CHECK (jsonb_typeof(qualifiers_json) = 'array'),
    CHECK (jsonb_typeof(source_object_json) = 'object'),
    CHECK (jsonb_typeof(completion_json) = 'object'),
    CHECK (jsonb_typeof(reminder_json) = 'object'),
    CHECK (jsonb_typeof(depends_json) = 'object')
);
CREATE INDEX IF NOT EXISTS idx_pa_followups_status
    ON pa_followups(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pa_followups_conversation
    ON pa_followups(conversation_id) WHERE conversation_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pa_findings (
    finding_id     TEXT PRIMARY KEY,
    followup_id    TEXT NOT NULL REFERENCES pa_followups(followup_id) ON DELETE CASCADE,
    dedup_key      TEXT NOT NULL,
    state          TEXT NOT NULL DEFAULT 'ready'
        CHECK (state IN ('ready', 'candidate', 'resolved', 'dismissed', 'invalidated')),
    silence_reason TEXT,
    summary        TEXT NOT NULL DEFAULT '',
    evidence_json  JSONB NOT NULL DEFAULT '[]'::jsonb,
    pending_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    model_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    depends_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    asset_id       TEXT NOT NULL DEFAULT '',
    version_id     TEXT NOT NULL DEFAULT '',
    observed_at    TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    feedback       TEXT,
    CHECK (jsonb_typeof(evidence_json) = 'array'),
    CHECK (jsonb_typeof(pending_json) = 'object'),
    CHECK (jsonb_typeof(model_json) = 'object'),
    CHECK (jsonb_typeof(depends_json) = 'object')
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_findings_dedup
    ON pa_findings(followup_id, dedup_key);
CREATE INDEX IF NOT EXISTS idx_pa_findings_followup_state
    ON pa_findings(followup_id, state);
"""


def _migrate_v18_hook(conn) -> None:
    from ..personal_agent import maintenance

    maintenance.revalidate_pending_conflicts(conn)


_MIGRATION_0019_SQL = """
ALTER TABLE pa_followups
    ADD COLUMN IF NOT EXISTS cursor_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS lookback_at TEXT,
    ADD COLUMN IF NOT EXISTS stopped_reason TEXT;
ALTER TABLE pa_followups DROP CONSTRAINT IF EXISTS pa_followups_status_check;
ALTER TABLE pa_followups
    ADD CONSTRAINT pa_followups_status_check
        CHECK (status IN ('active', 'paused', 'resolved', 'cancelled', 'expired')),
    ADD CONSTRAINT pa_followups_cursor_check CHECK (jsonb_typeof(cursor_json) = 'object');

ALTER TABLE pa_findings
    ADD COLUMN IF NOT EXISTS review_key TEXT,
    ADD COLUMN IF NOT EXISTS claimed_at TEXT,
    ADD COLUMN IF NOT EXISTS prev_state TEXT;
ALTER TABLE pa_findings DROP CONSTRAINT IF EXISTS pa_findings_state_check;
ALTER TABLE pa_findings
    ADD CONSTRAINT pa_findings_state_check
        CHECK (state IN ('ready', 'candidate', 'reviewing', 'resolved', 'dismissed', 'invalidated'));
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_findings_review
    ON pa_findings(followup_id, review_key) WHERE review_key IS NOT NULL;
-- 静默候选仍按 (跟进, 原因+片段) 去重；复核行改由 review_key 唯一索引约束，避免两个唯一索引同时冲突
DROP INDEX IF EXISTS idx_pa_findings_dedup;
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_findings_dedup
    ON pa_findings(followup_id, dedup_key) WHERE review_key IS NULL;
"""


def _migrate_v19_hook(conn) -> None:
    from ..personal_agent import followups

    followups.reconcile_orphans(conn)


_MIGRATION_0020_SQL = """
ALTER TABLE pa_followups
    ADD COLUMN IF NOT EXISTS resolved_by_finding_id TEXT;
CREATE INDEX IF NOT EXISTS idx_pa_followups_resolved_by
    ON pa_followups(resolved_by_finding_id) WHERE resolved_by_finding_id IS NOT NULL;
"""


def _migrate_v20_hook(conn) -> None:
    from ..personal_agent import followups

    followups.compat_v19_records(conn)


_MIGRATION_0021_SQL = """
ALTER TABLE pa_findings
    ADD COLUMN IF NOT EXISTS review_state TEXT,
    ADD COLUMN IF NOT EXISTS review_attempts INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS review_next_at TEXT,
    ADD COLUMN IF NOT EXISTS review_error TEXT,
    ADD COLUMN IF NOT EXISTS seen_at TEXT;
ALTER TABLE pa_findings DROP CONSTRAINT IF EXISTS pa_findings_review_state_check;
ALTER TABLE pa_findings
    ADD CONSTRAINT pa_findings_review_state_check
        CHECK (review_state IS NULL OR review_state IN ('pending', 'reviewing', 'done', 'rejected', 'exhausted', 'legacy'));
CREATE INDEX IF NOT EXISTS idx_pa_findings_review_pending
    ON pa_findings(review_state, review_next_at) WHERE review_state IS NOT NULL;
"""


def _migrate_v21_hook(conn) -> None:
    from ..personal_agent import followups

    followups.compat_v20_records(conn)


def _migrate_v22_hook(conn) -> None:
    """渐进启用 pgvector 0.8.x（halfvec 双读列）；无扩展或无权限时安全跳过并保持 BYTEA/int8 回退。"""
    conn.execute("SAVEPOINT sp_pgvector_v22")
    try:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
        conn.execute("ALTER TABLE chunk_embeddings ADD COLUMN IF NOT EXISTS embedding halfvec")
        conn.execute("RELEASE SAVEPOINT sp_pgvector_v22")
    except Exception:  # noqa: BLE001 - 外部 PG 未安装 pgvector 或无权限时保持兼容
        conn.execute("ROLLBACK TO SAVEPOINT sp_pgvector_v22")
        conn.execute("RELEASE SAVEPOINT sp_pgvector_v22")


_MIGRATION_0023_SQL = """
CREATE TABLE IF NOT EXISTS pa_turn_traces (
    trace_id              TEXT PRIMARY KEY,
    conversation_id       TEXT NOT NULL,
    message_id            TEXT,
    request_id            TEXT NOT NULL,
    execution_mode        TEXT NOT NULL DEFAULT 'direct',
    steps_json            TEXT NOT NULL DEFAULT '[]',
    excluded_sources_json TEXT NOT NULL DEFAULT '[]',
    verification_json     TEXT NOT NULL DEFAULT '{}',
    usage_json            TEXT NOT NULL DEFAULT '{}',
    created_at            TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_pa_turn_traces_conv_msg
    ON pa_turn_traces (conversation_id, message_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_pa_turn_traces_req
    ON pa_turn_traces (conversation_id, request_id);
"""


_MIGRATION_0024_SQL = """
ALTER TABLE pa_memories
    ADD COLUMN IF NOT EXISTS memory_layer TEXT NOT NULL DEFAULT 'project_memory',
    ADD COLUMN IF NOT EXISTS superseded_by TEXT,
    ADD COLUMN IF NOT EXISTS last_recalled_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_pa_memories_layer
    ON pa_memories (memory_layer, status);

CREATE TABLE IF NOT EXISTS pa_skills (
    skill_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    trigger_keywords_json TEXT NOT NULL DEFAULT '[]',
    prompt_template TEXT NOT NULL,
    allowed_tools_json TEXT NOT NULL DEFAULT '[]',
    scope_type TEXT NOT NULL DEFAULT 'global',
    scope_task_id TEXT,
    is_builtin BOOLEAN NOT NULL DEFAULT FALSE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    usage_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


_MIGRATION_0025_SQL = """
ALTER TABLE pa_followups
    ADD COLUMN IF NOT EXISTS routine_kind TEXT,
    ADD COLUMN IF NOT EXISTS schedule_cron TEXT,
    ADD COLUMN IF NOT EXISTS last_digest_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_pa_followups_routine
    ON pa_followups (routine_kind) WHERE routine_kind IS NOT NULL;
"""


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=9,
        name="0009_v0_8_1_foundation",
        sql=_MIGRATION_0009_SQL,
    ),
    Migration(version=10, name="0010_saved_tasks", sql=_MIGRATION_0010_SQL),
    Migration(version=11, name="0011_smart_search", sql=_MIGRATION_0011_SQL),
    Migration(version=12, name="0012_personal_agent_tasks", sql=_MIGRATION_0012_SQL),
    Migration(version=13, name="0013_personal_agent_decisions", sql=_MIGRATION_0013_SQL),
    Migration(version=14, name="0014_personal_agent_conversations", sql=_MIGRATION_0014_SQL),
    Migration(version=15, name="0015_personal_agent_memories", sql=_MIGRATION_0015_SQL),
    Migration(version=16, name="0016_personal_agent_maintenance", sql=_MIGRATION_0016_SQL),
    Migration(version=17, name="0017_personal_agent_beta53_fixes", sql=_MIGRATION_0017_SQL, hook=_migrate_v17_hook),
    Migration(version=18, name="0018_personal_agent_followups", sql=_MIGRATION_0018_SQL, hook=_migrate_v18_hook),
    Migration(version=19, name="0019_personal_agent_followup_review", sql=_MIGRATION_0019_SQL, hook=_migrate_v19_hook),
    Migration(version=20, name="0020_personal_agent_followup_completion", sql=_MIGRATION_0020_SQL, hook=_migrate_v20_hook),
    Migration(version=21, name="0021_personal_agent_followup_review_queue", sql=_MIGRATION_0021_SQL, hook=_migrate_v21_hook),
    Migration(version=22, name="0022_pgvector_dual_read", sql="SELECT 1;", hook=_migrate_v22_hook),
    Migration(version=23, name="0023_pa_turn_traces", sql=_MIGRATION_0023_SQL),
    Migration(version=24, name="0024_pa_memory_layers_and_skills", sql=_MIGRATION_0024_SQL),
    Migration(version=25, name="0025_pa_routines_extension", sql=_MIGRATION_0025_SQL),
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
