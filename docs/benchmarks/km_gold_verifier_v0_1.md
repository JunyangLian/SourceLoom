# Verifier 人工 Gold（300 条）：门禁复算

- 数据：`D:/ShiyuanData/evals/km_v0_1/km_gold_verifier.jsonl`（300 条，`split=frozen_test`，`provenance=human_verified`）
- 来源：二轮人工复核 CSV（`outputs/二轮复核/human_gold_review.csv`）；用户确认判定由本人完成，AI 仅协助整理 CSV；
- 标注者：`reviewer_id` 未单独提供，导入时记为 `user_attested_human`（可追溯性弱于实名，后续可替换）；
- 标签分布：supported 106 / contradicted 99 / insufficient 89 / ambiguous 6；
- 与原隐藏标签一致率 0.8567；二轮相对一轮改动 8 条（supported→insufficient 3、contradicted→ambiguous 2、contradicted→insufficient 2、ambiguous→insufficient 1）。

## 四分类指标（0.5 argmax）

| 模型 | Accuracy | Macro-F1 | supported P / R | contradicted P / R | insufficient P / R | ambiguous |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T0 零样本 | 0.7933 | 0.5973 | 0.7742 / 0.9057 | 0.7941 / 0.8182 | 0.8243 / 0.6854 | 0 |
| T2-p | **0.8100** | **0.6046** | 0.7769 / 0.9528 | 0.7895 / 0.9091 | 0.9286 / 0.5843 | 0 |
| ins2 | 0.8033 | 0.6027 | 0.7519 / 0.9434 | 0.7963 / 0.8687 | 0.9322 / 0.6180 | 0 |
| T3（128） | 0.8000 | 0.5991 | 0.7615 / 0.9340 | 0.7909 / 0.8788 | 0.9000 / 0.6067 | 0 |

- ambiguous 6 条全部未被任何模型预测（模型从未见过该类）；
- 四分类 Macro-F1 都在 0.60 左右，T2-p 最高，但相对 T0 仅 +0.007。

## 分领域 Accuracy / Macro-F1

| 领域 | 条数 | T0 | T2-p | ins2 | T3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| controlled（44 条独立 claim） | 44 | 0.6591 / 0.4542 | 0.7273 / 0.3902 | 0.7045 / 0.4310 | 0.7273 / 0.5067 |
| multi_nli | 154 | 0.7662 / 0.5833 | 0.7597 / 0.5809 | 0.7727 / 0.5874 | 0.7468 / 0.5686 |
| wikipedia | 102 | 0.8922 / 0.6215 | 0.9216 / 0.5830 | 0.8922 / 0.4621 | 0.9118 / 0.4723 |

controlled 是最难子集，所有模型 Accuracy 0.66–0.73；wikipedia 仍然偏易。

## 95% 精度门禁（supported 为正类）

阈值来自 development（同分布规则标签），只用于 Gold 复核：

| 模型 | dev 阈值 | Gold P | Gold R | 接受数 | tp / fp | Wilson 低 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T0 | 0.9561 | 0.8365 | 0.8208 | 104 | 87 / 17 | 0.7537 |
| T2-p | 0.9289 | 0.7917 | 0.8962 | 120 | 95 / 25 | 0.7105 |
| ins2 | 0.8708 | 0.7966 | 0.8868 | 118 | 94 / 24 | 0.7152 |
| ins2 | 0.9673 | 0.8411 | 0.8491 | 107 | 90 / 17 | 0.7602 |
| T3 | 0.9256 | 0.8051 | 0.8962 | 118 | 95 / 23 | 0.7245 |
| T3 | 0.9724 | **0.8532** | **0.8774** | 109 | 93 / 16 | 0.7748 |

在 300 条内选 95% 阈值（in-sample，乐观）：

| 模型 | 阈值 | Gold P | Gold R | tp / fp |
| --- | ---: | ---: | ---: | ---: |
| T0 | 0.9989 | 0.9643 | 0.2477 | 27 / 1 |
| T2-p | 0.9980 | 1.0000 | 0.2453 | 26 / 0 |
| ins2 | 0.9946 | 0.9538 | **0.5849** | 62 / 3 |
| T3 | 0.9902 | 0.9524 | **0.5660** | 60 / 3 |

## 混淆矩阵（Gold 300）

T3（128）：

```text
             pred S  pred C  pred I  pred A
gold S          99       3       4       0
gold C          10      87       2       0
gold I          18      17      54       0
gold A           3       3       0       0
```

ins2：

```text
             pred S  pred C  pred I  pred A
gold S         100       3       3       0
gold C          12      86       1       0
gold I          18      16      55       0
gold A           3       3       0       0
```

## 结论

- 人工 Gold 上的 95% 精度只有 **0.79–0.85**（dev 阈值迁移），Wilson 下界 0.71–0.77，**远未达到 0.95**；
- 即使允许在 300 条内挑阈值，最高召回也只有 0.57–0.58（3 个假阳性）；
- T2-p 的四分类 Accuracy 最高（0.8100），但 supported 精度只有 0.7769；T3/ins2 没有实质优势；
- 之前 SNLI frozen 上的 0.95+ 主要来自标签分布与任务难度差异，不能外推到 SourceLoom 专项数据；
- ambiguous 仍为 0 预测；insufficient 召回只有 0.58–0.62，是主要短板；
- 报告：`docs/benchmarks/km_gold_t0_v0_1.md`、`km_gold_t2p_v0_1.md`、
  `km_gold_ins2_v0_1.md`、`km_gold_t3_v0_1.md`。
