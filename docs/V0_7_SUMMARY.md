# SourceLoom v0.7 总结：内嵌式知识智能引擎

> 版本：`0.7`（验证与决策版）  
> 日期：2026-12-01  
> 基线：v0.6.0；保存标签 `v0.7-progress-2026-11-30`，核心功能提交 `1403a0d`  
> 结论：完成现成模型横评、训练数据构造与复核、微调探针、ONNX 部署与内嵌 Provider 门禁验证；**未把未达标模型接入生产链路**。

## 一、这一版做了什么

v0.7 最初包含 Task 43–51 的知识质量工作，随后路线调整为「内嵌式知识智能引擎」，暂停功能扩张，重点回答三个问题：

1. 现成专用模型（mDeBERTa、GLiNER2、UIE、MiniCheck 等）能否直接承担证据核验与知识抽取？
2. 如果不行，合成/独立数据微调是否值得继续？
3. 内嵌模型如何离线加载、分发，并保证未达标时不进入生产？

本版没有恢复 Chat，没有更换数据库，也没有扩大无效知识图谱。默认仍是确定性知识引擎；模型是可选、可关闭、可替换的增强层。

## 二、已完成工作

### 2.1 知识质量与治理（Task 43–51）

- 审计 v0.6 评测口径，解释 A6/A7 下降原因；冻结 K0/K1、A4–A7、F0–F2 口径。
- 建立 Gold Atom 规范与 137 条 `rule_verified` 数据；候选治理 A/B/C/D 分级。
- A 级确定性来源才自动晋升；B 级只允许批量审核；模型/Agent 候选只进候选池。
- 构建独立冻结集：Regression 126 / Dev 120 / Atom 114+23 / Hard No-Answer 24 / Multi-Source 72 / Synthetic 59。
- Knowledge Pack 性能优化：总 P95 6.5 s → 1.58–2.02 s；证据阶段 P95 2.8 s → 46–60 ms；原子 1–3 ms。
- 冻结回归 K0：hit@1 **0.5738**、hit@10 **0.877**、MRR **0.6741**、无答案 **1.0**、P50 793 ms、P95 2,652 ms，与历史基线一致，无召回退化。

### 2.2 现成模型横评（Phase A）

| 模型/任务 | 实测结果 | 结论 |
| --- | --- | --- |
| mDeBERTa-v3-base-mnli-xnli（证据核验，24 条受控） | Acc 0.8333 / F1 0.8182；ONNX fp32 P50 56.7 ms | 可运行，但零样本质量不足 |
| mDeBERTa 真实语料测试 53 对 | P 0.7931 / R 1.0 / F1 0.8846 | 正例是引文复制，指标被抬高；负例仅拒 24/30 |
| GLiNER2.5-multi（分类/实体/关系） | 分类 8/8；实体严格 F1 0.25、近似 0.50；关系 0 | 分类可用，中文零样本抽取不足 |
| PaddleNLP UIE-base（中文实体/关系） | 实体严格 F1 0.4444、近似 0.6667；关系 0；单次 3932 ms | 质量略高于 GLiNER2，但延迟与 Paddle 依赖过重 |
| MiniCheck / NuExtract / Qwen3-4B | 未实测 | 英文专用、CPU 成本高或仅作通用对照，理由已记录 |

关键审计：137 条 Gold Atom 中 **121 条正例与引文完全相同**，测试集独立陈述正例为 **0**；因此真实语料的 Recall/F1 不能证明“核验独立陈述”的能力，只能看负例拒绝。

### 2.3 语义失败与独立 claim 集

- 语义诊断集 17 条：mDeBERTa Acc 0.5882，跨句、过度概括、限定条件错配、阶段倒置出现 0.83–0.997 的高置信误支持。
- 独立预注册 claim 集 44 条（先提交后评测，SHA256 冻结）：基线 Acc 0.7727 / P 0.6897 / R 0.9524 / F1 0.8。
- 结论：零样本 NLI 既会放过错误陈述，也会误拒正确推断，不能作为生产门禁。

### 2.4 Phase C：数据、复核与微调探针

| 实验 | 结果 |
| --- | --- |
| 合成数据 | train 840 / dev 240 / test 120；文档级切分，`premise_overlap` 为空 |
| Synthetic test 零样本 | Acc 0.775 / P 0.6716 / R 0.9 |
| LoRA 探针 100 步（CPU 180.9 s，297k 参数） | 独立 44：0.773 → **0.909**；真实 53 误支持 6 → 5 |
| 前提改写增强（DeepSeek 67/70 篇，840→1644，200 步） | 独立 44：**0.9318 / P 0.9091**；真实 53：**P 0.8519 / FP 4** |
| 未重合 12 条 | 0.75 → 0.8333（两轮均未再提升） |
| 合成 test 120 | 0.775 → 0.95 → **0.9917** |

解读：

- 同模板集合大幅提升，说明模型确实学会模板；真实迁移只有小幅改善（误支持 6→5→4）。
- 未重合子集没有继续提升，瓶颈不是“换词”，而是真实语义/领域覆盖不足。
- 因此继续保留 LoRA 探针线，但**不启动 SourceLoom-KM 正式训练**。

### 2.5 阈值、组合与量化

| 方案 | 结果 |
| --- | --- |
| 阈值校准（开发集选 margin 0.94） | 测试集 P 1.0 / R **0.1304**；独立 44 P 1.0 / R 0.8571 |
| 默认 margin 0 | 测试集 P 0.8214 / R 1.0 / F1 0.902 |
| 规则 + NLI 组合 | 真实测试 P/R/F1 1.0，但属数字/年份构造偏差；独立 44 P 1.0 / R 0.9048 |
| mDeBERTa ONNX 动态 INT8 | Acc 0.375 / F1 0.5455，与 fp32 一致率 0.5417 |
| mDeBERTa ONNX 静态 INT8 + QDQ 校准 | Acc 0.375；概率塌缩 0.673–0.782，最优阈值 F1 0.429 |

结论：**95% 精度只能靠拒绝约 87% 的正确证据换来**，不可用；INT8 动态/静态都不可部署，保留 fp32 ONNX。

### 2.6 DeepSeek Flash 模型复核

- 按用户要求，用火山方舟 `deepseek-v4-1-flash-261017` 复核 84 条队列：独立 44 + 合成抽样 40。
- 完成 **84/84**，0 API 错误；与构造标签一致 **83/84**。
- 唯一分歧 `rev_063`「项目剩余预算 537 万元」：合同金额 860 万、支出 323 万，537 正确；DeepSeek 误判“原文没有预算总额”。
- 标注状态 `llm_verified`，**不是人工 Gold**；不改变 `human_gold` 门禁。

### 2.7 Embedded Provider：门禁、打包与离线验证

- 新增 [`core/shiyuan/embedded.py`](../core/shiyuan/embedded.py)，并接入 `/api/intelligence` 的 `embedded` 状态。
- 生产加载必须同时满足：`quality_status=production`、Precision ≥ 0.95、`human_gold=true`、含 LICENSE、SHA256 校验一致。
- 当前探针包被拒绝：

```text
installed=false
production_ready=false
reason=missing_files:LICENSE;quality_status:experimental;precision_below_0.95;no_human_gold
```

- `load_verifier()` 返回 None，调用方回退确定性能力。
- 已接入 [`knowledge_atoms.py`](../core/shiyuan/knowledge_atoms.py)：生产模型可用且判“不支持”时，原子转 `needs_review` 并记录 `semantic_not_supported`；未就绪时行为不变。
- 打包推理路径：冷加载 **11.96 s**，热推理 P50 **92.9 ms**、P95 105.9 ms，与合并 ONNX 预测一致率 **1.0**。
- 合并导出 ONNX：12.4 s、1,116 MB；PyTorch/ONNX 一致率 **1.0**。
- 分发缺口：LICENSE 缺失、INT8 不可用、1.1 GB 体积与约 1.67 GB RSS 未解决。

## 三、关键决策

| 决策 | 结论 |
| --- | --- |
| 现成模型直接接入生产 | 不接入 |
| 启动 SourceLoom-KM 正式训练 | 暂不启动 |
| 保留 LoRA 探针线 | 保留，用于数据/方法验证 |
| 用阈值换 95% 精度 | 不做 |
| 规则 + NLI 作为生产门禁 | 不做（真实 1.0 是构造偏差） |
| 内嵌 Provider 进入生产链路 | 不允许，门禁拒绝 |
| INT8 量化分发 | 不可用 |

重新开启训练/接入必须同时满足：人工 Gold 复核、独立/真实留出集 Precision ≥ 0.95 且召回可接受、只用公开/合成/授权数据、补齐 LICENSE、ONNX 一致性与离线回退通过。

## 四、关键代码与报告

| 能力 | 位置 |
| --- | --- |
| 内嵌 Provider 门禁/加载 | `core/shiyuan/embedded.py` |
| 语义门禁接入晋升 | `core/shiyuan/knowledge_atoms.py` |
| 候选治理 | `core/shiyuan/knowledge_governance.py` |
| 模型横评 | `core/benchmarks/embedded_models_eval.py` |
| 真实语料证据核验 | `core/benchmarks/evidence_verification_eval.py` |
| GLiNER2 / UIE | `core/benchmarks/gliner_extraction_eval.py`、`uie_extraction_eval.py` |
| 合成数据 | `core/benchmarks/synthetic_claims.py` |
| 独立 claim 集 | `core/benchmarks/independent_claims_eval.py` |
| LoRA 探针 / 合并导出 | `core/benchmarks/nli_lora_probe.py`、`merge_export_lora.py` |
| 阈值校准 | `core/benchmarks/threshold_calibration.py` |
| 复核与 DeepSeek | `core/benchmarks/review_queue.py`、`deepseek_review.py` |
| 前提改写增强 | `core/benchmarks/paraphrase_augment.py` |
| 打包与推理基准 | `core/benchmarks/package_embedded.py`、`embedded_provider_bench.py` |

核心报告：

- [`docs/audit/V0_7_PROGRESS_AUDIT.md`](audit/V0_7_PROGRESS_AUDIT.md)
- [`docs/audit/V0_7_DECISION_RECORD.md`](audit/V0_7_DECISION_RECORD.md)
- [`docs/research/embedded_models_v0_7.md`](research/embedded_models_v0_7.md)
- [`docs/benchmarks/`](benchmarks/) 下的模型、探针、阈值、门禁与复核报告。

## 五、验证

| 项目 | 结果 |
| --- | --- |
| 后端测试 | **418 passed / 3 deselected（共 421，含 KM Phase A 新增测试）** |
| 前端测试 | 本次未复测；v0.6 基线为 17 passed |
| 工作区 | 清洁；核心功能提交 `1403a0d` 已推送 |
| 评测数据 | `D:/ShiyuanData/evals/`（含用户资料，不提交 Git） |
| 模型与适配器 | `D:/ShiyuanData/models/`（含 1.1 GB ONNX 与 LoRA 适配器） |

## 六、明确未完成

- 人工 Gold 仍为 0；DeepSeek 复核不能替代人工确认。
- 真实/独立留出集未达到 95% 精度；未重合子集仍为 0.8333。
- 许可证未补齐；安装包分发与升级未验证。
- Embedded Provider 已接入晋升调用点，但当前无生产模型，实际仍回退确定性。
- INT8 与 1.1 GB 分发体积问题未解决。

## 七、复现入口

```bash
# 合成数据与清单校验
python -m benchmarks.synthetic_claims --out D:/ShiyuanData/evals/synthetic_v0_7 --docs 100
python -m benchmarks.synthetic_claims --out D:/ShiyuanData/evals/synthetic_v0_7 --check

# 独立 claim 集
python -m benchmarks.independent_claims_eval --report docs/benchmarks/independent_claims_v0_7.md

# 前提改写增强 + LoRA 探针 + 合并导出
python -m benchmarks.paraphrase_augment --source D:/ShiyuanData/evals/synthetic_v0_7 --out D:/ShiyuanData/evals/synthetic_v0_7_para
python -m benchmarks.nli_lora_probe --data D:/ShiyuanData/evals/synthetic_v0_7_para --steps 200 --batch 4 --threads 2
python -m benchmarks.merge_export_lora --adapter D:/ShiyuanData/models/adapters/shiyuan_nli_synth_para

# 阈值校准与内嵌门禁
python -m benchmarks.threshold_calibration
python -m benchmarks.package_embedded --model ... --tokenizer-dir ... --out D:/ShiyuanData/models/embedded

# 复核
python -m benchmarks.review_queue --out D:/ShiyuanData/evals/review_v0_7 --csv claims_review_deepseek.csv --check
```

复现时把 `TEMP/TMP` 指向 D 盘；ONNX 量化需要 ASCII 临时目录，否则 `quantize_dynamic` 会报 `model-inferred.onnx` 不存在。
