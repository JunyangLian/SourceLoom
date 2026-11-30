# Phase 4 审计（v0.5.5 → v0.6）

> 日期：2026-11-30  
> 基线：v0.5.5（commit `5103081`）  
> 方法：只读核对当前代码、数据库结构与测试；不把历史文档数字当作当前实现状态。  
> 对应任务：Task 25（审计与基线冻结）

## 一、基线冻结

| 项目 | v0.5.5 实测 |
| --- | ---: |
| 真实集 hit@1 / hit@10 | 0.4500 / 0.7400 |
| 真实集 MRR / Fact Coverage | 0.5518 / 0.3650 |
| 无答案准确率 | 1.0000 |
| 真实集 P50 / P95 | 711.0 / 1,493.8 ms |
| 126 题回归 hit@1 / hit@10 | 0.5738 / 0.8770 |
| 126 题回归 MRR / P95 | 0.6753 / 1,229.9 ms |
| 后端 / 前端测试 | 372 / 22 passed |
| 安装包 | `SourceLoom_0.5.5_x64-setup.exe`（138.62 MiB） |
| MCP | `serverInfo.version=0.5.5`，22 个只读工具 |

数据库：SQLite，`SCHEMA_VERSION = 3`（`core/shiyuan/db.py:15`），迁移只增不删
（`init_db` 先备份、再建表/补列，`db.py:683-698`）。真实库约 697k chunk；
本审计不重新跑全量基准，冻结上述数字作为 v0.6 对照的 K0。

## 二、现有知识结构

| 对象 | 实现位置 | 说明 |
| --- | --- | --- |
| 资产/版本/位置/证据 | `db.py:34-59`、`chunks` `db.py:162-174` | chunk 带 page/sheet/bbox/char_start/char_end/version_id，可回溯原文 |
| 章节 | `document_sections` `db.py:205`、`chunk_sections` `db.py:225` | 从 chunk 恢复，解析后同步重建 |
| 主题 | `document_topics` `db.py:247`、`topic_documents` `db.py:258` | 无模型规则/文件夹/词频 |
| 实体/提及/关系 | `doc_entities` `db.py:270`、`doc_entity_mentions` `db.py:294`、`doc_entity_relations` `db.py:310` | 规则抽取，共现关系未验证 |
| 家族 | `document_families` `db.py:388`、`family_content_sources` `db.py:424` | 只聚合，不判断最佳版本 |
| 模型衍生知识 | `knowledge_summaries/entities/relations/questions` `db.py:456-544` | 生成模型的摘要/实体/关系/FAQ；`knowledge_relations.evidence` 是自由文本，未关联 chunk |
| 生命周期/验证 | `assets.lifecycle`、`asset_locations.availability`、`content_versions.is_current` | 只有资产级状态，**没有知识对象级的生命周期/验证等级** |

结论：已有“证据定位”基础，但缺少统一的 KnowledgeAtom、候选池、验证等级、
知识级证据关联与时序字段。

## 三、关键审计结论

### 3.1 organize 不是细粒度增量（必须修）

`maintenance._run` 的 organize 分支（`core/shiyuan/maintenance.py:61-93`）：

1. `source_id` 只用于选择要加锁的数据源（`maintenance.py:50-52, 65-71`），
   `upgrade.run(conn)` 不接收 `source_id`；
2. `upgrade.run` 内 `entities.rebuild` 与 `topics.rebuild` 都是**全删全建**
   （`entities.py:176`、`topics.py:93`）；
3. `derived.clear_entities/clear_topics` 在 `maintenance.py:83-84` **无条件清除**，
   即使本轮没有重建也会把状态置为“已构建”（`derived.py:36-43`）；
4. `cleanup` 的全表 DELETE 也忽略 `source_id`（`maintenance.py:214-225`）。

因此文档里的“约 31 秒完成 organize”只是小库/增量后的表现，不代表数据库已具备
按资产局部更新能力。Phase 4A 需要：按资产记录知识抽取状态、只更新受影响
资产的知识、并且只在真正重建后清脏标记。

### 3.2 模型与 Chat 耦合面

- 生成式模型调用集中在 4 个模块：`answer.py`（openai/ollama/extractive）、
  `knowledge.py`（摘要/实体/FAQ）、`embeddings.py`（向量）、`rerank.py`（重排）。
- Chat 入口：后端 `/api/ask`、`/api/ask/stream`、`/api/chat/sessions`
  （`api.py:746, 806, 843`）；前端 `App.tsx:19` 与 `ChatView.tsx`。
- 公共模型接口被非 Chat 复用：`knowledge` 复用 `answer` 的配置与请求函数
  （`knowledge.py:496`），检索重排复用 `rerank`。
- MCP 全链路不导入 `answer`，22 个工具全部只读（`mcp_server.py:273-758`），
  没有 essential/advanced 分组，也没有候选知识提交入口。

隐私缺口：`answer.ask` 只校验全局 `allow_cloud`（`answer.py:813`），
不校验项目 `privacy_policy=local_only`；而 MCP 的 HTTP/stdio 入口已有项目
隐私复核（`api.py:110-148`、`mcp_server.py:155-174`）。退出 Chat 前必须先修
这一处，否则本机问答仍可把 local_only 项目内容发往云端。

### 3.3 检索与证据接口

- `search.search` 返回 `items/strong/...`（`search.py:288-850`），最终打分不读
  `retrieval.find_chunks` 的排序，只取其候选特征（v0.5 已确认）。
- `evidence.collect`（`evidence.py:71-268`）已有 `scope/primary_evidence/
  alternatives/related_resources/budget/coverage`，是 Knowledge Pack 的现成底座；
  REST 没有 `/api/evidence`，证据聚合只在 MCP。
- 项目范围过滤已下推到 SQL/内存/向量三层（`projects.py:505-555`、
  `retrieval.py:204-231`、`search.py:424-435`、`embeddings.py:801-820`）。
- 没有 `/api/knowledge/pack` 类统一结构化输出。

### 3.4 未发现的问题（避免重复实现）

- OCR 为 Windows 本机引擎（`ocr.py`），实体为确定性规则（`entities.py`），
  都不依赖生成式模型。
- 语义检索关闭时 `semantic_chunks` 返回空列表（`embeddings.py:837`），
  检索降级为 FTS/词面，不会硬失败；MCP 全部工具在无模型下可用。

## 四、Phase 4A 实施顺序与取舍

| 任务 | 本轮动作 |
| --- | --- |
| Task 26 | 先读 Octop Memory / Graphiti / LazyGraphRAG 源码，输出 Commit 级报告；未公开实现不声称复现 |
| Task 27 | schema v4：`knowledge_atoms`、`knowledge_atom_evidence`、`knowledge_candidates`；知识类型、限定条件、来源、生命周期、验证等级、时序字段 |
| Task 28 | 确定性引擎：文档元数据、表格字段结构、明确数值陈述、DOI/登录号显式关系；**不做逐单元格物化** |
| Task 29 | 候选池统一入口：schema/证据/引文/数值校验、内容 Hash 去重、多证据合并、确定性自动晋升 |
| Task 30 | `knowledge_pack` 构建器 + REST 接口；复用 `evidence.collect`，事实/原文/证据分层返回 |
| Task 31 | 修掉 organize 无条件清脏标记；按资产增量抽取知识；版本变化时失效并重建该资产知识 |
| Task 32 | Standalone 验收：无模型/无网络下跑通抽取、治理、Pack、MCP、文件变化 |

明确不做（本轮）：逐单元格 KnowledgeAtom、模型直接写正式知识、全库知识图谱、
自动删除历史版本、为评测题加专属规则。

## 五、风险与负结果预留

- 原子知识准确率未测：先以“引文逐字存在 + 数值/单位一致”为晋升门槛，
  宁可少抽，不生成无法核验的知识。
- 表格事实容易脱离表头：第一版只物化表头/字段与显式数值陈述，
  单元格级查询继续走 `structured.query_table` 按需读取。
- 增量维护需要逐资产记录版本：若实现后发现全表扫描仍占主导，
  记录负结果并保留 organize 兜底。
- 模型增强不得成为 Standalone 的前置条件；本轮不接入任何生成式模型。

## 六、Phase 4A 实施结果（本轮）

- `SCHEMA_VERSION=4`：新增 `knowledge_atoms`、`knowledge_atom_evidence`、
  `knowledge_candidates`、`knowledge_atom_assets`（`db.py`）。
- 新增 `knowledge_atoms.py`：确定性抽取（元数据/数值陈述/定义/DOI/表头字段）、
  候选治理（证据引文校验、数值单位校验、Hash 去重、多来源合并、来源分级晋升）。
- 新增 `knowledge_pack.py` 与 `GET /api/knowledge/pack`：事实、原文陈述、证据、
  关联对象、覆盖与预算统一输出；空查询与缺失内容不编造。
- 增量：解析后按资产抽取；文件变化撤回该资产证据后重抽；
  `upgrade.pending` 把脏标记视为待处理；organize 不再无条件清脏标记；
  organize 每轮按资产补齐知识（上限 500）。
- 验证：新增 16 项测试（知识引擎 12 + Standalone 4），全量 388 项中 385 passed、
  3 项 LibreOffice 转换受本机环境阻塞（与改动无关）。Task 26 源码研究见
  [`docs/research/open_source_phase4_v0_6.md`](../research/open_source_phase4_v0_6.md)，
  Task 32 验收见 [`docs/research/knowledge_engine_v0_6.md`](../research/knowledge_engine_v0_6.md)。

当时尚未完成、后续已补齐：MCP Knowledge Pack 工具、三模式/飞轮/Agent Benchmark、
Chat 退出、安装包与最终报告（见下文各节）。真实库全量抽取与知识质量评测仍未完成，
已在 v0.6 总结中标记为限制。

## 七、Phase 4B 进展（本轮）

- 新增 `intelligence.py`：None/Local/External 三模式、任务能力矩阵、
  项目策略降级与配置层健康检查；`GET /api/intelligence`。
- 修复隐私缺口：`/api/ask` 与模型增强在 `local_only` 项目下拒绝云端调用；
  全局查询若证据涉及 local_only 资产同样拒绝；Ollama 本地模型放行。
- 模型增强最小闭环：`extract_candidates` 复用统一请求层，模型输出只进候选池，
  不自动晋升；非法 JSON/超时/未知 chunk 均降级，不影响 Core Engine。
- 模板知识页：`GET /api/knowledge/page`，章节条目带 atom_id 与证据资产，
  不写独立事实表、不调用模型。
- 验证：`test_intelligence.py` 8 项、`test_answer_privacy.py` 3 项、
  知识页 1 项；全量 400 项中 397 passed（3 项 LibreOffice 环境问题）。
- 真实模型收益未测（无可用凭据），Task 35 标记 untested。报告：
  [`docs/research/intelligence_provider_v0_6.md`](../research/intelligence_provider_v0_6.md)。

## 八、Phase 4C 进展（第一步）

- MCP 新增只读工具 `get_knowledge_pack`，复用统一知识包；
- 新增 `SHIYUAN_MCP_TOOLSET=essential|advanced|all` 档位，越档调用直接拒绝；
- 新增 `submit_knowledge_candidate`，默认关闭；开启后仍只进候选池、
  不自动晋升，支持 `request_id` 幂等与可见资产校验；
- 报告：[`docs/research/mcp_knowledge_v0_6.md`](../research/mcp_knowledge_v0_6.md)。
- 以上为 Phase 4C 第一步状态；后续 K0/K1、F0–F2、A4–A7、三模式界面、
  Chat 退出与发布验证见下文。

## 九、Task 38 三模式 Benchmark（K0/K1 已跑）

- 新增可复现脚本 `core/benchmarks/knowledge_mode_eval.py`：一致性快照、
  按 gold 资产抽取知识、同题跑检索与 Knowledge Pack、输出 JSON 与 Markdown。
- 120 题真实集结果：K1 Pack Fact Coverage **0.4333**，高于检索片段 **0.365**
  （+6.8pp）；Pack Gold Asset Coverage 0.48；无答案 1.0；hit@1/hit@10 与 K0 相同。
- 负结果：最终复跑 K1 P95 4.609 s（K0 1.844 s），同机有用户模型训练/评测占用 CPU/GPU，
  绝对延迟不能与空闲基线比较；K1 的 1.5 s P95 目标仍未证明达成。
  Knowledge Pack 已复用同一次检索，仍需优化慢查询候选窗口并在空闲环境复测。
- hit@1 本次快照为 0.43（v0.5.5 记录 0.45），检索代码未改，差异来自活库变化；
  不据此判断回退。
- 报告：[`docs/benchmarks/three_modes_v0_6.md`](../benchmarks/three_modes_v0_6.md)。

## 十、Task 39 知识飞轮机制实验

- 新增 `core/benchmarks/knowledge_flywheel_eval.py`：F0 不沉淀 / F1 查询缓存 /
  F2 确定性知识沉淀，6 个连续任务 + 文件变化实验。
- 机制验证通过：文件修改后旧值失效、新值可见；删除来源后证据清理为 0。
- 负结果：受控小语料上 F0/F1/F2 成功率与事实覆盖均为 1.0，未观察到飞轮收益；
  任务集过于简单，不能外推真实项目。
- F3–F5、真实项目连续任务与 Token/成本指标标记 untested。
- 报告：[`docs/benchmarks/knowledge_flywheel_v0_6.md`](../benchmarks/knowledge_flywheel_v0_6.md)。

## 十一、Task 41 前端部分：知识库与 Chat 退出

- 主导航改为 `检索 / 知识库 / 数据 / 项目 / 更新`，删除 `ChatView.tsx`。
- 新增知识库页：知识包查询（事实/原文陈述/证据）、知识页章节、智能增强设置
  （三模式、模型/地址/Key/外部传输授权）。
- 前端 API 删除 ask/askStream/chat sessions 调用；主 bundle 413.5→226.1 kB。
- 后端 Chat 正式退出：删除 `answer.py`/`planner.py`/`rerank.py`/`chat.py` 与
  `/api/ask`、`/api/ask/stream`、`/api/chat/sessions*` 路由；设置迁移到
  `model_settings.py`，外部令牌白名单同步收缩。
- 删除 Chat 相关测试 4 个文件；后端 **333 passed / 3 deselected**（共 336），
  前端 **17 passed**，`tsc` 与生产构建通过。
- 历史会话表与数据保留，只移除读写入口。报告：
  [`docs/research/ui_chat_exit_v0_6.md`](../research/ui_chat_exit_v0_6.md)。

## 十二、Task 40 Agent 对照（A4–A7 确定性部分）

- `core/benchmarks/agent_eval.py` 新增 A6（Knowledge Pack）与 A7（Knowledge Pack +
  `get_evidence` 读原文），与 A4/A5 在同一 v4 快照、同一 24 题分层子集上对照。
- 结果：A5 任务成功 0.8333 最高；A6/A7 均为 0.5000，低于 A4 的 0.5833；
  A6/A7 无答案准确率仅 0.25。知识包的事实覆盖提升没有转化为 Agent 任务成功，
  属于负结果，已记录，不据此调整指标。
- A0/A1 原生文件搜索与 A4/A5 的 v0.5 结果继续保留；A6/A7 的真实 Agent 最终答案与
  Token 未配置模型，标记 untested。
- 该评测只新增 benchmark 代码，不进入产品运行路径；删除即可回滚。
- 结果：[`docs/research/agent_benchmark_v0_6.md`](../research/agent_benchmark_v0_6.md)。

## 十三、Task 42 安装、迁移与最终验证

- 版本统一为 `0.6.0`；Sidecar 与 NSIS 安装包重新构建。
- 安装包：`SourceLoom_0.6.0_x64-setup.exe`，145,280,605 字节（138.55 MiB），
  SHA256 `E2125F1542A240D7DA4DBC638330431AD25AE63867D7836BEDBEB2DD38724EEA`。
- 静默安装到临时目录后：`/api/health=0.6.0`、MCP `serverInfo.version=0.6.0`、
  默认 23 工具、开启写权限 24、essential 5；静默卸载退出码 0。
- v3→v4 迁移：自动备份 + 新增知识表 + 原数据保留；新增自动化测试
  `test_v3_to_v4_migration_keeps_data_and_adds_knowledge_tables`。
- 最终测试：后端 **333 passed / 3 deselected**（共 336），前端 **17 passed**，
  `tsc` 与生产构建通过。
- 最终 K0/K1 与升级/回滚说明：
  [`docs/research/release_v0_6.md`](../research/release_v0_6.md)、
  [`docs/V0_6_SUMMARY.md`](../V0_6_SUMMARY.md)。

