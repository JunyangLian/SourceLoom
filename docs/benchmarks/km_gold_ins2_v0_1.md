# ins2 on human Gold (300)

- 模型：`D:/ShiyuanData/models/km_t2p_ins2_lora_v0_1/merged`；split：`frozen_test`；样本 300；耗时 25.2 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8033 | 0.6027 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| controlled | 0.7045 | 0.431 |
| multi_nli | 0.7727 | 0.5874 |
| wikipedia | 0.8922 | 0.4621 |

## 混淆矩阵

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 20, 1, 0, 0
- 6, 10, 0, 0
- 4, 2, 1, 0
- 0, 0, 0, 0

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 34, 2, 3, 0
- 2, 31, 1, 0
- 9, 12, 54, 0
- 3, 3, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 46, 0, 0, 0
- 4, 45, 0, 0
- 5, 2, 0, 0
- 0, 0, 0, 0
