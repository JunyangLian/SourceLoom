# v0.6 Phase 4 开源研究（Octop Memory / Graphiti / GraphRAG / LazyGraphRAG）

> 日期：2026-11-30  
> 方法：浅克隆源码逐文件核对，不根据 README 生成结论；所有路径为本机克隆路径。  
> 对应 Task 26；QMD / MiniRAG 已在 v0.5 报告中完成，本轮不重复。

## 一、Octop Memory

- 仓库：`TencentCloud/octop-memory`，commit `8366513`，MIT（`LICENSE`，Copyright 2026 orcakit）。
  实现为 Python src 布局，SQLite/PostgreSQL 双后端，依赖为空（`pyproject.toml:24`）。
- 四层数据：L0 `RawEvent`（`src/octop_memory/types.py:57`）→ L1 `Candidate`（`:151`）
  → L2 `AtomCard`（`:199`）→ L3 Entity/Page，另有 L4 Journal。
  表：`{ns}_raw_events`（`storage/backends/sqlite.py:218`）、`{ns}_candidates`（`:241`）、
  `{ns}_atoms`（`:274`）、`{ns}_journal`（`:406`），FTS5 独立虚表（`:446-470`）。
- 候选字段：`raw_event_ids`、`verbatim_quote`、`quote_event_id`、`confidence`、
  `importance`、`recommended_action`、`extractor_version`；状态机
  `CandidateStatus`（`types.py:107`）：pending→promoted/rejected/needs_review/conflict/extractor_failed。
- 晋升（`pipeline/promotion/__init__.py:194`）依次：值检查（`checks.py:182`）→
  证据（`:209`，引用事件缺失转 needs_review）→实体消歧（`:272`）→去重（`:410`）
  →冲突（`:492`）→写 atom/树/页面脏标记/Journal（`:455`）。人工 `approve` 可跳过检查并
  以 `supersede_atom_id` 覆盖旧值。
- 去重键：`_assertion_signature = normalize_alias`（NFKC + casefold + 空白折叠，
  `checks.py:399`）；冲突条件为同实体 + token 重叠 ≥3 + 否定极性相反（`:39, :629`）。
  冲突时双方都保留，只有人工采纳才 supersede（旧 atom 标 `deprecated_at`/`superseded_by`，不删行）。
- 证据：atom 保存 `raw_event_ids`、`verbatim_quote`（≤200 字原文）、`quote_event_id`；
  `memory_get` 解析 `raw/<date>/<id>.md`、`atom/<id>.md`（`application/runtime.py:371,1205`）。
- Agent 接口：`MemoryService`（`service.py:90`）、stdio bridge、HTTP MCP（`server/mcp.py`）、
  host 插件；写入需 token/space 授权，`memory_propose` 校验引句确属该用户捕获事件
  （`core.py:446-457`），UUID5 幂等槽位。
- 借鉴：不可变原始事件 + 可变候选双表；五检查降级制；引文三字段；
  冲突双方保留 + supersede 链；幂等候选 ID；Journal 审计。
- 不引入：space/token 多租户、HTTP MCP/admin API、PostgreSQL；SourceLoom 保持单用户 SQLite。

## 二、Graphiti

- 仓库：`getzep/graphiti`，commit `343a7bb`，Apache-2.0（`pyproject.toml:11-23`）。
  默认依赖 Neo4j/FalkorDB 等图库，强制 LLM + embedding。
- `EntityEdge`（`graphiti_core/edges.py:228`）：`created_at`（记录时间，`:53`）、
  `valid_at`（事实开始为真，`:243`）、`invalid_at`（事实不再为真，`:250`）、
  `expired_at`（系统判定失效的事务时间，`:236`）、`reference_time`（`:254`）。
- 失效：`utils/maintenance/edge_operations.py`
  `_apply_temporal_invalidation`（`:762`）按 `valid_at` 排序，让新边结束于下一条更晚
  事实的开始；`resolve_edge_contradictions`（`:795`）仅在区间重叠且旧边更早时设置
  `invalid_at`。触发点是 LLM 判重后的 `contradicted_facts`（`:640-652`），**不是纯规则**。
- 增量：episode 按 uuid MERGE，无内容级去重（`models/nodes/node_db_queries.py:48`）；
  边先走规范化 fact 精确查重（`edge_operations.py:666`），未命中才 LLM 判重（`:928`）；
  重复边复用 uuid 并追加 episode 溯源。旧事实作为旧边保留，但单边属性整体覆盖
  （`models/edges/edge_db_queries.py:59`），没有逐边版本表。
- 检索：`search/search_filters.py:55-73` 支持 `valid_at/invalid_at/created_at/expired_at`
  过滤，但默认 `SearchFilters()` 为空（`graphiti.py:2358-2372`），不会自动排除失效边；
  社区检索可选，默认为 None。
- 借鉴：双时间五列；“更晚 valid_at 终止更早”且区间不重叠不终止；软期限不失效
  （`utils/maintenance/temporal_edge_utils.py:63-69`）；重复事实复用主键并追加来源；
  查询默认过滤当前有效。
- 不引入：Cypher/多图后端、图遍历与社区检测、Saga 链、强制 LLM 判重。

## 三、Microsoft GraphRAG

- 仓库：`microsoft/graphrag`，commit `bc7c828`，包版本 3.3.0，MIT。
  默认文件表（parquet）+ LanceDB 向量；标准索引必须 LLM（completion + embedding），
  Fast 模式抽取用 NLP，但社区报告仍需 LLM（`docs/index/methods.md:20-27`）。
- 数据模型：`Entity`/`Relationship`/`TextUnit`/`Community`/`CommunityReport`
  （`packages/graphrag/graphrag/data_model/*.py:12-44`），均带 `text_unit_ids` 引用链。
- 构建：`PipelineFactory`（`index/workflows/factory.py:52-62`）；
  分块 `create_base_text_units.py:56-124`（SHA512(text) 作 chunk id，1200/100）；
  社区 `create_communities.py:55-192` + `stable_lcc` + `hierarchical_leiden`
  （`graphs/hierarchical_leiden.py:11-26`，固定种子 0xDEADBEEF）；
  报告 `create_community_reports.py:92-140`，标准运行**全量重算**，仅响应级缓存。
- 增量：update 管线对 delta 文档重跑标准链后与旧表拼接
  （`workflows/factory.py:74-96`、`index/update/communities.py:14-149`），
  不重聚类旧图、不刷新受影响的旧社区报告——是“增量拼接”，不是语义增量维护。
- 查询：local（实体向量 + 四段预算，`local_search/mixed_context.py:131-222`）、
  global（社区报告分批 + map-reduce，`global_search/search.py:142-198`）、
  DRIFT（`drift_search/drift_context.py:168-229`）。
- LazyGraphRAG 在代码中**没有实现**：仅 `docs/blog_posts.md:41` 有博客链接；
  `build_noun_graph/p_extractors/regex_extractor.py:32` 注释提到其用于首次基准。
  动态社区筛选仍基于预生成报告，不是“查询时延迟编译”。
- 借鉴：内容哈希 chunk id；`stable_lcc` + 固定种子 Leiden 的社区树；
  `short_id`/`text_unit_ids` 引用链；Fast 模式名词短语共现图。
- 不引入：LLM 全量实体/关系抽取与描述、全社区报告、全局 map-reduce、
  parquet/LanceDB/Azure/Cosmos 依赖；复用社区代码时需把 `uuid4` 改成稳定 ID
  （`create_communities.py:159`、`finalize_entities.py:49`）。

## 四、LazyGraphRAG（公开博客，无公开实现）

- 来源：Microsoft Research Blog，2024-11-25，作者 Darren Edge 等；
  2025-06 编辑注说明已并入 Microsoft Discovery / Azure Local，非开源仓库。
- 关键主张（博客数据，未独立复现）：索引成本与向量 RAG 相同、约为完整 GraphRAG 的 0.1%；
  相同查询成本下优于向量 RAG 与 GraphRAG local/DRIFT；全局查询质量接近 GraphRAG
  global，但查询成本低 700 倍以上。
- 方法要点：建索引只做 NLP 名词短语与共现图 + 图统计社区划分，不做 LLM 摘要；
  查询时先用 chunk embedding 与 community 关系做 best-first 排序，再用 LLM
  句子级相关性判断（relevance test budget 控制成本），按需递归子社区，最后抽取 claims
  再 reduce；成本由单一 `relevance test budget` 参数控制。
- 对 SourceLoom 的启示：知识编译可以推迟到查询时；先做确定性概念图/社区，
  再用可选模型做句子级相关性判断与 claims 抽取；预算必须显式。
- 限制：无公开实现，不声称复现；博客指标不可直接作为 SourceLoom 的预期收益。

## 五、落地决定（供 Phase 4B/4C 使用）

| 方向 | 决定 | 理由 |
| --- | --- | --- |
| 候选/晋升/审计 | ADOPT（已部分实现） | Octop 的双层模型与五检查适合本地 SQLite；SourceLoom 已实现候选池、引文校验、Hash 去重与来源分级 |
| 双时间字段 | ADOPT（字段已建） | 采用 `valid_from/valid_to/recorded_at/supersedes/superseded_by`；Phase 4B 再接失效规则 |
| 冲突双方保留 | ADOPT（后续） | 需要冲突检测器与 UI；当前 `conflicts` 为空数组，不伪造 |
| 社区/主题编译 | OPTIONAL | 复用现有 topics + 社区划分，不引入 LLM 全量报告 |
| 查询时延迟编译 | EXPERIMENT | 先做确定性候选召回 + 可选模型相关性判断，独立评测后再决定默认 |
| 图数据库 / 多租户 / HTTP MCP | REJECT | 违背本地优先与 SQLite 单机约束 |
| 强制 LLM 抽取/判重 | REJECT | 违反 Standalone 验收 |
