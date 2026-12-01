# SourceLoom-KM 评测（frozen_test）

- 模型：`D:/ShiyuanData/models/km_t2ps2_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 2.9 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.816 | 0.609 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.816 | 0.609 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 158, 6, 10, 0
- 2, 139, 23, 0
- 18, 33, 111, 0
- 0, 0, 0, 0
