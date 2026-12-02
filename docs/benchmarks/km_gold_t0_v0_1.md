# T0 on human Gold (300)

- 模型：`MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`；split：`frozen_test`；样本 300；耗时 24.6 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.7933 | 0.5973 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| controlled | 0.6591 | 0.4542 |
| multi_nli | 0.7662 | 0.5833 |
| wikipedia | 0.8922 | 0.6215 |

## 混淆矩阵

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 16, 1, 4, 0
- 5, 10, 1, 0
- 2, 2, 3, 0
- 0, 0, 0, 0

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 35, 1, 3, 0
- 2, 30, 2, 0
- 9, 13, 53, 0
- 3, 3, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 45, 0, 1, 0
- 6, 41, 2, 0
- 1, 1, 5, 0
- 0, 0, 0, 0
