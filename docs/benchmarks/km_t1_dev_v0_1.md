# SourceLoom-KM 评测（T1 冻结 Encoder / development）

- 模型：`km_t1_freeze_v0_1`（权重已清理，配置见 `t1_metrics.json`）；split：`development`；样本 909；
- 设备：cuda（指标来自训练内评测；权重删除后未重跑 km_eval）

## 总体

| Accuracy | Macro-F1 |
| ---: | ---: |
| 0.8812 | 0.6443 |

## 按领域

| 领域 | Accuracy | Macro-F1 |
| --- | ---: | ---: |
| multi_nli | 0.866 | 0.6482 |
| controlled | 0.7273 | 0.3888 |
| wikipedia | 0.9205 | 0.4718 |

## 混淆矩阵

**multi_nli**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 150, 6, 18, 0
- 7, 159, 9, 0
- 22, 5, 124, 0
- 0, 0, 0, 0

**controlled**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 18, 1, 2, 0
- 5, 14, 4, 0
- 0, 0, 0, 0
- 0, 0, 0, 0

**wikipedia**（标签顺序：['supported', 'contradicted', 'insufficient', 'ambiguous']）

- 182, 0, 10, 0
- 11, 154, 8, 0
- 0, 0, 0, 0
- 0, 0, 0, 0
