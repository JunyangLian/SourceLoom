# SourceLoom-KM 评测（MiniLM 蒸馏 / development）

- 模型：`D:/ShiyuanData/models/km_minilm_distill_v0_1`；split：`development`；样本 909；耗时 2.4 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8174 | 0.5766 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.74 | 0.5448 |
| controlled | 0.5909 | 0.2951 |
| wikipedia | 0.9507 | 0.476 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 139, 19, 16, 0
- 16, 157, 2, 0
- 12, 65, 74, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 10, 11, 0, 0
- 6, 16, 1, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 184, 7, 1, 0
- 10, 163, 0, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
