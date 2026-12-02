# T3-128 on human Gold (300)

- 模型：`D:/ShiyuanData/models/km_t3_full128_v0_1`；split：`frozen_test`；样本 300；耗时 25.5 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8 | 0.5991 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| controlled | 0.7273 | 0.5067 |
| multi_nli | 0.7468 | 0.5686 |
| wikipedia | 0.9118 | 0.4723 |

## 混淆矩阵

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 19, 1, 1, 0
- 6, 10, 0, 0
- 2, 2, 3, 0
- 0, 0, 0, 0

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 34, 2, 3, 0
- 2, 30, 2, 0
- 10, 14, 51, 0
- 3, 3, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 46, 0, 0, 0
- 2, 47, 0, 0
- 6, 1, 0, 0
- 0, 0, 0, 0
