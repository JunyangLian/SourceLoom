# v0.5 开源源码研究（Task 15）

> 日期：2026-11-29  
> 方法：浅克隆到本地后直接阅读源码，不以 README 作为报告依据。  
> 用途：为 Task 16–19（文档层级、主题、实体关系、结构化查询）提供设计参考。

## 一、PageIndex

- 仓库：`VectifyAI/PageIndex`
- Commit：`0f0d5f77932e01f3704e696225ac6dbe5c338ac0`
- 许可证：MIT
- 依赖：LiteLLM（任意模型）、PyPDF2/pypdfium2；本地存储为 JSON
  （`pageindex/local_store.py: DocStore`，`manifest.json` + 每文档
  `tree.json` / `pages.json` / `doc.json`）。

### 数据结构

节点字段：`title`、`node_id`、`start_index` / `end_index`（1-based 物理页）、
`nodes`，可选 `summary` / `prefix_summary` / `key_items` / `text`；
Markdown 版用 `line_num` 代替页码。父节点区间覆盖整棵子树。

### 构建与算法

| 模式 | 核心路径 | 是否依赖 LLM |
| --- | --- | --- |
| Standard | `page_index_classic.tree_parser` → `meta_processor` → `utils.post_processing`（`end_index`、`utils.list_to_tree`、`utils.cover_subtree_ranges`） | 是（TOC 检测、页码回填、校验修复） |
| Flash | `flash/main.extract_toc` → `heading_detection` → `outline_assembly.assemble_outline` → `flash/outline/tree.build_tree`（层级栈 + `_promote` 拉长父节点 end） | **否** |
| 书签 | `flash/embedded_toc.bookmarks_to_structure` | 否 |
| Markdown | `page_index_md.md_to_tree`（`extract_nodes_from_markdown`、`build_tree_from_nodes`） | 否 |

摘要由 `utils.SummaryScheduler.summarize_tree` 自底向上生成：叶子用原文，
父节点用“子标题 + 子摘要 + 开头文本”再调 LLM；`utils.fallback_summary`
只用子标题拼接，属于纯结构兜底。

查询期没有独立算法：`agent_tools._get_document_structure` 把去掉正文的树
（带摘要、按字符预算分页）交给 LLM，`_get_page_content` 按页码区间取原文，
由模型自己完成树搜索、多章节证据组合与引用。

### 可复用 / 不适用

- **可复用**：Flash 全链路（字号/字重/编号/对齐→标题候选→层级→页边界）、
  PDF 书签、Markdown 标题树、`node_id`、父节点区间覆盖、纯结构摘要兜底。
  这些正好对应 Task 16 的 Document–Section–Chunk 层级，不需要新模型。
- **不适用**：Standard 模式的 LLM TOC 识别与修复、节点摘要、文档描述；
  我们本轮不引入生成式索引。
- **待验证假设**：中文 PDF 的字号/编号启发式是否足够稳定；标题树对扫描版
  PDF 无效，需要 OCR 页与页码对齐。

## 二、QMD

- 仓库：`tobi/qmd`
- Commit：`8be0c42395c02ff73bce6d6c2e67d7905b0a771c`
- 许可证：MIT
- 依赖：SQLite（better-sqlite3 / bun:sqlite）、FTS5、sqlite-vec；
  查询扩展（1.7B）与重排（Qwen3-Reranker-0.6B）为可选本地模型。

### 召回与融合

- `src/store.ts: searchFTS`：FTS5 `bm25(documents_fts, 1.5, 4.0, 1.0)`
  （filepath / title / body），每路 20 条，分数归一化为 `|s|/(1+|s|)`。
- `src/store.ts: searchVec`：sqlite-vec `vec0`，cosine，按 collection 分区，
  一个文档取最近 chunk。
- `reciprocalRankFusion`：k=60，`Σ weight/(k+rank+1)`；任一列表第 1 名 +0.05、
  第 2–3 名 +0.02；原始查询权重 2、扩展查询 1。
- 与重排结果再按 RRF 名次混合：≤3 / ≤10 / 其余分别乘 0.75 / 0.60 / 0.40；
  `candidateLimit = 40`。

### 查询期能力

- 查询扩展：`hybridQuery` → `store.expandQuery` → `LlamaCpp.expandQuery`
  （lex/vec/hyde；BM25≥0.85 且 gap≥0.15 时跳过）——**依赖 LLM，我们不采用**。
- 重排：`store.rerank`（Qwen3-Reranker-0.6B，intent 作前缀）——依赖模型。
- 文档上下文描述：`qmd context add` 人工维护，`getContextForFile` 附加到结果，
  不入索引、不参与排序。
- 缓存：仅 `llm_cache`（扩展与重排分数），没有检索结果缓存。
- MCP：`src/mcp/server.ts` 提供 query / get / multi_get / status / metadata；
  get 支持 docid（hash 前 6 位）、`:line`、`:from:count`
  （`findDocument`、`findDocumentByDocid`、`getDocumentBody`）。

### 对当前失败的启示

我们的 F06（正确证据排序过低）主要来自“每路候选太少 + 单 chunk 代表整篇”。
QMD 可借鉴：每路召回加深、候选 40、原始查询权重 2×、R 前列额外加成、
标题/路径 BM25 权重更高。**不照搬**生成式扩展与 hyde；人工上下文描述可先作为
项目元数据，不进入排序。其 top3 的 0.75 保护过强，不适合有强重排时照抄。

## 三、MiniRAG

- 仓库：`HKUDS/MiniRAG`
- Commit：`e204d239421f45004852953679927fdf6733f236`
- 许可证：MIT
- 依赖：NetworkX、NanoVectorDB（JSON）、tiktoken、transformers；
  模型 Phi-3.5-mini / GLM-Edge-1.5B / Qwen2.5-3B 等，embedding all-MiniLM-L6-v2。

### 数据结构

- 图里只有实体节点，没有 chunk 节点；节点 id 为 `clean_str` 后的大写实体名，
  属性 `entity_type / description / source_id`；边无类型（`kg/networkx_impl.py`
  用无向图），属性 `weight / description / keywords / source_id`。
- `source_id` 是 chunk id（`compute_mdhash_id`，md5），多个 chunk 用 `<SEP>` 拼接；
  Chunk 结构见 `TextChunkSchema`（content / full_doc_id / chunk_order_index）。
- 存储：`graph_chunk_entity_relation.graphml`、KV JSON、向量 JSON
  （`minirag.py:__post_init__`、`json_kv_impl.py`、`nano_vector_db_impl.py`）。

### 算法流程

1. `operate.extract_entities` + `_handle_single_*` + `_merge_*_then_upsert`
   用 LLM 抽取实体、关系、类型、描述、关键词（`prompt.py: entity_extraction`）。
2. `minirag_query._build_mini_query_context`：LLM 生成 answer_type_keywords + entities
   → `entity_name_vdb` top_k → `get_neighbors_within_k_hops(k=2)`。
3. 路径打分：短路径保留 20%，`cal_path_score_list` 按路径命中数；关系向量
   `edge_vote_path` 投票；`path2chunk` / `kwd2chunk` 对 chunk 计票。
4. local/global/hybrid 再用实体/关系向量与度排序。

### 可复用 / 不适用

- **可确定性实现**：分块与 chunk id、`source_id` 关联、同名合并、权重累加、
  2-hop 路径枚举与 chunk 计票；标题/编号/文件结构源码完全未用，我们可补。
- **必须模型**：实体/关系/描述/关键词抽取、别名归并、查询关键词生成。
- **不适用**：LLM 抽取全库实体。Task 18 应先做确定性实体（编号、版本号、
  文件名、机构/物种等）与共现边，模型抽取只作为可选的离线增强。
- **待验证假设**：2-hop 计票在 70 万 chunk 上是否会引入高成本；需要上界。

## 四、Foundry IQ（ignite26-LAB673）

- 仓库：`microsoft/ignite26-LAB673`
- Commit：`7c5b48f53c5a653a17655c9ad148086f4386eb73`
- 许可证：代码 MIT；文档 CC BY-SA 4.0。
- 依赖：Azure AI Search（GQL / 知识源）、Foundry 模型、Content Understanding、
  Blob Storage；无独立数据库。

### 数据结构

- 实体图：`infra/create-index-snapshots.py: build_pipeline` 生成边表
  （`cocoarynth-graph-index.json` 的 `graphProfile`）。每行一个断言：
  subject/object 的类型与 ID、`fact_id`、`chunk_id`、`parent_id`、
  `evidence_quotes`。`infra/restore-graph-indexes.py: load_bundle` 校验
  domain/range 与逐字证据。
- 主题图：没有构图代码，由 Foundry IQ 对 chunk 向量做层次聚类生成；
  `validate_topics` 固定 `topicgraph-release-v2`：`HasRootTopic`、`HasSubTopic`、
  `HasCentroidVector` 加 `prop:*`，叶子存 3072 维质心。主题图有层级和质心，
  但没有 chunk 成员边，成员用质心 kNN 近似。
- 本体：`data/graph-data/cocoarynth.owl`（13 类 19 属性）与 sitemap OWL，
  读取为 JSON-LD 后内联到知识源。

### 查询

`src/explorer/app.py`：

- `get_topic_hierarchy` / `get_topics`：按 manifest 计算成员比例；
- `get_topic_members`：质心 kNN 近似成员；
- `get_neighbors` / `get_evidence` / `get_catalog`：OData filter + GQL；
- `get_document_count`、`search.in` 批量属性、GQL `DISTINCT` / join
  用于计数与集合查询；`validate_topics` 校验比例求和与层级计数。

### 可复用 / 不适用

- **可复用**：扁平 OWL + JSON-LD、domain/range 校验、边表字段约定
  （`fact_id`、类型化 subject/object、`chunk_id`、`parent_id`、`evidence_quotes`）、
  主题覆盖比例统计、计数/集合查询语义、离线快照测试（`tests/test_topics.py`）。
- **不适用**：托管 GQL/知识库/agentic 检索/模型答案合成、Content Understanding、
  企业索引器与 diversified search。
- **待验证假设**：本地 SQLite 能否承载边表 + 质心 kNN；主题层次聚类是否需要
  固定簇数，以及如何保证主题 ID 稳定（Task 17）。

## 五、LazyGraphRAG

- 依据：微软研究院公开博客（2024-11-25），
  `https://www.microsoft.com/en-us/research/blog/lazygraphrag-setting-a-new-standard-for-quality-and-cost/`。
  **没有公开实现代码**，以下只记录可核实的公开描述，不声称复现。
- 索引：用 NLP 名词短语抽取概念及共现，靠图统计优化概念图并提取层次社区；
  不做 LLM 实体描述、社区摘要，索引成本与向量 RAG 相同（约为 GraphRAG 的 0.1%）。
- 查询：先用 LLM 把问题拆成 3–5 个子查询；对每个子查询用 chunk 向量与
  chunk–社区关系做“最佳优先”，再按社区顺序用 LLM 逐句判相关（“广度优先”），
  连续 z 个社区无相关块才递归子社区（迭代加深）；总预算由
  **relevance test budget** 控制。
- 成本：全局查询成本比 GraphRAG Global 低 700 倍以上；以 4% 查询成本
  同时覆盖 local/global。

### 对 SourceLoom 的启示

- 我们不做 LLM 概念抽取，但可以借鉴“从主题/章节到 chunk 的迭代加深 +
  固定证据预算”：先用确定性的主题/章节节点排序，再按预算逐层下钻，
  避免一次性扫描全部 chunk。
- “相关性判断”可以替换为词面覆盖 + 向量相似度的确定性打分；
  预算参数要可配置，并在评测中报告覆盖范围。
- 不引入其 LLM 子查询扩展与句子级 LLM 判定。

## 六、结论与对后续任务的输入

| 任务 | 直接输入 |
| --- | --- |
| Task 16 文档层级 | 采用 PageIndex Flash/Markdown 的无 LLM 建树；Section 节点带页/行/字符区间与父节点覆盖；摘要用结构兜底 |
| Task 17 主题索引 | 借鉴 Foundry 主题图的“质心 + 层次 + 覆盖比例”，但成员关系要显式存储；主题 ID 需稳定 |
| Task 18 实体关系 | 采用 Foundry 的边表字段与 domain/range 校验；实体先确定性抽取；MiniRAG 的 2-hop 计票需设上界 |
| Task 19 结构化查询 | 采用 Foundry 的计数/集合查询语义；不引入托管 GQL，用 SQLite 实现 |
| 检索增强 | 借鉴 QMD：加深每路召回、候选 40、原始查询权重与 R 前列加成；不引入 LLM 扩展/重排 |

所有对外部项目的引用仅限上述 Commit 与公开博客；后续若升级版本，需要重新记录
Commit 与差异。
