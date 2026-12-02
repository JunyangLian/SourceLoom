# T3-128 HANS

- 模型：`D:/ShiyuanData/models/km_t3_full128_v0_1`；split：`out_of_domain_test`；样本 600；耗时 2.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.5133 | 0.2115 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| hans | 0.5133 | 0.2115 |

## 混淆矩阵

**hans**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 297, 3, 0, 0
- 0, 0, 0, 0
- 169, 120, 11, 0
- 0, 0, 0, 0
