# T2 verifier（剔除跨切分文本重叠后的 dev）

- 模型：`D:/ShiyuanData/models/km_t2_lora_v0_1/merged`；split：`development`；样本 905；耗时 97.8 s；
- 设备：cpu

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.9149 | 0.6739 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.8795 | 0.6588 |
| controlled | 0.75 | 0.3882 |
| wikipedia | 0.9835 | 0.4923 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 152, 4, 18, 0
- 7, 157, 9, 0
- 17, 5, 129, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 17, 3, 1, 0
- 5, 16, 2, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 191, 0, 0, 0
- 5, 166, 1, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
