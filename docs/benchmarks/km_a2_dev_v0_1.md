# SourceLoom-KM 评测（Aligner T2 LoRA / development）

- 模型：`D:/ShiyuanData/models/km_a2_lora_v0_1/merged`；split：`development`；样本 1491；耗时 107.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.5681 | 0.2304 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.5168 | 0.1783 |
| squad_v2 | 0.6592 | 0.1589 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 423, 0, 68, 0, 0
- 4, 0, 1, 0, 0
- 366, 0, 70, 0, 0
- 21, 0, 1, 0, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 0, 0, 169, 0, 0
- 0, 0, 1, 0, 0
- 0, 0, 354, 0, 0
- 0, 0, 13, 0, 0
- 0, 0, 0, 0, 0
