# SourceLoom-KM 评测（MiniLM 蒸馏 / frozen_test）

- 模型：`D:/ShiyuanData/models/km_minilm_distill_v0_1`；split：`frozen_test`；样本 500；耗时 1.9 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.622 | 0.4437 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.622 | 0.4437 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 131, 38, 5, 0
- 17, 137, 10, 0
- 31, 88, 43, 0
- 0, 0, 0, 0
