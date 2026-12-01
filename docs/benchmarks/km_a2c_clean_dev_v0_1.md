# Aligner v3（剔除跨切分文本重叠后的 dev）

- 模型：`D:/ShiyuanData/models/km_a2c_lora_v0_1/merged`；split：`development`；样本 1476；耗时 162.3 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8428 | 0.4705 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8594 | 0.5016 |
| squad_v2 | 0.8126 | 0.3782 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 441, 0, 46, 0, 0
- 2, 0, 3, 0, 0
- 73, 0, 360, 2, 0
- 6, 0, 2, 18, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 151, 0, 16, 0, 0
- 1, 0, 0, 0, 0
- 70, 0, 272, 9, 0
- 1, 0, 1, 2, 0
- 0, 0, 0, 0, 0
