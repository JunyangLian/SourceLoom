# SourceLoom-KM v0.1 Phase A 审计：数据与基础模型

> 日期：2026-12-01  
> 基线：SourceLoom v0.7（提交 `1403a0d`）  
> 目标：为 Verifier / Aligner 选择底座，建立可审计的数据治理与训练入口；不伪造训练结果。

## 一、v0.7 可复用资产

| 资产 | 位置 | 复用方式 |
| --- | --- | --- |
| 知识原子/治理/Pack | `core/shiyuan/knowledge_atoms.py`、`knowledge_governance.py`、`knowledge_pack.py` | 保持 Core 不变，模型只做可选增强 |
| 内嵌 Provider 门禁 | `core/shiyuan/embedded.py` | 继续作为 Experimental/Advisory/Production 门禁 |
| 真实语料 Gold Atom | `D:/ShiyuanData/evals/gold_atoms_dev.jsonl` 等 | 只作评测/失败分析，不训练用户文件 |
| 冻结回归与 K0 | `D:/ShiyuanData/evals/frozen_v0_7/` | 软件级 K0–K5 对照基线 |
| 44 条独立 claim | `core/benchmarks/independent_claims_eval.py` | 降级为 development 诊断，不作最终盲测 |
| mDeBERTa ONNX/LoRA | `D:/ShiyuanData/models/` | 质量基线；1.1 GB，INT8 失败 |

## 二、基础模型审计（实际 config 参数）

| 模型 | 参数(M) | 层/隐藏 | 最大长度 | 许可证 | 结论 |
| --- | ---: | --- | ---: | --- | --- |
| mDeBERTa-v3-base-mnli-xnli | 278.2 | 12/768 | 512 | MIT | 质量基线；体积/RSS 过高 |
| multilingual-MiniLMv2-L6-mnli-xnli | 107.0 | 6/384 | 514 | MIT | 轻量候选；直接替换质量不足 |
| all-MiniLM-L6-v2 | 22.7 | 6/384 | 512 | Apache-2.0 | 嵌入模型，无 NLI 头，仅作检索/蒸馏目标参考 |
| paraphrase-multilingual-MiniLM-L12-v2 | 117.7 | 12/384 | 512 | Apache-2.0 | 嵌入模型，非句对分类 |
| distilbert-base-multilingual-cased | 134.7 | 6/768 | 512 | Apache-2.0 | 可作轻量备选，待 ONNX/质量实测 |
| distilbert-base-uncased | 66.4 | 6/768 | 512 | Apache-2.0 | 英文专用 |
| bert-base-chinese | 102.3 | 12/768 | 512 | Apache-2.0 | 中文备选，待 ONNX/质量实测 |
| cross-encoder/nli-MiniLM2-L6-H768 | 82.1 | 6/768 | 514 | Apache-2.0 | 英文 NLI，中文不适用 |
| cross-encoder/nli-distilroberta-base | 82.1 | 6/768 | 514 | Apache-2.0 | 英文 NLI，中文不适用 |

### 2.1 轻量候选实测（multilingual-MiniLMv2-L6-mnli-xnli）

| 集合 | mDeBERTa 基线 | MiniLM 107M |
| --- | ---: | ---: |
| controlled24 Acc / F1 | 0.7917 / 0.7826 | 0.75 / 0.7273 |
| semantic17 Acc / F1 | 0.6471 / 0.7 | 0.5882 / 0.5333 |
| independent44 Acc / F1 | 0.7727 / 0.8 | 0.6818 / 0.6818 |
| real_test53 Precision | 0.7931（FP 6） | **0.5610（FP 18）** |

资源对比：

| 指标 | mDeBERTa | MiniLM 107M |
| --- | ---: | ---: |
| 参数 | 278.2M | 107.0M |
| ONNX fp32 | 1,116 MB | **428 MB** |
| RSS | 约 1,669 MB | **168.7 MB** |
| ONNX 单对延迟 | 56.7–157 ms | **15.9–49.9 ms** |
| PyTorch/ONNX 一致率 | 1.0 | 1.0 |

结论：

- MiniLM 107M 在体积、内存、延迟上明显更优，但真实语料 Precision 从 0.793 降到 0.561，
  直接替换不可行；
- 两条路线保留：(a) 以 mDeBERTa 为质量底线做 KM 全参数微调；
  (b) 以 MiniLM 107M 为目标做知识蒸馏/全参数微调，验证能否把差距补回来；
- DistilBERT multilingual / bert-base-chinese 待下一步 ONNX 实测，不提前下结论。

## 三、数据现状与缺口

已落地的数据治理工具：`core/benchmarks/km_dataset.py`。

Schema 关键字段：

```text
id, task(verifier|aligner), language, domain, doc_id, family_id,
source, license, split(train|development|frozen_test|out_of_domain_test),
premise, claim, query, label, provenance, annotator, augmented, parent_id
```

已执行：

- 44 条独立 claim 导入为 **development 诊断集**（`rule_verified`，21 supported / 23 contradicted）；
- 公开数据首批：MultiNLI 4,000 train + 500 dev（CC BY 3.0），SNLI 500 frozen test（CC BY-SA 4.0），
  标签来自原始人工标注，记为 `human_verified`；
- 中文维基公开文档 1,200 个 passage（145 个家族，CC BY-SA 4.0），DeepSeek Flash 生成
  2,040 条 Verifier claim（`llm_verified`），见 3.2；
- 合并后 **7,084 条**：train 5,675 / development 909 / frozen_test 500；
- 文档级切分检查：doc/family 泄漏 0；
- 冻结测试强制 `human_verified`；增强样本只允许进 train；
- 生成人工复核 CSV（不含模型标签）。

当前缺口（Phase A 未完全达标）：

| 项目 | 现状 | 目标 |
| --- | ---: | ---: |
| train | 5,675（4,000 human + 1,675 llm_verified） | ≈5,000 起（数量已达标，质量待验证） |
| development | 909（500 英文 + 44 中文诊断 + 365 中文维基） | 数百 |
| frozen_test | 500（英文 SNLI） | 200–400 human_verified |
| out_of_domain_test | 0 | 单独领域 |
| human_verified | 5,000（原始数据人工标签） | 200–400 SourceLoom 专项人工 Gold |
| aligner 数据 | 0 | 与 verifier 同量级 |
| 中文/领域数据 | 2,084 条，仅 wikipedia 一个领域 | 真实中文/科研/金融/合同/技术文档 |

说明：frozen_test 的 500 条是 SNLI 原始人工标签，不是 SourceLoom 专项人工复核；
不能替代最终 200–400 条领域人工 Gold。

### 3.1 T0 基线（mDeBERTa，原生 3 类 NLI 头）

| 集合 | Accuracy | Macro-F1 | 备注 |
| --- | ---: | ---: | --- |
| frozen_test（SNLI 500） | 0.818 | 0.6114 | 3 类；ambiguous 未出现 |
| development（909） | 0.868 | 0.6364 | MultiNLI 0.868；中文诊断 0.6364；维基 0.8959 |

补充：development 在合并中文维基 claim 后重新评测（原 544 条时 Acc 0.8493 / F1 0.6356），
frozen_test 未变动，指标保持。维基子集 Acc 虽高，但 Macro-F1 仅 0.4609，且样本只含
supported/contradicted 两类，说明 LLM 生成的“改一个事实”对通用 NLI 模型偏容易，
不能代表真实业务难度。

报告：`docs/benchmarks/km_t0_frozen_v0_1.md`、`km_t0_dev_v0_1.md`。

### 3.2 中文维基语料管线（`km_import_zhwiki` + `km_generate_zh_claims`）

数据来源：`wikimedia/wikipedia` `20231101.zh` 流式读取，不下载整站，不涉及用户文件。

处理规则：

- 正文压平空白后按句号/分号切段，每段 300–1200 字、至少 2 个数字；
- 同一篇文章的所有 passage 共享 `family_id` 与 split（按文章 id 哈希 80/20），避免家族泄漏；
- DeepSeek Flash 每篇生成 supported（必须换词改写，禁止照抄或只做繁简转换）与
  contradicted（只改一个事实，措辞贴近原文）各至少 1 条；
- 规则校验：quote 必须是原文连续子串、正例数字必须在 quote 内、正例相似度 >0.85 判为
  近复制、负例必须存在 2 字以上实质差异或数字变化、quote 必须含中文；
- 全部记为 `provenance=llm_verified`，不冒充人工 Gold，只进入 train/development。

产出（2026-12-01）：

| 项目 | 数值 |
| --- | ---: |
| passage / 家族 | 1,200 / 145 |
| 生成 claim | 2,040（supported 1,089 / contradicted 951） |
| 覆盖文档 | 1,131 / 1,200 |
| 传输失败文档 | 50 |
| 主要拒绝原因 | negative_too_weak 132、quote 非中文/过短 100、negative_too_far 47、近复制 37 |

已知限制：

- 单篇单批调用（`--batch 1 --workers 4`）约 1.5 小时完成；批大小 2 时出现空响应，
  已改为逐篇调用；
- 维基 claim 对 mDeBERTa 偏容易（dev Acc 0.8959），只能补充中文覆盖，
  不能当作困难负样本或验收集；
- 未覆盖 insufficient / ambiguous 两类中文样本，需要后续用检索错配构造。
注意：第一次评测误把 3 类头覆盖成随机 4 类，Acc 0.328 已作废，重新按原生标签映射后得到上表。

数据来源计划：

- 公开且许可允许的真实文档（CC BY / CC0 / Apache-2.0 等）；
- 公开 NLI / 事实核验 / 信息抽取 / 排序数据（逐项核对训练与商用条款）；
- SourceLoom 真实失败案例的**模式**（不训练用户私人文件）；
- 确定性困难负样本与外部模型辅助标注（`llm_verified`，不冒充人工）；
- 200–400 条人工 Gold 冻结测试。

## 四、Phase A 任务状态

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| 复用资产审计 | 完成 | 本文第一节 |
| 基础模型 config/许可证审计 | 完成 | `docs/benchmarks/km_model_probe_v0_1.md` |
| 轻量候选实测 | 完成（1 个） | `docs/benchmarks/km_candidate_v0_1.md` |
| 数据 schema/切分/清单 | 完成 | `core/benchmarks/km_dataset.py`、`docs/benchmarks/km_data_v0_1.md` |
| 44 条降级开发诊断 | 完成 | `D:/ShiyuanData/evals/km_v0_1/seed.jsonl` |
| 首批训练数据 | 完成（train 5,675；含 5,000 human_verified） | `docs/benchmarks/km_data_v0_1.md` |
| 中文/领域训练数据 | 部分完成（中文 2,084 条，仅 wikipedia 领域） | `km_import_zhwiki.py`、`km_generate_zh_claims.py` |
| 200–400 专项人工 Gold | 未完成 | SNLI 原始标签不能替代 |
| Aligner 数据 | 未完成 | 需真实查询/候选排序样本 |
| T0 基线 | 完成 | `km_t0_frozen_v0_1.md`、`km_t0_dev_v0_1.md` |
| Colab 全参数训练 | 入口已交付；2 步 smoke 通过，正式训练未运行 | `km_train.py`、`km_v0_1_phase_b_colab.md` |

## 五、Phase B 计划（数据达标后执行）

1. 用同一数据划分训练 T0–T3：原模型、冻结 Encoder、LoRA、全参数；
2. Verifier 四分类：supported / contradicted / insufficient / ambiguous；
3. Aligner 五分类 + 排序分数：direct / partial / related / constraint_mismatch / uncertain；
4. 先独立训练，再比较共享 Encoder 是否负迁移；
5. 只在开发集调阈值；frozen_test 只做最终验收；
6. 记录参数、数据版本、超参数、种子、设备、步数与耗时；
7. 交付可直接在 Colab 运行的脚本/Notebook；无法运行时如实标注。

Phase B 入口已交付：

- `core/benchmarks/km_train.py`：T1 冻结 / T2 LoRA / T3 全参数，输出 metrics、checkpoint、可选 ONNX；
- `core/benchmarks/km_eval.py`：T0 与训练后统一评测，自动映射原生 3 类/微调 4 类头；
- `docs/research/km_v0_1_phase_b_colab.md`：Colab 环境、数据、T0–T3 命令与记录要求；
- 本地 smoke：16 train / 8 dev、CPU、冻结 Encoder、2 步跑通；**smoke 指标不作为训练效果**。
- 正式 T3 全参数训练尚未运行（本地 GPU 被 GRPO 占用；等待 Colab 或空闲 GPU）。

## 六、风险

- **模板过拟合**：v0.7 合成 test 0.99 但真实 P 0.85，不能继续扩大同模板数据；
- **LLM 生成偏易**：维基 claim 以“改写正例 + 改一个事实的负例”为主，dev Acc 0.8959，
  说明难度低于真实业务；只能补中文覆盖，不能当作困难负样本或验收依据；
- **许可证**：公开数据集需逐项核对商用条款，XNLI/OCNLI 等非商用数据不能直接进入产品训练；
- **用户数据**：未经授权不得上传 Colab/外部模型/公共仓库；
- **部署**：INT8 已失败，1.1 GB fp32 与 1.67 GB RSS 不满足 300 MB/8 GB 目标；
- **人工 Gold**：DeepSeek 复核只是 `llm_verified`，不能替代人工测试集。

## 七、结论

Phase A 已建立可审计的数据与模型入口：verifier 数据量达到 7,084 条（train 5,675），
中文覆盖从 44 条扩到 2,084 条，但**人工 Gold、Aligner 数据和轻量部署仍未达标**，
域外/困难负样本仍缺。下一步优先补 Aligner 数据与 200–400 条人工冻结测试集，
再进入 Colab 全参数训练。
