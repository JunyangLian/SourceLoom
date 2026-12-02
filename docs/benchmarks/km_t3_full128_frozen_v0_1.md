# T3 full-parameter 128 frozen

- 模型：`D:/ShiyuanData/models/km_t3_full128_v0_1`；split：`frozen_test`；样本 500；耗时 2.8 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.822 | 0.6145 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.822 | 0.6145 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 154, 9, 11, 0
- 2, 141, 21, 0
- 18, 28, 116, 0
- 0, 0, 0, 0
