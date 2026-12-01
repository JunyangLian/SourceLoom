# SourceLoom-KM Aligner 排序学习（LTR）

- 模型：`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`；train 2442 组 / dev 567 组；max_length 128；epochs 2；lr 2e-05；pair_weights on（boost，cap 10.0）
- 训练 942.4 s；评测 19.5 s；设备 cpu

| 指标 | 本模型 | 基线（aligner v3 期望分数） |
| --- | ---: | ---: |
| Pairwise Accuracy | 0.9402 | - |
| NDCG@3 | 0.9841 | - |

| 标签对 | 本模型 | 基线 | 对数 |
| --- | ---: | ---: | ---: |
| direct_support>constraint_mismatch | 1.0 | - | 30 |
| direct_support>related_only | 0.9464 | - | 560 |
| partial_support>related_only | 0.6667 | - | 3 |
| related_only>constraint_mismatch | 0.7692 | - | 26 |

## 说明

- 标签序：direct 3 > partial 2 > related 1 > mismatch 0；
- 组内大多数只有 direct/related 两类，mismatch 组仅 127，总体指标需结合分标签对结果看；
- 这是规则标签上的排序评测，不是人工 Gold。
