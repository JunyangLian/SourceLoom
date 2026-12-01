# SourceLoom-KM 评测（T1 冻结 Encoder / frozen_test）

- 模型：`D:/ShiyuanData/models/km_t1_freeze_v0_1`；split：`frozen_test`；样本 500；耗时 28.9 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.818 | 0.611 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.818 | 0.611 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 156, 9, 9, 0
- 1, 141, 22, 0
- 16, 34, 112, 0
- 0, 0, 0, 0
