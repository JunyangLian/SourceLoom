# Aligner T3 seed1 on human Gold (250)

- 模型：`D:/ShiyuanData/models/km_a3_full128_v0_1`；split：`frozen_test`；样本 250；耗时 22.7 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.796 | 0.4807 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8478 | 0.5233 |
| squad_v2 | 0.7321 | 0.4146 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 49, 0, 4, 0, 0
- 4, 0, 2, 1, 0
- 3, 0, 45, 0, 0
- 3, 0, 3, 23, 0
- 0, 0, 1, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 44, 0, 3, 0, 0
- 4, 0, 4, 0, 0
- 1, 0, 31, 0, 0
- 10, 0, 7, 7, 0
- 0, 0, 0, 1, 0
