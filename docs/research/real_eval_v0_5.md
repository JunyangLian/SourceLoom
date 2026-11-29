# v0.5 真实评测集与失败归因（Task 14，进行中）

> 日期：2026-11-29  
> 代码：`core/benchmarks/retrieval_eval.py`、`core/benchmarks/eval_metrics.py`、
> `core/benchmarks/annotation_queue.py`  
> 数据快照：真实库一致性快照（697,140 chunks，13,069 可用文件）

## 一、评测集划分

| 集合 | 内容 | 用途 | 状态 |
| --- | --- | --- | --- |
| Regression Set | 现有 126 题（29 curated + 97 auto） | 防退化、快速消融、同快照重复运行 | 已有 |
| Real-world Set | 至少 100 可答 + 20 无答案，人工核验 | 产品效果主证据 | **已用 DeepSeek Flash 生成（`llm_verified`，非人工）** |
| 待标注队列 | `real_world_queue.jsonl` 120 条（100 可答 + 20 无答案占位） | 供人工补写问题与答案 | 已生成 |

按任务书要求，缺少人工标注时不得编造真实问题来源。本轮生成的是**待标注队列**，
记录统一标记 `annotation_status=pending`，不参与任何正式指标计算。

在用户明确要求后，已用火山方舟 `deepseek-v4-1-flash-261017` 根据预填引文生成
120 条评测集（100 可答 + 20 无答案），自动校验答案逐字落在引文中、无答案独特词
全库 0 命中，标记为 `llm_verified`。它不是人工核验，但在当前环境下是可复现的
真实文档基线。报告：[`real_eval_deepseek_v0_5.md`](real_eval_deepseek_v0_5.md)。

队列生成方式（`python -m benchmarks.annotation_queue`）：

- 从真实库按扩展名与家族分布等距抽样，100 条可答记录各对应一份不同文档；
- 每条预填 `gold_assets` 与 `gold_evidence`（文件、页码/工作表、字符区间、原文引文）；
- 另留 20 条无答案占位，需人工填写并确认全库无答案；
- 建议分布：精确事实 20 / 语义 20 / 多跳 20 / 主题 15 / 结构化 15 / 版本 10 / 无答案 20。

人工补写时填写 `query`、`expected_answer`、`required_facts`，必要时补充
`gold_evidence` 与 `acceptable_evidence_alternatives`，并把 `annotation_status`
改为 `verified`。只有 `verified` 记录进入正式报告。

## 二、指标定义

`eval_metrics.py` 实现并区分：

| 指标 | 定义 |
| --- | --- |
| Hit@K | 前 K 条中是否命中至少一个正确目标文件（0/1） |
| Recall@K | 前 K 条覆盖的标注目标文件比例（多目标题） |
| Evidence Recall@K | 按文件 + 页码/工作表/字符区间/引文匹配的原始证据召回率 |
| All Evidence Recall@K | 全部必要证据是否都出现在前 K 条（0/1） |
| MRR | 首个正确目标文件排名的倒数 |
| Fact Coverage | 标注的 `required_facts` 在命中片段中的覆盖比例 |

历史 `recall@K` 实际等于 Hit@K。为避免混用，报告同时输出：

- `hit@K`：正式 Hit@K；
- `recall@K_legacy_hit`：旧字段的等价实现，仅用于和 v0.4.1 历史数字对齐；
- `recall@K`：真正的多目标召回率。

家族归并后的 `family_versions` 仍算可见证据；这与桌面端展开版本的行为一致。

## 三、回归集新基线（126 题）

同一真实库快照、默认通道（path/name + fulltext + vector + family），
`--diagnose` 开启失败归因：

| 指标 | 数值 |
| --- | ---: |
| 题数 | 126（可答 122 + 无答案 4） |
| Hit@1 | 0.5574 |
| Hit@10 | 0.8770 |
| Recall@10（真多目标） | 0.7242 |
| MRR | 0.6600 |
| 无答案准确率 | 1.0000 |
| 延迟 P50 / P95（空闲后复跑，无 diagnose） | **525.8 / 751.1 ms** |

第一版延迟测量期间用户 Ollama 评测任务仍在运行，P50/P95 曾达到 1,059/1,576 ms；
模型任务结束后复跑为 525.8/751.1 ms（`docs/research/v0_5_baseline.md` 第六节）。
相关性指标不受影响。
97 道 auto 题命中率（hit@1 0.5876 / hit@10 0.8763）与 29 道 curated 题
（0.44 / 0.88）差异明显：auto 题的期望文件列表很长，容易“命中”；
curated 题更接近真实使用，是后续优化重点。

完整结果：`D:/tmp/v05/regression_baseline_v05.json`（本地，不入库）。

## 四、失败归因（启发式）

`--diagnose` 对未命中题先做 `top=100` 深召回，再按任务书 F01–F15 归类：

| 代码 | 含义 | 题数 |
| --- | --- | ---: |
| F04 | 中文分词错误 | 2 |
| F05 | 语义召回不足 | 3 |
| F06 | 正确证据排序过低 | 10 |
| F08 | 文档家族冗余 | 1 |

- **F06 是当前最大失败类型**：正确文件已在深召回中出现，但排在前 10 之后。
  后续应优先做证据选择与上下文扩展，而不是继续扩大索引。
- F04/F05 需要人工复核：启发式只检查“原文含查询词但候选没召回”，
  可能把表格/图片型内容误判为分词问题。
- 归因允许一题多码；未识别的失败标记 `UNCLASSIFIED` 交人工复核。
- 没有标注 `gold_evidence` 的回归题，Evidence Recall / Fact Coverage 显示 `—`，
  不能把缺失当 0。

## 五、评测纪律

- Regression Set 与 Real-world Set 分开命名；正式效果只引用 Real-world Set。
- 每次重大架构改造前保存旧结果 JSON；所有对比必须同快照、同题集、同预算。
- 不使用 Real-world Set 反复调阈值/排序参数；调参只看 Regression Set 或开发子集。
- 小样本结果同时报告题数与配对变化，必要时补配对 bootstrap 置信区间。

## 六、待办

1. 人工补写 120 条待标注队列，形成 ≥100 可答 + ≥20 无答案的 Real-world Set。
2. 用 `verified` 子集跑首版真实基线，替换回归集数字作为产品效果证据。
3. 针对 F06 做证据选择/上下文扩展实验（Task 20–21）。
