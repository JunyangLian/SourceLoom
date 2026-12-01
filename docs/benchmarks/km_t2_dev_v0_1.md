# SourceLoom-KM 评测（T2 LoRA / development）

- 模型：`D:/ShiyuanData/models/km_t2_lora_v0_1/merged`；split：`development`；样本 909；耗时 96.5 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.9153 | 0.6741 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.88 | 0.659 |
| controlled | 0.75 | 0.3882 |
| wikipedia | 0.9836 | 0.4924 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 152, 4, 18, 0
- 7, 159, 9, 0
- 17, 5, 129, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 17, 3, 1, 0
- 5, 16, 2, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 192, 0, 0, 0
- 5, 167, 1, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
