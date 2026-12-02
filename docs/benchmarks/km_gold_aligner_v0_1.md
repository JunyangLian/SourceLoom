# Aligner 人工 Gold（250 条）：五分类复算

- 数据：`D:/ShiyuanData/evals/km_v0_1/km_gold_aligner.jsonl`（250 条，`split=frozen_test`，`provenance=human_verified`）
- 来源：二轮人工复核 CSV（`outputs/二轮复核/human_gold_review_aligner.csv`）；用户确认判定由本人完成，AI 仅协助整理 CSV；
- 标注者记为 `user_attested_human`（未提供实名 `reviewer_id`）；
- 标签分布：direct 100 / related 80 / **constraint_mismatch 53** / **partial 15** / **uncertain 2**；
- 与原隐藏标签一致率 0.824；二轮相对一轮改动 3 条（direct→partial 2、partial→related 1）；
- **限制**：250 条来自 development 子集，行级从 dev 留出，但文档/家族与剩余 dev 重叠，
  模型选择也在 dev 上做过；因此它是 **in-domain 人工复核集**，不是独立冻结集。

## 五分类指标（0.5 argmax）

| seed | Accuracy | Macro-F1 | direct P/R/F1 | related P/R/F1 | mismatch P/R/F1 | partial | uncertain |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.7960 | 0.4807 | 0.7881 / 0.9300 / 0.8532 | 0.7600 / 0.9500 / 0.8444 | 0.9375 / 0.5660 / 0.7059 | 0 | 0 |
| 2 | 0.7720 | 0.4568 | 0.7480 / 0.9500 / 0.8370 | 0.7551 / 0.9250 / 0.8315 | 0.9600 / 0.4528 / 0.6154 | 0 | 0 |

- **partial 与 uncertain 的召回都是 0**：Gold 中 15 条 partial、2 条 uncertain 全部被判成
  direct/related；这是五分类对齐的主要缺口；
- mismatch 精度很高（0.94–0.96），但召回只有 0.45–0.57；Gold 的 mismatch 有 53 条，
  比 dev 的 30 条更全，之前 dev 上的 F1 0.77–0.83 明显偏乐观。

## 分领域（seed1）

| 领域 | 条数 | Accuracy | Macro-F1 | mismatch F1 |
| --- | ---: | ---: | ---: | ---: |
| cmrc2018 | 138 | 0.8478 | 0.5233 | 0.8679 |
| squad_v2 | 112 | 0.7321 | 0.4146 | 0.4375 |

## 混淆矩阵（seed1）

```text
                pred D  pred P  pred R  pred M  pred U
gold direct         93       0       7       0       0
gold partial         8       0       6       1       0
gold related         4       0      76       0       0
gold mismatch       13       0      10      30       0
gold uncertain       0       0       1       1       0
```

seed2：

```text
                pred D  pred P  pred R  pred M  pred U
gold direct         95       0       5       0       0
gold partial         9       0       6       0       0
gold related         6       0      74       0       0
gold mismatch       17       0      12      24       0
gold uncertain       0       0       1       1       0
```

## 结论

- 人工 Gold 上 aligner 总体 Accuracy 0.77–0.80，Macro-F1 0.46–0.48；
- direct/related 可用（F1 0.83–0.85），mismatch 高精度低召回；
- **partial/uncertain 完全不可用**：训练集中只有 30 条 partial、0 条 uncertain，
  dev 也只有 6 条 partial，模型没有学到这两类；
- 之前“全参数 T3 两 seed mismatch F1 0.77/0.83、不再双峰”的结论只在 dev 上成立；
  Gold 上 mismatch F1 回落到 0.71/0.62，说明稀有类仍需更多人工样本与显式约束特征；
- 报告：`docs/benchmarks/km_gold_a3_s1_v0_1.md`、`km_gold_a3_s2_v0_1.md`。
