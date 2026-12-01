# v0.7 进度审计与保存点（2026-11-30）

> 背景：v0.7 路线调整为「内嵌式知识智能引擎」，暂停功能扩张，
> 保留并审计已完成的 v0.7 工作，不回滚有效代码。
> 本页是保存点清单；详细逐项记录见
> [`PHASE5_AUDIT.md`](PHASE5_AUDIT.md)；决策与重开条件见
> [`V0_7_DECISION_RECORD.md`](V0_7_DECISION_RECORD.md)。

## 一、保存点

- Git：`main` 分支，保存标签 `v0.7-progress-2026-11-30`；
- 后端测试：**407 passed / 3 deselected（共 410）**；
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
  | mDeBERTa PyTorch | 0.8333 | 0.8182 | 199.3 ms | 约 1.1 GB |
  | 确定性 + mDeBERTa | **0.875** | **0.8571** | — | — |
  | mDeBERTa ONNX fp32 | 0.8333 | 0.8182 | 56.7 ms | 1.1 GB |
  | mDeBERTa ONNX INT8（动态） | 0.375 | 0.5455 | 38.9 ms | 338 MB |
  | mDeBERTa ONNX INT8（静态 QDQ + 200 条校准） | 0.375 | 0.5455 | 178.3 ms | 281 MB |

- 部署结论：ONNX fp32 与 PyTorch 同分、约 3.5× 加速，可作为候选分发形态；
  **动态 INT8 是负结果**（全部判为支持、与 fp32 一致率 0.54）；
  **静态 QDQ + 200 条开发集校准同样是负结果**：概率塌缩到 0.67–0.78，
  阈值扫描最优 F1 仅 0.429，且 P50 178 ms 慢于 fp32 的 58 ms；
  结论是当前 DeBERTa NLI 只能保留 fp32，或换更小的专用核验模型；
- 语义型诊断集（17 条，后补，非独立测试集）：逐字 0.647、mDeBERTa 0.588、
  组合 0.647（召回降到 0.571）；零样本 NLI 对跨句拼接、过度概括、限定条件错配、
  阶段倒置给出 0.83–0.997 的高置信误支持，同时误拒“雄性比雌性多”
  “指标逐年增加”等支持型陈述；既不能做生产门禁，也不适合做兜底；
- 独立预注册 claim 集（44 条，先提交 `ca0f0d5` 再跑）：逐字 0.6591、
  mDeBERTa 0.7273、组合 0.7727；NLI 精度仅 0.6957，7 个负例高置信误支持、
  5 个正例误拒，组合仍漏 5 个负例；
- 决策：零样本现成模型不能达到 95% 证据核验目标，暂不接入；
  微调在原理上有必要，但 44 条独立数据不足，先扩充并人工复核，暂不启动训练；
- Phase C 合成数据：840/240/120（按文档切分、无泄漏、清单可校验）；
  零样本 test 120 条：逐字 0.5833、mDeBERTa 0.775（P 0.6716）、组合 0.75；
  `plan_vs_actual` 10/10、`entity_swap` 5/5、`wrong_action` 5/5 误支持，
  `supported_arithmetic` 5/10 误拒；合成模板只作训练增强，不作评测集；
  微调暂缓：缺人工复核，4 GB GPU 被 GRPO 占用；
  模型 1.1 GB；离线加载通过，但缓存快照缺少 `LICENSE`，分发前必须补齐；
  8 GB 内存机器只能作为可选组件懒加载；
- 前提改写增强（DeepSeek 改写 67/70 篇前提，样本 840→1644，训练 200 步）：
  独立 44 0.9091→0.9318，未重合 12 条仍 0.8333，真实 53 误支持 5→4、
  Precision 0.8214→0.8519；数据多样性有小幅收益，但仍远低于 95%；
- LoRA 探针（合成 100 步，CPU 180.9 s，297k 参数）：合成 test 0.775→0.95，
  独立 44 0.773→0.909（其中句式重合 32 条 0.781→0.938，未重合 12 条
  0.75→0.833），真实 test 53 误支持 6→5、Precision 0.793→0.821；
  同模板提升明显、真实迁移有限，方向可行但仍远低于 95%；
  不启动正式训练、不接入生产，真实语料只评测不训练；
- LoRA 合并导出 ONNX：12.4 s、1,116 MB，PyTorch/ONNX 预测一致率 1.0
  （独立 44 0.9091、真实 53 Precision 0.8214）；部署链路成立，
  但真实精度未达 95%，仍不得接入生产；
- 阈值校准（开发集选、测试集验）：margin 0.94 时测试集 Precision 1.0 但
  Recall 0.1304（默认 margin 0 时 P 0.8214 / R 1.0）；独立 44 为 P 1.0 /
  R 0.8571；95% 精度只能靠拒绝约 87% 支持证据换来，不可用；
- 规则 + NLI 组合在真实测试 53 上 P/R/F1 均为 1.0，但这是负例构造偏差
  （数字/年份改写）+ 正例复制，不能作为证据；独立 44 为 P 1.0 / R 0.9048；
- 内嵌 Provider 门禁：`core/shiyuan/embedded.py` 接入 `/api/intelligence`；
  生产要求 production + Precision ≥ 0.95 + 人工 Gold + LICENSE + 校验和。
  当前探针模型打包后 `production_ready=false`（缺 LICENSE、experimental、
  Precision 0.8214、无人工 Gold），`load_verifier()` 不加载，回退确定性；
  已接入 `knowledge_atoms.submit`：生产模型判不支持时转 `needs_review`；
  打包推理路径冷加载 11.96 s、热 P50 92.9 ms，与合并 ONNX 一致率 1.0；
- 复核队列：`D:/ShiyuanData/evals/review_v0_7/claims_review.csv`
  （独立 44 + 合成抽样 40，共 84）；已用 DeepSeek Flash 完成模型复核 84/84，
  83 条与构造一致；唯一分歧 `rev_063` 是模型算术错误（860−323=537 正确）；
  标注为 `llm_verified`，**不是人工 Gold**，`human_gold` 门禁仍未满足；
- 工具注意：`onnxruntime.quantization.quantize_dynamic` 在含中文的临时目录下
  会报 `model-inferred.onnx` 不存在；量化时把 `TEMP/TMP` 指到 ASCII 路径
  （如 `D:/ShiyuanData/tmp`），其余测试仍可用仓库 `.tmp`；
- 真实语料复测（137 条 Gold Atom，测试 53 对，文档家族隔离）：

  | 方案 | Accuracy | Precision | Recall | F1 |
  | --- | ---: | ---: | ---: | ---: |
  | 逐字规则 | 0.8491 | 0.7419 | 1.0 | 0.8519 |
  | mDeBERTa ONNX | 0.8868 | 0.7931 | 1.0 | 0.8846 |
  | 确定性 + NLI 组合 | 1.0 | 1.0 | 1.0 | （构造偏差） |

- 阈值 0.7/0.8/0.9 时 mDeBERTa 精度 0.895/0.917/1.0，召回 0.739/0.478/0.304；
  **没有单一阈值同时达到 95% 精度与可接受召回**；
- **证据核验构造缺陷（本轮审计发现）**：Gold Atom 的 `source_excerpt` 直接取自引文，
  121/137 正例与引文完全相同，测试集独立陈述正例为 0；recall=1.0 / F1≈0.85
  只能说明模型能识别同一段文字，不能证明核验独立陈述的能力。
  有效信号只有负例拒绝：逐字 22/30、mDeBERTa 24/30、组合 30/30；
- 组合策略 1.0 是负例构造偏差（负例都由数值/年份改写），不能作为生产可用性证据；
- GLiNER2 `gliner2.5-multi-v1`（287M，CPU）实测：
  - 文档分类 8/8 正确，P50 186 ms；
  - 实体抽取严格 span F1 0.25、包含近似 F1 0.50；关系抽取 F1 0.0（返回空）；
  - 中文零样本抽取不足，分类可先用；
- UIE `uie-base`（约 118M，CPU，PaddlePaddle 2.6.2）实测：
  - 实体严格 F1 0.444、包含近似 F1 0.667，单次 3932 ms；
  - 关系 `使用` 在两版 schema 下均未命中；
  - 实体覆盖略优于 GLiNER2，但延迟约 10 倍、Paddle 依赖重（缓存 0.9 GB），
    暂不作为内嵌候选；
- 模型与 venv 全部放在 D 盘（`D:/ShiyuanData/models`、`data/venvs/embedded`），
  清理了 C 盘重复的 mDeBERTa 缓存与失败的 INT8 文件；
- 磁盘清理：C 盘可用从 1.4 GB 提升到约 7.0 GB，删除 C 盘重复的
  Qwen2.5-Coder-1.5B 缓存（2.0 GB，完整权重已在 `D:/models`）与遗留的
  3.8 GB 基准临时库（`%TEMP%/shiyuan-bench-*`）；后续测试/量化仍把 `TEMP/TMP` 指到 D 盘；
- 决策：暂不启动 SourceLoom-KM 训练，也不把 mDeBERTa 接入生产门禁。
  下一步先构造人工/独立标注的语义型负例（限定条件、跨句、同义改写），
  再决定是否微调知识核验模型；GLiNER2/UIE 已跑完，还缺 MiniCheck；
- 报告：[`embedded_models_v0_7.md`](../benchmarks/embedded_models_v0_7.md)、
  [`evidence_verification_v0_7.md`](../benchmarks/evidence_verification_v0_7.md)；
- 代码：`core/benchmarks/embedded_models_eval.py` 与
  `core/tests/test_embedded_models_eval.py`（不下载模型也能跑确定性部分）。
