# Aligner T3 seed2 on human Gold (250)

- 模型：`D:/ShiyuanData/models/km_a3_full128_s2_v0_1`；split：`frozen_test`；样本 250；耗时 22.6 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.772 | 0.4568 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8333 | 0.5132 |
| squad_v2 | 0.6964 | 0.3623 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 50, 0, 3, 0, 0
- 5, 0, 2, 0, 0
- 4, 0, 44, 0, 0
- 5, 0, 3, 21, 0
- 0, 0, 1, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 45, 0, 2, 0, 0
- 4, 0, 4, 0, 0
- 2, 0, 30, 0, 0
- 12, 0, 9, 3, 0
- 0, 0, 0, 1, 0
