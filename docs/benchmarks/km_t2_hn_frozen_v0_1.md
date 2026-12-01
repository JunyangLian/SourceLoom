# SourceLoom-KM 评测（T2-HN 硬负样本 / frozen_test）

- 模型：`D:/ShiyuanData/models/km_t2_hn_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 3.3 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.814 | 0.6078 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.814 | 0.6078 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 157, 7, 10, 0
- 2, 138, 24, 0
- 18, 32, 112, 0
- 0, 0, 0, 0
