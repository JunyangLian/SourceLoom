# SourceLoom-KM 评测（Aligner T2 v3 / development）

- 模型：`D:/ShiyuanData/models/km_a2c_lora_v0_1/merged`；split：`development`；样本 1486；耗时 345.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8439 | 0.471 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8601 | 0.5018 |
| squad_v2 | 0.8144 | 0.3789 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 445, 0, 46, 0, 0
- 2, 0, 3, 0, 0
- 73, 0, 361, 2, 0
- 6, 0, 2, 18, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 153, 0, 16, 0, 0
- 1, 0, 0, 0, 0
- 70, 0, 275, 9, 0
- 1, 0, 1, 2, 0
- 0, 0, 0, 0, 0
