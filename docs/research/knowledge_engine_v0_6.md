# Phase 4A：确定性知识引擎实施报告

> 日期：2026-11-30  
> 基线：v0.5.5（commit `5103081`）  
> 范围：Task 26 源码研究、Task 27–29、Task 30（REST）、Task 31（按资产增量）、Task 32 Standalone 验收  
> 约束：不依赖任何生成式模型；同快照同题集；未验证的能力明确标记未完成。

## 一、本轮完成内容

### 1.1 统一知识数据模型（Task 27）

`SCHEMA_VERSION = 4`，新增 4 张表（`core/shiyuan/db.py`）：

| 表 | 作用 |
| --- | --- |
| `knowledge_atoms` | 原子知识：类型、主体、谓词、值、单位、限定条件、来源、生命周期、验证等级、时序字段、内容 Hash 去重 |
| `knowledge_atom_evidence` | 知识级证据：asset/version/chunk/page/sheet/char 区间/引文，一条知识可多来源 |
| `knowledge_candidates` | 统一候选池：规则/模型/Agent/用户提交都先入池，保留校验状态与原因 |
| `knowledge_atom_assets` | 每个资产的抽取进度（version_id），用于按资产增量与失败重试 |

迁移只增不删，沿用 `init_db` 的“先备份、再建表/补列”流程；旧库升级会产生一次
数据库备份（与既有 v2→v3 行为一致）。

### 1.2 确定性抽取（Task 28）

`core/shiyuan/knowledge_atoms.py`，Standalone 可用，不调用任何模型：

- 文档元数据：标题、扩展名、文本块数（`native_parser`）；
- 明确数值陈述：`主体 + 为/是/达到/共… + 数值 + 单位` → `measurement`；
- 明确释义：`X 是指/定义为 Y` → `definition`；
- 显式 DOI 引用：`10.xxxx/...` → `relation: mentions_doi`；
- 表格字段：只物化表头字段、列序、工作表与行数，**不逐单元格生成知识**，
  单元格查询继续走 `structured.query_table` 按需读取。

防膨胀：单资产最多 4,000 chunk、120 条原子知识、40 个表格字段。

### 1.3 候选治理（Task 29）

所有来源统一走 `submit()`：

1. 类型/陈述长度/证据非空校验；
2. 资产可用、chunk 存在且属于该资产、引文逐字存在（空白归一化后子串匹配）；
3. 数值与单位必须出现在引文中；
4. 内容 Hash（类型+主体+谓词+值+单位+限定条件）去重：重复知识新增证据而不是新对象；
5. 确定性来源（规则/原生解析/表格/用户确认）满足校验自动晋升 `active` +
   `source_supported`；模型/Agent 来源最多进入 `pending_review`，不自动晋升；
6. 候选池保留 `promoted/merged/rejected` 与拒绝原因，便于审计。

### 1.4 Knowledge Pack（Task 30）

`core/shiyuan/knowledge_pack.py` + `GET /api/knowledge/pack`：

- 输出 `facts / source_statements / evidence / related_entities / related_topics /
  related_documents / conflicts / missing_evidence / coverage / freshness / budget`；
- 事实与原文分离，证据复用 `evidence.collect` 的预算与 stale 过滤；
- 事实检索只返回 `active` 且证据资产可见的知识，支持项目范围；
- `conflicts`、`missing_evidence` 在未实现检测前保持空数组，不编造；
- `structured_results` 本阶段返回空列表（表格查询仍走 `query_table`）。

### 1.5 增量维护与脏标记修正（Task 31）

- 解析完成后按资产调用 `extract_asset`：内容未变的资产不重复抽取；
- 文件内容变化时先撤回该资产贡献的证据，再重抽；仅当知识没有其他来源时删除；
- `upgrade.pending` 现在把“脏标记”也视为待处理，不再只看“是否构建过”；
- 修复 `maintenance.organize` 无条件清脏标记的问题：只有真正重建后才清除；
- organize 增加按资产知识补齐（每轮上限 500 个资产），未完成的资产留到下一轮；
- `/api/stats` 增加 `knowledge_atoms` 统计（原子数、证据数、候选状态、抽取覆盖）。

## 二、任务 26 / 32 补充

### 2.1 Task 26 源码研究

已完成 Octop Memory（commit `8366513`）、Graphiti（`343a7bb`）、GraphRAG（`bc7c828`）
的源码级研究与 LazyGraphRAG 公开博客核对，结论见
[`open_source_phase4_v0_6.md`](open_source_phase4_v0_6.md)。关键采用项：
不可变原始事件 + 候选双表、五检查降级制、冲突双方保留、双时间字段、
内容哈希 chunk id 与固定种子社区划分；明确拒绝图数据库、多租户 HTTP MCP、
强制 LLM 抽取/判重。

### 2.2 Task 32 Standalone 验收

`core/tests/test_standalone.py` 在显式阻断网络（`socket.connect` / 
`create_connection` 抛错）且无 API Key 的环境下验证：

- 默认 `provider=extractive`、`has_key=false`、衍生知识生成关闭；
- 扫描/解析/检索/章节/主题/实体/结构化查询/知识抽取/Pack/MCP 搜索均可运行；
- 文件变化后检索与原子知识按资产更新；
- 项目范围过滤仍然生效；
- 全过程网络连接尝试为 0。

## 三、验证

| 项目 | 结果 |
| --- | --- |
| 新增测试 | `test_knowledge_atoms.py` 12 项 + `test_standalone.py` 4 项 |
| 全量后端测试 | **385 passed / 3 deselected**（共 388） |
| LibreOffice 用例 | 3 项因本机 `soffice --convert-to` 挂起（手工 `--version` 正常，转换无输出后超时），与本次改动无关；未改 `extractors.py` |
| 测试覆盖点 | 抽取、证据校验、引文不存在拒绝、模型来源不自动晋升、多来源合并、文件变更替换、表格字段、统计/覆盖、Pack、项目范围、REST 路由、空查询不编造、Standalone 无网络 |
| 无模型依赖 | 上述测试全部在默认 `provider=none`、无 API Key、无网络调用下通过 |

未做/未声称：

- 未在 697k 真实库上跑全量知识抽取与准确率评测（只做了单元与集成测试）；
- 未测原子知识 Precision/Recall、限定条件保留率；
- 实体/主题仍是全量重建，真正细粒度更新只有知识层已做到按资产；
- Knowledge Pack 尚未接入 MCP（Task 37）；未做模型增强（Task 33–36）。

## 四、风险与下一步

1. **首次升级成本**：v3→v4 会触发一次数据库备份；大库需预留磁盘空间。
2. **知识抽取覆盖**：现有规则只覆盖明确数值/释义/DOI/表头，Fact Coverage
   目标 60% 尚未验证；需要独立评测集后再判断是否需要领域插件。
3. **候选池增长**：确定性候选每次重抽都会新增审计行；后续需要保留期限/清理策略。
4. **真实库性能**：单资产抽取有上限，但全库 backfill 仍需分批；organize 每轮
   500 个资产，避免长时间占库。
5. 下一阶段：Task 30 的 MCP 工具与 Task 32 Standalone 验收清单，再进入 Phase 4B
   Provider 抽象。
