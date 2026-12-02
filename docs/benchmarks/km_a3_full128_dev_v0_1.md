# Aligner T3 full 128 seed1 dev

- 模型：`D:/ShiyuanData/models/km_a3_full128_v0_1`；split：`development`；样本 1486；耗时 14.1 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8863 | 0.5106 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.9134 | 0.55 |
| squad_v2 | 0.8371 | 0.4142 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 461, 0, 30, 0, 0
- 1, 0, 4, 0, 0
- 44, 0, 391, 1, 0
- 2, 0, 1, 23, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 149, 0, 18, 2, 0
- 1, 0, 0, 0, 0
- 55, 0, 289, 10, 0
- 0, 0, 0, 4, 0
- 0, 0, 0, 0, 0
