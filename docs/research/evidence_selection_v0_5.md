# v0.5 证据选择与 MCP 增强（Task 20–21）

> 日期：2026-11-29  
> 代码：`core/shiyuan/evidence.py`、`core/benchmarks/evidence_eval.py`  
> 入口：MCP `collect_evidence`

## 一、证据选择流程

1. **检索**：`search.search` 取候选（最多 40 条），默认排除 stale 证据，
   保留 `weak` 标记。
2. **层级聚合**：同一 `section_id` 只保留一个证据单元；选中后再取章节上下文，
   避免为全部候选构造成本。
3. **家族去重**：同一 `family_id` 只进一个主证据；其它版本进入
   `alternatives`，标注 `reason=family_version`，不与原文证据混在一起。
4. **动态预算**：
   - 条数上限（默认 8，最大 20）；
   - 字符预算（默认 6,000，可调 200–40,000）；
   - 每份文档最多 2 条；
   - 片段先占预算，剩余额度才分配给邻近章节上下文，保证 `used_chars ≤ max_chars`。
5. **多主题覆盖**：用 `topics.search` 取前 5 个主题，第一轮优先让不同主题各有一个
   主证据；主题与实体只放在 `related_resources`，不算原文证据。
6. **弱证据**：不直接丢弃，按排名保留并标记 `weak=true`，同时统计
   `coverage.weak_leads`；调用方应把它当线索而不是答案。

输出结构：`primary_evidence` / `alternatives` / `related_resources` / `budget` /
`coverage`；所有数字都带“排名采样、非全库完整证据集”的说明。

## 二、评测（126 题，122 道可答）

同一真实库，`include_related=False`，对比普通检索 top-1/top-8：

| 预算 | hit@1 | hit@8 | 替代版本命中 | 平均条数 | 平均字符 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2,000 | 0.5328 | 0.8689 | 0.3279 | 7.98 | 1,998 |
| 4,000 | 0.5328 | 0.8689 | 0.3279 | 7.98 | 3,834 |
| 6,000 | 0.5328 | 0.8689 | 0.3279 | 7.98 | 5,397 |
| 普通 search | **0.5328** | **0.8689** | — | 8 | 片段约 960 |

结论：

1. 证据选择在 8 条预算内**没有损失召回**：hit@1 与 hit@8 和普通检索完全一致，
   同时多了家族替代、章节上下文与主题/实体导航。
2. 预算主要影响上下文量（2,000 → 6,000 字符），不影响文件级命中；
   查找型任务可用 2,000，解释型任务再用 `get_section` 或 `get_document_text` 展开。
3. 32.8% 的题依赖家族替代版本才算命中，说明“主证据 + 替代版本分离”是必要的。
4. 初版曾把弱证据直接丢弃，导致 hit@8 掉到 0.7951；改为保留并标记后恢复到 0.8689。
   该负结果保留在评测记录中，避免再次误删弱线索。

## 三、MCP 能力清单（Task 21）

| 能力 | 工具 |
| --- | --- |
| 检索与预算证据 | `search_knowledge`、`collect_evidence`、`get_evidence` |
| 文档目录与章节 | `list_sections`、`get_section`、`get_document_text` |
| 主题 | `list_topics`、`get_topic` |
| 实体与关系证据 | `search_entities`、`get_entity`（depth ≤ 2，邻居带样例证据） |
| 结构化查询 | `query_table`、`intersect_tables` |
| 版本家族 | `list_document_families`、`get_document_family`、`compare_versions` |
| 项目与范围 | `list_projects`、`get_project`、`search_assets`、`get_source_status` |

渐进式上下文顺序：`collect_evidence`（摘要 + 预算）→
`get_section` / `get_evidence`（原文片段）→ `get_document_text`（整篇）；
目录、主题与实体用于导航，不作为原文证据。

## 四、限制

- 证据单元仍以 chunk 为粒度，不是完整章节；章节聚合只做去重与上下文拼接。
- 主题优先只影响“先选哪几条”，不改检索分数；主题覆盖少时按原排名补齐。
- 预算按字符数近似，不等同于模型 Token；不同模型需要重新换算。
- 弱证据保留可能导致回答引用低置信片段；MCP 描述已要求把 weak 当线索。
