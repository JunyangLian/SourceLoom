# SourceLoom-KM 评测（MiniLM 107M 零样本 / development）

- 模型：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`；split：`development`；样本 909；耗时 2.6 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.7448 | 0.5498 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.792 | 0.5935 |
| controlled | 0.5909 | 0.3167 |
| wikipedia | 0.6986 | 0.3555 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 132, 9, 33, 0
- 17, 142, 16, 0
- 14, 15, 122, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 14, 5, 2, 0
- 7, 12, 4, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 170, 6, 16, 0
- 75, 85, 13, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
