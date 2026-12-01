# SourceLoom-KM 评测（MiniLM 107M 零样本 / frozen_test）

- 模型：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`；split：`frozen_test`；样本 500；耗时 1.2 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.688 | 0.5137 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.688 | 0.5137 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 132, 27, 15, 0
- 18, 119, 27, 0
- 26, 43, 93, 0
- 0, 0, 0, 0
