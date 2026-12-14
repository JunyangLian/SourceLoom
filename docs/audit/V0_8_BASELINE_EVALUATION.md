# SourceLoom v0.8.0 基座能力审计与优缺点评测报告

> **审计基准**：仓库当前 `HEAD`（`core/pyproject.toml`、`desktop/package.json`、`desktop/src-tauri/tauri.conf.json` 均已标为 `0.8.0`；最新 Git Tag 为 `v0.7.0`，其后提交覆盖 PostgreSQL 迁移、脱敏、本地翻译、智能回答、版式译文与 Pa'lais/Visitors 桌面端重构）  
> **审计日期**：2026-12-13  
> **审计目的**：在向 Personal Context Engine / Personal Cognitive Engine 演进前，对 v0.8.0 现有代码底座、评测基线、产品边界与技术债做客观摸底，明确哪些资产可直接复用、哪些短板必须在推进认知层前优先补齐。  
> **证据口径**：所有结论均基于仓库源码、数据库 Schema 与已有基准报告核验；未在当前环境复跑全量基准的指标，明确标注其来源基线（v0.7 冻结集）。

---

## 1. 总体评价

SourceLoom v0.8.0 是一个**工程纪律极强、产品边界清醒、底层数据可信度高**的本地优先个人知识工作台。它在“原件不动、分层解析、原文可追溯、拒绝把模型自信当事实、离线可用”这五条主线上已经做到了同类个人知识库中极高的水准。

但从**“向个人认知基础设施演进的基座”**视角审视，v0.8.0 呈现出显著的**“内核强、外显弱；确定性极强、语义/任务/时序层尚浅；安全组件齐全、但局部链路未打通”**的特征：

| 维度 | 成熟度评级 | 一句话现状 |
| --- | :---: | --- |
| 原件保护 / 解析 / OCR / 副本管理 | ★★★★★ | 显式格式清单、分层 L0/L1/L2、双 OCR、来源更新追踪，底座扎实 |
| 混合检索与证据选择（A5 链路） | ★★★★☆ | PG FTS + jieba + 路径 + 可选向量 + 家族去重，24 题集 A5 成功率 0.8333 |
| 确定性知识原子与治理机制 | ★★★★☆ | A/B/C/D 四级晋升治理与逐字核验极其严谨，但覆盖率仅能覆盖 5% 可答题 |
| 存储与持久化（内嵌 PG0） | ★★★☆☆ | 已迁至 PostgreSQL + GIN 索引，但缺版本化增量迁移、仍残留 SQLite 兼容包装 |
| 隐私控制与脱敏 | ★★★☆☆ | `local_only` 与 `redaction.py` 设计优秀，但脱敏未自动接入模型/外搜链路，智能回答未接 `project_id` |
| 后台调度与任务可靠性 | ★★☆☆☆ | 散落十余处 `threading.Thread(daemon=True)`，缺少统一持久化任务队列、取消与预算审计 |
| 桌面端 UI 与后端能力对齐 | ★★☆☆☆ | 后端 121 个 HTTP 路由 + 24 个 MCP 工具，但主导航仅暴露 5 个入口，项目/知识治理等视图已脱钩 |
| 评测体系与工程测试 | ★★★★☆ | 77 个后端测试文件 + 严谨冻结集 + 拒绝虚高指标的文化，但 PG 迁后缺新全量基线、人工 Gold 仍为 0 |

---

## 2. 分层现状核验

### 2.1 存储层与数据模型（`db.py` / `pg0_runtime.py` / `upgrade.py`）
- **现状**：底层已从 SQLite 切换为内嵌 PostgreSQL（`pg0`，默认端口 `55432`，`C:/ProgramData/ShiyuanPG` 规避 Windows 中文路径 `initdb` 限制，含非正常退出后的 `pg_ctl` 自动 WAL 恢复）。
- **表结构**：[db.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/db.py) 定义了 47 张核心表，涵盖数据源/资产/版本（`sources`, `assets`, `asset_locations`, `content_versions`, `source_origins`）、项目空间（`projects`, `project_sources`, `project_assets`）、分块与全文索引（`chunks` 含生成列 `tsv` + GIN 索引）、章节/主题/实体（`document_sections`, `document_topics`, `doc_entities`, `doc_entity_relations`）、文档家族（`document_families`, `family_content_groups`）、衍生知识与原子治理（`knowledge_atoms`, `knowledge_atom_evidence`, `knowledge_candidates`, `knowledge_candidate_events`）、脱敏（`redaction_terms`, `redaction_sessions`）以及外部客户端（`external_clients`）。
- **关键特征**：
  - 通过 `Connection` / `Row` 包装层兼容历史 `?` 占位符与 `sqlite3.Row` 访问方式，降低迁移改造成本。
  - `chunks_cleanup` 触发器在重解析删除旧 chunk 时自动级联清理 `chunk_sections`、`doc_entity_mentions`、`chunk_embeddings`，避免孤儿索引。

### 2.2 检索、证据选择与 Knowledge Pack（`search.py` / `evidence.py` / `knowledge_pack.py` / `query_constraints.py`）
- **三路召回与混合排序**：[search.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/search.py) 支持路径/文件名/正文（PG `tsvector` + jieba + 短词回退）及可选语义向量（z-score 归一化或 RRF），并带成稿加权、版本查询识别与二轮桥接词扩展。
- **证据选择（A5）**：[evidence.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/evidence.py) 按字数与条数预算选取多文档/多版本覆盖的原文片段，将同家族旧版单独放入 `alternatives`，并附带 `section_title` 与 `stale` / `weak` 标记。
- **Knowledge Pack**：[knowledge_pack.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/knowledge_pack.py) 输出统一结构，包含 `direct_facts`、`partial_facts`、`related_context`、`evidence`、`conflicts`、`unresolved_constraints`、`coverage`、`budget`、`timings`。
- **关键实测事实（v0.7 冻结基线）**：
  - 在 24 题对照集上（[agent_e2e_v0_7.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/agent_e2e_v0_7.md)）：**A5（检索 + 读证据）任务成功率 0.8333、hit@10 0.80**，仍是当前最强默认链路；A6/A7（Knowledge Pack）任务成功率 0.6250、hit@10 0.55。
  - 在 120 题真实集上（[three_modes_v0_7.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/three_modes_v0_7.md)）：K0 hit@1 0.43 / hit@10 0.74 / MRR 0.5421；K1 无答案准确率 0.90（False Support Rate 0.10），但 **100 道可答题中仅 5% 返回 `direct_facts`**。
  - 性能分阶段画像（[knowledge_pack_perf_v0_7.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/benchmarks/knowledge_pack_perf_v0_7.md)）：预热后 `knowledge_pack.build` P50 1,087 ms / P95 2,020 ms，其中 `atom_search_ms` 仅 1.5 ms，主要耗时在 `base_search_ms`（P50 999 ms，含向量检索 390 ms + 查询向量化 205 ms + 路径检索 190 ms）。

### 2.3 知识原子引擎与治理（`knowledge_atoms.py` / `knowledge_governance.py` / `embedded.py`）
- **抽取范围**：[knowledge_atoms.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/knowledge_atoms.py) 虽在 `KNOWLEDGE_TYPES` 预留了 12 类（含 `conclusion`、`decision`、`constraint`、`task`），但实际启用的 5 个确定性抽取器仅覆盖 `document_metadata`、`measurement`（数值+单位）、`definition`、`mentions_doi`、`table_field`（仅表头）。
- **治理机制**：[knowledge_governance.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/knowledge_governance.py) 实现 A/B/C/D 四级分级：A 级确定性来源自动晋升，B 级逐字命中且排除否定/推测/引述他人研究可批量审核，C 级语义判断必须逐条人工审核，D 级无据直接拒绝；所有治理动作写入不可删的 `knowledge_candidate_events`。
- **内嵌模型门禁**：[embedded.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/embedded.py) 已把质量门禁写死在代码中（`quality_status=production` + Precision ≥ 0.95 + `human_gold=true` + LICENSE + SHA256），未达标一律回退确定性引擎。

### 2.4 智能回答与模型路由（`agent.py` / `intelligence.py` / `budget.py`）
- **固定状态机 RAG**：[agent.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/agent.py) 采用「追问改写 → 拆解（1–4 子问题）→ 分路检索 → 选读（≤8 窗、≤30,000 字）→ 综合生成 → 编号校验与重排」固定流程，带 `_Budget`（最多 6 次模型调用、120s 超时）与三级清晰降级（无模型 / 模型失败 / 无证据）。
- **Provider 抽象**：[intelligence.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/intelligence.py) 已实现 `none / local / external` 三模式及任务级能力矩阵，并支持 `project_local_only` 自动降级。
- **每日预算**：[budget.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/budget.py) 使用行锁（`FOR UPDATE`）统计每日 L1 解析 / L2 OCR / 衍生知识生成次数。

### 2.5 MCP 服务、HTTP API 与桌面端 UI（`mcp_server.py` / `api.py` / `desktop/src/`）
- **MCP 服务**：[mcp_server.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/mcp_server.py) 基于 stdio JSON-RPC 2.0 暴露 24 个工具（含 `essential` 5 工具精简档位），每次调用均通过 `_ensure_session()` 实时复核令牌有效性、`project_id` 强绑定与 `local_only` 隐私策略；默认只读，仅在显式开启 `SHIYUAN_MCP_ALLOW_WRITE=1` 时开放 `submit_knowledge_candidate` 且仅落待审池。
- **HTTP API**：[api.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/api.py) 共暴露 121 个路由，覆盖完整后端能力。
- **桌面端 UI**：[App.tsx](file:///d:/1_yanjiusheng/实习项目/拾源/desktop/src/App.tsx) 采用页面保活设计（隐藏不卸载、记忆滚动位置），小精灵收集/剪贴板/贴屏预览体验完整，但主导航仅挂载 5 个页面（检索 / 知识库 / 收件箱 / 小精灵 / 设置）+ 隐藏入口（翻译）。

---

## 3. 核心优点清单（可直接继承的基座资产）

| # | 优点 | 事实依据 | 对后续认知层演进的价值 |
| :-: | --- | --- | --- |
| **S1** | **原件不动与严格证据溯源贯穿全链路** | `asset_locations` + `content_versions` + `chunks`（页码/sheet/bbox/char_start/char_end）+ `source_origins` 变更监测 | 认知层的 `Evidence` 与 `Claim` 可直接锚定到 `(asset_id, version_id, chunk_id, locator)`，天然支持来源失效检测 |
| **S2** | **数据库已升级至 PostgreSQL，无需推倒重来** | [db.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/db.py) 内嵌 PG0 + `tsvector` GIN + 事务/行锁 (`FOR UPDATE`) + 触发器 | 后续构建逻辑图谱表（Claim/Relation/Decision/Outcome）、JSONB/复杂联查与持久化任务队列（`SKIP LOCKED`）都有了工业级关系库底座 |
| **S3** | **确定性治理与防污染机制极其成熟** | [knowledge_governance.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/knowledge_governance.py) 四级分级、否定/推测/二手引用拦截、`knowledge_candidate_events` 审计日志 | 直接作为认知层“候选区 vs 已验证区”的治理骨架，天然防御 AI 幻觉沉淀与回音室效应 |
| **S4** | **项目逻辑隔离 + 隐私策略架构干净** | [projects.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/projects.py) 三档成员关系（`primary / linked / excluded`）、`local_only` 策略、一份内容只索引一次 | 认知层 `Project / Task` 范围界定与“绝不向外部泄露私有项目资料”已有现成模型 |
| **S5** | **MCP 协议层安全边界严谨且已可用** | [mcp_server.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/mcp_server.py) 24 工具、单项目令牌硬绑定、每次调用实时鉴权、默认只读 | SourceLoom 作为外部 Agent 的“认知外脑”已有现成接入通道，无需另起炉灶 |
| **S6** | **高水准的本地脱敏引擎** | [redaction.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/redaction.py) 含身份证/信用代码校验位、Luhn 算法、姓名误报抑制、自定义词库与会话级占位符还原 | 未来向云模型发请求、向外部搜索发脱敏查询时，可直接复用此脱敏/还原基础设施 |
| **S7** | **反“虚高指标”的硬核评测与门禁文化** | 77 个 `pytest` 测试文件、预注册 SHA256 冻结集、[V0_7_DECISION_RECORD.md](file:///d:/1_yanjiusheng/实习项目/拾源/docs/audit/V0_7_DECISION_RECORD.md) 明确拒绝未达标模型进入生产 | 为认知层高不确定性任务（冲突识别、原创保护、防过度干预）提供了可复制的科学验收方法论 |
| **S8** | **优雅降级与固定预算意识** | [agent.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/agent.py) 固定流程 + 步数/字数/超时上限 + 三级明确降级提示 | 避免认知工作流失控消耗 Token 或在离线环境下完全瘫痪 |

---

## 4. 核心缺点与技术债清单（按严重程度分级）

### P0 级：进入认知层前必须优先修复或决策的阻断性短板

| # | 短板 / 技术债 | 代码与实测依据 | 对后续演进的影响 |
| :-: | --- | --- | --- |
| **W1** | **智能回答（`agent.py`）未接入 `project_id` 与项目 `local_only` 隐私拦截** | [agent.py:472](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/agent.py#L472) 与 [api.py:584-597](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/api.py#L584-L597) 仅接受 `source_id/ext/mtime_days`，调用 `intelligence.resolve(conn, "agentic_rag")` 时未传 `project_id` | 当某个项目设为 `local_only` 但用户配置了云端模型时，通过全局/库级检索触发智能回答存在**隐私越界风险**；且无法按项目范围构建任务上下文 |
| **W2** | **缺乏真正的版本化数据库增量迁移机制** | [db.py:26](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/db.py#L26) 注明迁 PG 后为全新建表；`init_db()` 仅执行 `CREATE TABLE IF NOT EXISTS` 并覆盖写 `schema_version=8`，无 `ALTER TABLE` 迁移流水线 | 认知层需要持续新增表与字段（Claim、Assessment、Decision、Watch 等），若无版本号驱动的幂等迁移脚本（`migrations/`），用户升级必然损坏或缺失列 |
| **W3** | **无统一持久化任务队列，后台任务以裸守护线程散落运行** | 全仓 10+ 处直接起 `threading.Thread(..., daemon=True)`（`api.py`, `scanner.py`, `embeddings.py`, `families.py`, `knowledge.py`, `origins.py`, `watcher.py` 等）；无统一取消、重试退避、并发上限与重启续跑 | 认知层引入异步主张核查、定向外搜、定时 Watch、决策重审后，裸线程会导致**重复扣费、进程退出丢任务、无法审计与取消、数据库连接争抢** |
| **W4** | **脱敏引擎（`redaction.py`）尚未接入云模型/外部请求主链路** | 全仓搜索显示 `redaction` 仅在 `/api/redaction/*` 手动工具路由被调用，未与 `agent.py`、`knowledge.py` 或 MCP 输出联动 | 认知层若执行云端推理或外部联网核查，私有研究数据/个人敏感信息缺乏自动脱敏护栏 |
| **W5** | **文档/外部内容注入（Prompt Injection）缺少系统级隔离** | [agent.py:61-73](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/agent.py#L61-L73) 仅在 `ANSWER_SYSTEM` 提示词中要求“只依据给定证据回答”，未对读取的原文窗口做结构化数据边界隔离、指令过滤或工具调用权限物理隔离 | 一旦认知层接入联网搜索或读写类工具，恶意网页/PDF 中的隐藏提示词可能诱导系统伪造证据评估或越权调用 |

### P1 级：直接限制认知能力上限的核心架构瓶颈

| # | 短板 / 技术债 | 代码与实测依据 | 对后续演进的影响 |
| :-: | --- | --- | --- |
| **W6** | **原子知识与冲突检测粒度过窄，无法承载“观点/技术判断/条件性主张”** | 120 题真实集 `direct_facts` 覆盖率仅 **5%**；[knowledge_pack.py:86-111](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/knowledge_pack.py#L86-L111) 的冲突检测仅支持“同 `(subject, predicate, unit)` 出现不同 `value`”，且 `missing_evidence`、`structured_results` 字段仍硬编码为空数组 `[]` | 认知层关注的核心对象是“判断、结论、假设、适用边界”（非单一数值），现有 `knowledge_atoms` 无法表达适用条件、反例、竞争性假设与多维评价 |
| **W7** | **缺乏“时间与上下文维度”与“派生谱系”一等建模** | `knowledge_atoms` 虽预留 `valid_from/valid_to/supersedes`，但抽取与检索链路几乎未利用；全库无 `derived_from` 溯源链，无法识别“同一原始来源的 3 篇摘要/转载” | 无法支持时效性调度、决策重审触发，也无法从结构上防止同一原始来源经 AI 摘要/二次引用后被重复计为独立证据 |
| **W8** | **检索存在生信/特定语料硬编码规则，跨领域泛化不足** | [search.py:34-60](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/search.py#L34-L60) 硬编码 `PRJ/SAM/SRR/GCA/Chr/GO:/KEGG` 桥接与加权规则；[query_constraints.py:25-35](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/query_constraints.py#L25-L35) 硬编码 `sex/group/stage` 限定词 | 面向软件工程、硬件/PCB、金融、综合科研等通用个人认知任务时，领域规则无法复用且难以维护，需要下沉为可插拔领域词典/配置 |
| **W9** | **桌面端 UI 与后端能力严重割裂（大量后端能力无界面入口）** | 统计显示 `ProjectsView`、`KnowledgeView`、`FamilyDetailView`、`UpdatesView`、`ParseResultsView`、`SourcesView`、`IngestedFilesPanel` 的引用次数均为 **0**；主导航 [App.tsx](file:///d:/1_yanjiusheng/实习项目/拾源/desktop/src/App.tsx) 仅暴露 5 个入口 | 项目知识空间、候选知识审核队列、冲突对比、MCP 连接管理等“人类掌控台”核心交互目前在桌面端缺失或隐藏，用户无法审核认知层产出 |
| **W10** | **预算管理割裂，缺少 Token/费用/联网调用级治理** | [budget.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/budget.py) 仅计 L1/L2/knowledge 次数；[agent.py](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/agent.py) 仅做单次请求内存计数；全库无 Token 消耗、API 费用、外部搜索次数的持久化账本 | 认知层引入多步推理与按需外搜后，缺乏全局成本上限与可视化账单，容易失控 |

### P2 级：长期可维护性与工程卫生债

| # | 短板 / 技术债 | 代码与实测依据 | 建议处理时机 |
| :-: | --- | --- | --- |
| **W11** | **SQLite 遗留痕与类型标注漂移** | 全仓大量函数仍标注 `conn: sqlite3.Connection`、返回 `sqlite3.Row`；[db.py:781](file:///d:/1_yanjiusheng/实习项目/拾源/core/shiyuan/db.py#L781) 靠字符串替换把 `?` 转 `%s`（遇到含 `?` 的 JSONB 操作符如 `?` / `?|` / `?&` 会直接破坏 SQL） | **在引入 PostgreSQL JSONB 查询前必须修复**（改用显式原生参数化接口或修复 SQL 词法转换） |
| **W12** | **超大单文件模块耦合度偏高** | `api.py`（1,846 行、121 路由单文件）、`mcp_server.py`（2,076 行）、`search.py`（1,081 行）、`projects.py`（864 行）、`redaction.py`（847 行） | 认知层新能力严格独立到 `core/shiyuan/cognitive/` 子包与独立路由/MCP 命名空间，不再往大文件里堆砌 |
| **W13** | **评测基线滞后于 PG 迁移，且端到端真实模型评测与人工 Gold 空白** | 现有基准报告均为 v0.7 SQLite 快照；K2–K5（真实模型/Agent）标记为 `untested`；人工 Gold 复核数仍为 `0` | 应在 Stage 0 补跑 PG 基线，并在 P0/P1 建立小规模但含人工 Gold 的认知评测集 |
| **W14** | **代码与文档存在少量历史残留** | `db.py` 仍有旧版 `chat_sessions / chat_messages / knowledge_summaries / knowledge_questions` 等未完全退场的历史表；`mcp_server.py` 头部注释仍写“SQLite 数据库”且重复 import `datetime` | Stage 0 做轻量清理与注释同步，避免误导后续贡献者 |

---

## 5. 基座加固结论：进入 P0 之前必须先做的 5 件事（Stage 0）

在写第一行认知层业务代码之前，建议先完成一轮短小精悍的 **Stage 0（基座加固）**，把上述 P0/关键 P2 隐患彻底封口：

1. **建立版本化 PostgreSQL 迁移机制**：在 `core/shiyuan/migrations/` 引入顺序迁移与 `schema_migrations` 记录表，停止仅靠 `CREATE TABLE IF NOT EXISTS` 演化；同时修复 `db.py` 的 `?` 占位符替换，为原生 PG `JSONB` 与参数化查询留出通道。
2. **补齐全链路 `project_id` + `local_only` 隐私强校验**：把 `project_id` 接入 `agent.py` 与 `/api/agent/query`，任何外发模型请求（LLM / Embedding / 未来外搜）必须经过统一的 `PrivacyGate` 校验。
3. **落地轻量持久化任务队列（基于 PG 表）**：新增通用 `cognitive_jobs`（支持 `FOR UPDATE SKIP LOCKED`、幂等键、状态机、取消、重试上限、预算扣减与审计日志），彻底告别认知层裸线程。
4. **把 `redaction.py` 封装为可复用的外发前脱敏中间件**：明确“纯本地模型免脱敏 / 云端推理与外部搜索按项目策略强制或建议脱敏”的统一入口。
5. **冻结 v0.8.0 PostgreSQL 基线指标**：在 PG0 上复跑 K0/K1/A5 核心回归集并归档为 `v0.8.0` 基线报告，作为后续 P0–P5 所有收益与退化的唯一基准线。
