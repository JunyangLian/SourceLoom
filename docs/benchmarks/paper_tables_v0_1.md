# 论文表格感知抽取 v0.1：能力、覆盖与结论

本轮按计划先做表格感知抽取，再用 61 条人工 Gold 复测。结论先说：**表格抽取能力已建成，但对当前 Gold 没有可提升空间**——人工通过的问题几乎都不落在表格上。

## 实现

`core/benchmarks/paper_tables.py`：

- 用 PyMuPDF `page.find_tables()` 恢复单元格，保留页码与 bbox；
- 表头识别：前 3 行里“非纯数字且至少两个非空单元格”的行；
- `caption`：表格上方 90pt 内最近的 `Table N`；
- 输出 `tables.json`：每张表含 `page / caption / columns / rows / text`；
- `lookup(table, metric, model, dataset)`：按指标列 + 行标签取单元格；
- `covers_value(table, value)`：判断某数值是否出现在表格中；
- 预筛：页面文本没有 “Table” 且数字少于 40 个时跳过；每篇最多 25 张表，支持断点续跑。

## 覆盖（30 篇试点论文）

| 指标 | 数值 |
| --- | ---: |
| 试点论文 | 30 |
| 检出表格的论文 | 16 |
| 表格总数 | 112 |
| 含表格的页 | 64 |
| 人工 Gold 可答题 | 32 |
| 其中“标注页有表格”的题 | **4** |
| 其中“答案出现在表格单元格里”的题 | **0** |

两道指标题都不在表格上：

- `OBS-VM 23.0`：第 1 页摘要正文 “OBS-VM reaches 23.0% top-1 recognition accuracy…”；
- `Laban 97.8`：第 3 页正文 “a fine-tuned model achieved 97.8% accuracy on the Shuffle Test”。
- 这两页用 `find_tables()` 检测到的表格数都是 **0**。

原因是：之前被你驳回的 53 道题大量来自表格碎片（同一指标多列、表头缺失、条件不同），而人工通过的题恰好以正文为主。**表格题不成立，不是抽取没做好。**

## 同一批题的复测

表格证据**没有**接入增强排序：当前 0/32 的 Gold 答案落在表格里，接入只会用无证据的表格片段挤掉正文片段。复测只包含本轮同时修的读数改进（前 3 条证据 + 锚点优先 + 指标数值支持“数值在指标名前”）。

| 流程 | Recall@5 | 首条命中@1 | 带引文答案正确率 |
| --- | ---: | ---: | ---: |
| baseline（复测前） | 0.7188 | 0.6562 | 0.5938 |
| baseline（复测后） | 0.7188 | 0.6562 | **0.6562** |
| 科研增强（复测后） | 0.7500 | 0.7500 | **0.6875** |

读数修复来源：

- 以前只读第 1 条证据，rank 2–3 的正确答案读不出来；
- 现在读前 3 条，按问题锚点重合度选择；
- 指标题支持 `97.8% accuracy` 这种“数值在前”的写法（之前只找指标名后面的数字）。

失败分布（复测后）：正常 21、候选未召回 8、读数错误 2、排序过低 1。

> 后续诊断（v0.2）修正了这里的归因：这 8 道的 gold 片段其实都进了候选，只是在
> “同一 PDF 只保留一个代表片段”时被同篇其它片段顶掉（`representative_dropped`），
> 论文级检索仍然命中（31/32 在 top-5）。详见 `paper_recall_diagnose_v0_1.md`。

## 决策

1. 表格抽取保留为能力与数据（`tables.json`），**暂不接入默认流程**；
2. 下一批问题如果要覆盖“实验分组/指标数值”，必须**专门从表格出题**（例如“Table 3 中 X 组在 Y 指标上的值是多少”），并让人工 Gold 明确表格页码与行列；
3. 当前 61 条 Gold 上的瓶颈是**同篇片段选择**，不是正文召回（32/32 片段均进入候选）。
   独立的表格题集见 `paper_table_questions_v0_1.md`（30 道待人工核对，不参与默认检索）。

## 复跑

```bash
cd core
python -m benchmarks.paper_pilot --command tables --pilot-only \
  --tables-out D:/paper_pilot_data/tables.json \
  --gold-in D:/paper_pilot_data/gold/paper_gold_human_merged.jsonl

python -m benchmarks.paper_pilot --command gold-merge \
  --gold-in D:/paper_pilot_data/gold/paper_gold_human_v0_1.jsonl,D:/paper_pilot_data/gold/paper_gold_human_v0_2.jsonl \
  --gold-out D:/paper_pilot_data/gold/paper_gold_human_merged.jsonl \
  --report docs/benchmarks/paper_gold_human_merged.md
```
