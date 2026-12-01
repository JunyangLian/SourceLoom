# Aligner v3（新 dev 同口径）

- 模型：`D:/ShiyuanData/models/km_a2c_lora_v0_1/merged`；split：`development`；样本 1486；耗时 20.5 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8392 | 0.4699 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| cmrc2018 | 0.8539 | 0.5007 |
| squad_v2 | 0.8125 | 0.3783 |

## 混淆矩阵

**cmrc2018**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 439, 0, 45, 0, 0
- 8, 0, 4, 0, 0
- 73, 0, 361, 2, 0
- 6, 0, 2, 18, 0
- 0, 0, 0, 0, 0

**squad_v2**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 152, 0, 16, 0, 0
- 2, 0, 0, 0, 0
- 70, 0, 275, 9, 0
- 1, 0, 1, 2, 0
- 0, 0, 0, 0, 0
