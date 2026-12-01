# SourceLoom-KM 评测（T0 基线 / frozen_test）

- 模型：`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`；split：`frozen_test`；样本 500；耗时 3.8 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.818 | 0.6114 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.818 | 0.6114 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 155, 6, 13, 0
- 2, 139, 23, 0
- 17, 30, 115, 0
- 0, 0, 0, 0
