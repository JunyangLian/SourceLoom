# Aligner T3 full 128 seed2 dev

- 模型：`D:/ShiyuanData/models/km_a3_full128_s2_v0_1`；split：`development`；样本 1486；耗时 13.8 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8647 | 0.5124 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.9019 | 0.5333 |
| squad_v2 | 0.7973 | 0.449 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 467, 0, 23, 1, 0
- 1, 0, 4, 0, 0
- 59, 0, 376, 1, 0
- 4, 0, 1, 21, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 153, 0, 14, 2, 0
- 1, 0, 0, 0, 0
- 89, 0, 265, 0, 0
- 1, 0, 0, 3, 0
- 0, 0, 0, 0, 0
