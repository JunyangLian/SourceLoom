"""SQLite 连接与表结构。

M1 落地"位置 / 资产 / 内容版本"；M3 增加 parse_artifacts、chunks 与 FTS5。
index_jobs（异步任务表）仍未建：当前解析在扫描线程内同步完成。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from .config import db_path

SCHEMA_VERSION = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id    TEXT PRIMARY KEY,
    root_uri     TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    policy       TEXT NOT NULL DEFAULT 'readonly',
    excludes     TEXT NOT NULL DEFAULT '[]',
    state        TEXT NOT NULL DEFAULT 'active',
    health       TEXT NOT NULL DEFAULT 'unknown',
    -- 0 = 旧行为（加入即入库）；1 = 先盘点、由用户逐文件勾选入库
    selection_mode INTEGER NOT NULL DEFAULT 0,
    kind         TEXT NOT NULL DEFAULT 'folder',   -- folder / inbox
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
    -- 被同家族的新版取代后保留资产与历史，但检索不再把它当作当前事实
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
    mtime_ns       INTEGER NOT NULL DEFAULT 0,
    ext            TEXT NOT NULL DEFAULT '',
    -- 用户是否选择把该文件加入知识库；未选文件只做轻量盘点
    selected       INTEGER NOT NULL DEFAULT 1,
    selected_at    TEXT,
    first_seen_at  TEXT NOT NULL,
    last_seen_at   TEXT NOT NULL,
    UNIQUE (source_id, path)
);

CREATE INDEX IF NOT EXISTS idx_locations_asset ON asset_locations(asset_id);
CREATE INDEX IF NOT EXISTS idx_locations_native ON asset_locations(source_id, native_file_id);
CREATE INDEX IF NOT EXISTS idx_locations_avail ON asset_locations(source_id, availability);

-- 项目：逻辑知识空间，不是物理文件夹；文件始终留在原位置。
-- 同一资产可被多个项目引用，项目关系不复制资产、不重复解析、不重复生成向量。
CREATE TABLE IF NOT EXISTS projects (
    project_id       TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'active',          -- active / archived
    kind             TEXT NOT NULL DEFAULT 'standard',        -- global / standard
    retrieval_policy TEXT NOT NULL DEFAULT 'project_first',    -- project_first / expanded / global
    privacy_policy   TEXT NOT NULL DEFAULT 'external_allowed', -- external_allowed / local_only
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- 全局项目有且只有一个：数据页录入的文件夹自动属于它，子项目按需拉取。
-- 唯一索引在补列之后创建，旧库才能先 ADD COLUMN kind 再建索引。

CREATE TABLE IF NOT EXISTS project_sources (
    project_id       TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    source_id        TEXT NOT NULL REFERENCES sources(source_id) ON DELETE CASCADE,
    relation_type    TEXT NOT NULL DEFAULT 'primary',          -- primary / linked
    retrieval_policy TEXT NOT NULL DEFAULT 'inherit',
    path_prefix      TEXT NOT NULL DEFAULT '',                 -- 数据源内子目录（rel_path 前缀）
    created_at       TEXT NOT NULL,
    PRIMARY KEY (project_id, source_id)
);

CREATE INDEX IF NOT EXISTS idx_project_sources_source
    ON project_sources(source_id);

CREATE TABLE IF NOT EXISTS project_assets (
    project_id      TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    asset_id        TEXT NOT NULL REFERENCES assets(asset_id) ON DELETE CASCADE,
    membership_type TEXT NOT NULL DEFAULT 'primary',           -- primary / linked / excluded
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
    mtime_ns    INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    is_current  INTEGER NOT NULL DEFAULT 1,
    -- observed：未入库文件的观察版本；pending/preview：待确认新版；
    -- confirming：用户已确认、等待解析成功；confirmed：知识库当前版本；failed：解析失败
    state       TEXT NOT NULL DEFAULT 'confirmed'
);

CREATE INDEX IF NOT EXISTS idx_versions_asset ON content_versions(asset_id, is_current);

-- 疑似新版：同路径覆盖（overwrite）或不同路径的相似文件（similar）。
-- 用户确认后才会切换检索/引用使用的当前版。
CREATE TABLE IF NOT EXISTS version_candidates (
    candidate_id    TEXT PRIMARY KEY,
    source_id       TEXT NOT NULL,
    kind            TEXT NOT NULL,              -- overwrite / similar
    asset_id        TEXT NOT NULL,              -- 新文件的资产
    base_asset_id   TEXT,                       -- 原当前版资产（similar 时不同）
    family_id       TEXT,
    left_version_id TEXT,                       -- 原当前版本
    right_version_id TEXT,                      -- 新版本
    similarity      REAL,
    reason          TEXT,
    state           TEXT NOT NULL DEFAULT 'pending',
                                                -- pending/later/confirming/awaiting_parse/failed/resolved
    resolution      TEXT,                       -- current / independent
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
    event_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    type      TEXT NOT NULL,
    source_id TEXT,
    detail    TEXT,
    outcome   TEXT,
    timestamp TEXT NOT NULL
);

-- 以下为 M3 内容层：解析产物与检索块。缓存键 = version_id + parser_signature。
CREATE TABLE IF NOT EXISTS parse_artifacts (
    artifact_id      TEXT PRIMARY KEY,
    version_id       TEXT NOT NULL,
    parser_signature TEXT NOT NULL,
    state            TEXT NOT NULL,          -- ok / empty / failed
    quality          TEXT NOT NULL DEFAULT 'good',  -- good / low / empty
    char_count       INTEGER NOT NULL DEFAULT 0,
    page_count       INTEGER NOT NULL DEFAULT 0,    -- PDF 总页数（其他类型为 0）
    text_pages       INTEGER NOT NULL DEFAULT 0,    -- 有文本层的页数
    image_count      INTEGER NOT NULL DEFAULT 0,    -- 演示文稿等内嵌图片数（供 L2 OCR 判定）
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
    page        INTEGER,
    sheet       TEXT,
    bbox        TEXT,                        -- OCR 行坐标 JSON：[[x,y,w,h], …]
    char_start  INTEGER NOT NULL DEFAULT 0,
    char_end    INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_chunks_artifact ON chunks(artifact_id);
CREATE INDEX IF NOT EXISTS idx_chunks_version ON chunks(version_id);
CREATE INDEX IF NOT EXISTS idx_chunks_asset ON chunks(asset_id);
-- 证据上下文只读目标 chunk 前后各一段；没有 (version_id, ordinal) 联合索引时，
-- 整篇只有一章的大文件必须先扫完该章的全部 chunk 才能定位邻接片段。
CREATE INDEX IF NOT EXISTS idx_chunks_version_ordinal
    ON chunks(version_id, ordinal);
-- 项目统计需要「某资产的 chunk + 是否有向量」，复合索引避免回表读正文。
CREATE INDEX IF NOT EXISTS idx_chunks_asset_chunk ON chunks(asset_id, chunk_id);

-- 中文没有词边界，trigram 让"结果表"这类子串可以直接命中（查询需 ≥3 字符，
-- 更短的查询在 search.py 里退化为 LIKE 扫描）。
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
    text,
    chunk_id UNINDEXED,
    version_id UNINDEXED,
    tokenize = 'trigram'
);

-- 两字词兜底：CJK 2-gram + 2–3 字符 ASCII 词的独立倒排。
-- rowid 与 chunks.rowid 对齐，避免再存一份 chunk_id / 路径。
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_bigram USING fts5(
    tokens,
    tokenize = 'unicode61'
);

-- 删除 chunk 时同步清理 bigram，覆盖重索引、撤销授权和家族清理等所有路径。
CREATE TRIGGER IF NOT EXISTS chunks_bigram_cleanup AFTER DELETE ON chunks
BEGIN
    DELETE FROM chunk_bigram WHERE rowid = OLD.rowid;
END;

-- 文档层级：Section 从现有 chunk 顺序恢复，不重新解析原文。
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

-- chunk 被删除时同步清理层级映射，覆盖重索引与维护清理。
CREATE TRIGGER IF NOT EXISTS chunks_sections_cleanup AFTER DELETE ON chunks
BEGIN
    DELETE FROM chunk_sections WHERE chunk_id = OLD.chunk_id;
END;

-- 实体提及随 chunk 删除失效；关系与计数由下一次全量重建修正。
CREATE TRIGGER IF NOT EXISTS chunks_entity_mentions_cleanup AFTER DELETE ON chunks
BEGIN
    DELETE FROM doc_entity_mentions WHERE chunk_id = OLD.chunk_id;
END;

-- 主题索引：文档级轻量主题（文件夹 / 文件名主题词），不依赖模型。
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
    weight            REAL NOT NULL DEFAULT 0,
    is_representative INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (topic_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_topic_documents_asset
    ON topic_documents(asset_id);

-- 确定性实体与共现关系：编号、版本、染色体、拉丁名与文件名主题词。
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

-- 无向共现关系按 (src < dst) 存一份；遍历时双向查询。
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

-- M4：回答设置（提供商、模型、密钥等）。密钥只在本机数据库里，接口永不回显。
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- M6：解析任务账本。一个内容版本在一个阶段（l1 文本 / l2 OCR）只有一条记录。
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

-- 可选语义检索：按 chunk 保存向量，模型名参与匹配；换模型需要重建。
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    chunk_id   TEXT PRIMARY KEY,
    asset_id   TEXT,
    model      TEXT NOT NULL,
    dim        INTEGER NOT NULL,
    vector     BLOB NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embeddings_model ON chunk_embeddings(model);

-- 不值得做语义向量的 chunk（纯数字表格、序列、空文本）：记下原因，避免每次重建都重新判断。
CREATE TABLE IF NOT EXISTS chunk_embedding_skips (
    chunk_id   TEXT PRIMARY KEY,
    model      TEXT NOT NULL,
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embedding_skips_model ON chunk_embedding_skips(model);

-- 对话管理：会话与消息（助手消息的完整结果存 payload JSON）。
CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role       TEXT NOT NULL,            -- user / assistant
    content    TEXT NOT NULL,
    payload    TEXT,                     -- assistant：完整 AnswerResult JSON
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages(session_id, created_at);

-- 文档家族：同一份知识内容的不同版本文件。成员仍各自保留独立资产与路径。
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
    similarity   REAL,
    is_recommended INTEGER NOT NULL DEFAULT 0,
    reason       TEXT,
    PRIMARY KEY (family_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_family_members_asset
    ON document_family_members(asset_id);

-- 家族内段落级内容分组：相同段落只存一份，来源保留到 chunk。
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

-- 近似重复审核：用户对一组高度相似文件的选择（全部保留 / 只保留一份）。
-- signature 由组内资产 ID 排序后哈希得到；成员变化后会重新询问。
CREATE TABLE IF NOT EXISTS duplicate_reviews (
    signature     TEXT PRIMARY KEY,
    asset_ids     TEXT NOT NULL,
    decision      TEXT NOT NULL,             -- keep_all / keep_one
    keep_asset_id TEXT,
    created_at    TEXT NOT NULL
);

-- 外部 Agent 连接：Codex / Claude Code / DeepSeek Harness 等本机客户端。
-- token 用 DPAPI 保护；列表接口永不回显明文，只有配置接口按需解密。
CREATE TABLE IF NOT EXISTS external_clients (
    client_id    TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    preset       TEXT NOT NULL,
    transport    TEXT NOT NULL,            -- mcp / http
    token        TEXT NOT NULL,
    state        TEXT NOT NULL DEFAULT 'active',
    project_id   TEXT,                     -- 绑定的项目；为空按全局项目处理
    created_at   TEXT NOT NULL,
    last_test_at TEXT,
    last_status  TEXT,                     -- ok / failed
    last_error   TEXT,
    call_count   INTEGER NOT NULL DEFAULT 0,
    last_call_at TEXT
);

-- 衍生知识：由生成模型批量产出的层级摘要、实体关系与 FAQ。
-- 任务账本 UNIQUE(kind, scope_id)：同一份内容（文档/家族）每种知识只有一条任务，
-- 内容重新解析后重新入队会重置为 pending，再次生成。
CREATE TABLE IF NOT EXISTS knowledge_jobs (
    job_id     TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,              -- summary / entities / questions
    scope_type TEXT NOT NULL,              -- document / family
    scope_id   TEXT NOT NULL,
    model      TEXT,
    status     TEXT NOT NULL DEFAULT 'pending',  -- pending / running / done / failed
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (kind, scope_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_jobs_status
    ON knowledge_jobs(status, updated_at);

CREATE TABLE IF NOT EXISTS knowledge_summaries (
    summary_id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL,              -- document / family
    scope_id   TEXT NOT NULL,
    title      TEXT NOT NULL,
    summary    TEXT NOT NULL,
    model      TEXT,
    status     TEXT NOT NULL DEFAULT 'ok', -- ok / failed
    updated_at TEXT NOT NULL,
    UNIQUE (scope_type, scope_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_summaries_scope
    ON knowledge_summaries(scope_type, scope_id);

-- 衍生知识 - 关系层：实体 / 关系 / FAQ。family_id 存生成时的分组键
-- （家族级为 family_id，文档级为 asset_id）。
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
    confidence  REAL NOT NULL DEFAULT 0.5,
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

-- FAQ 的语义向量，独立于 chunk_embeddings：chunk 清理不会误删知识向量。
CREATE TABLE IF NOT EXISTS knowledge_vectors (
    knowledge_id TEXT PRIMARY KEY,
    kind         TEXT NOT NULL,              -- question
    model        TEXT NOT NULL,
    dim          INTEGER NOT NULL,
    vector       BLOB NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_vectors_model
    ON knowledge_vectors(model);

-- v4：确定性知识引擎。KnowledgeAtom 只保存可回溯原文的高价值知识，
-- 不把每个 chunk / 实体提及 / 单元格都物化成原子知识。
CREATE TABLE IF NOT EXISTS knowledge_atoms (
    atom_id           TEXT PRIMARY KEY,
    knowledge_type    TEXT NOT NULL,              -- fact/definition/method/parameter/measurement/relation...
    subject           TEXT NOT NULL DEFAULT '',
    predicate         TEXT NOT NULL DEFAULT '',
    value_json        TEXT,                       -- JSON：数值、对象或关系目标
    value_type        TEXT NOT NULL DEFAULT '',   -- number/string/object
    unit              TEXT NOT NULL DEFAULT '',
    qualifiers_json   TEXT NOT NULL DEFAULT '{}', -- 阶段/群体/时间/条件等限定
    statement         TEXT NOT NULL,              -- 可逐字核对的原文陈述
    origin_method     TEXT NOT NULL,              -- deterministic_rule/native_parser/table_extraction/...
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

-- 原子知识的证据：一条知识可以有多个来源；删除来源时只删证据，
-- 由治理层决定知识是保留（仍有其他来源）还是标记 unsupported。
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

-- 统一候选池：确定性规则、模型、Agent、用户提交都先进入这里，
-- 校验通过后才晋升为 knowledge_atoms。
CREATE TABLE IF NOT EXISTS knowledge_candidates (
    candidate_id    TEXT PRIMARY KEY,
    knowledge_type  TEXT NOT NULL,
    statement       TEXT NOT NULL DEFAULT '',
    payload_json    TEXT NOT NULL,
    source          TEXT NOT NULL,              -- deterministic_rule/local_model/external_model/external_agent/user
    agent_identifier TEXT,
    request_id      TEXT,
    status          TEXT NOT NULL DEFAULT 'pending', -- pending/promoted/merged/needs_review/rejected
    reason          TEXT,
    atom_id         TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_candidates_status
    ON knowledge_candidates(status, updated_at);

-- 治理审计：晋升、拒绝、过期等动作都留痕，不能靠删除未处理候选制造完成率。
CREATE TABLE IF NOT EXISTS knowledge_candidate_events (
    event_id       TEXT PRIMARY KEY,
    candidate_id   TEXT NOT NULL,
    action         TEXT NOT NULL,               -- assess/promote_auto/review_approve/review_reject/expire
    actor          TEXT,
    reason         TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_candidate_events_candidate
    ON knowledge_candidate_events(candidate_id, created_at);

-- 每个资产的知识抽取进度：同一 content version 只抽取一次，
-- 文件内容变化后重新抽取该资产，而不是重建全库知识。
CREATE TABLE IF NOT EXISTS knowledge_atom_assets (
    asset_id    TEXT PRIMARY KEY,
    version_id  TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT 'done',   -- done / failed
    atom_count  INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL
);
"""


# v2/v3 新增列的索引必须在 _ensure_columns 之后创建，旧库才能先补列再建索引。
POST_MIGRATION_INDEXES = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_projects_global
    ON projects(kind) WHERE kind = 'global';
CREATE INDEX IF NOT EXISTS idx_embeddings_asset ON chunk_embeddings(asset_id);
CREATE INDEX IF NOT EXISTS idx_external_clients_project
    ON external_clients(project_id);
CREATE INDEX IF NOT EXISTS idx_locations_selected
    ON asset_locations(source_id, selected, availability);
CREATE INDEX IF NOT EXISTS idx_versions_state
    ON content_versions(asset_id, state);
CREATE INDEX IF NOT EXISTS idx_assets_superseded
    ON assets(superseded_by);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(path) if path is not None else db_path()
    # FastAPI 的同步依赖可能在线程池的不同线程里初始化与收尾，连接不能沿用
    # sqlite3 默认的同线程限制；每个连接仍只服务单次请求，不跨请求共享。
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """给旧数据库补列：CREATE IF NOT EXISTS 不会修改已存在的表。"""
    additions = {
        "sources": {
            "l0_completed_at": "TEXT",
            "l1_completed_at": "TEXT",
            "l2_completed_at": "TEXT",
            "full_coverage_at": "TEXT",
            "selection_mode": "INTEGER NOT NULL DEFAULT 0",
            "kind": "TEXT NOT NULL DEFAULT 'folder'",
        },
        "assets": {
            "superseded_by": "TEXT",
        },
        "asset_locations": {
            "selected": "INTEGER NOT NULL DEFAULT 1",
            "selected_at": "TEXT",
        },
        "content_versions": {
            "state": "TEXT NOT NULL DEFAULT 'confirmed'",
        },
        "version_candidates": {
            "resolution": "TEXT",
            "error": "TEXT",
        },
        "source_scan_runs": {
            "files_skipped": "INTEGER NOT NULL DEFAULT 0",
            "skip_reasons": "TEXT",
        },
        "parse_artifacts": {
            "page_count": "INTEGER NOT NULL DEFAULT 0",
            "text_pages": "INTEGER NOT NULL DEFAULT 0",
            "image_count": "INTEGER NOT NULL DEFAULT 0",
        },
        "chunks": {
            "bbox": "TEXT",
            "char_start": "INTEGER NOT NULL DEFAULT 0",
            "char_end": "INTEGER NOT NULL DEFAULT 0",
        },
        "project_sources": {"path_prefix": "TEXT NOT NULL DEFAULT ''"},
        "projects": {"kind": "TEXT NOT NULL DEFAULT 'standard'"},
        "external_clients": {"project_id": "TEXT"},
        "chunk_embeddings": {"asset_id": "TEXT"},
        "knowledge_candidates": {
            "tier": "TEXT",
            "verification_level": "TEXT",
            "priority": "INTEGER NOT NULL DEFAULT 0",
            "evidence_json": "TEXT",
            "reviewed_at": "TEXT",
            "reviewed_by": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, ddl in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _schema_version(conn: sqlite3.Connection) -> int:
    """读取数据库结构版本；没有记录但有 sources 表视为 v1。"""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_settings'"
    ).fetchone()
    if exists is None:
        return 0
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'schema_version'").fetchone()
    if row is None:
        return 1
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return 1


def _database_file(conn: sqlite3.Connection) -> Path | None:
    for row in conn.execute("PRAGMA database_list"):
        if row["name"] == "main" and row["file"]:
            return Path(row["file"])
    return None


def _backfill_embedding_assets(conn: sqlite3.Connection) -> None:
    """v3：把向量行关联到资产，项目统计与范围过滤不再回表读向量。"""
    pending = conn.execute(
        "SELECT 1 FROM chunk_embeddings WHERE asset_id IS NULL LIMIT 1").fetchone()
    if pending is None:
        return
    conn.execute(
        "UPDATE chunk_embeddings SET asset_id = ("
        " SELECT c.asset_id FROM chunks c WHERE c.chunk_id = chunk_embeddings.chunk_id)"
        " WHERE asset_id IS NULL")


def _ensure_global_project(conn: sqlite3.Connection) -> None:
    """确保全局项目存在，并把历史外部连接归入全局项目。

    全局项目是虚拟的：数据页录入的文件夹天然属于它，不写 project_sources，
    也不复制 project_assets；子项目按需通过 source_id 拉取。
    """
    from .projects import GLOBAL_PROJECT_DESCRIPTION, GLOBAL_PROJECT_ID, GLOBAL_PROJECT_NAME

    now = datetime.now().astimezone().isoformat(timespec="seconds")
    conn.execute(
        "INSERT OR IGNORE INTO projects"
        " (project_id, name, description, status, kind, retrieval_policy,"
        "  privacy_policy, created_at, updated_at)"
        " VALUES (?, ?, ?, 'active', 'global', 'global', 'external_allowed', ?, ?)",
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


def _backup_database(conn: sqlite3.Connection) -> str | None:
    """结构升级前做一次在线备份，文件名带时间戳，不和正式库混用。"""
    target = _database_file(conn)
    if target is None or not target.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = target.with_name(f"{target.stem}.bak-{stamp}{target.suffix}")
    dest = sqlite3.connect(str(backup))
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return str(backup)


def init_db(conn: sqlite3.Connection) -> None:
    version = _schema_version(conn)
    if 0 < version < SCHEMA_VERSION:
        # 迁移失败不能破坏原库：先备份，再执行只增不删的建表与补列。
        _backup_database(conn)
    conn.executescript(SCHEMA)
    _ensure_columns(conn)
    conn.executescript(POST_MIGRATION_INDEXES)
    if version < 3:
        _backfill_embedding_assets(conn)
    _ensure_global_project(conn)
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES ('schema_version', ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
