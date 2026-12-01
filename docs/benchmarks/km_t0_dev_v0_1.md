# SourceLoom-KM 评测（T0 基线）

- 模型：`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`；split：`development`；样本 544；耗时 112.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8493 | 0.6356 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| controlled | 0.6364 | 0.3485 |
| multi_nli | 0.868 | 0.6504 |

## 混淆矩阵

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 16, 1, 4, 0
- 7, 12, 4, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 149, 3, 22, 0
- 9, 156, 10, 0
- 18, 4, 129, 0
- 0, 0, 0, 0
