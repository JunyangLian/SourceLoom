# T2-p（等量逐字/近复制）frozen_test

- 模型：`D:/ShiyuanData/models/km_t2p_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 3.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.814 | 0.6078 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.814 | 0.6078 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 156, 7, 11, 0
- 2, 140, 22, 0
- 17, 34, 111, 0
- 0, 0, 0, 0
