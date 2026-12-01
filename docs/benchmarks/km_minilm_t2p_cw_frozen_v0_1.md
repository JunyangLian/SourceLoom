# SourceLoom-KM 评测（frozen_test）

- 模型：`D:/ShiyuanData/models/km_minilm_verifier_t2p_cw_v0_1`；split：`frozen_test`；样本 500；耗时 1.0 s；
- 设备：cuda

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.686 | 0.513 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| snli | 0.686 | 0.513 |

## 混淆矩阵

**snli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 122, 35, 17, 0
- 9, 129, 26, 0
- 22, 48, 92, 0
- 0, 0, 0, 0
