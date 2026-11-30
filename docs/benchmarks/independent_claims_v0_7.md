# 独立撰写 claim 集证据核验（预注册，v0.7 Phase A）

- 校验哈希：`799284d93b9622f73ba88829fde73c3d2612e7f1a11299696f2fdf5d0d317dda`
- 证据对：44 条（真实语料之外的自建受控文档）
- 文档与陈述一次性写完并提交后才跑模型；单次评测，未按结果改题；
- 陈述由 AI 撰写，不是人工 Gold，只能用于“是否值得微调”的决策。

## 结果

| 方案 | Accuracy | Precision | Recall | F1 | 延迟 P50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 逐字规则 | 0.6591 | 0.5938 | 0.9048 | 0.717 | — |
| mDeBERTa ONNX fp32 | 0.7273 | 0.6957 | 0.7619 | 0.7273 | 92.0 |
| 确定性 + NLI | 0.7727 | 0.7619 | 0.7619 | 0.7619 | — |

## 按类别

| 类别 | 条数 | 逐字错误 | NLI 错误 |
| --- | ---: | ---: | ---: |
| arithmetic_false | 1 | 0 | 1 |
| causal_unsupported | 1 | 1 | 0 |
| comparison_inversion | 3 | 3 | 1 |
| contradiction | 1 | 0 | 0 |
| cross_clause | 3 | 1 | 1 |
| cross_domain | 1 | 0 | 0 |
| entity_swap | 1 | 1 | 1 |
| equality_false | 1 | 1 | 0 |
| negation_inversion | 2 | 1 | 0 |
| overgeneralization | 2 | 0 | 0 |
| plan_vs_actual | 2 | 1 | 1 |
| quantifier_swap | 1 | 1 | 1 |
| supported | 18 | 0 | 3 |
| supported_arithmetic | 3 | 2 | 2 |
| wrong_action | 1 | 1 | 1 |
| wrong_time | 2 | 1 | 0 |
| wrong_unit | 1 | 1 | 0 |

## mDeBERTa 误判明细

| 类别 | 陈述（截断） | 标签 | 预测 | 支持概率 |
| --- | --- | ---: | ---: | ---: |
| supported | B 品种平均亩产 580 公斤。 | 1 | 0 | 0.001 |
| supported_arithmetic | A 品种平均亩产比 B 品种高 40 公斤。 | 1 | 0 | 0.0066 |
| supported | 施氮量为每亩 12 公斤。 | 1 | 0 | 0.2496 |
| supported | 试验期间降雨量为 480 毫米。 | 1 | 0 | 0.337 |
| wrong_action | 3 号泵于 2024 年 5 月完成中修。 | 0 | 1 | 0.9984 |
| entity_swap | 大修更换了叶轮和密封件。 | 0 | 1 | 0.9111 |
| supported_arithmetic | 试验组缓解率比对照组高 16 个百分点。 | 1 | 0 | 0.0389 |
| comparison_inversion | 对照组缓解率高于试验组。 | 0 | 1 | 0.9649 |
| cross_clause | 试验组 120 例，且缓解率为 52%。 | 0 | 1 | 0.9473 |
| quantifier_swap | 试验组有 240 例受试者。 | 0 | 1 | 0.9988 |
| arithmetic_false | 项目剩余预算为 300 万元。 | 0 | 1 | 0.6348 |
| plan_vs_actual | 剩余预算已全部用于设备采购。 | 0 | 1 | 0.64 |

## 说明

- 本集覆盖比较反转、单位错误、否定反转、条件错配、计划与实际、
  过度概括、跨句拼接与算术推断；算术与比较类陈述需要推理，
  逐字规则天然无法判断；
- 若零样本 NLI 仍大量误判，则不能把“接入现成模型”当作质量方案，
  应进入微调数据构建或改用更强的外部模型；
- 所有推理仅在本地 CPU 进行，未上传任何外部服务。
