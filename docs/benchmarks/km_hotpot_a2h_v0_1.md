# SourceLoom-KM 评测（development）

- 模型：`D:/ShiyuanData/models/km_a2h_lora_v0_1/merged`；split：`development`；样本 1021；耗时 8.5 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.9696 | 0.1969 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| hotpot | 0.9696 | 0.1969 |

## 混淆矩阵

**hotpot**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 0, 0, 0, 0, 0
- 15, 990, 16, 0, 0
- 0, 0, 0, 0, 0
- 0, 0, 0, 0, 0
- 0, 0, 0, 0, 0
