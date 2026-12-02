# T2-p on human Gold (300)

- 模型：`D:/ShiyuanData/models/km_t2p_lora_v0_1/merged`；split：`frozen_test`；样本 300；耗时 25.0 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.81 | 0.6046 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| controlled | 0.7273 | 0.3902 |
| multi_nli | 0.7597 | 0.5809 |
| wikipedia | 0.9216 | 0.583 |

## 混淆矩阵

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 20, 1, 0, 0
- 4, 12, 0, 0
- 3, 4, 0, 0
- 0, 0, 0, 0

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 35, 1, 3, 0
- 1, 32, 1, 0
- 11, 14, 50, 0
- 3, 3, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 46, 0, 0, 0
- 3, 46, 0, 0
- 4, 1, 2, 0
- 0, 0, 0, 0
