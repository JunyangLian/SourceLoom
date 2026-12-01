# SourceLoom-KM 评测（T2-HN 硬负样本 / development）

- 模型：`D:/ShiyuanData/models/km_t2_hn_lora_v0_1/merged`；split：`development`；样本 909；耗时 8.6 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.901 | 0.6605 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.866 | 0.6484 |
| controlled | 0.6364 | 0.3471 |
| wikipedia | 0.9808 | 0.4916 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 150, 5, 19, 0
- 8, 157, 10, 0
- 18, 7, 126, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 18, 1, 2, 0
- 6, 10, 7, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 191, 1, 0, 0
- 4, 167, 2, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
