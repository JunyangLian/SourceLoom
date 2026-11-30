# Phase 5 审计（v0.7 Task 43）

> 日期：2026-11-30  
> 基线：v0.6.0，Git commit `9635f7b0251c6c8208daec74d0fda25b6473895c`  
> 数据库：`data/shiyuan.db`（4.4 GB，schema v3，13,069 资产 / 697,271 chunk）  
> 数据集：`D:/ShiyuanData/evals/real_world_set.jsonl`（120 题，100 可答 / 20 无答案）  
> 目的：先冻结基线、核对评测口径，再决定 Phase 5 的改造方向。

## 一、结论摘要

A6/A7 相对 A5 的下降不是单一“知识抽取算法不好”，而是四类问题叠加：

1. **K1 的“无答案准确率 1.0”不是 Knowledge Pack 指标**：代码实际统计的是检索结果
   `strong == 0`，与 pack 的事实无关；20 道无答案题中有 11 道 pack 仍返回事实。
2. **A6/A7 的排序只看 pack evidence，且 pack evidence 丢失了 `family_versions`**：
   5 道 A5 命中而 A6 未命中的题里，有 2 道两边 top 文件名完全相同，仅因家族版本
   展开信息缺失而判为未命中。
3. **A6/A7 的候选预算与 A5 不同**：pack 固定 `limit=8`，A5 是检索 top-10 + 读 2 篇原文；
   家族/章节去重会改变顺序，另外 3 道 A5 命中题因此被挤出。
4. **知识原子召回是无阈值的词面 OR 匹配**：没有主体/谓词/限定条件适配，导致无答案题
   也能返回事实；A6/A7 用 `facts == 0` 判断无答案，于是 4 道无答案题只通过 1 道。

A6/A7 在 24 题上没有任何一题是 A5 未命中而 A6 命中的；A6 与 A7 的逐题名次完全一致，
说明 A7 的“读原文”没有改变成功判定，只增加了上下文成本。

因此本轮**不把 Knowledge Pack 提升为默认链路**，继续保留 A5 的
“混合检索 → 高价值原文证据 → 按需读取”作为生产默认。

## 二、审计范围与基线

| 项目 | 值 |
| --- | --- |
| 代码 | `knowledge_atoms.py`、`knowledge_pack.py`、`intelligence.py`、`model_settings.py`、`mcp_server.py`、`api.py`、`KnowledgeView.tsx`、三个 benchmark |
| 数据库 | `data/shiyuan.db`，4,412,235,776 字节，SHA256 `01687611…34e1ca` |
| 数据集 | 120 题，123,871 字节，SHA256 `3582a4af…e3b015` |
| 后端测试 | 354 passed / 3 deselected（共 357；基线 338，Task 44–47 新增 19 项） |
| 前端测试 | 17 passed |
| 基线清单 | [`phase5_baseline.json`](phase5_baseline.json) |
| 逐题原始结果 | `D:/ShiyuanData/evals/baseline_v0_7/`（含用户资料，不随仓库分发） |

已冻结的逐题结果：

| 文件 | 内容 | SHA256 |
| --- | --- | --- |
| `final-mode-eval.json` | 120 题 K0/K1 逐题结果 | `e6236c45…812941` |
| `agent-v06.json` | 24 题 A4–A7 逐题结果 | `9b344469…f506da` |

## 三、评测口径矩阵

| 项目 | K0 | K1 | A4 / A5 | A6 / A7 | F0–F2 |
| --- | --- | --- | --- | --- | --- |
| 数据集 | 120 题真实集 | 同 K0 | 24 题分层子集 | 同 A4/A5 | 6 个受控任务 |
| 快照 | 同一 SQLite 快照 | 同 K0 | 同一 v4 副本 | 同 A4/A5 | 独立小语料快照 |
| 可答 / 无答案 | 100 / 20 | 100 / 20 | 20 / 4 | 20 / 4 | 机制实验 |
| Top-K / 预算 | top=10 | pack limit=8，max_chars=6000，level=2 | A4/A5 检索 top=10；A5 读 2 篇、每篇 1200 字符 | pack limit=8，max_chars=6000，level=1；A7 读 2 个 chunk、每个 1200 字符 | 任务级 |
| 成功条件 | gold 资产出现在检索结果 | **实际仍用检索结果判定** | `_match_rank` 检索条目（含 `family_versions`） | `_match_rank` 仅 pack evidence（**无 `family_versions`**） | 任务成功 / 事实覆盖 |
| 无答案条件 | `result.strong == 0` | **同样用 `result.strong == 0`，不是 pack** | `result.strong == 0` | 非 weak evidence 为空 **且** facts 为空 | 不适用 |
| 计时边界 | 单次 search | search + pack | 单次工具策略执行 | pack + 可选读 evidence | 单次任务 |
| 缓存 / 负载 | 活库快照；同机有模型训练 | 同左 | 同左 | 同左 | 轻量 |
| 模型配置 | 无 | 无 | 无 | 无 | 无 |

**结论：K1 与 A6/A7 不是同一口径。** K1 的无答案数字不能与 A6/A7 比较；
K1 的“Pack 指标”只有 Fact Coverage / Gold Asset Coverage / 事实/证据条数，
没有独立的 Pack 支持率或无答案率。

## 四、A6/A7 下降的逐项原因

### 4.1 K1 无答案指标统计错对象

`core/benchmarks/knowledge_mode_eval.py:201-202`：

```python
metrics["passed"] = (
    metrics["rank"] > 0 if answerable else result.get("strong", 0) == 0)
```

`result` 是 `search.search` 的返回，不是 `knowledge_pack.build` 的返回。
因此 K1 报告的无答案准确率 1.0 实际等于 K0 的检索无答案率。

同一份 120 题结果中，20 道无答案题：

- K0/K1 报告通过：20 / 20；
- pack 事实非空：**11 / 20**；
- pack 证据非空：20 / 20（其中部分为 weak）；
- pack 事实平均 3.4 条，最多 8 条。

所以“K1 无答案 1.0，A6/A7 只有 0.25”首先是指标定义差异，不是模型或抽取质量差异。

### 4.2 Pack evidence 丢失 `family_versions`

- `retrieval_eval._match_rank` 会展开 `item["family_versions"]`（旧版本也算命中）；
- `evidence._unit`（`core/shiyuan/evidence.py:46-68`）没有 `family_versions` 字段；
- `knowledge_pack.build` 只把 `primary_evidence` 放进 `evidence`，没有把
  `evidence.collect` 返回的 `alternatives` 放进 pack。

结果：A5 能在 top-1 的家族版本里找到 gold，A6/A7 看到相同文件名却判 0。

逐题证据（仅列 ID，不复制用户原文）：

| 题 | A5 名次 | A6 名次 | A5/A6 top 文件 | 原因 |
| --- | ---: | ---: | --- | --- |
| `real_061` | 1 | 0 | 前 3 个文件名完全相同 | 家族版本信息缺失 |
| `real_091` | 1 | 0 | 前 3 个文件名完全相同 | 家族版本信息缺失 |

### 4.3 Pack 候选预算与选择策略不同

- A5：`search.search(limit=10)`，读 top-2 原文；
- A6/A7：`knowledge_pack.build(limit=8)`，内部 `evidence.collect` 再做家族/章节去重、
  每文档最多 2 条、字符预算 6000。

因此 A6 最多只有 8 条 evidence，而 A5 有 10 条检索结果；家族去重还会改变顺序。
以下 3 道题 A5 在 top-4 内命中，A6 的前 3 条完全换成了其他文件：

| 题 | A5 名次 | A6 名次 | 说明 |
| --- | ---: | ---: | --- |
| `real_032` | 3 | 0 | pack 前 3 被 annotation / 图片 / 报告占据 |
| `real_044` | 2 | 0 | pack 前 3 被 SSR 分布表 / 其他 seed 表占据 |
| `real_050` | 4 | 0 | pack 前 3 被压缩包 / 汇总表占据 |

A5 命中而 A6 未命中合计 **5 题**；A6 命中而 A5 未命中 **0 题**。
这解释了 hit@10 从 0.80 降到 0.55 的主要部分。

### 4.4 知识原子召回无查询适配

`core/shiyuan/knowledge_atoms.py:513-519` 对查询词做：

```sql
(statement LIKE ? OR subject LIKE ? OR predicate LIKE ?)
```

多个词之间是 OR，且没有：

- 主体匹配；
- 谓词匹配；
- 时间/阶段/群体限定条件；
- 否定与不确定性；
- 最低分阈值；
- `direct_support / partial / related` 状态。

无答案题里的“标准、要求、管理、数据”等泛词会召回大量无关事实。
A6/A7 的无答案判定是“非 weak evidence 为空且 facts 为空”，因此只要 facts 非空就失败：

- 4 道无答案题中，`real_101`（facts=1）、`real_112`（facts=7）、`real_117`（facts=8）失败；
- `real_106`（facts=0）通过；
- A6/A7 无答案准确率 0.25。

### 4.5 A7 的名次判定不包含读回内容

`run_knowledge_pack` 在 A6 与 A7 中都使用：

```python
rank = _match_rank(evidence, expect)
```

A7 之后调用 `get_evidence` 只累加 `output_chars`，不改变 `rank`/`passed`。
因此 24 题 A6/A7 的逐题名次完全一致；A7 的“读原文”只增加约 1.4k 字符成本，
没有衡量最终答案质量。真实 Agent 的 A7 必须由真实模型回答后再评价。

### 4.6 Fact Coverage 与任务成功不是同一指标

K1 Pack Fact Coverage 0.4333 高于检索片段 0.365，但统计的是
`required_facts` 是否以字符串形式出现在 pack 的 facts/statement/evidence 里。
它不检查：

- 事实是否属于问题所问主体；
- 谓词是否一致；
- 限定条件是否满足；
- 事实是否被正确证据支持。

所以“覆盖率提高 6.8 个百分点”不能推出“Agent 更容易答对”。
本次 24 题 A6/A7 没有任何新增命中，正是这一差异的直接证据。

### 4.7 K1 与 A6/A7 的 pack level 不同

K1 使用 `level=2`，A6/A7 使用 `level=1`；level 只影响 `related_entities/topics/documents`，
不影响 facts/evidence 主结果。它不是本次下降的主因，但属于口径差异，后续必须统一记录。

## 五、核心模块审计

| 模块 | 发现 | 影响 | 后续 |
| --- | --- | --- | --- |
| `knowledge_atoms.py` | 词面 OR 召回，无阈值/主体/谓词/限定条件/极性判断；项目范围下逐条查证据（N+1） | 无答案误支持、项目 pack 慢 | Task 45/46/48 |
| `knowledge_atoms.py` | 晋升只校验引文、数值、单位在引文中；不校验主体绑定、否定、模态、时间 | 可能把“未使用 GATK”抽成“使用 GATK” | Task 45 |
| `knowledge_atoms.py` | `purge_asset` 删除无证据原子，没有 stale/superseded 状态 | 生命周期只有 active/pending，历史不可见 | Task 51 |
| `knowledge_pack.py` | facts 与 evidence 并列返回，但没有 `status/direct/partial/related` 分区 | 调用方无法判断“有事实”是否“有答案” | Task 46/47 |
| `knowledge_pack.py` | evidence 只来自 `primary_evidence`，丢失 alternatives/family_versions | A6/A7 家族版本命中丢失 | Task 46/47 |
| `knowledge_pack.py` | `limit=8` 固定候选预算，无分阶段计时 | 与 A5 预算不一致，P95 无法归因 | Task 48 |
| `intelligence.py` | 三模式与 local_only 降级存在；外部请求尚未做网络捕获验证 | 不能只证明配置字段正确 | Task 50/52 |
| `model_settings.py` | DPAPI、密钥不回显；设置键沿用 `answer` | 未见明文泄露 | 保持 |
| `mcp_server.py` | essential 5 工具；写权限默认关闭；候选只进 pending | 未发现越权 | 保持 |
| `api.py` | 外部 GET 白名单已收敛到检索/知识包/知识页/统计 | Chat 退出后无 `/api/ask` | 保持 |
| `KnowledgeView.tsx` | 能看 fact/evidence，但未区分直接支持/相关背景/证据不足；无项目策略编辑、无 Embedding 设置 | 用户无法判断 pack 状态 | Task 57 |
| `knowledge_mode_eval.py` | K1 无答案用 search strong；K1 检索指标按构造等于 K0；无分阶段耗时 | K1 指标误导 | Task 47/48 |
| `agent_eval.py` | A6/A7 rank 只看 pack evidence；A7 读回不参与判定；无 Token | A6/A7 不是最终答案评测 | Task 55 |
| `knowledge_flywheel_eval.py` | 6 个小任务全部 1.0，存在天花板效应；F3–F5 untested | 不能证明飞轮收益 | Task 54 |

## 六、测试覆盖审计（v0.5.5 → v0.6 → 当前）

### 6.1 后端

| 版本 | 测试函数 | 说明 |
| --- | ---: | --- |
| v0.5.5（`5103081`） | 372 | 含 Chat / answer |
| v0.6.0（`9635f7b`） | 336 | 移除 Chat/answer，新增知识引擎测试 |
| 当前（Task 43 恢复 OCR + Task 44–47） | 357 | 354 passed / 3 deselected |

变化分解：

| 类别 | 数量 | 明细 |
| --- | ---: | --- |
| 删除：Chat / answer | 66 | `test_answer.py` 52、`test_chat.py` 4、`test_recall.py` 5（answer/path followup/ask stream）、`test_knowledge.py` 4（answer.retrieve 注入）、`test_projects.py` 1（ask 项目范围） |
| 新增：知识引擎 / Provider / MCP / 迁移 / 原子评测 / 对齐 / 无答案 | 51 | `test_intelligence.py` 8、`test_knowledge_atoms.py` 18（含 Task 45 新增 4）、`test_standalone.py` 4、`test_mcp.py` +4、`test_projects.py` +2、`test_atom_quality.py` 5、`test_query_constraints.py` 7、`test_no_answer_eval.py` 3 |
| 恢复：OCR 回归 | 2 | 扫描 PDF 页码/L2、混合 PDF skip_pages/bbox |
| 其他修改 | — | `test_ocr.py` 删除的 2 项含 answer 断言，本轮已还原纯 OCR 断言 |

372 − 66 + 51 = 357。

### 6.2 前端

| 版本 | 测试数 | 说明 |
| --- | ---: | --- |
| v0.5.5 | 22 | 含 ChatView / 会话 |
| 当前 | 17 | 移除 6 项对话测试，新增 1 项知识库测试 |

### 6.3 LibreOffice 测试入口

原先 3 项转换测试只在命令里用 `-k not ...` 排除，容易被误认为永久忽略。本轮：

- 给 `test_rtf_is_converted_and_indexed`、`test_legacy_doc_is_converted_and_indexed`、
  `test_xls_falls_back_to_xlrd_when_conversion_fails` 加 `@pytest.mark.libreoffice`；
- 在 `core/pyproject.toml` 注册 marker；
- 本机常规验证：`python -m pytest -q -m "not libreoffice"`；
- 独立环境验证：`python -m pytest -q -m libreoffice`。

### 6.4 仍需注意

- 原先 `answer.retrieve(path_only=True)` 的路径追问测试随 Chat 移除；该能力已不在生产代码中，
  不属于“意外失去回归覆盖”。
- 知识质量（Precision/Recall）、否定、限定条件、单位绑定没有测试或 Gold，属于 Task 44/45。

## 七、冻结基线与复现

```powershell
cd core
python -m pytest -q -m "not libreoffice"      # 335 passed / 3 deselected
python -m benchmarks.knowledge_mode_eval `
  --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
  --json D:/ShiyuanData/evals/baseline_v0_7/final-mode-eval.json
python -m benchmarks.agent_eval `
  --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
  --db <v4 快照> --modes a4,a5,a6,a7 --limit 24 --quiet `
  --json D:/ShiyuanData/evals/baseline_v0_7/agent-v06.json
```

冻结内容：

- Git commit：`9635f7b0251c6c8208daec74d0fda25b6473895c`；
- 数据集 SHA256：`3582a4af…e3b015`；
- 数据库 SHA256：`01687611…34e1ca`；
- K0/K1 逐题 JSON、A4–A7 逐题 JSON（本地基线目录，含用户资料，不提交 Git）；
- 测试数量、安装包、MCP 工具数、性能与负载见
  [`phase5_baseline.json`](phase5_baseline.json) 与 v0.6 总结。

## 八、已知失败清单

| ID | 失败 | 证据 | 归属 |
| --- | --- | --- | --- |
| F1 | K1 无答案指标统计检索，不统计 pack | `knowledge_mode_eval.py:201-202`；20 题中 11 题 pack 有 facts | Task 47 |
| F2 | pack facts 词面误召回 | 无答案 20 题中 11 题 facts 非空；A6 3/4 失败 | Task 45/46/47 |
| F3 | pack evidence 丢失 family_versions | `real_061`、`real_091` 名次 1→0 | Task 46/47 |
| F4 | pack 候选预算/顺序与 A5 不同 | `real_032/044/050` A5 命中、A6 未命中 | Task 46/48 |
| F5 | A7 读回不参与成功判定 | 24 题 A6/A7 名次完全一致 | Task 55 |
| F6 | 无分阶段性能数据 | 只有总 P50/P95，无 SQL/候选耗时 | 已修复（Task 48） |
| F7 | 无 Gold Atom，知识质量未测 | 只有 coverage，没有 Precision/Recall | Task 44 |
| F8 | 飞轮小语料天花板 | F0/F1/F2 全 1.0 | Task 54 |

## 九、结论与下一步

- A5 继续作为生产默认证据策略；
- Knowledge Pack 保持按需实验能力，不进入默认链路；
- 先完成 Phase 5A（Task 44 Gold Atom、Task 45 抽取验证、Task 49 独立测试集），
  再进入 Phase 5B 修复 F1–F4；
- 本审计只新增测试与文档，没有修改生产检索/知识逻辑；
  所有基线结论可由上述 commit、哈希与命令复现。

下一步：Task 44，建立可人工核验的 Gold Atom 标注结构与评测指标；
在没有人工标注条件时，先用规则核验状态和公开/授权语料完成可执行部分，
不得把未核验结果称为人工 Gold。

## 十、Task 44/45 执行结果

### Task 44

- 新增 [`docs/architecture/knowledge_quality.md`](../architecture/knowledge_quality.md)：
  Gold Atom 结构、四种标注状态、困难样本清单与指标定义；
- 新增 `core/benchmarks/atom_quality_eval.py` 与 `core/tests/test_atom_quality.py`；
- 从已有 `llm_verified` 问题集生成 **137 条 `rule_verified`** 开发集：
  - Recall **0.0073**（1 / 137）；
  - Precision 只是下界（Gold 只覆盖问题 facts，不是资产全量知识）；
  - Unsupported Claim Rate 0.0；
  - subject / predicate / qualifier / polarity / modality 无 Gold，标记 not_measured；
- 低召回的主要原因是设计边界：表格单元格与空格分隔表的邻接数值不物化为原子，
  继续走 `query_table` / 原文证据；不是评测器故障；
- 人工 Gold 阻塞：没有人工标注人员，未建立 300–500 条 `human_verified`，
  不宣称 Knowledge Precision / Recall 最终成绩。报告：
  [`docs/benchmarks/atom_quality_v0_7.md`](../benchmarks/atom_quality_v0_7.md)。

### Task 45

- `knowledge_atoms.py` 新增 `EXTRACTORS` 能力声明与 `EXTRACTOR_VERSION=1.1`；
- deterministic 来源新增验证：
  - `subject_not_in_quote`：主体不在引文中直接拒绝；
  - `unsupported_predicate`：谓词与知识类型不匹配直接拒绝；
  - 否定句、不确定句、引用他人研究句不生成确定性事实，保留原文；
- 新增 4 项测试，覆盖否定/不确定/外部研究、主体绑定、谓词校验与能力声明；
- 当前后端 **344 passed / 3 deselected（共 347）**；
- 仍未实现限定条件、多值绑定、跨句指代与领域规则包，已在规范中标记。

### Task 46

- 新增 `core/shiyuan/query_constraints.py`：确定性抽取主体、谓词、值类型、年份、
  性别/实验组/阶段限定条件；无法解析的约束保持为空；
- `knowledge_pack.build` 增加 `direct_support / partial_support / related_context /
  conflicting_evidence / constraint_mismatch / uncertain` 判定；
- 新增 `status`、`direct_facts`、`partial_facts`、`related_context`、
  `unresolved_constraints`、`constraints`；`facts` 只保留 direct，避免相关背景冒充答案；
- 同一 subject/predicate/unit 出现不同值 → `conflicts`，相关原子降为 partial；
- 示例：无性别限定的“70 个样本”不再回答“雌性样本有多少”，
  `status=insufficient_evidence`，`unresolved_constraints=["qualifier:sex"]`；
- 新增 6 项测试，当前 **350 passed / 3 deselected（共 353）**；
- 规范：[`docs/architecture/query_knowledge_alignment.md`](../architecture/query_knowledge_alignment.md)。

### 影响说明

- 本轮不改变默认混合检索排序，A5 仍是生产默认证据策略；
- Knowledge Pack 的 `facts` 变得更严格，可能减少返回事实数，这是预期行为；
- 需要重新跑 K1/A6/A7 才能量化对齐后的事实覆盖、无答案与任务成功变化，
  不能沿用 v0.6 的 0.4333 / 0.25 / 0.50 直接下结论。

### Task 47

- 新增 `core/benchmarks/no_answer_eval.py` 与 `tests/test_no_answer_eval.py`：
  59 道合成受控问题，覆盖属性缺失、对象不匹配、时间/阶段不匹配、否定、
  错误前提、相关但无直接支持、项目权限不足；
- 修正 K1 无答案指标：改用 `status` + `direct_facts`，不再复用 `search.strong`；
- 修正 A6/A7 无答案判定：同样使用 `status`，不再用“数组非空”；
- 受控集结果：无答案准确率 **1.0**、False Support **0.0**、可答题误拒绝 **0.0**；
  但这是与规则同源的合成集，不能外推；
- 真实 120 题 K1：无答案 **0.90**、False Support **0.10**、可答题 direct facts **0.05**；
- A6/A7 真实 24 题：无答案 **0.25 → 1.0**，任务成功 **0.50 → 0.625**，
  evidence hit 不变；A5 仍为 **0.8333**，继续作为生产默认；
- 可答题 direct facts 仅 5% 的原因：100 道可答题中 90 道的 gold 资产没有
  measurement/definition 原子（1,015 个 fact 多为元数据/表头，measurement 仅 56 条）；
  这是原子覆盖不足，不是本轮阈值造成的大量空结果；
- 报告： [`no_answer_v0_7.md`](../benchmarks/no_answer_v0_7.md)、
  [`three_modes_v0_7.md`](../benchmarks/three_modes_v0_7.md)、
  [`agent_e2e_v0_7.md`](../benchmarks/agent_e2e_v0_7.md)。

### Task 48

- `knowledge_pack.build` 增加分阶段计时：`atom_search_ms / base_search_ms /
  evidence_collect_ms / alignment_ms / total_ms`，并把检索内部阶段
  （`search.*`）与证据内部阶段（`collect.*`）一并输出；
- 新增 `core/benchmarks/knowledge_pack_profile.py`：24 题分阶段剖析、
  冷/热缓存对照、最慢 10 次请求；基准脚本会先量化未预热的首个请求，
  再调用 `embeddings.warm_cache()` 预热，稳态分位数不含冷启动；
- 定位到三个真实原因：
  1. **短词兜底整表计数**：每次短词查询都执行
     `SELECT COUNT(*) FROM chunk_bigram`（约 70 万行，实测 0.5–3.7 s），
     用于判断索引是否完整；改为 `bigram_backfill_rowid` 水位 + 尾部缺失检查，
     回填后为 O(1)。索引写入路径由 indexer 同步维护水位；
  2. **章节上下文读整章**：`sections.contexts_for` 原先按 section 读取全部
     chunk 正文，整篇只有一章的大表格会一次拉取数万条；改为按
     `(version_id, ordinal)` 只读目标 chunk 前后各一条，并新增
     `idx_chunks_version_ordinal` 支撑范围扫描；
  3. **向量模型冷启动混入 P95**：本地 bge-m3 首次加载 12–21 s 被算进首个请求；
     新增同步 `warm_cache()`，桌面端启动即可预热，基准单列冷启动；
- 实测（同一 24 题、快照库、同批负载；优化后重复两次，
  第二次从冻结开发集读取，差值来自机器上并行运行的评测任务）：

  | 指标 | 优化前 | 优化后 |
  | --- | ---: | ---: |
  | total P50 / P95 / max | 1498 / 6487 / 17325 ms | 820–1087 / 1581–2020 / 1767–2104 ms |
  | evidence_collect P95 | 2817 ms | 46–60 ms |
  | base_search P95 | 6415 ms | 1443–1503 ms |
  | atom_search P95 | 6.8 ms | 2.3–2.8 ms |

- 结论：Knowledge Pack 相对 A5 的固定额外成本约为
  `atom_search ≈1.5–2.8 ms + collect ≈30–46 ms`（P95）；剩余 P95 来自共享混合检索
  （向量召回 390–472 ms、路径 190–363 ms、FTS 69–174 ms、查询向量化 205–354 ms、
  短词兜底 0–54 ms），不是知识包本体；Pack 仍不进入默认链路；
- 取舍与风险：
  - bigram 完整性不再逐查询计数；正常删除由触发器同步清理，
    若外部直接删行则不会自动回退 instr（测试已改为模拟“未回填”库）；
  - 新增 `chunks(version_id, ordinal)` 索引，升级后首次启动一次性建立；
- 报告：[`knowledge_pack_perf_v0_7.md`](../benchmarks/knowledge_pack_perf_v0_7.md)。

### Task 49

- 新增 `core/benchmarks/freeze_splits.py` 与 `core/tests/test_freeze_splits.py`；
- 生成冻结版本 `v0.7-frozen-1`：

  | 集合 | 数量 | 说明 |
  | --- | ---: | --- |
  | Regression | 126 | 29 curated + 97 auto，冻结后不再调参 |
  | Development | 120 | 100 可答 + 20 无答案 |
  | Atom Development / Test | 114 / 23 | 按文档家族隔离，共享家族 0 |
  | Hard No-Answer | 24 | 20 开发无答案 + 4 回归无答案 |
  | Multi-Source | 72 | 接受多个来源文件的题 |
  | Synthetic No-Answer | 59 | 规则合成，仅口径回归 |

- 文档家族泄露：回归集与开发集共享 **11** 个家族、涉及开发集 **16** 题；
  两集共用同一批用户语料，因此回归成绩只能宣称“问题集合独立、
  冻结后未参与调参”，不能宣称“独立外部语料”；
- `manifest.json` 记录源文件与产出文件的 SHA256，`--check` 可检测冻结文件被改动；
- 阻塞：
  - 30 条人工抽检清单仍为 LLM 预检，没有人工确认；
  - 开发集 **0** 题含 ≥2 条 `gold_evidence`，“多来源”不等于“多证据 Gold”；
  - 合成无答案题与规则同源，不能替代独立人工无答案测试；
- 报告：[`frozen_splits_v0_7.md`](../benchmarks/frozen_splits_v0_7.md)；
- 冻结回归集 K0（126 题，本机活库，未复制快照）：
  hit@1 **0.5738**、hit@10 **0.8770**、Recall@10 0.7183、MRR **0.6741**、
  无答案 **1.0**、P50 793 ms、P95 2,652 ms；
  与 v0.5.5 记录的 0.5738 / 0.8770 / 0.6753 一致，
  说明 Task 48 的性能优化没有造成可观测的召回退化。
  逐题 JSON：`D:/ShiyuanData/evals/baseline_v0_7/frozen_regression_k0_v0_7.json`。

### Task 50

- 新增 `core/benchmarks/three_mode_eval.py` 与 `core/tests/test_three_mode_eval.py`：
  自建 8 篇受控文本（无用户资料），统一 10 个知识管理任务；
- Standalone（确定性）实测：

  | 任务 | F1 | 说明 |
  | --- | ---: | --- |
  | numeric_fact | 1.00 | measurement 原子，含冲突值 |
  | deduplication | 1.00 | 文档家族归并 |
  | conflict_analysis | 1.00 | Pack 冲突检测 |
  | knowledge_page | 1.00 | 章节覆盖与引用率 1.0 |
  | query_constraint | 1.00 | 主体/谓词/年份/限定条件 |
  | 文档分类 / 主题标签 / 限定条件 / 方法 / 关系 | — | 目前没有确定性实现 |

- Local：Ollama 已安装 `qwen2.5-coder:3b-local`，但本机 GPU 正被 QLoRA 训练占用，
  45 s 探测未返回；空闲时单次 28 Token 调用约 107 s。全量任务标记 **untested**；
- External：配置的智谱 `glm-5.3-flashx` 探测返回 **HTTP 429**（限流或额度），
  未执行任务，标记 **untested**；只记录状态码，不记录密钥；
- 配置不一致：应用设置里 `provider=ollama` 但 `base_url` 指向云端；
  评测按 OpenAI 协议覆盖 provider 才完成探测，设置页需要修正（Task 57）；
- Mock 验证：`tests/test_three_mode_eval.py` 覆盖调用、JSON 解析、集合 F1、
  Token 统计与策略判定链路，**Mock 分数不代表模型质量**；
- 当前策略表（只由实测决定）：数值事实、去重、冲突、知识页、查询约束
  → `deterministic_preferred`；其余 → `insufficient_evidence`；
- 报告：[`three_modes_task50_v0_7.md`](../benchmarks/three_modes_task50_v0_7.md)。

### Task 51

- 新增 `core/shiyuan/knowledge_governance.py`：A/B/C/D 四级治理；
  A 确定性来源自动晋升，B 逐字可核验但**仍需人工确认**（可批量），
  C 需逐条语义审核，D 在提交校验阶段拒绝；
- `knowledge_candidates` 新增 `tier / verification_level / priority /
  evidence_json / reviewed_at / reviewed_by`；新增 `knowledge_candidate_events`
  审计表；候选状态改为如实反映结果：
  模型/Agent 候选是 `needs_review`，不再把 `pending_review` 原子称作已晋升；
- 新增单条与批量审核、积压统计、过期标记：
  - `approve` 才能把原子从 `pending_review` 激活为 `active`（此前没有激活路径）；
  - 批量 `approve` 只允许 A/B，C 级返回 `tier_requires_individual_review`；
  - `expire` 只标记 `expired`，不删除候选与审计事件；
- 新增 API：`GET /api/knowledge/candidates`、
  `GET /api/knowledge/candidates/backlog`、`POST /api/knowledge/candidates/review`；
- 机制评测（合成 60 条候选）：

  | 指标 | 结果 |
  | --- | ---: |
  | 治理判定准确率 | 1.0 |
  | 误晋升率（应审核/应拒绝却 active） | 0.0 |
  | 批量通过 / 需逐条审核 | 20 / 20 |
  | 重复合并 | 10 |
  | 过期标记后队列 / 审计事件 | 0 / 101 |

- 说明：这是治理规则机制验证，不是模型质量评测；真实语料的审核成本未计时；
- 报告：[`governance_v0_7.md`](../benchmarks/governance_v0_7.md)。
