# SourceLoom Phase 3 审计：v0.5 起点与基线冻结

> 日期：2026-11-29  
> 基线版本：v0.4.1（commit `1bc2255`）  
> 数据库：`data/shiyuan.db`（3.2 GB，602,209 chunks，13,069 可用文件）  
> 方法：核对最新代码、测试、历史评测报告与当前工作区；不把历史文档数字直接当作当前实现状态。

## 一、Task 11 核对结果

| 项目 | 结果 |
| --- | --- |
| 最新 Commit | `1c87611 feat: 证据选择与 MCP 渐进式上下文（Task 20-21）` |
| 历史测试 | 后端 322 passed / 前端 21 passed（v0.4.1 交付时） |
| 当前测试 | 后端 **372 passed**（bigram、stale、越权、分页、指标、层级、主题、实体、结构化、证据选择、增量维护、升级补齐、短词整词匹配） |
| 历史评测报告 | `data/evals/reports/` 共 67 个 JSON（本地，不入库） |
| 未提交改动 | 本轮 Phase 2.1 工作，见第三节；不是用户遗留改动 |
| 外部占用 | 用户本地模型评测任务 `training\evaluate_adapter.py` 正在运行，影响大索引构建 |

历史基线（v0.4.1 文档）与当前实测的差异：

| 指标 | 历史记录 | 当前实测 |
| --- | ---: | ---: |
| 126 题 P50 | 501 ms | **729.8 ms** |
| 126 题 P95 | 2,961 ms | **4,464.0 ms** |
| 关闭向量 P50 | — | 223.9 ms |
| 关闭向量 P95 | — | 3,927.9 ms |

结论：以当前实测为准；历史 501/2961 只作为对照。P95 的 84% 来自两字词 `instr` 兜底。

## 二、阶段 1 已有进展

### 2.1 分阶段延迟追踪

- 新增 `core/shiyuan/profiling.py`，在 `search.search`、`retrieval.find_chunks`、
  `embeddings.semantic_chunks` 中加入可选 `profile` 字典；默认 None 零开销。
- 新增 `core/benchmarks/latency_profile.py`，输出 17 个阶段的 P50/P95/P99、
  查询形态分组与最慢 5%。
- 报告：[`docs/research/v0_5_baseline.md`](../research/v0_5_baseline.md)。

### 2.2 两字词索引

- 新增 `chunk_bigram` FTS5 表（rowid 与 `chunks` 对齐）、删除触发器。
- `indexer._write_artifact` 同步写入 bigram；旧库由
  `core/benchmarks/build_bigram.py` 分批回填。
- `retrieval.find_chunks` 的短词兜底优先 bigram；ASCII 2–3 字符也走 bigram
  （与建库同一套切分，正文后处理仍按词边界过滤），索引缺失或无命中时回退 `instr`。
- 实验报告：[`docs/research/shortword_index.md`](../research/shortword_index.md)。

20k / 100k / 600k 结果（候选阶段）：

| 规模 | 方法 | recall | P50 | P95 | 索引 |
| --- | --- | ---: | ---: | ---: | ---: |
| 100k | instr | 0.750 | 450.9 ms | 550.5 ms | 101 MB |
| 100k | bigram | 0.750 | **3.1 ms** | **20.5 ms** | 75 MB |
| 100k | bigram + trigram | 0.980 | 17.1 ms | 169.4 ms | 330 MB |
| 600k | instr | 0.750 | 2,655.6 ms | 3,221.6 ms | 607 MB |
| 600k | bigram | **0.792** | **24.4 ms** | **92.7 ms** | 442 MB |

真实库（697,140 chunks）已回填 bigram：113.9 s，磁盘 +437.9 MB（+11.9%）。
集成后 126 题复测：关闭向量 P95 从 3,927.9 ms 降到 **686.1 ms**，
短词兜底 P95 从 3,730.7 ms 降到 21.0 ms，`instr` 触发 0/126。
向量开时 P95 仍为 4.6 s，主因是与用户 Ollama 评测任务争用导致 `query_embedding`
P95 达 3,879 ms；待用户任务结束后补跑确认。

### 2.3 可靠性与权限（Task 13 进行中）

- MCP `search_knowledge` 默认排除 `stale` 证据，并返回 `stale_filtered` 计数；
  桌面端仍展示过期结果并标记。
- 修复 `get_evidence(chunk_id=...)` 的已知 ID 越权：绑定项目之外的行直接拒绝。
- 新增分页一致性测试：两页合并与一次取满的顺序一致，无重复/跳过；
  家族聚合后再分页也不重复代表项。
- 派生缓存核对：家族关系每次检索按当前库重算（`family_map`），不存在跨请求的
  stale 缓存；向量缓存按 rowid 水位增量、删除后回表过滤，不会把已删片段当证据。
  主题/实体/关系索引尚未实现（Task 17+），实现时必须按 `artifact_id` 版本失效。
- 相关测试：`test_mcp_search_excludes_stale_evidence`、
  `test_external_token_is_bound_to_one_project`（含 chunk_id 越权）、
  `test_search_offset_pages_are_consistent`、
  `test_family_pagination_has_no_duplicates_or_gaps`。

### 2.4 真实评测集（Task 14 进行中）

- 新增 `benchmarks/eval_metrics.py`：区分 Hit@K、Recall@K、Evidence Recall@K、
  All Evidence Recall@K、MRR、Fact Coverage；旧 `recall@K` 更名
  `recall@K_legacy_hit`，不再和真实召回混用。
- `benchmarks/retrieval_eval.py` 支持任务书 7.3 的真实评测格式
  （gold_assets / gold_evidence / required_facts / annotation_status），
  并新增 `--diagnose`：F01–F15 启发式失败归因 + 深召回复核。
- 新增 `benchmarks/annotation_queue.py`：从真实库抽取 100 份不同文档，
  预填文件、页码/工作表、字符区间与原文引文，另加 20 条无答案占位，
  共 120 条；队列保存在 `D:/ShiyuanData/evals/real_world_queue.jsonl`。
- 按用户要求，新增 `benchmarks/generate_real_eval.py`，用火山方舟
  `deepseek-v4-1-flash-261017` 根据预填引文生成 100 可答 + 20 无答案，
  自动校验 `required_facts` 与无答案独特词，标记 `llm_verified`（非人工核验）。
- 真实集初版基线：hit@1 0.3700、hit@10 0.6600、Recall@10 0.6600、
  Evidence Recall@10 0.2100、MRR 0.4722、无答案 0.8000、Fact Coverage 0.3383；
  失败归因 F06 19 / F04 9 / F08 9 / F05 6 / F12 1，F06 仍是最大失败类型。
- v0.5.1 排序修复后（同快照、同题集，`--diagnose`）：hit@1 0.4200、
  hit@10 0.7400、MRR 0.5313、无答案 0.9500、P50 745.9 ms、P95 1390.3 ms；
  失败归因 F06 12 / F04 8 / F05 6 / F08 5 / F12 1。hit@1 目标 0.45 仍未达成，
  剩余失败多为表格题标注歧义（无表头 TSV 列义、同名不同内容副本），
  如实记录，不通过删题或放宽 gold 凑指标。
- v0.5.3 用 `--snapshot` 一致性快照复跑：同口径基线 hit@1 0.4100 / hit@10 0.7300 /
  MRR 0.5238；加入「染色体→chr、基因→gene」映射与 GO/KEGG 登录号先验后为
  hit@1 **0.4400**、hit@10 0.7400、MRR **0.5467**、无答案 0.9500。
  `id/number/start/end` 等泛词实测 hit@10 −2，已回退。
- v0.5.4 增加冒号前缀锚点（`nai:` 在全库唯一）后：hit@1 **0.4500**、
  hit@10 0.7400、MRR **0.5517**、无答案 0.9500、P50/P95 568.9/1477.4 ms；
  **hit@1 0.45 目标达成**。
- v0.5.5 把 2–3 字母 ASCII 缩写的正文命中改为整词匹配（`lot` 不再命中
  `pilot_batches`）：无答案准确率 0.95→**1.00**，hit@1 0.4500、hit@10 0.7400、
  MRR **0.5518** 不变，P50/P95 711.0/1493.8 ms（与用户本地模型评测并行）；
  20 道无答案题全部正确拒答。
- 回归集 126 题（v0.5.5）：hit@1 **0.5738**、hit@10 0.8770、Recall@10 0.7285、
  MRR 0.6753、无答案 1.0、P50 637.9 ms、P95 1229.9 ms（与本地模型评测并行）；
  相对初版 0.5574 不降。
- 人工抽检：已从 120 条真实集中抽 30 条（20 无答案 + 10 可答）生成带疑点标注的
  清单 [`docs/research/real_eval_spotcheck_v0_5.md`](../research/real_eval_spotcheck_v0_5.md)，
  属 LLM 预检，**仍待人工确认**。
- 报告：[`docs/research/real_eval_v0_5.md`](../research/real_eval_v0_5.md)、
  [`docs/research/real_eval_deepseek_v0_5.md`](../research/real_eval_deepseek_v0_5.md)。

### 2.5 开源研究（Task 15 完成）

已完成 PageIndex、QMD、MiniRAG、Foundry IQ 的源码研究（记录 Commit、核心文件/函数、
数据结构、算法、模型与存储依赖、许可证、可复用与不适用部分），并单独记录
LazyGraphRAG 的公开博客内容（无公开实现，不声称复现）。
报告：[`docs/research/open_source_study_v0_5.md`](../research/open_source_study_v0_5.md)。

### 2.6 文档层级索引（Task 16 完成，检索排序为负结果）

- 新增 `shiyuan/sections.py`：从现有 chunk 恢复 Document–Section–Chunk，
  不重新解析原文；Markdown/PDF 按标题、Excel 按工作表、PPTX 按页。
- 新增 `benchmarks/build_sections.py`；真实库回填 4,661 个版本、
  16,560 个章节、697,140 个 chunk 映射，60 s，磁盘 +80.0 MiB（+2.0%）。
- MCP 新增只读工具 `list_sections` / `get_section`，支持章节级原文读取与定位。
- 126 题消融（关闭向量）：开启层级后 Hit@1 0.5000 → 0.4918、MRR 0.594 → 0.589、
  P50 234.8 → 433.9 ms。**收益为负，默认关闭 `use_sections`**，不接入默认排序；
  只保留章节读取能力，停止继续调标题权重。
- 报告：[`docs/research/document_hierarchy_v0_5.md`](../research/document_hierarchy_v0_5.md)。

### 2.7 文档主题索引（Task 17 完成，检索为辅助能力）

- 新增 `shiyuan/topics.py`：文件夹主题、文件名/章节主题词、版本家族主题；
  主题 ID 稳定，一份文档可关联多个主题；代表性资料按权重与正文完整度选取。
- 真实库：2,138 个主题、30,524 条关联，12,480 / 13,069 份文档有主题（95.49%），
  构建 1.7 s。
- 126 题主题覆盖评测：Topic Hit@1 0.1148、Hit@10 0.1803、MRR 0.1339，
  **不作为默认检索通道**；主题用于浏览、覆盖说明与后续证据选择。
- MCP 新增只读工具 `list_topics` / `get_topic`，绑定项目时按项目范围重算计数。
- 报告：[`docs/research/topic_index_v0_5.md`](../research/topic_index_v0_5.md)。

### 2.8 实体与共现关系（Task 18 完成，辅助能力）

- 新增 `shiyuan/entities.py`：确定性识别编号、版本、染色体、学名、文件代号与
  文件名主题词；保存别名、原文提及与同章节共现关系。
- 真实库：4,636 个实体、707,180 条提及、9,465 条共现关系；
  有正文文档覆盖 39.46%（1,839 / 4,661），构建 238.6 s，磁盘 +194.1 MiB。
- 126 题评测：仅 9 题含显式非主题词实体，Entity Hit@1 0.8889；含编号/版本题
  2/2 命中。**实体路径不作为默认检索通道**，用于编号查找、引用与关系证据。
- 本地 NER 对照（200 份文档）：确定性规则 431 个实体 / 0.17s；
  jieba 词性 627 个 / 5.37s；交集为 0，两者互补，不引入训练型 NER。
- MCP 新增 `search_entities` / `get_entity`，支持项目隔离与深度 ≤2 的有界遍历。
- 报告：[`docs/research/entity_index_v0_5.md`](../research/entity_index_v0_5.md)。

### 2.9 结构化查询（Task 19 完成）

- 新增 `shiyuan/structured.py`：Excel/CSV/TSV 字段定位、过滤、计数、去重计数、
  分组聚合、排名与两表集合交集；只读原始文件，单表上限 5,000 行 / 80 MB。
- 所有结果带覆盖说明（工作表、扫描行数、是否截断），不把局部结果说成全库总数。
- 真实库验证：`SSR_distribution_result.csv` 的 Count 合计 102,298；
  `SSR_summary_by_repeat_class.tsv` 按重复单元分组得到 5 组，2 碱基重复 61,665。
- MCP 新增 `query_table`、`intersect_tables`，绑定项目时先做可见性检查。
- 新增 `tests/test_structured.py`；后端 **355 passed**。
- 报告：[`docs/research/structured_query_v0_5.md`](../research/structured_query_v0_5.md)。

### 2.10 证据选择与 MCP 增强（Task 20–21 完成）

- 新增 `shiyuan/evidence.py`：检索 → 章节聚合 → 家族去重 → 动态预算 →
  主题覆盖；弱证据保留并标记，不直接丢弃。
- 输出 `primary_evidence` / `alternatives` / `related_resources` / `budget` /
  `coverage`；原文证据与主题、实体、版本替代明确分离。
- 122 题评测：2,000 / 4,000 / 6,000 字符预算下 hit@1 0.5328、hit@8 0.8689，
  与普通检索 top-1/top-8 完全一致；32.8% 的题依赖家族替代版本命中。
  初版丢弃弱证据时 hit@8 只有 0.7951，已作为负结果记录并修正。
- MCP 新增 `collect_evidence`，与 `get_section` / `get_evidence` /
  `get_document_text` 组成渐进式上下文链路；主题、实体、结构化查询工具齐备。
- 新增 `tests/test_evidence.py`；后端 **359 passed**。
- 报告：[`docs/research/evidence_selection_v0_5.md`](../research/evidence_selection_v0_5.md)。

### 2.11 Agent A0–A5 对照（Task 22 完成）

- 确定性工具策略 24 题复测：A5 任务成功 0.9167、hit@1 0.6957；
  A4 0.6667 / 0.3478；A0/A1 均为 0.1250 / 0.0870。A5 用 3 倍上下文换取
  +25 pt 任务成功；A4 用约 1/29 输出字符、约 1/10 延迟达到 A0 的 5.3 倍成功。
- 真实 Ollama 模型（`qwen2.5-coder:1.5b-local`）6 题：A4 成功 0.3333，
  A5 0.1667；A0/A1 均为 0。A5 证据命中 0.3333 高于 A4 0.1667，但最终答案
  没有更好，属于负结果。Token、工具调用、P50/P95 见报告。
- A2 QMD `2.9.0 (aa247d0)`、A3 zvec-grep `0.3.1`：v0.5.1 已补齐端到端验证。
  QMD 用 `init` / `collection add` / `search` 对 2 份文档建 BM25 索引并命中；
  zvec-grep 下载本地嵌入模型 `bekko-256-int8`（54 MiB），24 s 建 2 文件索引，
  `zg "N50"` 命中。两者均为本地单机可运行，未接入主检索链路。
- 报告：[`docs/research/agent_benchmark_v0_5.md`](../research/agent_benchmark_v0_5.md)。

### 2.12 增量维护与升级补齐（Task 23 完成）

- 新增 `shiyuan/derived.py`：正文变化写实体/主题脏标记，维护完成后清除；
  `search.stats()["derived"]` 可查询 `entities_stale` / `topics_stale` 与构建状态。
- `db.py` 新增 `chunks_entity_mentions_cleanup` 触发器：删除 chunk 立即清理实体提及。
- `maintenance` 新增 `organize`：补齐 bigram / 章节 / 实体 / 主题并清标记；
  API `POST /api/maintenance/organize` 可用。
- 新增 `shiyuan/upgrade.py`：旧库升级后检查缺失派生索引，核心启动时后台自动补齐，
  不阻塞启动；构建标记区分“从未构建”和“构建过但为空”。
- 新增 `tests/test_derived.py`（7 项）与维护 API `organize` 测试；后端 **372 passed**。
- 安装版首次启动自动 `organize`：约 6 分钟完成，`entities_built/topics_built=true`，
  未再出现 `database is locked`（维护期间占用所有活动数据源的同步权 + 锁冲突重试）。
- 报告：[`docs/research/incremental_maintenance_v0_5.md`](../research/incremental_maintenance_v0_5.md)。

### 2.13 数据迁移实测（Task 24 完成）

- 用 2026-11-26 的真实备份（schema v2，2.1 GB，382,678 chunk）复制后执行迁移：
  schema v2 → v3，chunks / FTS / 资产 / 版本计数完全不变，自动创建全局项目，
  `quick_check ok`、外键 0 违规，耗时 75.0 s。
- 升级后新表为空，由 `upgrade.pending` + 后台 `organize` 补齐。
- 报告：[`docs/research/migration_v0_5.md`](../research/migration_v0_5.md)。

## 三、当前工作区改动（未提交）

| 文件 | 内容 |
| --- | --- |
| `core/shiyuan/profiling.py` | 新增分阶段计时 |
| `core/shiyuan/shortwords.py` | 新增 bigram 分词 |
| `core/shiyuan/db.py` | `chunk_bigram` 表与删除触发器 |
| `core/shiyuan/indexer.py` | 写入 bigram |
| `core/shiyuan/retrieval.py` | 短词兜底走 bigram、回退 instr、profile 参数 |
| `core/shiyuan/search.py` | 分阶段 profile、数字锚点证据门槛、`identifier_matches`、GO/KEGG 登录号文件名先验 |
| `core/shiyuan/query.py` | 长数字/小数/千分位标识符抽取，排除 4 位年份；`染色体→chr`、`基因→gene` 中英列名映射；2–4 位冒号前缀锚点 |
| `core/tests/test_recall.py` | 长数字标识符与年份排除测试 |
| `desktop/src/api.ts` | `OverviewStats.derived` 与 `organize` 维护动作 |
| `desktop/src/views/HealthView.tsx` | 实体与主题索引状态面板、重建入口 |
| `core/shiyuan/embeddings.py` | 查询向量化计时 |
| `core/tests/test_core.py` | bigram 回退/清理/回填、ASCII 混合短词、分页测试 |
| `core/tests/test_families.py` | 家族聚合分页一致性测试 |
| `core/tests/test_eval_metrics.py` | 指标定义、真实评测格式、待标注队列测试 |
| `core/benchmarks/{latency_profile,shortword_bench,build_bigram}.py` | 新增实验与回填脚本 |
| `core/benchmarks/{eval_metrics,annotation_queue}.py` | 指标与待标注队列 |
| `core/shiyuan/sections.py`、`core/benchmarks/build_sections.py` | 文档层级与回填 |
| `core/tests/test_sections.py` | 层级、上下文、MCP 章节读取测试 |
| `core/shiyuan/topics.py`、`core/benchmarks/{build_topics,topic_eval}.py` | 主题索引与评测 |
| `core/tests/test_topics.py` | 主题构建、稳定 ID、项目范围、MCP 工具测试 |
| `core/shiyuan/entities.py`、`core/benchmarks/{build_entities,entity_eval,ner_compare}.py` | 实体与关系索引 |
| `core/tests/test_entities.py` | 实体模式、别名、关系、项目范围、MCP 测试 |
| `core/shiyuan/structured.py`、`core/tests/test_structured.py` | 结构化查询与测试 |
| `core/shiyuan/evidence.py`、`core/benchmarks/evidence_eval.py` | 证据选择与评测 |
| `core/tests/test_evidence.py` | 家族去重、预算、项目范围、MCP 证据测试 |
| `core/benchmarks/real_agent_eval.py` | 真实 Ollama Agent A0/A1/A4/A5 评测 |
| `core/benchmarks/generate_real_eval.py` | DeepSeek Flash 生成真实评测集 |
| `core/shiyuan/derived.py`、`core/shiyuan/upgrade.py` | 脏标记、升级补齐 |
| `core/tests/test_derived.py` | 增量维护、升级补齐测试 |
| `core/benchmarks/zvec_reliability.py` | Zvec 增量/并发/崩溃恢复测试 |
| `docs/research/{v0_5_baseline,shortword_index,real_eval_v0_5,open_source_study_v0_5,document_hierarchy_v0_5,topic_index_v0_5,entity_index_v0_5,structured_query_v0_5,evidence_selection_v0_5,agent_benchmark_v0_5,incremental_maintenance_v0_5,migration_v0_5,zvec_reliability}.md` | 新增报告 |
| `docs/V2_IMPROVEMENTS.md` | v2 总结（尚未提交） |

## 四、可复用模块

- **资产/版本/位置**：`asset_locations`、`content_versions`、`chunks` 三层模型直接复用。
- **FTS5**：`chunk_fts`（trigram）保留为长词通道；`chunk_bigram` 只补短词。
- **家族/项目**：`families`、`project_assets` 直接复用，不新建重复关系表。
- **证据接口**：`range`/`stale`/`freshness` 已有，Phase 3.1 只需补 `section_id`。
- **MCP**：现有 `search_knowledge`、`get_document_text`、`get_evidence` 可扩展，
  不需要为每个能力新建工具。
- **任务调度**：`index_jobs`、`maintenance` 可承载增量知识组织任务。

## 五、风险与待确认

- 向量开的 126 题 P95 受用户 Ollama 评测任务争用，需在任务结束后复跑确认。
- Bigram 表在真实库增加 437.9 MB（+11.9%）；若继续增长需评估裁剪方案。
- 任务书明确禁止把局部结果宣称为全库准确总数；后续统计必须带覆盖范围。
- 600k 实测与回填期间机器仍有用户任务，数字按同一口径对比，但不代表空闲机器最优值。

## 六、下一阶段顺序

1. Task 12：已完成（60 万实测、真实库回填、126 题集成回归）；待用户任务结束后复跑向量开一列。
2. Task 13：已完成（stale 过滤、派生缓存核对、项目权限、MCP 越权、分页/家族一致性）。
3. Task 14：已完成指标定义、真实评测格式、失败归因与 126 题基线；
   120 条真实文档评测集已用 DeepSeek Flash 生成并自动校验（`llm_verified`），
   v0.5.5 完成排序修复（hit@1 0.45、无答案 1.00），30 条人工抽检清单已生成待确认。
4. Task 15：已完成（PageIndex / QMD / MiniRAG / Foundry IQ / LazyGraphRAG 公开资料）。
5. Task 16：已完成层级构建与章节读取；检索排序消融为负，默认不启用。
6. Task 17：已完成主题索引与覆盖评测；主题不作为默认检索通道，只提供浏览/覆盖能力。
7. Task 18：已完成实体与共现关系；编号题精确但覆盖面小，作为引用/关系辅助。
8. Task 19：已完成结构化查询（字段、过滤、计数、分组、排名、交集）。
9. Task 20–21：已完成证据选择与 MCP 渐进式上下文；召回与普通检索一致。
10. Task 22：已完成确定性 24 题与真实模型 6 题复测；A2/A3 已补齐端到端验证。
11. Task 23：已完成增量维护、脏标记、升级补齐与测试。
12. Task 24：已完成。数据迁移已实测；消融与生产选型结论已写入 v2 总结；
    安装包 `SourceLoom_0.5.5_x64-setup.exe` 已构建并在清理旧 sidecar 残留后重装验证
    （`/api/health=0.5.5`、MCP `serverInfo.version=0.5.5` 共 22 工具、
    `POST /api/maintenance/organize` 返回 202；活库在 v0.5.4 后继续被扫描，
    派生索引脏标记为 true 属预期，后台 organize 约 31 s 完成后复查为 false）。
