"""PostgreSQL 存储层：连接、Schema 与初始化。

历史版本使用内嵌 SQLite；现在统一改用 PostgreSQL。为了尽量少改动上层模块，
这里提供一个轻量连接包装：
- 仍接受 `?` 占位符（内部转换为 psycopg 的 `%s`，并处理字面量 `%`）；
- 行对象同时支持 `row[0]` 与 `row["col"]`、`.keys()`、`dict(row)`，与 sqlite3.Row 用法兼容；
- 提供 `execute / executemany / executescript / commit / close`。

全文检索改用 PostgreSQL `tsvector`：`chunks.search_text` 存应用层（jieba）分词后的文本，
`chunks.tsv` 为 `to_tsvector('simple', search_text)` 的生成列，并建 GIN 索引。
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any, Iterable, Sequence

import psycopg

from . import config
from .config import db_path  # 兼容旧调用点（mcp_server 等）；PG 下不作为连接目标

SCHEMA_VERSION = 21

# 迁移为 PostgreSQL 后的完整结构（全新库，不再需要 SQLite 的补列/备份逻辑）。
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id    TEXT PRIMARY KEY,
    root_uri     TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    policy       TEXT NOT NULL DEFAULT 'readonly',
    excludes     TEXT NOT NULL DEFAULT '[]',
    state        TEXT NOT NULL DEFAULT 'active',
    health       TEXT NOT NULL DEFAULT 'unknown',
    selection_mode INTEGER NOT NULL DEFAULT 0,
    kind         TEXT NOT NULL DEFAULT 'folder',
    last_scan_at TEXT,
    l0_completed_at TEXT,
    l1_completed_at TEXT,
    l2_completed_at TEXT,
    full_coverage_at TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    asset_id   TEXT PRIMARY KEY,
    kind       TEXT NOT NULL DEFAULT 'file',
    lifecycle  TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_locations (
    location_id    TEXT PRIMARY KEY,
    asset_id       TEXT NOT NULL REFERENCES assets(asset_id),
    source_id      TEXT NOT NULL REFERENCES sources(source_id),
    path           TEXT NOT NULL,
    rel_path       TEXT NOT NULL,
    native_file_id TEXT,
    availability   TEXT NOT NULL DEFAULT 'AVAILABLE',
    size           INTEGER NOT NULL DEFAULT 0,
    mtime_ns       BIGINT NOT NULL DEFAULT 0,
    ext            TEXT NOT NULL DEFAULT '',
    selected       INTEGER NOT NULL DEFAULT 1,
    selected_at    TEXT,
    first_seen_at  TEXT NOT NULL,
    last_seen_at   TEXT NOT NULL,
    UNIQUE (source_id, path)
);

CREATE INDEX IF NOT EXISTS idx_locations_asset ON asset_locations(asset_id);
CREATE INDEX IF NOT EXISTS idx_locations_native ON asset_locations(source_id, native_file_id);
CREATE INDEX IF NOT EXISTS idx_locations_avail ON asset_locations(source_id, availability);

CREATE TABLE IF NOT EXISTS projects (
    project_id       TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'active',
    kind             TEXT NOT NULL DEFAULT 'standard',
    retrieval_policy TEXT NOT NULL DEFAULT 'project_first',
    privacy_policy   TEXT NOT NULL DEFAULT 'external_allowed',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_global
    ON projects(kind) WHERE kind = 'global';

CREATE TABLE IF NOT EXISTS project_sources (
    project_id       TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    source_id        TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    relation_type    TEXT NOT NULL DEFAULT 'primary',
    retrieval_policy TEXT NOT NULL DEFAULT 'inherit',
    path_prefix      TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    PRIMARY KEY (project_id, source_id)
);

CREATE INDEX IF NOT EXISTS idx_project_sources_source
    ON project_sources(source_id);

CREATE TABLE IF NOT EXISTS project_assets (
    project_id      TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    asset_id        TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    membership_type TEXT NOT NULL DEFAULT 'primary',
    priority        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TEXT NOT NULL,
    PRIMARY KEY (project_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_project_assets_asset
    ON project_assets(asset_id);
CREATE INDEX IF NOT EXISTS idx_project_assets_type
    ON project_assets(project_id, membership_type);

CREATE TABLE IF NOT EXISTS content_versions (
    version_id  TEXT PRIMARY KEY,
    asset_id    TEXT NOT NULL REFERENCES assets(asset_id),
    hash        TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    BIGINT NOT NULL,
    observed_at TEXT NOT NULL,
    is_current  INTEGER NOT NULL DEFAULT 1,
    state       TEXT NOT NULL DEFAULT 'confirmed'
);

CREATE INDEX IF NOT EXISTS idx_versions_asset ON content_versions(asset_id, is_current);
CREATE INDEX IF NOT EXISTS idx_versions_state ON content_versions(asset_id, state);

CREATE TABLE IF NOT EXISTS version_candidates (
    candidate_id    TEXT PRIMARY KEY,
    source_id       TEXT NOT NULL,
    kind            TEXT NOT NULL,
    asset_id        TEXT NOT NULL,
    base_asset_id   TEXT,
    family_id       TEXT,
    left_version_id TEXT,
    right_version_id TEXT,
    similarity      DOUBLE PRECISION,
    reason          TEXT,
    state           TEXT NOT NULL DEFAULT 'pending',
    resolution      TEXT,
    error           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (source_id, kind, asset_id, left_version_id)
);

CREATE INDEX IF NOT EXISTS idx_version_candidates_state
    ON version_candidates(state, updated_at);
CREATE INDEX IF NOT EXISTS idx_version_candidates_asset
    ON version_candidates(asset_id);

CREATE TABLE IF NOT EXISTS source_scan_runs (
    run_id        TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL,
    state         TEXT NOT NULL,
    files_seen    INTEGER NOT NULL DEFAULT 0,
    files_new     INTEGER NOT NULL DEFAULT 0,
    files_updated INTEGER NOT NULL DEFAULT 0,
    files_moved   INTEGER NOT NULL DEFAULT 0,
    files_missing INTEGER NOT NULL DEFAULT 0,
    files_skipped INTEGER NOT NULL DEFAULT 0,
    skip_reasons  TEXT,
    errors        INTEGER NOT NULL DEFAULT 0,
    message       TEXT,
    started_at    TEXT NOT NULL,
    finished_at   TEXT
);

CREATE TABLE IF NOT EXISTS maintenance_events (
    event_id  BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    type      TEXT NOT NULL,
    source_id TEXT,
    detail    TEXT,
    outcome   TEXT,
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parse_artifacts (
    artifact_id      TEXT PRIMARY KEY,
    version_id       TEXT NOT NULL,
    parser_signature TEXT NOT NULL,
    state            TEXT NOT NULL,
    quality          TEXT NOT NULL DEFAULT 'good',
    char_count       INTEGER NOT NULL DEFAULT 0,
    page_count       INTEGER NOT NULL DEFAULT 0,
    text_pages       INTEGER NOT NULL DEFAULT 0,
    image_count      INTEGER NOT NULL DEFAULT 0,
    message          TEXT,
    created_at       TEXT NOT NULL,
    UNIQUE (version_id, parser_signature)
);

CREATE INDEX IF NOT EXISTS idx_artifacts_version ON parse_artifacts(version_id);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id    TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL,
    version_id  TEXT NOT NULL,
    asset_id    TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    search_text TEXT NOT NULL DEFAULT '',
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('simple', search_text)) STORED,
    page        INTEGER,
    sheet       TEXT,
    bbox        TEXT,
    char_start  INTEGER NOT NULL DEFAULT 0,
    char_end    INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_chunks_artifact ON chunks(artifact_id);
CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id);
CREATE INDEX IF NOT EXISTS idx_chunks_asset ON chunks(asset_id);
CREATE INDEX IF NOT EXISTS idx_chunks_version_ordinal ON chunks(version_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_chunks_asset_chunk ON chunks(asset_id, chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON chunks USING gin(tsv);

CREATE TABLE IF NOT EXISTS document_sections (
    section_id        TEXT PRIMARY KEY,
    version_id        TEXT NOT NULL,
    asset_id          TEXT NOT NULL,
    parent_section_id TEXT,
    title             TEXT NOT NULL,
    level             INTEGER NOT NULL,
    ordinal           INTEGER NOT NULL,
    page_start        INTEGER,
    page_end          INTEGER,
    sheet             TEXT,
    chunk_count       INTEGER NOT NULL DEFAULT 0,
    built_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sections_version
    ON document_sections(version_id, ordinal);
CREATE INDEX IF NOT EXISTS idx_sections_asset
    ON document_sections(asset_id);

CREATE TABLE IF NOT EXISTS chunk_sections (
    chunk_id        TEXT PRIMARY KEY,
    section_id      TEXT NOT NULL,
    section_ordinal INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunk_sections_section
    ON chunk_sections(section_id);

CREATE OR REPLACE FUNCTION chunks_cleanup_fn() RETURNS trigger AS $$
BEGIN
    DELETE FROM chunk_sections WHERE chunk_id = OLD.chunk_id;
    DELETE FROM doc_entity_mentions WHERE chunk_id = OLD.chunk_id;
    -- 重解析会整块替换 chunk：不清掉旧向量与跳过记录，就会留下孤儿向量。
    DELETE FROM chunk_embeddings WHERE chunk_id = OLD.chunk_id;
    DELETE FROM chunk_embedding_skips WHERE chunk_id = OLD.chunk_id;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS chunks_cleanup ON chunks;
CREATE TRIGGER chunks_cleanup AFTER DELETE ON chunks
FOR EACH ROW EXECUTE FUNCTION chunks_cleanup_fn();

CREATE TABLE IF NOT EXISTS document_topics (
    topic_id        TEXT PRIMARY KEY,
    label           TEXT NOT NULL,
    kind            TEXT NOT NULL,
    parent_topic_id TEXT,
    doc_count       INTEGER NOT NULL DEFAULT 0,
    built_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_topics_kind ON document_topics(kind, doc_count);

CREATE TABLE IF NOT EXISTS topic_documents (
    topic_id          TEXT NOT NULL,
    asset_id          TEXT NOT NULL,
    weight            DOUBLE PRECISION NOT NULL DEFAULT 0,
    is_representative INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (topic_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_topic_documents_asset
    ON topic_documents(asset_id);

CREATE TABLE IF NOT EXISTS doc_entities (
    entity_id     TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    canonical     TEXT NOT NULL,
    display       TEXT NOT NULL,
    mention_count INTEGER NOT NULL DEFAULT 0,
    doc_count     INTEGER NOT NULL DEFAULT 0,
    built_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_doc_entities_kind
    ON doc_entities(kind, doc_count);
CREATE INDEX IF NOT EXISTS idx_doc_entities_canonical
    ON doc_entities(canonical);

CREATE TABLE IF NOT EXISTS doc_entity_aliases (
    alias     TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    PRIMARY KEY (alias, entity_id)
);

CREATE INDEX IF NOT EXISTS idx_doc_entity_aliases_entity
    ON doc_entity_aliases(entity_id);

CREATE TABLE IF NOT EXISTS doc_entity_mentions (
    entity_id   TEXT NOT NULL,
    asset_id    TEXT NOT NULL,
    chunk_id    TEXT NOT NULL,
    page        INTEGER,
    section_id  TEXT,
    char_offset INTEGER,
    PRIMARY KEY (entity_id, chunk_id)
);

CREATE INDEX IF NOT EXISTS idx_doc_entity_mentions_asset
    ON doc_entity_mentions(asset_id);
CREATE INDEX IF NOT EXISTS idx_doc_entity_mentions_entity
    ON doc_entity_mentions(entity_id);

CREATE TABLE IF NOT EXISTS doc_entity_relations (
    src_entity_id TEXT NOT NULL,
    dst_entity_id TEXT NOT NULL,
    weight        INTEGER NOT NULL DEFAULT 1,
    doc_count     INTEGER NOT NULL DEFAULT 1,
    sample_chunk_id TEXT,
    PRIMARY KEY (src_entity_id, dst_entity_id)
);

CREATE INDEX IF NOT EXISTS idx_doc_entity_relations_dst
    ON doc_entity_relations(dst_entity_id);

CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS index_jobs (
    job_id     TEXT PRIMARY KEY,
    source_id  TEXT NOT NULL,
    version_id TEXT NOT NULL,
    asset_id   TEXT NOT NULL,
    stage      TEXT NOT NULL,
    status     TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (version_id, stage)
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON index_jobs(stage, status);
CREATE INDEX IF NOT EXISTS idx_jobs_source ON index_jobs(source_id);

CREATE TABLE IF NOT EXISTS chunk_embeddings (
    seq        BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE,
    chunk_id   TEXT PRIMARY KEY,
    asset_id   TEXT,
    model      TEXT NOT NULL,
    dim        INTEGER NOT NULL,
    vector     BYTEA NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embeddings_model ON chunk_embeddings(model);
CREATE INDEX IF NOT EXISTS idx_embeddings_asset ON chunk_embeddings(asset_id);

CREATE TABLE IF NOT EXISTS chunk_embedding_skips (
    chunk_id   TEXT PRIMARY KEY,
    model      TEXT NOT NULL,
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embedding_skips_model ON chunk_embedding_skips(model);

CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    payload    TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages(session_id, created_at);

CREATE TABLE IF NOT EXISTS document_families (
    family_id            TEXT PRIMARY KEY,
    title                TEXT NOT NULL,
    recommended_asset_id TEXT,
    confidence           TEXT NOT NULL DEFAULT 'medium',
    rules_version        TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_family_members (
    family_id    TEXT NOT NULL,
    asset_id     TEXT NOT NULL,
    version_label TEXT,
    similarity   DOUBLE PRECISION,
    is_recommended INTEGER NOT NULL DEFAULT 0,
    reason       TEXT,
    PRIMARY KEY (family_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_family_members_asset
    ON document_family_members(asset_id);

CREATE TABLE IF NOT EXISTS family_content_groups (
    content_group_id    TEXT PRIMARY KEY,
    family_id           TEXT NOT NULL,
    normalized_hash     TEXT NOT NULL,
    representative_text TEXT NOT NULL,
    created_at          TEXT NOT NULL,
    UNIQUE (family_id, normalized_hash)
);

CREATE INDEX IF NOT EXISTS idx_content_groups_family
    ON family_content_groups(family_id);

CREATE TABLE IF NOT EXISTS family_content_sources (
    content_group_id TEXT NOT NULL,
    chunk_id         TEXT NOT NULL,
    asset_id         TEXT NOT NULL,
    location_id      TEXT,
    PRIMARY KEY (content_group_id, chunk_id)
);

CREATE INDEX IF NOT EXISTS idx_content_sources_group
    ON family_content_sources(content_group_id);

CREATE TABLE IF NOT EXISTS duplicate_reviews (
    signature     TEXT PRIMARY KEY,
    asset_ids     TEXT NOT NULL,
    decision      TEXT NOT NULL,
    keep_asset_id TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS external_clients (
    client_id    TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    preset       TEXT NOT NULL,
    transport    TEXT NOT NULL,
    token        TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'active',
    project_id   TEXT,
    created_at   TEXT NOT NULL,
    last_test_at TEXT,
    last_status  TEXT,
    last_error   TEXT,
    call_count   INTEGER NOT NULL DEFAULT 0,
    last_call_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_external_clients_project
    ON external_clients(project_id);

CREATE TABLE IF NOT EXISTS knowledge_jobs (
    job_id     TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id   TEXT NOT NULL,
    model      TEXT,
    status     TEXT NOT NULL DEFAULT 'pending',
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (kind, scope_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_jobs_status
    ON knowledge_jobs(status, updated_at);

CREATE TABLE IF NOT EXISTS knowledge_summaries (
    summary_id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL,
    scope_id   TEXT NOT NULL,
    title      TEXT NOT NULL,
    summary    TEXT NOT NULL,
    model      TEXT,
    status     TEXT NOT NULL DEFAULT 'ok',
    updated_at TEXT NOT NULL,
    UNIQUE (scope_type, scope_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_summaries_scope
    ON knowledge_summaries(scope_type, scope_id);

CREATE TABLE IF NOT EXISTS knowledge_entities (
    entity_id   TEXT PRIMARY KEY,
    family_id   TEXT NOT NULL,
    name        TEXT NOT NULL,
    type        TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    model       TEXT,
    updated_at  TEXT NOT NULL,
    UNIQUE (family_id, name)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_entities_family
    ON knowledge_entities(family_id);

CREATE TABLE IF NOT EXISTS knowledge_relations (
    relation_id TEXT PRIMARY KEY,
    family_id   TEXT NOT NULL,
    subject     TEXT NOT NULL,
    predicate   TEXT NOT NULL,
    object      TEXT NOT NULL,
    confidence  DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    evidence    TEXT NOT NULL DEFAULT '',
    model       TEXT,
    updated_at  TEXT NOT NULL,
    UNIQUE (family_id, subject, predicate, object)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_relations_family
    ON knowledge_relations(family_id);

CREATE TABLE IF NOT EXISTS knowledge_questions (
    question_id        TEXT PRIMARY KEY,
    family_id          TEXT NOT NULL,
    question           TEXT NOT NULL,
    answer             TEXT NOT NULL,
    related_entity_ids TEXT NOT NULL DEFAULT '[]',
    model              TEXT,
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_questions_family
    ON knowledge_questions(family_id);

CREATE TABLE IF NOT EXISTS knowledge_vectors (
    knowledge_id TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,
    model        TEXT NOT NULL,
    dim          INTEGER NOT NULL,
    vector       BYTEA NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_vectors_model
    ON knowledge_vectors(model);

CREATE TABLE IF NOT EXISTS knowledge_atoms (
    atom_id           TEXT PRIMARY KEY,
    knowledge_type    TEXT NOT NULL,
    subject           TEXT NOT NULL DEFAULT '',
    predicate         TEXT NOT NULL DEFAULT '',
    value_json        TEXT,
    value_type        TEXT NOT NULL DEFAULT '',
    unit              TEXT NOT NULL DEFAULT '',
    qualifiers_json   TEXT NOT NULL DEFAULT '{}',
    statement         TEXT NOT NULL,
    origin_method     TEXT NOT NULL,
    origin_provider   TEXT NOT NULL DEFAULT 'none',
    origin_model      TEXT,
    extractor_version TEXT NOT NULL DEFAULT '1.0',
    lifecycle_status  TEXT NOT NULL DEFAULT 'candidate',
    verification_level TEXT NOT NULL DEFAULT 'unverified',
    content_hash      TEXT NOT NULL UNIQUE,
    valid_from        TEXT,
    valid_to          TEXT,
    recorded_at       TEXT,
    supersedes        TEXT,
    superseded_by     TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_atoms_type_status
    ON knowledge_atoms(knowledge_type, lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_atoms_subject
    ON knowledge_atoms(subject);

CREATE TABLE IF NOT EXISTS knowledge_atom_evidence (
    evidence_id  TEXT PRIMARY KEY,
    atom_id      TEXT NOT NULL REFERENCES knowledge_atoms(atom_id) ON DELETE CASCADE,
    asset_id     TEXT NOT NULL,
    version_id   TEXT,
    chunk_id     TEXT,
    page         INTEGER,
    sheet        TEXT,
    char_start   INTEGER,
    char_end     INTEGER,
    quote        TEXT NOT NULL,
    locator_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_atom_evidence_atom
    ON knowledge_atom_evidence(atom_id);
CREATE INDEX IF NOT EXISTS idx_atom_evidence_asset
    ON knowledge_atom_evidence(asset_id);

CREATE TABLE IF NOT EXISTS knowledge_candidates (
    candidate_id    TEXT PRIMARY KEY,
    knowledge_type  TEXT NOT NULL,
    statement       TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL,
    source          TEXT NOT NULL,
    agent_identifier TEXT,
    request_id      TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    reason          TEXT,
    atom_id         TEXT,
    tier            TEXT,
    verification_level TEXT,
    priority        INTEGER NOT NULL DEFAULT 0,
    evidence_json   TEXT,
    reviewed_at     TEXT,
    reviewed_by     TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_candidates_status
    ON knowledge_candidates(status, updated_at);

CREATE TABLE IF NOT EXISTS knowledge_candidate_events (
    event_id       TEXT PRIMARY KEY,
    candidate_id   TEXT NOT NULL,
    action         TEXT NOT NULL,
    actor          TEXT,
    reason         TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_candidate_events_candidate
    ON knowledge_candidate_events(candidate_id, created_at);

CREATE TABLE IF NOT EXISTS knowledge_atom_assets (
    asset_id    TEXT PRIMARY KEY,
    version_id  TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT 'done',
    atom_count  INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_records (
    record_id    TEXT PRIMARY KEY,
    asset_id     TEXT NOT NULL,
    version_id   TEXT,
    location_id  TEXT,
    name         TEXT NOT NULL,
    source_path  TEXT,
    library_id   TEXT,
    library_name TEXT,
    status_override TEXT,
    message      TEXT,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ingest_records_created
    ON ingest_records(created_at);

-- 复制入库文件的原始来源：用于检测用户磁盘上的源文件是否被更新。
CREATE TABLE IF NOT EXISTS source_origins (
    origin_id       TEXT PRIMARY KEY,
    library_id      TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    location_id     TEXT,
    asset_id        TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    origin_path     TEXT NOT NULL,
    origin_dir      TEXT NOT NULL,
    origin_name     TEXT NOT NULL,
    native_file_id  TEXT,
    size            BIGINT NOT NULL DEFAULT 0,
    mtime_ns        BIGINT NOT NULL DEFAULT 0,
    content_hash    TEXT,
    state           TEXT NOT NULL DEFAULT 'active',
    baseline_at     TEXT NOT NULL,
    last_checked_at TEXT,
    last_change_at  TEXT,
    last_error      TEXT,
    created_at      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_origins_location
    ON source_origins(location_id) WHERE location_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_origins_library_path
    ON source_origins(library_id, lower(origin_path));
CREATE INDEX IF NOT EXISTS idx_origins_native
    ON source_origins(origin_dir, native_file_id);
CREATE INDEX IF NOT EXISTS idx_origins_state
    ON source_origins(library_id, state);
CREATE INDEX IF NOT EXISTS idx_candidates_source
    ON version_candidates(source_id, kind, state);

-- 脱敏词库：用户维护的公司名、缩写、项目名等难检测词条。
CREATE TABLE IF NOT EXISTS redaction_terms (
    term_id        TEXT PRIMARY KEY,
    library_id     TEXT,
    label          TEXT NOT NULL,
    term           TEXT NOT NULL,
    case_sensitive INTEGER NOT NULL DEFAULT 0,
    enabled        INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_redaction_terms_enabled
    ON redaction_terms(enabled);

-- 脱敏会话：保存占位符到真实值的映射，用于 Agent 回复后一键还原。
CREATE TABLE IF NOT EXISTS redaction_sessions (
    session_id   TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    location_id  TEXT,
    source_chars INTEGER NOT NULL DEFAULT 0,
    mapping      TEXT NOT NULL,
    prompt       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_redaction_sessions_created
    ON redaction_sessions(created_at);

CREATE INDEX IF NOT EXISTS idx_locations_selected
    ON asset_locations(source_id, selected, availability);
CREATE INDEX IF NOT EXISTS idx_assets_superseded
    ON assets(superseded_by);
"""


class Row:
    """兼容 sqlite3.Row 的行对象：支持下标（int/str）、keys() 与 dict(row)。"""

    __slots__ = ("_keys", "_index", "_values")

    def __init__(self, keys: Sequence[str], index: dict[str, int],
                 values: Sequence[Any]) -> None:
        self._keys = tuple(keys)
        self._index = index
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._index[key]]

    def keys(self) -> list[str]:
        return list(self._keys)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, key) -> bool:
        return key in self._index

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._keys, self._values))})"


def _row_factory(cursor):
    keys = [item.name for item in cursor.description] if cursor.description else []
    index = {name: position for position, name in enumerate(keys)}

    def make(values: Sequence[Any]) -> Row:
        return Row(keys, index, values)

    return make


def _to_pyformat(sql: str) -> str:
    """词法安全地把 `?` 占位符换成 psycopg 的 `%s`，同时转义字面量 `%`。

    跳过单引号字符串字面量、双引号标识符、`$$...$$` 函数体以及 PostgreSQL JSONB
    操作符 `?|` / `?&`，避免误改字面量或 JSONB 语法。
    """
    out: list[str] = []
    i = 0
    length = len(sql)
    in_single = False
    in_double = False
    in_dollar = False
    while i < length:
        if not in_single and not in_double and sql.startswith("$$", i):
            in_dollar = not in_dollar
            out.append("$$")
            i += 2
            continue
        ch = sql[i]
        if in_dollar:
            out.append("%%" if ch == "%" else ch)
            i += 1
            continue
        if ch == "'" and not in_double:
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            if in_double and i + 1 < length and sql[i + 1] == '"':
                out.append('""')
                i += 2
                continue
            in_double = not in_double
            out.append(ch)
            i += 1
            continue
        if in_single or in_double:
            out.append("%%" if ch == "%" else ch)
            i += 1
            continue
        if ch == "%":
            out.append("%%")
            i += 1
            continue
        if ch == "?":
            # 保留 PostgreSQL JSONB 操作符 ?| / ?&，其余 ? 视为位置参数占位符。
            if i + 1 < length and sql[i + 1] in ("|", "&"):
                out.append(ch)
                out.append(sql[i + 1])
                i += 2
                continue
            out.append("%s")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


class Connection:
    """对 psycopg 连接的轻量包装，尽量保持 sqlite3.Connection 的调用习惯。"""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn
        self._transactions: list = []

    def execute(self, sql: str, params=None):
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(_to_pyformat(sql), params)

    def execute_raw(self, sql: str, params=None):
        """原生 psycopg 执行入口（使用 `%s` 占位符，适合含 JSONB `?` 操作符的查询）。"""
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(sql, params)

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]):
        cursor = self._conn.cursor()
        cursor.executemany(_to_pyformat(sql), list(seq))
        return cursor

    def executescript(self, script: str) -> None:
        for statement in _split_sql(script):
            self._conn.execute(statement)

    def commit(self) -> None:
        # 连接使用 autocommit；显式事务里由事务上下文负责提交，这里保持幂等。
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def cursor(self):
        return self._conn.cursor()

    def __enter__(self) -> "Connection":
        # autocommit 连接上显式开启事务，`with conn:` 才具备原子性；
        # 嵌套调用由 psycopg 自动降级为 SAVEPOINT。
        transaction = self._conn.transaction()
        transaction.__enter__()
        self._transactions.append(transaction)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if not self._transactions:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
            return False
        transaction = self._transactions.pop()
        return transaction.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _split_sql(script: str) -> list[str]:
    """按 `;` 切分脚本，忽略 `$$ ... $$` 内的分号（触发器函数体）。"""
    statements: list[str] = []
    buffer: list[str] = []
    in_dollar = False
    index = 0
    length = len(script)
    while index < length:
        if script.startswith("$$", index):
            in_dollar = not in_dollar
            buffer.append("$$")
            index += 2
            continue
        char = script[index]
        if char == ";" and not in_dollar:
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
        else:
            buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def connect(path: Path | str | None = None) -> Connection:
    """建立 PostgreSQL 连接。

    - 显式传入 `postgresql://` 连接串时直接使用；
    - 旧的“数据库文件路径”参数在 PostgreSQL 下会被忽略（生产统一用公共 schema）；
    - 测试通过 `SHIYUAN_DATABASE_SCHEMA` 指定独立 schema。
    """
    dsn = config.database_url()
    schema: str | None = config.database_schema()
    if path is not None:
        text = str(path)
        if text.startswith(("postgres://", "postgresql://")):
            dsn = text
    conn = psycopg.connect(dsn, autocommit=True, row_factory=_row_factory)
    if schema:
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        conn.execute(f'SET search_path TO "{schema}", public, pg_temp')
    return Connection(conn)


def _ensure_global_project(conn: Connection) -> None:
    """确保全局项目存在，并把历史外部连接归入全局项目。"""
    from .projects import GLOBAL_PROJECT_DESCRIPTION, GLOBAL_PROJECT_ID, GLOBAL_PROJECT_NAME

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO projects"
        " (project_id, name, description, status, kind, retrieval_policy,"
        "  privacy_policy, created_at, updated_at)"
        " VALUES (?, ?, ?, 'active', 'global', 'global', 'external_allowed', ?, ?)"
        " ON CONFLICT (project_id) DO NOTHING",
        (GLOBAL_PROJECT_ID, GLOBAL_PROJECT_NAME, GLOBAL_PROJECT_DESCRIPTION, now, now),
    )
    conn.execute(
        "UPDATE projects SET kind = 'global', status = 'active',"
        " retrieval_policy = 'global' WHERE project_id = ?",
        (GLOBAL_PROJECT_ID,),
    )
    conn.execute(
        "UPDATE external_clients SET project_id = ?"
        " WHERE project_id IS NULL OR project_id = ''",
        (GLOBAL_PROJECT_ID,),
    )


def init_db(conn: Connection) -> None:
    from . import __version__, migrations

    conn.executescript(SCHEMA)
    _ensure_global_project(conn)
    migrations.apply_all(conn)
    migrations.record_app_version(conn, __version__)
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES ('schema_version', ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),),
    )
