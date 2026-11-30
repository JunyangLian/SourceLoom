# 现成专用模型横评：证据核验（Phase A/B）

- 证据对：24 条（中文 19 / 英文 5，含错值、错单位、错时间、否定、阶段错配、相关但无支持）
- 语料为自建受控文本，不含用户资料；模型缓存在本地目录，不随仓库分发。

## 结果

| 方案 | 状态 | Accuracy | Precision | Recall | F1 | P50 ms | P95 ms | 体积 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| deterministic | ok | 0.625 | 0.5 | 1.0 | 0.6667 | — | — | — |
| mDeBERTa XNLI (PyTorch) | ok | 0.8333 | 0.6923 | 1.0 | 0.8182 | 207.6 | 517.2 | — |
| deterministic + mDeBERTa（先拒后判） | ok | 0.875 | 0.75 | 1.0 | 0.8571 | — | — | — |
| mDeBERTa ONNX fp32 | ok | 0.8333 | 0.6923 | 1.0 | 0.8182 | 58.3 | 75.3 | 1116 MB |
| mDeBERTa ONNX 动态 INT8 | ok | 0.375 | 0.375 | 1.0 | 0.5455 | 45.0 | 115.7 | 338 MB |
| mDeBERTa ONNX 静态 INT8 | ok | 0.375 | 0.375 | 1.0 | 0.5455 | 178.3 | 240.8 | 281 MB |

## 失败类别（确定性 vs 组合）

| 类别 | 条数 | 确定性错误 | 组合错误 |
| --- | ---: | ---: | ---: |
| ambiguous_time | 1 | 1 | 1 |
| negation | 2 | 1 | 0 |
| related_only | 1 | 1 | 0 |
| supported | 9 | 0 | 0 |
| unsupported_detail | 1 | 0 | 0 |
| wrong_method | 1 | 1 | 0 |
| wrong_qualifier | 2 | 2 | 0 |
| wrong_stage | 1 | 0 | 0 |
| wrong_time | 2 | 0 | 0 |
| wrong_unit | 1 | 1 | 1 |
| wrong_value | 3 | 2 | 1 |

## ONNX 部署验证

- fp32 体积 1116 MB，P50 58.3 ms；
- INT8 体积 338 MB，P50 45.0 ms，RSS 681.2 MB；
- 逐条一致率：**0.5417**；
- 概率范围：动态 0.632–0.689（fp32 0.000–0.999）；动态阈值扫描最佳 Acc 0.625 / F1 0.1818；
- **负结果**：动态 INT8 明显掉点（全部预测为“受支持”），不能直接部署；静态校准结果见下。

### 静态 INT8 + QDQ 校准

- 校准对：200 条（开发集，避开测试家族）；
- 体积 281 MB，P50 178.3 ms，RSS 757.7 MB；
- Accuracy 0.375 / F1 0.5455；与 fp32 逐条一致率 **0.5417**。
- 概率范围 0.673–0.782；阈值扫描最佳 Acc 0.6667 / F1 0.4286；P50 178.3 ms，反而慢于 fp32 58.3 ms。
- **负结果**：静态 QDQ 与动态量化同样出现概率塌缩（全部判为支持），阈值扫描也无法恢复到可用水平；保留 fp32。

## 说明

- 这是小样本可行性横评，不替代 LLM-AggreFact 等公开基准；
- 同一台机器上并行运行 QLoRA 训练，绝对延迟只作同批比较；
- MiniCheck / NuExtract / UIE / GLiNER2 的权衡见 [`docs/research/embedded_models_v0_7.md`](../research/embedded_models_v0_7.md)，未在本轮实际推理的模型一律标记 untested；
- ONNX 与 INT8 只验证一致性、延迟与体积，最终是否集成由质量收益决定。
