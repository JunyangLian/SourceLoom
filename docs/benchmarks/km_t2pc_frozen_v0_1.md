# SourceLoom-KM 评测（frozen_test）

- 模型：`D:/ShiyuanData/models/km_t2pc_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 3.3 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.816 | 0.6094 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.816 | 0.6094 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 156, 7, 11, 0
- 1, 140, 23, 0
- 17, 33, 112, 0
- 0, 0, 0, 0
