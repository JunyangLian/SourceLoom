# 论文检索排序：问题–片段打分（独立实验）

数据：`paper_pilot --command pairs` 从 **43 篇非试点论文**生成，每条 1 正例 +
1–2 个同篇困难负例（同一指标不同数值 / 同篇其它数值片段）；按论文家族切分。

| split | 对数 | 论文家族 |
| --- | ---: | --- |
| train | 52 | 60% |
| dev | 16 | 20% |
| test | 18 | 20% |

训练：`microsoft/MiniLM-L12-H384-uncased`，3 epoch，batch 4 × grad-accum 2，
lr 3e-5，max_length 256，RTX 3050 Ti 4 GB，**20.7 s**；checkpoint 由 dev MRR 选择。
基线是同一条命令里“训练前的同一个模型”在同一候选集上的打分，因此差值只反映微调。

| 指标 | 训练前（baseline） | 训练后（best） | 变化 |
| --- | ---: | ---: | ---: |
| dev MRR | 0.8667 | **0.9667** | +0.1000 |
| dev pairwise acc | 0.7500 | **0.9375** | +0.1875 |
| test MRR | 0.8889 | **0.9167** | +0.0278 |
| test pairwise acc | 0.7778 | **0.8333** | +0.0556 |

- dev 15 组、test 18 组，样本很小；test 上 +2.8 pt MRR 只能当方向性信号；
- 基线本身已经很高（0.89），因为正例就是含答案的原片段、负例来自同一论文，
  这道题比真实检索容易，**不能把 0.92 当成端到端检索质量**；
- 与“科研增强”的收益（Recall@5 0.628→0.651、答案 0.488→0.547）分开报告：
  两者作用在不同环节，不能相加。

## 与端到端瓶颈的关系

端到端评测里，正确证据已进入候选但排得太靠后的只有 **3/86（3.5%）**，
候选完全没召回的占 **29/86（34%）**。因此：

- 排序微调**不是**当前主线；先修召回（尤其是表格/数值片段）与读数；
- 排序实验保留代码与 Notebook，等召回把候选命中率提上去后，再用同一套题复测，
  那时排序收益才有可测量的空间。

## 复跑

```bash
cd core
python -m benchmarks.paper_pilot --command pairs --data <WORK> --pilot 30 \
  --pairs <WORK>/pairs.jsonl
python -m benchmarks.paper_rank --pairs <WORK>/pairs.jsonl \
  --model microsoft/MiniLM-L12-H384-uncased --output <WORK>/rank \
  --epochs 3 --batch 4 --grad-accum 2 --lr 3e-5 --max-length 256
```

`metrics.json` 同时保存 `baseline_dev/baseline_test` 与训练后 `dev/test`，
便于在同一候选集上做前后对照。
