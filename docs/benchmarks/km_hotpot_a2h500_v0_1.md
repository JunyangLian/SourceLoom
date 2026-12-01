# SourceLoom-KM 评测（development）

- 模型：`D:/ShiyuanData/models/km_a2h500_lora_v0_1/merged`；split：`development`；样本 1021；耗时 8.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.6964 | 0.1642 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| hotpot | 0.6964 | 0.1642 |

## 混淆矩阵

**hotpot**（标签顺序：['direct_support', 'partial_support', 'related_only', 'constraint_mismatch', 'uncertain']）

- 0, 0, 0, 0, 0
- 215, 711, 86, 4, 5
- 0, 0, 0, 0, 0
- 0, 0, 0, 0, 0
- 0, 0, 0, 0, 0
