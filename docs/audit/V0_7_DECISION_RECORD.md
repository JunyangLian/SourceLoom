# v0.7 内嵌式知识智能引擎：决策记录（2026-11-30）

> 本页只记录**已经用实验数据闭合**的决策，不作为质量宣传。
> 所有评测集、脚本与复现命令见文末。

## 一、当前决策

| 决策 | 结论 | 依据 |
| --- | --- | --- |
| 现成模型直接接入生产 | **不接入** | 零样本 mDeBERTa 真实语料 Precision 0.7931，独立 44 条 0.6897；语义诊断集 0.5882 |
| 启动 SourceLoom-KM 正式训练 | **暂不启动** | 合成数据 100 步微调仅带来有限真实迁移；模型复核已完成但非人工 Gold；许可证缺失 |
| 继续保留 LoRA 探针线 | **保留** | 独立 44 条 Acc 0.7727→0.9091（前提改写后 0.9318）；真实误支持 6→5→4 |
| 用阈值换 95% 精度 | **不做** | margin 0.94 时真实测试 Recall 0.1304，拒绝约 87% 支持证据 |
| 规则 + NLI 组合作为生产门禁 | **不做** | 真实测试 1.0 是数字/年份负例构造偏差；独立 44 为 P 1.0 / R 0.9048，仍非人工 Gold |
| 内嵌 Provider 进入生产链路 | **不允许** | 质量门禁 `production_ready=false`；`load_verifier()` 返回 None，回退确定性 |
| INT8 量化分发 | **不可用** | 动态 INT8 Acc 0.375；静态 QDQ 概率塌缩，最优阈值 F1 0.429 |

## 二、重新开启训练/接入的条件

必须**同时**满足，缺一不可：

1. 人工复核 84 条队列完成，且结论与构造标签一致率可接受；
2. 在独立/真实留出集上 Precision ≥ 0.95，且 Recall 不低于约定下限；
3. 使用公开、合成或明确授权数据训练；**不得使用用户私人文件**；
4. 补齐模型 `LICENSE`，生成含 SHA256 的 manifest；
5. 合并导出 ONNX 后与 PyTorch 预测一致，并通过离线加载与回退测试。

当前内嵌 Provider 门禁已经把这些条件写成代码：
`core/shiyuan/embedded.py` 会拒绝 experimental、缺许可证、无人工 Gold、
Precision < 0.95 或校验和不一致的包。门禁通过后，`knowledge_atoms.submit`
会在自动晋升前调用模型；模型判“不支持”时原子转 `needs_review`。

## 三、关键实验数据

| 实验 | 结果 | 报告 |
| --- | --- | --- |
| 真实语料证据核验（测试 53 对） | 正例复制引文，指标被抬高；负例拒绝：规则 22/30、NLI 24/30 | [`evidence_verification_v0_7.md`](../benchmarks/evidence_verification_v0_7.md) |
| 语义诊断集 17 条 | NLI Acc 0.5882，高置信误支持跨句/过度概括/条件错配 | [`embedded_models_v0_7.md`](../benchmarks/embedded_models_v0_7.md) |
| 独立预注册 44 条 | 基线 Acc 0.7727 / P 0.6897 | [`independent_claims_v0_7.md`](../benchmarks/independent_claims_v0_7.md) |
| 合成 LoRA 探针 100 步 | 独立 44 0.9091；真实 53 FP 6→5 | [`lora_probe_v0_7.md`](../benchmarks/lora_probe_v0_7.md) |
| 前提改写增强 200 步 | 独立 44 0.9318；真实 53 P 0.8519 / FP 4；未重合仍 0.8333 | [`lora_probe_para_v0_7.md`](../benchmarks/lora_probe_para_v0_7.md) |
| 合并 ONNX | PyTorch/ONNX 一致率 1.0；1,116 MB | [`lora_onnx_v0_7.md`](../benchmarks/lora_onnx_v0_7.md) |
| 阈值校准 | margin 0.94 → 测试 P 1.0 / R 0.1304 | [`threshold_calibration_v0_7.md`](../benchmarks/threshold_calibration_v0_7.md) |
| 内嵌门禁与打包 | `production_ready=false`，原因逐项可查 | [`embedded_gate_v0_7.md`](../benchmarks/embedded_gate_v0_7.md) |
| 打包推理路径 | 冷加载 11.96 s，热 P50 92.9 ms，一致率 1.0 | [`embedded_provider_v0_7.md`](../benchmarks/embedded_provider_v0_7.md) |
| DeepSeek 模型复核 | 84/84，83 条一致，1 条模型算术误判；非人工 Gold | [`deepseek_review_v0_7.md`](../benchmarks/deepseek_review_v0_7.md) |

## 四、复现入口

```bash
# 合成数据与清单校验
python -m benchmarks.synthetic_claims --out D:/ShiyuanData/evals/synthetic_v0_7 --docs 100
python -m benchmarks.synthetic_claims --out D:/ShiyuanData/evals/synthetic_v0_7 --check

# 独立 claim 集（预注册哈希）
python -m benchmarks.independent_claims_eval --report docs/benchmarks/independent_claims_v0_7.md

# LoRA 探针（CPU）与合并导出
python -m benchmarks.nli_lora_probe --steps 100 --batch 4 --threads 2
python -m benchmarks.merge_export_lora --adapter D:/ShiyuanData/models/adapters/shiyuan_nli_synth_probe

# 阈值校准与内嵌门禁
python -m benchmarks.threshold_calibration
python -m benchmarks.package_embedded --model ... --tokenizer-dir ... --out D:/ShiyuanData/models/embedded

# 人工复核
python -m benchmarks.review_queue --check
python -m benchmarks.review_queue --merge D:/ShiyuanData/evals/review_v0_7/reviewed.jsonl
```

## 五、复核结果（2026-12-01）

按用户要求，用火山方舟 `deepseek-v4-1-flash-261017` 对 84 条队列做模型复核：

- 完成 84/84，0 API 错误；
- 与构造标签一致 83/84；唯一不一致为 `rev_063`
  “项目剩余预算为 537 万元”：原文合同金额 860 万、累计支出 323 万，
  537 正确，DeepSeek 误以为原文没有预算总额；
- 标注状态 `llm_verified`，**不是人工 Gold**，不改变 `human_gold` 门禁。

## 六、明确未完成

- 人工 Gold 仍为 0；模型复核不能替代人工确认；
- 真实/独立留出集未达到 95% 精度；
- 许可证未补齐，安装包分发未验证；
- Embedded Provider 已接入 `knowledge_atoms.submit` 的晋升前检查，但当前无
  生产模型，实际仍回退确定性；门禁、加载路径与性能验证已完成。
