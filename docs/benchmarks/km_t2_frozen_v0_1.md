# SourceLoom-KM 评测（T2 LoRA / frozen_test）

- 模型：`D:/ShiyuanData/models/km_t2_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 30.8 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.81 | 0.605 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.81 | 0.605 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 157, 6, 11, 0
- 3, 135, 26, 0
- 17, 32, 113, 0
- 0, 0, 0, 0
