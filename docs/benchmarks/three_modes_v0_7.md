# 三模式对照 Benchmark（v0.7 K0 / K1）

> 日期：2026-11-30  
> 数据集：120 题真实集（100 可答 / 20 无答案），SHA256 `3582a4af…e3b015`  
> 数据库：同一 SQLite 一致性快照，schema v4；gold 资产 100 个，抽取原子 1,075 条  
> 环境：同机有本地模型评测任务占用 CPU/GPU，绝对延迟不能与空闲基线比较

## 一、指标

| 指标 | K0 检索 | K1 检索 + Knowledge Pack |
| --- | ---: | ---: |
| hit@1 | 0.43 | 0.43 |
| hit@10 | 0.74 | 0.74 |
| MRR | 0.5421 | 0.5421 |
| Fact Coverage（检索片段） | 0.365 | 0.365 |
| Pack Fact Coverage | — | 0.4133 |
| Pack Gold Asset Coverage | — | 0.48 |
| Pack facts / evidence 平均条数 | — | **0.13 / 7.92** |
| 无答案准确率 | 1.0 | **0.90** |
| False Support Rate | — | **0.10** |
| 可答题 direct facts 比例 | — | **0.05** |
| P50 / P95 | 969 / 2,797 ms | 968 / 5,000 ms |

## 二、最重要的发现

### 2.1 K1 无答案不再复用检索指标

v0.6 的 K1 无答案 1.0 实际统计的是 `search.search().strong == 0`，不是 Knowledge Pack。
v0.7 改为：

```text
无答案 = direct_facts 为空 且 status ∈
  {insufficient_evidence, related_only, no_match, ambiguous_query}
```

真实 120 题结果：

- K1 无答案准确率 **0.90**（18 / 20）；
- False Support Rate **0.10**（2 / 20）；
- 与 A6/A7 的 1.0（24 题子集）不再互相矛盾，因为口径已对齐。

### 2.2 K1 的可答题 direct facts 只有 5%

100 道可答题中只有 5 道返回 direct facts。原因不是本次对齐阈值，而是**原子覆盖不足**：

- gold 资产上的原子类型：`fact` 1,015、`definition` 164、`relation` 120、
  `measurement` **56**；
- 100 道可答题中，**90 道**的 gold 资产没有任何 measurement/definition 原子；
- 这些 `fact` 大多是文档元数据、表头字段，不是问题要求的具体数值；
- Pack evidence 仍然平均 7.92 条，原文入口没有丢失。

因此：

- Knowledge Pack 2.0 目前不能作为答案通道替代 A5；
- 0.4133 的 Pack Fact Coverage 来自“原文证据 + 少量事实”，不是“可回答率”；
- 若要让 Pack 覆盖表格单元格/邻接值，必须新增受控的 table record 抽取，
  或继续使用 `query_table` / 原文证据，而不是把所有单元格物化为原子。

### 2.3 延迟

- K1 P95 5,000 ms，K0 P95 2,797 ms；
- 同机有本地模型评测任务，绝对值不代表空闲基线；
- K1 的额外开销仍主要来自 pack 组装与证据选择，Task 48 需要分阶段 profiling。

## 三、结论

| 项目 | 结论 |
| --- | --- |
| 无答案识别 | 修正指标后 K1 0.90，仍有 2/20 false support |
| 可答覆盖 | direct facts 5%，Knowledge Pack 暂不能替代 A5 |
| 原文回退 | evidence 平均 7.92 条，回退链路存在 |
| 生产默认 | 继续使用 A5：混合检索 → 原文证据 → 按需读取 |
| Knowledge Pack | 保持按需实验能力，不进入默认链路 |

## 四、复现

```powershell
cd core
python -m benchmarks.knowledge_mode_eval `
  --dataset D:/ShiyuanData/evals/real_world_set.jsonl `
  --json D:/ShiyuanData/evals/baseline_v0_7/final-mode-eval_v0_7.json
```

K2–K5 需要本地/外部模型或 Agent，本机未配置，保留 **untested**。
