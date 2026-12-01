# T2-v（逐字支持增强）frozen_test

- 模型：`D:/ShiyuanData/models/km_t2v_lora_v0_1/merged`；split：`frozen_test`；样本 500；耗时 3.6 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.808 | 0.6039 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.808 | 0.6039 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 152, 10, 12, 0
- 1, 141, 22, 0
- 15, 36, 111, 0
- 0, 0, 0, 0
