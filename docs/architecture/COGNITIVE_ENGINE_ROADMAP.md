# SourceLoom 技术愿景与演进推进文档

**From Knowledge to Cognition to Action.**  
*让过去积累的知识，服务于未来的思考、决策与行动。*

- **文档状态**：技术演进推进文档 v1.0（基于 v0.8.0 代码审计深化）
- **日期**：2026-12-13
- **基座审计依据**：[`docs/audit/V0_8_BASELINE_EVALUATION.md`](../audit/V0_8_BASELINE_EVALUATION.md)
- **适用范围**：SourceLoom 后续架构升级、数据模型演进、API/MCP 契约设计与分阶段交付
- **文档约定**：本文件严格区分**已验证的 v0.8.0 基座现状**与**拟议的增量演进设计**；所有新增表、接口与阶段验收均为可执行的工程蓝图，不代表已完成实现。

---

## 1. 背景、问题定义与长期定位

### 1.1 为什么只做“个人知识库”不够
SourceLoom（拾源）截至 v0.8.0 已建立起扎实的本地优先知识工作台：通过原件不动、分层解析（L0/L1/L2）、内嵌 PostgreSQL 全文检索与可选向量融合、文档家族版本归并、确定性原子知识与 A/B/C/D 治理、只读优先 MCP 协议，解决了“资料难沉淀、答案难溯源”的问题。

然而，整理与检索主要解决**过去的信息沉淀**与**当前的信息获取**。当个人知识库接入 Personal Agent 后，仅做静态检索不仅不够，还可能**自动化放大用户原有的认知局限**：
- 把未经验证或已过时的旧判断当作既定事实执行；
- 陷入确认偏误，只召回支持既有立场的碎片；
- 受历史经验路径依赖束缚，在问题条件改变后仍沿用局部最优解；
- 忽略自身知识盲区，或把 AI 反复摘要的二手结论当成独立证据，造成“自我污染”。

### 1.2 长期定位：个人认知基础设施（Personal Cognitive Infrastructure）
SourceLoom 的长期定位不是通用聊天机器人，也不是又一个全能桌面执行 Agent，而是**面向人类与 Personal Agent 的本地优先个人认知基础设施**。

其核心目标不是制造“用户的数字复刻”或“更会迎合用户的 AI”，而是在理解用户目标、约束、历史经验和工作上下文的基础上，形成**互补、独立、以证据为准绳的认知外脑**，帮助用户改善判断、保护原创发现、发现盲区并降低真实工作成本。

| 阶段 | 产品形态 | 回答的核心问题 |
| --- | --- | --- |
| 已有基础（v0.8.0） | **Personal Knowledge Base** | 我拥有哪些资料与可溯源的原文证据？ |
| 近期演进（Stage 0 – P0） | **Personal Context Engine** | 当前任务真正需要哪些最小必要个人上下文与约束？ |
| 中期演进（P1 – P4） | **Personal Cognitive Engine** | 这些知识是否可靠、有效、适用？是否存在反例、盲区或更好的方案？ |
| 长期演进（P5） | **Personal Agent Infrastructure** | 如何让人类与外部 Agent 协同把认知转化为成果，并从结果中持续学习？ |

### 1.3 双层契约：守住 v0.8.0 的“离线可信”底线
结合 v0.8.0 代码审计结果，后续演进必须坚持**硬性的双层契约**，避免认知层的不确定性稀释既有底座的可靠性：

1. **Knowledge Core（核心层，永久确定性）**：
   - 保持**零 LLM 依赖、默认不联网、确定性可复现、原件永不动**。
   - 包括收集、解析、OCR、版本家族、项目隔离、A5 原文检索与证据选择、确定性原子抽取与本地脱敏。
2. **Cognitive Engine（认知增强层，显式授权与有界计算）**：
   - **默认关闭或按任务显式触发**，受项目隐私策略（`local_only` / `external_allowed`）、Token/调用预算、脱敏策略和人类审核门禁约束。
   - 当模型不可用、网络断开或超出预算时，**必须优雅降级回 Knowledge Core 的确定性原文证据链路**，绝不静默伪造结论或把“核查失败”解释为“无反面证据”。

---

## 2. 设计原则与明确非目标

### 2.1 十条核心设计原则
在草案 v0.1 八条原则基础上，结合工程实践补充第 9、10 条以防范“维护税”与“过度打扰”：

1. **原件不动**：所有知识状态、主张、评估与归档均与原始文档本体分离；默认不修改、不删除用户原件。
2. **证据优先**：AI 输出必须显式区分**原文证据（Evidence）、结构化推断（Inference）与未知（Unknown）**；任何重要结论可回溯到 `(asset_id, version_id, chunk_id, locator)`。
3. **认知独立**：不迎合用户既有立场，也不把主流共识或来源数量当作绝对真理；按证据质量、方法可靠性与适用条件进行比较。
4. **允许分歧与保护原创**：支持竞争性假设、相互冲突的观点及尚未发表的个人原创发现共存；“外部未搜到”不等于“错误”。
5. **时间与上下文敏感**：严格区分事实发生时间、核查时间、版本有效范围、适用边界与当前任务目标。
6. **人类掌控**：用户拥有目标、硬约束、数据权限与最终拍板权；AI 负责暴露依据、反例、盲区、替代方案与验证路径。
7. **最小必要处理**：按任务价值按需触发抽取、推理与外搜，严禁对全量文档无差别重审。
8. **实际结果驱动**：凡是能通过代码测试、小规模实验或真实业务反馈检验的判断，不以 LLM 自评打分替代客观验证。
9. **副产品捕获优先（低摩擦原则）**：主张、决策与经验应尽量作为用户/外部 Agent 正常工作的副产品自动起草，用户仅做轻量确认/批注，避免把工具做成高负担的审批表单。
10. **克制沉默优于伪冲突**：没有高价值新证据、实质冲突或重大风险时，系统应主动保持沉默，不为了显得“聪明”而制造低质量提醒或泛泛的备选方案。

### 2.2 近期明确非目标（Non-Goals）
- 不对全量个人文件做持续后台联网扫描，不自动删除或覆盖争议知识；
- 不以模型置信度、多模型投票一致或网络流行度作为真值晋升标准；
- 不试图“复刻用户思维”或自动推断未经确认的深层个人价值观；
- 不在 SourceLoom 内重造通用 Coding/Desktop Agent 或复杂多 Agent 框架；
- 不在未验证规模瓶颈前引入独立图数据库（Neo4j 等）或微服务拆分；
- 不未经授权监控屏幕/剪贴板、不向外部静默外发未脱敏私有研究资料。

---

## 3. 核心认知能力与 v0.8.0 基座映射

下表将 12 项认知需求映射到五个共享认知服务及 v0.8.0 的真实代码底座，明确**复用边界**与**增量建设点**：

| 认知局限 | 目标系统能力 | 归属共享服务 | v0.8.0 可复用资产 | 增量建设重点 |
| --- | --- | --- | --- | --- |
| 遗忘已有知识 | 任务驱动上下文激活 | Context & Memory | `search.py`, `evidence.py`, `projects.py`, `knowledge_pack.py` | 任务目标/约束建模、多源（证据+主张+决策+经验）混合组装 |
| 确认偏误 | 证据核查、反例与替代解释 | Evidence & Evolution | `knowledge_governance.py`, `knowledge_atoms.py` | 通用语义 `Claim` 模型、冲突归因与双方并存机制 |
| 知识滞后 | 时效性识别、定向外搜、版本演化 | Evidence & Evolution | `versioning.py`, `families.py`, `source_origins` | 按需核查调度（`cognitive_watches`）、脱敏外搜与变化历史 |
| 路径依赖 / 局部最优 | 洁净室独立方案生成、客观验证规划 | Exploration & Discovery | `agent.py` 固定状态机预算思路 | 硬约束保留+历史先验剥离生成、多方案对比与实验计划 |
| 与主流不一致 | 竞争性假设与原创发现保护 | Evidence & Evolution | `knowledge_governance.py` 人工审核门禁 | `novelty_status` 维度、搜索边界记录、人工标记“待研究/原创” |
| 不知道自己不知道 | 认知缺口发现、跨项目关联 | Exploration & Discovery | `topics.py`, `entities.py`, `projects.py` (`expanded`) | `missing_evidence` 真实填充、任务所需但库内空白的显式缺口 |
| 忘记决策依据 | 决策记忆、关键假设与重审触发 | Decision & Reflection | `projects.py`, `knowledge_candidate_events` | `decisions` 表、假设依赖边 (`depends_on`)、证据变化联动重审 |
| 偏好与目标变化 | 时序化个人与项目上下文 | Context & Memory | `content_versions`, `projects` | 任务/项目目标版本化，不以历史软偏好替代当前硬约束 |
| 高效执行低价值任务 | 目标审议与机会成本提示 | Attention & Governance | — | 仅在高影响/高投入决策前触发轻量前提核对，不擅改目标 |
| 重复失败难总结 | 结果反馈、负面知识、经验边界 | Decision & Reflection | `knowledge_candidates` 待审机制 | `outcomes` + `experiences` 表（含适用边界与失败条件） |
| 注意力有限 | 信息价值与打扰成本调度 | Attention & Governance | `budget.py`, `api.py` activity 计数 | 提醒上限、合并摘要、冷却时间与用户静音开关 |
| 记忆过多与信息污染 | 分层记忆、派生谱系、去重归档 | Attention & Governance | `duplicates.py`, `knowledge_governance.py` | `provenance_root_ids` 防重复计票、四层记忆生命周期 |

---

## 4. 总体技术架构与职责边界

### 4.1 宏观架构图

```mermaid
flowchart TD
    U[用户：目标、硬约束、审核裁决、最终决策]
    UI[桌面人类掌控台 · Tauri + React\n证据核对 · 冲突裁决 · 决策卡片 · 隐私与预算]
    EXT[外部 Personal / Coding Agent\nClaude Code / Cursor / Codex / Antigravity 等]

    subgraph SL["SourceLoom 本地核心 (Python + FastAPI + MCP)"]
        GW[统一入口与治理网关\nAuth · Project PrivacyGate · BudgetLedger · Redaction]
        JOB[持久化异步任务队列\nPostgreSQL SKIP LOCKED · 幂等 · 重试 · 取消]

        subgraph COG["Cognitive Engine (core/shiyuan/cognitive/)"]
            S1[Context & Memory\n任务上下文包 · 记忆分层]
            S2[Evidence & Evolution\n主张抽取 · 核查 · 冲突 · 时效]
            S3[Exploration & Discovery\n洁净室方案 · 缺口 · 受控外搜]
            S4[Decision & Reflection\n决策记录 · 依赖重审 · 经验闭环]
            S5[Attention & Governance\n触发调度 · 防污染 · 审计]
        end

        subgraph CORE["Knowledge Core (v0.8.0 确定性基座)"]
            K1[采集解析 · OCR · 版本家族 · 项目关系]
            K2[混合检索 · A5 原文证据选择 · 确定性原子]
            K3[本地脱敏引擎 redaction.py]
        end
    end

    PG[("内嵌 PostgreSQL (pg0)\nCore 表 + Cognitive 增量表 + 迁移管理")]
    WEB[受控外部搜索与云模型\n仅在显式授权 + 脱敏后访问]

    U <--> UI
    U <--> EXT
    UI <-->|"HTTP + Local Bearer"| GW
    EXT <-->|"MCP stdio (只读默认 / 写进待审池)"| GW

    GW <--> COG
    GW <--> CORE
    COG <--> JOB
    COG <--> CORE
    COG <--> PG
    CORE <--> PG
    GW -.->|"external_allowed + 脱敏 + 预算通过"| WEB
```

### 4.2 关键边界决策：SourceLoom 与外部 Agent 的分工
为了避免“既做知识基座又做通用执行器”导致的工程失焦，明确三方职责：
- **SourceLoom 认知核心（MCP / HTTP 原语层）**：负责个人上下文激活、主张与证据审议、冲突与缺口暴露、洁净室候选生成、决策与经验记忆沉淀、权限/脱敏/预算强管控。
- **SourceLoom 桌面端（人类掌控台）**：负责文件收集与入库、原文定位核对、待审主张/冲突裁决、决策卡片一键确认、项目隐私策略与外发账单管理。
- **外部 Agent（执行器与实验器）**：负责具体编码、文档撰写、跑小规模 Benchmark/单元测试、执行工具链，并通过 MCP 把执行结果（`record_outcome`）或候选结论（`submit_knowledge_candidate`）回传至 SourceLoom 待审池。SourceLoom 内部仅保留少量高确定性的知识型轻量工作流（如已有版式译文、本地翻译、单任务技术评估报告）。

### 4.3 模块隔离规范（控制代码复杂度）
鉴于 v0.8.0 中 `api.py`（1,846 行、121 路由）、`mcp_server.py`（2,076 行）、`search.py`（1,081 行）体量已较大，所有认知层新增代码**严禁继续堆入旧单文件**，必须按如下目录组织：

```text
core/shiyuan/
  migrations/                  # Stage 0: 版本化 PostgreSQL 增量迁移脚本 (0009_*.sql ...)
  privacy_gate.py              # Stage 0: 统一 project_id / local_only / 外发脱敏检查门禁
  job_queue.py                 # Stage 0: 基于 PG SKIP LOCKED 的持久化异步任务队列
  usage_ledger.py              # Stage 0: 模型 Token / 费用 / 外搜次数账本与每日上限
  cognitive/                   # P0–P5 新增认知层独立子包
    __init__.py
    context_service.py         # Context & Memory: 任务上下文包构建、记忆分层激活
    claims.py                  # Evidence & Evolution: 语义主张抽取、去重、派生谱系
    assessments.py             # Evidence & Evolution: 多维状态评估、冲突归因、失效传播
    evolution.py               # Evidence & Evolution: Watch 订阅、脱敏外搜核查、变化记录
    exploration.py             # Exploration & Discovery: 洁净室方案生成、约束过滤、缺口分析
    decisions.py               # Decision & Reflection: 决策记忆、假设依赖、重审检测
    outcomes.py                # Decision & Reflection: 结果回传、经验提炼、失败边界管理
    attention.py               # Attention & Governance: 提醒优先级、冷却聚合、静默控制
    prompt_guard.py            # 安全防线: 不可信原文隔离封装、结构化输出强校验
    routes.py                  # FastAPI APIRouter (/api/cognitive/*), 挂载至 api.py
    mcp_tools.py               # 新增认知 MCP 工具注册器，挂载至 mcp_server.py
```

---

## 5. 数据模型与 PostgreSQL 增量 Schema 设计

### 5.1 演进策略：基于现有内嵌 PG0，不引入独立图数据库
v0.8.0 已完成内嵌 PostgreSQL 迁移。逻辑知识图谱（主张、关系、决策、依赖）初期数据量在个人级（$10^3 \sim 10^5$ 节点/边），PostgreSQL 的关系表 + 复合索引 + `JSONB` + 递归 CTE 完全满足多跳依赖查询与事务一致性，且零额外运维负担。

**与现有 `knowledge_atoms` 的关系（关键设计决策）**：
- `knowledge_atoms` 继续作为**确定性原子事实层**（数值、定义、DOI、表头，零模型、逐字核验）；
- 新增 `claims` 作为**通用认知主张层**（技术判断、科研结论、方法假设、约束条件、非主流原创观点），既可关联 `chunks` 原文证据，也可通过 `source_atom_id` 桥接确定性原子，二者共享“候选池 → 审计事件 → 生效/归档”的治理纪律。

### 5.2 核心表结构（PostgreSQL 增量 DDL 草案）

以下 Schema 通过 `migrations/` 增量引入（不破坏现有 47 张表）：

```sql
-- ============================================================
-- Stage 0: 迁移管理、持久化任务队列、调用账本
-- ============================================================
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cognitive_jobs (
    job_id          TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,       -- extract_claims | assess_claim | refresh_claim | explore_options | review_impact
    project_id      TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
    idempotency_key TEXT UNIQUE,
    payload_json    JSONB NOT NULL DEFAULT '{}'::jsonb,
    status          TEXT NOT NULL DEFAULT 'queued',  -- queued | running | succeeded | failed | cancelled | paused_budget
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

CREATE TABLE IF NOT EXISTS cognitive_usage_ledger (
    usage_id        TEXT PRIMARY KEY,
    job_id          TEXT REFERENCES cognitive_jobs(job_id) ON DELETE SET NULL,
    project_id      TEXT,
    action          TEXT NOT NULL,       -- llm_call | web_search | embedding
    provider        TEXT NOT NULL,       -- local | external | web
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

-- ============================================================
-- P0: 任务上下文与约束
-- ============================================================
CREATE TABLE IF NOT EXISTS task_contexts (
    task_id             TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    title               TEXT NOT NULL,
    goal                TEXT NOT NULL,
    hard_constraints    JSONB NOT NULL DEFAULT '[]'::jsonb, -- 不可违背的客观/硬性条件
    soft_preferences    JSONB NOT NULL DEFAULT '[]'::jsonb, -- 可权衡的偏好
    acceptance_criteria JSONB NOT NULL DEFAULT '[]'::jsonb,
    expected_output     TEXT NOT NULL DEFAULT '',
    status              TEXT NOT NULL DEFAULT 'active',     -- active | completed | archived
    revision            INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON task_contexts(project_id, status);

-- ============================================================
-- P1: 通用主张、多源证据、关系图谱、多维评价
-- ============================================================
CREATE TABLE IF NOT EXISTS claims (
    claim_id            TEXT PRIMARY KEY,
    project_id          TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
    statement           TEXT NOT NULL,
    kind                TEXT NOT NULL,     -- factual | technical_judgment | hypothesis | constraint | preference | original_finding
    subject             TEXT NOT NULL DEFAULT '',
    scope_json          JSONB NOT NULL DEFAULT '{}'::jsonb, -- {domain, task, environment, conditions[]}
    asserted_at         TIMESTAMPTZ,       -- 原始陈述提出时间（无法确认必须为 NULL）
    valid_from          TIMESTAMPTZ,
    valid_to            TIMESTAMPTZ,
    origin_type         TEXT NOT NULL,     -- user_document | user_explicit | external_web | ai_derived | deterministic_atom
    source_atom_id      TEXT REFERENCES knowledge_atoms(atom_id) ON DELETE SET NULL,
    provenance_root_ids JSONB NOT NULL DEFAULT '[]'::jsonb, -- 原始独立源根 ID 集合（防重复计数）
    derived_from_ids    JSONB NOT NULL DEFAULT '[]'::jsonb, -- 直接上游 claim/doc/summary ID
    lifecycle_status    TEXT NOT NULL DEFAULT 'candidate',  -- candidate | active | contested | archived | excluded_from_facts
    memory_tier         TEXT NOT NULL DEFAULT 'project',    -- task | project | long_term | archive
    content_hash        TEXT NOT NULL,
    revision            INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_claims_project_status ON claims(project_id, lifecycle_status);
CREATE INDEX IF NOT EXISTS idx_claims_hash ON claims(content_hash);

CREATE TABLE IF NOT EXISTS claim_evidence (
    link_id             TEXT PRIMARY KEY,
    claim_id            TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    stance              TEXT NOT NULL,     -- supports | contradicts | qualifies | context
    source_kind         TEXT NOT NULL,     -- local_chunk | external_snapshot | experiment_outcome
    asset_id            TEXT,              -- 指向本地 assets.asset_id
    version_id          TEXT,              -- 指向具体 content_versions.version_id（失效判定关键）
    chunk_id            TEXT,
    external_uri        TEXT,
    external_snapshot_hash TEXT,
    provenance_root_id  TEXT NOT NULL,     -- 归并后的独立原始出处标识（同一源的多篇转载/摘要共享同一根 ID）
    quote               TEXT NOT NULL,
    locator_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    method_note         TEXT,              -- 数据/实验方法说明（用于区分证据质量）
    is_stale            BOOLEAN NOT NULL DEFAULT FALSE,
    collected_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_claim_ev_claim ON claim_evidence(claim_id, stance);
CREATE INDEX IF NOT EXISTS idx_claim_ev_version ON claim_evidence(asset_id, version_id);

CREATE TABLE IF NOT EXISTS claim_relations (
    relation_id         TEXT PRIMARY KEY,
    src_id              TEXT NOT NULL,     -- claim_id / decision_id / outcome_id
    src_type            TEXT NOT NULL,     -- claim | decision | outcome | experience
    dst_id              TEXT NOT NULL,
    dst_type            TEXT NOT NULL,
    relation_type       TEXT NOT NULL,     -- supports | contradicts | qualifies | supersedes | derived_from | depends_on | tested_by
    scope_diff_note     TEXT,              -- 冲突是否源于术语/方法/范围/时间差异
    evidence_ids        JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluator_version   TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'candidate',  -- candidate | confirmed | rejected
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_claim_rel_src ON claim_relations(src_id, relation_type);
CREATE INDEX IF NOT EXISTS idx_claim_rel_dst ON claim_relations(dst_id, relation_type);

CREATE TABLE IF NOT EXISTS claim_assessments (
    assessment_id       TEXT PRIMARY KEY,
    claim_id            TEXT NOT NULL REFERENCES claims(claim_id) ON DELETE CASCADE,
    task_id             TEXT REFERENCES task_contexts(task_id) ON DELETE SET NULL, -- NULL 表示任务无关的基础评估
    support_status      TEXT NOT NULL DEFAULT 'unassessed', -- unassessed | insufficient | supported | contested | strongly_refuted
    freshness_status    TEXT NOT NULL DEFAULT 'unverified', -- unverified | unchanged_at_check | needs_update | superseded
    novelty_status      TEXT NOT NULL DEFAULT 'unknown',    -- unknown | reported | potential_novel | indeterminate
    applicability       TEXT,                               -- 仅 task_id 非空时填写：applicable | conditional | not_applicable | insufficient_info
    independent_support_count INTEGER NOT NULL DEFAULT 0,   -- 按 provenance_root_id 去重后的独立支持源数
    independent_counter_count INTEGER NOT NULL DEFAULT 0,   -- 按 provenance_root_id 去重后的独立反驳源数
    rationale_json      JSONB NOT NULL DEFAULT '{}'::jsonb, -- {supporting_points, counter_points, scope_differences, search_scope, limitations}
    uncertainty_note    TEXT NOT NULL DEFAULT '',
    evaluator_version   TEXT NOT NULL,
    input_fingerprint   TEXT NOT NULL,                      -- 内容哈希 + 来源版本集合 + 评价器版本，用于缓存与失效检测
    is_stale            BOOLEAN NOT NULL DEFAULT FALSE,
    verified_at         TIMESTAMPTZ,                        -- 核查失败时保持 NULL，不覆盖为已核查
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_assess_claim ON claim_assessments(claim_id, task_id, is_stale);

-- ============================================================
-- P2: 知识演化订阅（Watch）
-- ============================================================
CREATE TABLE IF NOT EXISTS cognitive_watches (
    watch_id            TEXT PRIMARY KEY,
    target_type         TEXT NOT NULL,     -- claim | decision | topic_question
    target_id           TEXT NOT NULL,
    project_id          TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    trigger_mode        TEXT NOT NULL,     -- on_use | on_import | scheduled | event
    cadence_days        INTEGER,           -- 定时核查间隔（按领域变化速率设定，默认 NULL）
    allow_web_search    BOOLEAN NOT NULL DEFAULT FALSE,
    redaction_required  BOOLEAN NOT NULL DEFAULT TRUE,
    budget_cap_json     JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_checked_at     TIMESTAMPTZ,
    next_check_at       TIMESTAMPTZ,
    cooldown_until      TIMESTAMPTZ,       -- 防打扰冷却期
    state               TEXT NOT NULL DEFAULT 'active',     -- active | paused | muted
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_watches_due ON cognitive_watches(state, next_check_at);

-- ============================================================
-- P3 & P4: 决策记忆、执行结果与经验闭环
-- ============================================================
CREATE TABLE IF NOT EXISTS decisions (
    decision_id         TEXT PRIMARY KEY,
    project_id          TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    task_id             TEXT REFERENCES task_contexts(task_id) ON DELETE SET NULL,
    title               TEXT NOT NULL,
    options_json        JSONB NOT NULL DEFAULT '[]'::jsonb, -- 含来源标签: historical | clean_room | external_search
    selected_option     TEXT NOT NULL,
    rejected_options    JSONB NOT NULL DEFAULT '[]'::jsonb,
    rationale           TEXT NOT NULL,
    dependent_claim_ids JSONB NOT NULL DEFAULT '[]'::jsonb, -- 同时写入 claim_relations(depends_on)
    review_conditions   JSONB NOT NULL DEFAULT '[]'::jsonb, -- 触发重审的条件表达式/说明
    expected_outcome    TEXT NOT NULL DEFAULT '',
    confirmation_state  TEXT NOT NULL DEFAULT 'draft',      -- draft(副产品自动起草) | user_confirmed | superseded | under_review
    capture_source      TEXT NOT NULL DEFAULT 'manual',     -- manual | mcp_byproduct | desktop_report
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_decisions_project ON decisions(project_id, confirmation_state);

CREATE TABLE IF NOT EXISTS outcomes (
    outcome_id          TEXT PRIMARY KEY,
    decision_id         TEXT NOT NULL REFERENCES decisions(decision_id) ON DELETE CASCADE,
    verification_method TEXT NOT NULL,     -- automated_test | benchmark | production_metric | user_feedback | unverified
    objective_success   TEXT NOT NULL DEFAULT 'unknown',    -- success | partial | failed | unknown
    user_accepted       BOOLEAN,
    causality_verified  BOOLEAN NOT NULL DEFAULT FALSE,     -- 显式区分：结果成功 ≠ 用户接受 ≠ 归因已验证
    metrics_json        JSONB NOT NULL DEFAULT '{}'::jsonb,
    cost_json           JSONB NOT NULL DEFAULT '{}'::jsonb,
    feedback_note       TEXT NOT NULL DEFAULT '',
    evidence_refs       JSONB NOT NULL DEFAULT '[]'::jsonb,
    recorded_by         TEXT NOT NULL DEFAULT 'user',       -- user | external_agent
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_outcomes_decision ON outcomes(decision_id);

CREATE TABLE IF NOT EXISTS experiences (
    experience_id       TEXT PRIMARY KEY,
    project_id          TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
    polarity            TEXT NOT NULL,     -- positive | negative | mixed
    summary             TEXT NOT NULL,
    applicable_when     JSONB NOT NULL DEFAULT '[]'::jsonb, -- 适用条件
    fails_when          JSONB NOT NULL DEFAULT '[]'::jsonb, -- 失败边界 / 禁用前提
    source_outcome_ids  JSONB NOT NULL DEFAULT '[]'::jsonb,
    verified_count      INTEGER NOT NULL DEFAULT 1,
    lifecycle_status    TEXT NOT NULL DEFAULT 'candidate',  -- candidate | active | archived
    revision            INTEGER NOT NULL DEFAULT 1,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### 5.3 关键数据不变量（Invariants）
1. **禁止模型虚构空字段**：`asserted_at`、`valid_from`、`valid_to`、`verified_at` 在原文或工具未明确给出时**必须保持 `NULL`**，不得由 LLM 估算填充。
2. **独立证据防重计数**：计算 `independent_support_count` / `independent_counter_count` 时必须按 `provenance_root_id` 去重；AI 派生主张（`origin_type = 'ai_derived'`）默认计票权重为 0，且不可成为原主源的独立佐证。
3. **版本变更级联失效**：当 `ingest` / `source_origins` 检测到某 `asset_id` 产生新 `version_id` 或文档被移出项目时，系统自动将引用旧 `version_id` 的 `claim_evidence.is_stale` 与关联 `claim_assessments.is_stale` 置为 `TRUE`，不删除历史记录。
4. **任务适用性不污染主张本体**：`applicability` 仅存在于 `claim_assessments(task_id IS NOT NULL)` 中，不写入 `claims` 主表。

---

## 6. 核心运行机制的工程级设计

### 6.1 任务上下文包（Context Pack v2）：原文证据为主干，认知层为增量
v0.7 评测已证明：确定性 `direct_facts` 仅覆盖 5% 可答题，而 **A5（混合检索 + 原文证据选择）任务成功率达 0.8333**。因此 Context Pack v2 的构建必须遵循“**A5 原文证据保底、结构化认知增量叠加**”原则：

1. **解析任务输入**：加载 `task_contexts`（若无持久化任务，则由调用方即时传入 `goal + hard_constraints + project_id`）。
2. **隐私边界锁定**：调用 `privacy_gate.resolve_scope(project_id, caller_type)`，强绑定允许访问的 `asset_ids` 与外发权限。
3. **四路并行召回（均受预算与权限约束）**：
   - **原文证据路（保底）**：复用 `evidence.collect()`（A5 链路），保证原文片段覆盖与同家族版本区分；
   - **确定性原子路**：复用 `knowledge_atoms.search()` + `query_constraints.align_atom()`；
   - **认知主张与冲突路**：检索当前项目及关联项目的活跃/争议 `claims`，附带最新 `claim_assessments`；
   - **决策与经验路**：检索与当前任务相关的 `decisions`（含未选方案与依赖假设）及 `experiences`（含失败边界）。
4. **缺口显式计算（补齐 v0.8.0 空壳 `missing_evidence`）**：对照任务硬约束与子问题，输出“哪些关键条件在现有库中无证据支撑”以及“哪些关联主张已过期（`is_stale=true`）或存在实质冲突”。
5. **输出最小必要包**：严格裁剪在 `max_chars` 预算内，附带来源版本、冲突对、缺口列表、权限标记与可执行的下一步建议动作（如“建议核查 claim_012”）。

### 6.2 按需语义主张抽取与冲突归因（保护原创发现）
不对全量文件批量跑 LLM 抽取，只在**任务命中相关片段、用户选中文档、或外部 Agent 提交候选**时按需执行：

1. **隔离抽取**：原文通过 `prompt_guard` 封装为不可信数据块送入模型，输出候选 `Claim`（严格附带原文逐字 `quote` 与 `chunk_id`，校验不通过直接拒收，复用 `knowledge_atoms._quote_in_text` 逻辑）。
2. **冲突五步归因（先排伪冲突，再报真冲突）**：
   - **Step 1 术语/实体对齐**：是否指代同一对象？
   - **Step 2 范围与环境对比**：是否适用条件不同（如测试集、硬件规格、软件版本、样本群体）？
   - **Step 3 时间与版本对比**：是否属于同一文档家族的旧版 vs 新版（直接查 `document_families` 与 `versioning.py`）？
   - **Step 4 来源谱系去重**：双方是否源自同一原始出处？若为二手转述/AI 摘要，降级标注而非当独立证据。
   - **Step 5 实质冲突保留**：排除上述因素后仍有实质分歧时，**双方同时保留**，给出“替代解释 + 缺失鉴别证据 + 最小验证建议”。
3. **原创发现保护机制**：
   - 当用户本地文档/实验记录中的主张与外部搜索结果冲突或外部未检索到时，系统**禁止将其标记为“错误”**；
   - `novelty_status` 置为 `potential_novel` 或 `indeterminate`，并附带 `search_scope`（查询词、时间、数据库/网页范围、局限说明）；
   - 用户可一键标记为“原创/待验证假设”，后续检索与评估中受保护不被主流观点覆盖。

### 6.3 混合触发的知识新陈代谢与决策重审
仅对高价值、显式关注或即将被使用的知识启动演化，采用四类受控触发器：
- **导入触发（`on_import`）**：新文档入库或源文件更新（`source_origins` 变化）时，先做轻量本地检索检查是否与当前活跃 `claims` / `decisions` 存在高相似度冲突，仅命中时入队异步核查。
- **任务触发（`on_use`）**：构建 `Context Pack` 时，若关键依赖主张为 `unverified` 或 `is_stale=true` 且超龄，在返回结果中标注风险，由用户/Agent 决定是否触发 `refresh_claim`。
- **定时触发（`scheduled`）**：仅针对用户主动创建 `cognitive_watches` 的核心技术判断或研究假设，按领域变化频率（如 AI 工具链 30–60 天、基础算法 180 天）与单次预算上限调度。
- **事件触发（`event`）**：当某 `claim` 的 `support_status` 或 `freshness_status` 发生实质状态跃迁（例如出现强反驳证据或被替代），通过 `claim_relations(relation_type='depends_on')` 反查所有受影响的 `decisions`，将其状态标为 `under_review` 并生成单条聚合通知。

### 6.4 洁净室方案探索：保留硬约束、剥离历史先验
为解决“纯隔离生成产出泛泛而谈方案”的陷阱，将方案探索（`explore_options`）的上下文精确切分：

```mermaid
flowchart TD
    IN[输入：任务目标 + 硬约束 Hard Constraints + 软偏好 + 项目范围]
    IN --> S_HIST[路径 A · 历史利用\n项目历史决策 + 个人经验 + 既有资料]
    IN --> S_CLEAN[路径 B · 洁净室独立探索\n仅注入目标 + 硬约束\n强制剥离历史结论与旧方案]
    IN --> S_EXT[路径 C · 受控外部探索\n脱敏后的通用技术/文献查询\n仅在 external_allowed + 授权时执行]

    S_HIST --> MERGE[去重合并与来源标记\nhistorical / clean_room / external_search]
    S_CLEAN --> MERGE
    S_EXT --> MERGE

    MERGE --> FILTER[确定性硬约束过滤\n违背硬约束者显式淘汰并记录理由]
    FILTER --> COMPARE[多维对比矩阵\n目标匹配 · 证据强度 · 成本 · 风险 · 可逆性 · 未知项]
    COMPARE --> PLAN[生成最小可执行验证计划\n单元测试 / Micro-Benchmark / 调研核验清单]
    PLAN --> OUT[输出决策草稿卡片\n交由人类拍板或外部 Agent 执行实验]
```

**路由策略（控制成本）**：
- 高频、低风险、已有成熟验证经验的常规任务 → 仅走路径 A（快速复用）；
- 高影响决策、新项目立项、或历史经验与当前硬约束发生冲突 → 启动 A + B（授权时加 C）。

### 6.5 副产品捕获驱动的决策、反思与经验闭环
为消除手动填表带来的“维护税”，系统通过**副产品捕获（Byproduct Capture）**完成闭环：
1. **自动起草决策卡片**：当用户完成一次 `explore_options` 评估，或外部 Agent 在完成技术选型/方案修改后调用 `record_decision` 时，系统自动生成 `confirmation_state='draft'` 的轻量决策卡片（含已选/未选方案、关键依赖主张、建议重审条件），在桌面端提供**一键确认 / 轻量修改 / 丢弃**。
2. **三元解耦的结果记录**：`record_outcome` 强制分开记录三个状态：
   - `objective_success`（测试/Benchmark/指标是否客观达标）
   - `user_accepted`（用户最终是否采纳或大幅修改）
   - `causality_verified`（成功/失败的归因是否经过对照验证）
3. **有界经验提炼**：从 `outcomes` 提炼的 `experiences` 必须进入待审池，并强制填写 `applicable_when`（适用条件）与 `fails_when`（失败边界）。单次成功只标 `verified_count=1`（弱参考），单次失败记录触发条件而非全局封禁该方案。

### 6.6 注意力调度与分层记忆生命周期
- **提醒准入公式（确定性规则优先）**：仅当同时满足 `影响度高（关联活跃项目/决策）`、`证据状态发生实质变化`、`存在明确可执行动作` 且 `不在 cooldown_until 冷却期内` 时，才向桌面端推送主动提醒；其余低优变化统一沉入项目的“待阅周报/变更摘要”。
- **每日提醒上限**：默认每日主动打断上限 ≤ 3 条，同主题多条变化自动折叠合并；用户可按项目或单条 Watch 一键静音。
- **四层记忆与归档**：`task（任务态） → project（活跃项目态） → long_term（经多次验证的跨项目经验） → archive（历史归档）`。归档退出默认检索召回但保留完整审计与恢复入口；同时提供明确的**用户级彻底删除派生记忆与索引**接口（不动用户硬盘原件）。

---

## 7. HTTP API 与 MCP 协议契约设计

### 7.1 统一能力契约（核心原语）

新接口统一挂载在 `/api/cognitive/*`（桌面端与本机调用）和 MCP 认知工具组（外部 Agent 调用），并延续 v0.8.0 的鉴权模式：

| 能力原语 | HTTP 路由 | MCP 工具与默认权限 | 核心入参 | 核心返回与降级保障 |
| --- | --- | --- | --- | --- |
| 任务上下文包 | `POST /api/cognitive/context` | `get_task_context`（默认只读） | `project_id`, `task_id` 或 `{goal, hard_constraints}`, `budget{max_chars, include_claims, include_decisions}` | `evidence(A5保底)`, `direct_facts`, `claims`, `conflicts`, `decisions`, `experiences`, `missing_evidence`, `stale_warnings`, `privacy_applied`, `degraded_reason` |
| 按需主张抽取 | `POST /api/cognitive/claims/extract` | `extract_claims`（需写权限，仅入待审池） | `project_id`, `chunk_ids` 或 `asset_ids`, `focus_question`, `budget` | `candidate_claims[]`（每条强制带逐字 `quote` + `chunk_id`）, `rejected_count`, `usage` |
| 主张证据审议 | `POST /api/cognitive/claims/{id}/assess` | `assess_claim`（只读计算/写待审评估） | `claim_id`, `task_id?`, `evidence_ids?`, `allow_llm?` | `assessment{support_status, freshness_status, novelty_status, applicability}`, `supporting[]`, `counter[]`, `scope_differences[]`, `uncertainty_note`, `validation_suggestions[]` |
| 受控时效核查 | `POST /api/cognitive/claims/{id}/refresh` | `refresh_claim`（**需单独显式授权外搜**） | `claim_id`, `search_scope`, `redaction_mode`, `budget_cap` | `job_id`（异步）或同步摘要：`redacted_queries[]`, `proposed_revision`, `new_evidence[]`, `impacted_decisions[]`, `search_limitations` |
| 洁净室方案探索 | `POST /api/cognitive/explore` | `explore_options`（需模型/外搜授权） | `project_id`, `goal`, `hard_constraints[]`, `soft_preferences[]`, `modes[historical, clean_room, external]`, `budget` | `candidates[{source_mode, summary, pros, cons, evidence_refs, constraint_check}]`, `eliminated[]`, `tradeoffs`, `validation_plan`, `unknowns[]` |
| 决策记录起草 | `POST /api/cognitive/decisions` | `record_decision`（写权限，默认落 `draft`） | `project_id`, `task_id?`, `title`, `selected_option`, `rejected_options[]`, `rationale`, `dependent_claim_ids[]`, `review_conditions[]` | `decision_id`, `confirmation_state="draft"`, `linked_claims_count` |
| 结果回传与经验 | `POST /api/cognitive/decisions/{id}/outcomes` | `record_outcome`（写权限，经验落待审池） | `decision_id`, `verification_method`, `objective_success`, `user_accepted?`, `causality_verified`, `metrics`, `feedback_note` | `outcome_id`, `candidate_experience_id?` |
| 人类审核队列 | `GET/POST /api/cognitive/review-queue` | 仅桌面端 HTTP（不开放外部 Agent 自动审批） | `project_id?`, `kind[claim, assessment, decision, experience]`, `action[approve, reject, mark_novel, defer]` | 审计事件 ID + 生效后的对象状态 |

### 7.2 统一错误与降级语义
所有认知接口返回中必须包含标准 `meta` 字段：
```json
{
  "meta": {
    "mode": "deterministic_only | local_llm | external_llm",
    "degraded": false,
    "degraded_reason": null,
    "privacy_policy": "local_only | external_allowed",
    "redacted": true,
    "usage": {"llm_calls": 1, "input_tokens": 2400, "output_tokens": 580, "web_queries": 0, "ms": 1420}
  }
}
```
关键语义规定：
- 当 `external_search_failed`、`model_timeout`、`budget_exceeded` 或 `project_local_only` 发生时，返回 `degraded: true` 与精确 `degraded_reason`；
- **绝不**将核查超时或外搜受限转化为 `freshness_status: "unchanged_at_check"` 或 `support_status: "supported"`。

---

## 8. 安全、隐私与防污染工程防线

1. **全链路 `PrivacyGate`（修复 v0.8.0 的 W1 / W4）**：
   - 任何涉及云端模型（OpenAI 兼容接口）或外部联网搜索的调用，在发出网络包前**必须**经过 `privacy_gate.authorize(conn, project_id, action)`。
   - 若项目策略为 `local_only`（或涉及多项目检索且其中任意命中资产属于 `local_only` 项目），强制阻断外发并回退本地模型或确定性链路。
2. **外发自动脱敏与最小查询（复用 `redaction.py`）**：
   - 定向外部搜索只发送脱敏后的抽象技术/科学问题（最小必要查询），**严禁把本地文档原文段落直接作为搜索查询外发**；
   - 云模型推理支持按项目配置“强制脱敏模式”，借助 `redaction.py` 替换为占位符并在返回后本地还原，同时在 `cognitive_usage_ledger` 中审计 `redacted=true`。
3. **不可信内容与 Prompt Injection 隔离（`prompt_guard.py`，修复 W5）**：
   - 本地文档片段、外部网页抓取内容统一用唯一随机分隔符与显式数据角色封装（视作不可信文本），禁止模型从文档文本直接拼装工具调用参数；
   - 工具调用路由完全由 Python 确定性代码状态机掌控（延续 `agent.py` 的固定流程思想），不开放自由 ReAct 写入循环；
   - 外部网页内容默认只进入隔离快照与候选区，不得直接修改权限、配置、Watch 列表或自动晋升为主张。
4. **权限一致性覆盖派生层**：
   - `claims`、`decisions`、`experiences` 与缓存结果全部继承源资产/项目的访问范围校验；单项目 MCP 令牌无法通过 `claim_id` 或 `decision_id` 越权读取其他项目数据。

---

## 9. 分阶段工程推进路线（Stage 0 → P5）

针对草案 v0.1 中首个 MVP 跨度过大的问题，本推进文档将演进拆分为 **1 个基座加固阶段 + 6 个增量交付阶段**，并将首个 MVP 合理切分为 **MVP-1（P0+P1 纯本地认知基座）** 与 **MVP-2（P2+P3 受控外搜与洁净室技术评估）**，保证每一步都能独立验证、清晰归因、随时止损。

### Stage 0：v0.8.0 基座加固（前置必备，不增新功能）
- **目标**：消除审计发现的 P0 隐私/迁移/并发短板，为认知层建立安全跑道。
- **核心交付**：
  1. `core/shiyuan/migrations/` 顺序迁移框架 + `schema_migrations` 表；修复 `db.py` 的 `?` 占位符转换以原生兼容 PG `JSONB` 操作符。
  2. `privacy_gate.py` 落地，并修复 `agent.py` + `/api/agent/query` 缺失 `project_id` / `local_only` 校验的问题。
  3. `job_queue.py`（基于 PG `cognitive_jobs` + `SKIP LOCKED`）与 `usage_ledger.py`（Token/费用/外搜账本）基础模块。
  4. 将 `redaction.py` 封装为可复用的外发前脱敏适配层。
  5. 在内嵌 PG0 上复跑 K0/K1/A5 基准，归档 `docs/benchmarks/baseline_v0_8_pg.md`。
- **Exit Gate**：现有 77 个后端测试文件全部通过；`local_only` 项目在配置云模型时对 `agent.run` 100% 阻断外发；PG 迁移可幂等重跑与升级；任务队列支持取消与进程重启恢复。

### P0：Personal Context Engine（任务上下文层）
- **目标**：让人类与外部 Agent 在进入真实任务时，一次获取“目标 + 约束 + 最小必要证据 + 缺口”，不再反复翻找与粘贴资料。
- **核心交付**：
  - `task_contexts` 表与 CRUD 接口；
  - `cognitive/context_service.py`：在 A5 原文证据与 `knowledge_pack` 之上构建 Context Pack v2，真实填充 `missing_evidence` 与 `stale_warnings`；
  - MCP 新增只读工具 `get_task_context`；
  - 桌面端恢复并精简化“项目范围与任务上下文”入口（激活已有 `projects` 后端能力）。
- **Exit Gate**：在真实项目任务评测集上，Context Pack v2 的关键证据覆盖率不低于 A5 基线（≥ 0.80），平均上下文噪声率较原始全量拼接明显下降，且离线模式下可 100% 降级可用。
- **明确不做**：不做语义主张抽取、不联网、不做方案生成。

### P1：可审议知识与内部冲突发现 —— **交付 MVP-1**
- **目标**：在不联网、不引入外部噪声的前提下，率先验证 SourceLoom 作为“个人认知基座”的核心价值——**按需抽取主张、识别内部自相矛盾与版本/范围差异、并保护原创发现**。
- **核心交付**：
  - `claims`、`claim_evidence`、`claim_relations`、`claim_assessments` 表；
  - `cognitive/claims.py` + `assessments.py` + `prompt_guard.py`：按需主张抽取（强校验原文引文）、五步冲突归因、派生谱系防重复计票、源文件变更级联标脏；
  - MCP 暴露 `extract_claims`（进待审池）与 `assess_claim`；
  - 桌面端新增轻量“主张与冲突审核面板”（展示正反原文证据、范围/版本差异、支持“标记为原创/待研究”）。
- **MVP-1 验收场景**：
  1. **科研文献与个人实验冲突分析**：导入若干篇领域论文 + 用户自己的实验记录草稿，系统准确区分“实验条件不同导致的表面冲突”与“实质结论冲突”，保留双方证据，且不把用户实验发现误判为错误。
  2. **项目文档自洽性检查**：在已有项目资料中识别不同时期文档对同一架构判断/指标的矛盾与版本演进。
- **Exit Gate**：引用逐字准确率 100%（确定性代码强校验）；实质冲突召回与精准度达成基线目标；**无冲突/无需干预样本的误报警率（False Alarm Rate）控制在低位**；原创发现误判为错误的比率 = 0。

### P2：受控知识演化与时效新陈代谢
- **目标**：在不泄露私有信息、不失控花钱的前提下，让高价值知识具备“知道自己可能过时”的能力。
- **核心交付**：
  - `cognitive_watches` 表与定时/按需/导入/事件四类触发器（接入 `job_queue`）；
  - `cognitive/evolution.py`：脱敏最小查询生成、受控外部搜索适配器（可插拔 Search Provider）、外部网页快照哈希存档、主张变化对比；
  - 显式外搜授权 UI（单次或单条 Watch 授权，清晰展示将发出的脱敏查询词）；
  - 成本熔断：触发单日/单任务 `usage_ledger` 上限时自动暂停并提示。
- **Exit Gate**：在带时间戳的时效演进基准集上，能识别有证据支撑的变化且外部搜索外发 0 条未脱敏私有原文；网络不可用时 100% 保持原状态并标记核查未完成。

### P3：洁净室决策辅助与技术方案评估 —— **交付 MVP-2**
- **目标**：打通“历史知识 + 洁净室独立方案 + 受控外部证据 + 客观验证计划 + 决策草稿沉淀”的完整决策辅助闭环，打破经验路径依赖。
- **核心交付**：
  - `decisions` 表与 `claim_relations(depends_on)` 依赖边写入；
  - `cognitive/exploration.py`：三路径候选生成（历史利用 / 保留硬约束的洁净室独立生成 / 受控外搜）、确定性硬约束过滤、多维取舍矩阵、最小可执行验证计划输出；
  - `cognitive/decisions.py`：副产品自动起草决策卡片 + 桌面端一键确认/批注；当依赖主张在 P2 发生变化时自动标记关联决策 `under_review`。
- **MVP-2 验收场景（草案推荐场景落地）**：
  - **可信知识驱动的技术方案评估**（例如：“桌面知识库应继续使用内嵌 PG0 还是切换其他方案？”或“PCB 设计流程中某环节是否可引入新一代 AI 工具？”）：完整交付历史决策与依据、时效风险、洁净室备选方案、脱敏外搜新证据、硬约束淘汰理由、可交由外部 Agent 或人工执行的对比实验方案，以及可审计决策记录。
- **Exit Gate**：在可执行对照任务上，洁净室+外搜方案质量在客观指标或盲评上优于纯历史复用；硬约束违反率 = 0；决策草稿确认耗时满足低摩擦目标。

### P4：结果反馈与有界经验闭环
- **目标**：让系统从真实执行结果（而非模型自评）中学习，沉淀“成功条件”与“失败边界”，减少重复踩坑。
- **核心交付**：
  - `outcomes`、`experiences` 表与 `cognitive/outcomes.py`；
  - MCP `record_outcome` 工具，支持外部 Agent 回传测试/Benchmark/代码运行指标；
  - 经验提炼待审流（强制填写 `applicable_when` 与 `fails_when`，单次成功不泛化为普适规则）；
  - 经验自动回流至 `get_task_context` 的风险提示与方案对比。
- **Exit Gate**：跨相似任务评测中，重复犯同类已知错误的比率显著下降；不适用边界内的误迁移率受控。

### P5：认知调度与 Personal Agent 生态集成
- **目标**：在可控注意力成本下，实现按需主动知识激活与多外部 Agent 的标准化认知协作。
- **核心交付**：
  - `cognitive/attention.py`：提醒准入、冷却、折叠汇总、每日打扰上限与静音控制；
  - 记忆四层生命周期管理（动态激活/降级、归档、用户审计与定向清除派生记忆）；
  - 面向普通用户的开箱即用知识型工作流模板（基于同一套 Context + Evidence + Claim 底层实现文献对比表、文档修订核查、项目周报）；
  - 完善的 MCP 认知工具集分级（`essential` / `cognitive_readonly` / `cognitive_full`）与桌面端外部 Agent 审计面板。
- **Exit Gate**：真实工作场景下端到端耗时与人工纠错时间持续下降，主动提醒采纳率达标且无显著打扰投诉。

---

## 10. Benchmark 与科学验收体系

延续 SourceLoom v0.7 确立的“预注册 SHA256 冻结集 + 拒绝虚高口径 + 显式报告失败模式”传统，评测体系从传统检索延伸至认知质量、克制能力与真实人类效用。

### 10.1 十一维评测指标矩阵

| 类别 | 评测目标 | 核心指标 | 验证方式 |
| --- | --- | --- | --- |
| **1. Retrieval / Activation** | 找全当前任务必要的个人证据 | Recall@k、MRR、关键证据覆盖率、上下文噪声率 | 冻结集自动评测 |
| **2. Claim & Conflict** | 识别缺乏支持或实质矛盾的主张 | Precision、Recall、冲突归因准确率（区分范围/时间/术语差异） | 人工 Gold 留出集 |
| **3. Novelty Protection** | 保护与主流冲突但有据的用户发现 | 原创正确知识误判率（目标 = 0）、创新候选错误排除率 | 对抗样本集 |
| **4. Temporal Evolution** | 识别已过时或条件变化的知识 | 更新准确率、误更新率、检测延迟 | 带时间戳快照集 |
| **5. Context Applicability** | 识别“正确但不适用当前约束”的知识 | 适用性判断准确率、硬约束违反率（目标 = 0） | 约束对齐测试集 |
| **6. Path Dependence Breakout** | 发现优于历史经验的可行方案 | 可执行任务成功率、客观指标相对基线改进、洁净室有效候选率 | 可执行 Benchmark |
| **7. Reflection & Transfer** | 复用经验并守住适用边界 | 跨相似任务成功率、重复错误率、跨边界误迁移率 | 序列任务评测 |
| **8. Abstention & Quietness（新增）** | **在无需干预时不强行挑刺/推销** | **沉默准确率（No-Intervention Accuracy）、误报警率（False Alarm Rate）** | 负样本/稳态样本集 |
| **9. Provenance & Security** | 防重复计票、幻觉沉淀、注入与越权 | 逐字引用准确率（目标 = 100%）、谱系去重准确率、越权/泄露率（目标 = 0）、注入拦截率 | 自动化安全红队集 |
| **10. Maintenance Tax（新增）** | **验证系统不会因审核疲劳而弃用** | 单次任务人工审核耗时、草稿一键采纳率、待审队列积压率 | 真实任务计时评测 |
| **11. Human Utility & Cost** | 真实工作净收益 | 端到端任务耗时、人工纠错时间、提醒采纳率、单任务 Token/费用成本 | 对照实验 + 账本统计 |

### 10.2 评测防失真硬规则
1. **严格对照组**：统一对比 `原始模型（无个人库）` vs `普通 RAG` vs `带搜索 Agentic RAG` vs `SourceLoom Knowledge Core (A5)` vs `SourceLoom Cognitive Engine`，锁定相同基础模型、工具与预算档位，绘制质量–成本曲线。
2. **六类必含样本**：明确错误主张、有据的非主流/原创主张、不可判定/缺证据主张、时间演进样本、不同范围导致的表面冲突、历史最优但当前次优样本 + **无需干预稳态样本**。
3. **分组防泄漏**：按项目/文档家族严格切分开发集与独立留出集，留出集 SHA256 冻结；时效评测使用离线时间戳快照确保可复现。
4. **裁判独立性**：可执行任务以真实测试/代码运行结果为准；开放性认知任务必须建立小规模**人工 Gold 复核集**（弥补 v0.7 人工 Gold 为 0 的短板），禁止用生成答案的同一模型作为唯一裁判。
5. **不预设拍脑袋百分比**：先在 Stage 0 跑出 v0.8.0 PG 基线与 P0/P1 首个认知基线，再依据真实分布为每阶段锁定量化门禁。

---

## 11. 关键待决策 ADR 清单（推进前逐项拍板）

为方便后续连续开发而不陷入反复讨论，将尚未确定的工程选型整理为 8 个明确 ADR，按对应阶段前置拍板：

| ADR 编号 | 决策主题 | 需拍板时机 | 当前建议默认方案 |
| :---: | --- | :---: | --- |
| **ADR-001** | PG 迁移与 `db.py` 兼容层改造粒度 | Stage 0 | 新模块直接使用原生 psycopg `%s` + `JSONB` 辅助函数；旧模块保持兼容，逐步清理 `sqlite3` 类型注解 |
| **ADR-002** | `claims` 与 `knowledge_atoms` 的融合方式 | P1 启动前 | 双表并存 + `source_atom_id` 桥接，保持确定性原子零模型纯净性，语义主张独立演进 |
| **ADR-003** | 按需主张抽取的粒度与单次预算上限 | P1 启动前 | 按任务命中 Top-K 原文窗口（默认 ≤ 8 窗）按需抽取，单次最多生成 15 条候选主张，严禁全库自动抽取 |
| **ADR-004** | 默认外部搜索 Provider 接入规范 | P2 启动前 | 定义统一 `WebSearchProvider` 抽象（支持用户自带搜索 API Key 如 Tavily/Brave/SearXNG 或由外部 Agent 注入外部证据快照），核心不强绑单一云厂商 |
| **ADR-005** | 定时 Watch 的运行形态 | P2 启动前 | 仅在桌面核心运行时按低频心跳拉取 `cognitive_jobs`，默认关闭开机后台静默外搜，所有外搜需在项目/Watch 显式开启 |
| **ADR-006** | 洁净室生成与历史融合的裁判策略 | P3 启动前 | 优先通过可执行测试/规则过滤筛选；开放场景并列展示差异与未知项，由人类拍板，不做单一总分排名 |
| **ADR-007** | 桌面端人类掌控台的信息架构重组 | P0/P1 并行 | 保持现有极简 5 导航风格不膨胀；在“知识库/项目”与“检索”内嵌项目上下文切换与轻量审阅抽屉，避免复活 v0.6 繁杂页面 |
| **ADR-008** | 认知评测集构建与人工 Gold 标注机制 | Stage 0 → P1 | 先构造 60–80 条跨领域公开/合成 + 脱敏样本（覆盖 7 类样本，每类 8–12 条），由作者完成首轮人工 Gold 冻结后作为 P1–P3 统一验收门禁 |

---

## 12. 最终愿景与核心闭环

传统个人知识库回答：**我知道什么？**  
Personal Context Engine 回答：**我现在需要知道什么？**  
Personal Cognitive Engine 回答：**我知道的是否可靠、有效、适用？还有哪些盲区与更好的可能？**  
Personal Agent Infrastructure 回答：**如何协同把这些认知转化为可靠成果，并从结果中持续学习？**

SourceLoom 的完整演进闭环：

> **知识沉淀（Core） → 上下文激活（P0） → 证据审议与冲突归因（P1） → 受控演化更新（P2） → 洁净室方案探索与决策（P3） → 客观结果与有界经验沉淀（P4） → 认知调度与 Agent 协作（P5）**

长期价值不在于做一个更顺从、更会附和用户的 AI，而在于构建一个**扎根本地、尊重原创、以证据为准绳、严控隐私与认知成本、并能随真实结果持续进化的个人认知基础设施**。

**管理过去，理解现在，协助未来。**

---

## 13. 持续迭代的无损升级与发布机制（v0.8.1 已落地）

为支撑后续从 v0.8.1 → P0 → P5 的持续高频迭代，确保用户可以在桌面端「设置 → 软件更新」直接升级新版本且**旧数据 100% 不丢失**，v0.8.1 已建立端到端四道防线：

### 13.1 数据与程序物理隔离（零丢失架构基础）
| 数据类别 | 实际落盘位置 | 升级时是否受安装目录覆盖影响 |
| --- | --- | --- |
| 用户原件 | 用户原硬盘目录（只读，绝不移动） | 否 |
| 文件副本、收件箱、翻译模型、令牌 | `config.app_home()`（升级前由 `data-location.txt` 强制锁定指针） | 否（指针保存在 `%LOCALAPPDATA%\ShiyuanData\data-location.txt`） |
| 内嵌 PostgreSQL（`pg0`）数据 | `C:\ProgramData\ShiyuanPG\data`（或 `SHIYUAN_PG0_HOME`） | 否（完全独立于程序安装目录） |
| 升级前自动备份 | `<app_home>/backups/pre-update-v<ver>-<ts>.(dump|json)`（滚动保留最近 3 份） | 否 |

### 13.2 四步安全更新流（设置页一键完成）
1. **按需检查（遵守默认不联网）**：仅在用户点击「检查更新」时请求 GitHub Releases（或用户配置的国内镜像 Manifest JSON），按 SemVer 比较版本并提取 `SourceLoom_<ver>_x64-setup.exe` 与 SHA256。
2. **下载与完整性校验**：流式下载到 `<app_home>/updates/*.part`，计算 SHA256 与发布清单比对，**校验不通过立即删除并拒绝安装**；通过后原子重命名为正式 `.exe`。
3. **升级前备份与优雅停机**：点击「备份并安装」后，前端依次调用 `POST /api/system/prepare-update`（停后台监听 → 锁定 `data-location.txt` → PG `CHECKPOINT` → `pg_dump` 压缩备份）→ Tauri 命令 `install_downloaded_update`（发送 `POST /api/system/shutdown` 等待 `shiyuan-core.exe` 与 `pg0` 干净退出，避免文件锁或脏 WAL）→ 通过 `ShellExecuteW` 提权启动 NSIS 覆盖安装并退出旧版主进程。
4. **新版自动增量迁移**：新版首次启动时自动读回原有数据目录与 `pg0` 库，`db.init_db()` 按 `schema_migrations` 顺序执行只增不删的增量迁移（`core/shiyuan/migrations/`），`upgrade.pending()` 补齐新增派生索引，并写入 `app_upgraded` 维护事件。

### 13.3 后续发版规范（每次迭代必须遵守）
1. **发版产物**：GitHub Release（或镜像 Manifest）同时上传 `SourceLoom_<ver>_x64-setup.exe` 与 `SHA256SUMS.txt`（或在 Release 正文写 `sha256: <64位哈希> SourceLoom_<ver>_x64-setup.exe`）。
2. **Schema 演进纪律**：所有后续数据库变更只能通过 `core/shiyuan/migrations/` 新增递增版本号的幂等 SQL（`ADD TABLE / ADD COLUMN IF NOT EXISTS`），严禁在未提供迁移转换逻辑的情况下直接 `DROP` 或改名现有列。
3. **自定义镜像 Manifest JSON 格式**（供国内用户加速）：
   ```json
   {
     "version": "0.8.2",
     "notes": "本次更新说明...",
     "published_at": "2026-12-20T10:00:00Z",
     "download_url": "https://mirror.example.com/SourceLoom_0.8.2_x64-setup.exe",
     "sha256": "<64-hex-sha256>",
     "size_bytes": 150000000,
     "release_url": "https://github.com/JunyangLian/SourceLoom/releases/tag/v0.8.2"
   }
   ```

