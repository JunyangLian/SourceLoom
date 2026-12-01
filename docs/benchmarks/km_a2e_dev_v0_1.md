# Aligner v5（年份移除 partial 增强，checkpoint-380）

- 模型：`D:/ShiyuanData/models/km_a2e2_ckpt380_merged`；split：`development`；样本 1486；耗时 184.7 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.7961 | 0.3224 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8225 | 0.3337 |
| squad_v2 | 0.7481 | 0.2976 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 462, 0, 29, 0, 0
- 4, 0, 1, 0, 0
- 110, 0, 326, 0, 0
- 25, 0, 1, 0, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 153, 0, 16, 0, 0
- 1, 0, 0, 0, 0
- 112, 0, 242, 0, 0
- 4, 0, 0, 0, 0
- 0, 0, 0, 0, 0
