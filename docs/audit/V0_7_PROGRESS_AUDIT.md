# v0.7 进度审计与保存点（2026-11-30）

> 背景：v0.7 路线调整为「内嵌式知识智能引擎」，暂停功能扩张，
> 保留并审计已完成的 v0.7 工作，不回滚有效代码。
> 本页是保存点清单；详细逐项记录见
> [`PHASE5_AUDIT.md`](PHASE5_AUDIT.md)。

## 一、保存点

- Git：`main` 分支，保存标签 `v0.7-progress-2026-11-30`；
- 后端测试：**371 passed / 3 deselected（共 374）**；
- 前端测试：17 passed；
- 评测数据与逐题结果保存在 `D:/ShiyuanData/evals/`（含用户资料，不提交 Git）；
- 冻结数据集：`D:/ShiyuanData/evals/frozen_v0_7/`，
  清单 `manifest.json` 记录源/产出 SHA256，`python -m benchmarks.freeze_splits --check` 可校验。

## 二、已完成并有实测数据的工作

| Task | 交付 | 关键结果 |
| --- | --- | --- |
| 43 | 代码/口径审计、冻结基线 | 证明 A6/A7 下降来自评测口径、家族信息丢失、候选预算不一致、原子无对齐、A7 读回不计分 |
| 44 | Gold Atom 规范与开发集 | 137 条 `rule_verified`；Recall 0.0073（表格单元格不物化的设计边界）；人工 Gold 阻塞 |
| 45 | 抽取器能力声明与校验 | 否定/不确定/外部研究跳过；主体绑定、谓词校验；新增 4 测试 |
| 46 | Query–Knowledge Alignment | `direct_support / partial / related / conflicting / mismatch / uncertain`；Pack 状态化 |
| 47 | 无答案识别与困难集 | 受控集 1.0；真实 K1 无答案 0.90、False Support 0.10；A6/A7 无答案 1.0 |
| 48 | Knowledge Pack 性能 | P95 total 6.5 s → 1.58–2.02 s；证据阶段 P95 2.8 s → 46–60 ms；原子 1–3 ms |
| 49 | 独立冻结测试集 | Regression 126 / Dev 120 / Atom 114+23 / 无答案 24 / 合成 59；家族泄露 11、Atom 隔离 0 |
| 50 | 三模式对照 | Standalone 5 项 F1=1.0；Local/External 因 GPU 占用与 HTTP 429 标记 untested |
| 51 | 候选分级治理 | A/B/C/D；误晋升率 0.0；批量通过 20、逐条 20；过期只标记不删除 |

性能优化后冻结回归集 K0：hit@1 **0.5738**、hit@10 **0.877**、MRR **0.6741**、
无答案 **1.0**、P50 793 ms、P95 2,652 ms，与历史基线一致（无召回退化）。

## 三、明确保留的技术决策

- 混合检索 + 原文证据读取仍是默认链路；Knowledge Pack 按需使用，不进入默认；
- 模型/Agent 候选不自动进入正式知识；A 级（确定性来源）才自动晋升；
- 无人工标注时，只使用 `rule_verified` / `llm_verified` 并如实标注，不宣称人工 Gold；
- 评测口径：K1 用 Pack `status`，A6/A7 用 Pack `status`，不复用检索 `strong`；
- 合成无答案题只用于规则回归，不替代独立人工测试。

## 四、已知问题与技术债

| 项 | 现状 | 影响 |
| --- | --- | --- |
| 人工 Gold | 30 条抽检仍为 LLM 预检 | 不能宣称人工 Precision/Recall |
| 多证据 Gold | 开发集 0 题含 ≥2 条 gold_evidence | 多证据问答未覆盖 |
| 本地模型 | Ollama 3B 可达，但 GPU 被训练任务占用，单次 >100 s | Local 模式未完成全量评测 |
| 外部模型 | 智谱 GLM 探测 HTTP 429 | External 模式未完成评测 |
| 模型配置 | `provider=ollama` 但 `base_url` 指向云端 | 设置页表达不一致，需产品修正 |
| 知识覆盖 | 可答题 gold 资产直接事实覆盖约 5% | Pack 事实能力受限，需专用模型/抽取增强 |
| 表格结构 | 单元格/邻接值不物化为原子 | 表格题走 `query_table` / 原文证据 |
| 磁盘 | D 盘约 7.8 GB；**C 盘曾不足 100 MB**，导致 pytest/ORT 临时文件写失败 | 运行测试与量化时把 `TEMP/TMP` 指到仓库 `.tmp`，并先清理空间 |

## 五、暂停与保留范围

- 原 Task 52–58 的「功能扩张」暂停：项目级模型策略编辑、飞轮重设计、
  真实 Agent E2E、规模/增量维护、产品设置完善、最终安装包；
- 其中与后续路线直接相关的部分保留并复用：
  权限/隐私模型（Task 52 的安全边界）、知识治理（Task 51）、
  冻结评测集与 K0/K1/A 口径、性能基线；
- 不恢复 Chat，不更换数据库，不扩大无效知识图谱。

## 六、下一步（新路线 Phase A）

1. 现成专用模型事实核查与横评（GLiNER2、mDeBERTa NLI、MiniCheck、
   NuExtract-2.0-2B、PaddleNLP、tiny-graph-extractor、Qwen 4B 对照）；
2. CPU + ONNX/INT8 部署验证（输出一致性、延迟、内存、离线可用）；
3. 用真实失败案例决定是否启动 SourceLoom-KM 微调。

未经验证的模型不进入生产链路；所有结论以实测数据为准。

## 七、Phase A/B 首轮执行结果（2026-11-30）

- 事实核查完成：GLiNER2 / mDeBERTa XNLI / MiniCheck / NuExtract / UIE /
  tiny-graph-extractor / Qwen3-4B 的参数、语言、许可证与部署形态，
  见 [`embedded_models_v0_7.md`](../research/embedded_models_v0_7.md)；
- 实际推理（24 条中英证据对，自建语料，不含用户资料）：

  | 方案 | Accuracy | F1 | P50 | 体积 |
  | --- | ---: | ---: | ---: | ---: |
  | 逐字规则基线 | 0.625 | 0.667 | — | — |
  | mDeBERTa PyTorch | 0.8333 | 0.8182 | 220.8 ms | 约 1.1 GB |
  | mDeBERTa ONNX fp32 | 0.8333 | 0.8182 | 62.5 ms | 1.1 GB |
  | mDeBERTa ONNX INT8（动态） | 0.375 | 0.5455 | 48.3 ms | 338 MB |

- 部署结论：ONNX fp32 与 PyTorch 同分、约 3.5× 加速，可作为候选分发形态；
  **动态 INT8 是负结果**（全部判为支持、与 fp32 一致率 0.54），
  必须静态量化 + 校准或改用专用核验模型，不能直接部署；
- 决策：暂不启动 SourceLoom-KM 训练。先扩到 100–200 条中文真实失败案例，
  并实际跑 GLiNER2 multi / UIE / MiniCheck；
- 报告：[`embedded_models_v0_7.md`](../benchmarks/embedded_models_v0_7.md)；
- 代码：`core/benchmarks/embedded_models_eval.py` 与
  `core/tests/test_embedded_models_eval.py`（不下载模型也能跑确定性部分）。
