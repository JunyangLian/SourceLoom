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
- 公开 QA 数据构造 7,489 条 Aligner 样本（CMRC2018 + SQuAD2，CC BY-SA 4.0，
  `rule_verified`），见 3.3；
- 合并后 **14,573 条**：verifier 7,084（train 5,675 / dev 909 / frozen 500）、
  aligner 7,489（train 6,003 / dev 1,486）；
- 文档级切分检查：doc/family 泄漏 0；文本级 40 字 shingle 检查发现 dev 14 行跨来源重叠
  （影响 <0.0012，见 3.6），frozen 0；
- 冻结测试强制 `human_verified`；增强样本只允许进 train；
- 生成人工复核 CSV（不含模型标签）。

当前缺口（Phase A 未完全达标）：

| 项目 | 现状 | 目标 |
| --- | ---: | ---: |
| verifier train | 5,675（4,000 human + 1,675 llm_verified） | ≈5,000 起（数量已达标，质量待验证） |
| verifier development | 909（500 英文 + 44 中文诊断 + 365 中文维基） | 数百 |
| verifier frozen_test | 500（英文 SNLI） | 200–400 human_verified |
| verifier ambiguous | 0（train / dev / frozen 均无） | 需要可判定的歧义样本；否则 4 类 Macro-F1 实际把空类记 0 |
| aligner 数据 | 7,489（4 类；partial 30 / mismatch 182 偏少） | 五类均衡，与 verifier 同量级 |
| aligner frozen_test | 0 | 200+ 人工 Gold |
| out_of_domain_test | 0 | 单独领域 |
| human_verified | 5,000（原始数据人工标签） | 200–400 SourceLoom 专项人工 Gold |
| 中文/领域数据 | 6,798 条，wikipedia/cmrc2018 两个领域 | 真实中文/科研/金融/合同/技术文档 |

说明：`ambiguous` 全为 0，意味着模型从未见过也不可能预测该类；报告里的 4 类
Macro-F1（如 T2 的 0.6741）已经把空类按 0 计入，不应解读为模型能力。

frozen_test 的 500 条是 SNLI 原始人工标签，不是 SourceLoom 专项人工复核；
不能替代最终 200–400 条领域人工 Gold。

### 3.1 T0 基线（mDeBERTa，原生 3 类 NLI 头）

| 集合 | Accuracy | Macro-F1 | 备注 |
| --- | ---: | ---: | --- |
| frozen_test（SNLI 500） | 0.818 | 0.6114 | 3 类；ambiguous 未出现 |
| development（909） | 0.868 | 0.6364 | MultiNLI 0.868；中文诊断 0.6364；维基 0.8959 |

补充：development 在合并中文维基 claim 后重新评测（原 544 条时 Acc 0.8493 / F1 0.6356），
frozen_test 未变动，指标保持。维基子集 Acc 虽高，但 Macro-F1 仅 0.4609，且样本只含
supported/contradicted 两类，说明 LLM 生成的“改一个事实”对通用 NLI 模型偏容易，
不能代表真实业务难度。注意：第一次评测误把 3 类头覆盖成随机 4 类，Acc 0.328 已作废，
重新按原生标签映射后得到上表。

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

### 3.3 Aligner 数据（`km_import_qa_aligner`）

数据来源（均为 CC BY-SA 4.0，人工问题与答案）：

- `hfl/cmrc2018`：中文维基段落 + 人工问题（train 10,142 / validation 3,219）；
- `rajpurkar/squad_v2`：英文维基段落 + 人工问题，含 43,498 条不可回答样本。

字段映射：`query=问题`，`premise=上下文窗口`，`claim=候选知识句`。
训练与推理只输入 `query` 与 `claim`（对应 `query_constraints.align_atom`），
`premise` 保留在 schema 里用于追溯，不拼进模型输入，避免长证据被截断。
标签由确定性规则推导，全部 `provenance=rule_verified`，不冒充人工 Gold：

| 标签 | 规则 | 数量 |
| --- | --- | ---: |
| direct_support | 候选句包含标准答案 | 3,566 |
| partial_support | 问题含年份约束，候选句回答了实体但缺年份 | 30 |
| related_only | 同段落其他句子；SQuAD2 不可回答问题 | 3,711 |
| constraint_mismatch | 问题与候选句年份一致时，把候选年份改成下一年 | 182 |
| uncertain | 暂无可靠规则，未生成 | 0 |

切分与泄漏：以段落（context 哈希）为单位，训练段落出现在验证集时整段丢弃；
`doc/family` 泄漏 0。aligner 没有 frozen_test，冻结测试仍需人工 Gold。

已知限制：

- 旧版把“答案数字改错”当 mismatch，但 query 不含该数字时标签不可从 query+claim 判定，
  已改为只在 query 与候选年份一致时构造冲突；
- partial 仅 30 条、mismatch 182 条，实体类冲突尚未覆盖，五类不均衡；
- 规则标签只保证“答案是否出现”，不保证语义对齐，需人工抽检后再决定是否扩大规模；
- LLM 抽检（§5.19）发现 30 条 partial 中有 8 条实为 direct，partial 一致率仅 0.667；
  在人工 Gold 前这些 partial 标签不可用于训练或验收；
- mismatch 本身是双峰的：9 次 aligner 训练中 5 次 F1 0.64–0.69、4 次 0–0.065；
  去掉 partial（v6）、截断类别权重（v7）和 2 epoch（v8）都没有消除双峰
  （§5.20–§5.22）。mismatch 需要更多样本或新的采样方式，不能靠删/留 partial 解决；
- boost 2 + 类别权重（§5.23）在 3/3 seed 上都学到 mismatch（F1 0.568–0.676），
  是研究稳定化配方；但精度仅 0.42–0.57，仍不能作为生产指标；
- 全参数 T3（§5.32）两个 seed 的 mismatch F1 为 **0.7714 / 0.8276**、无崩溃，
  是目前最好的研究配方；但第三 seed 因显存分页中止，且仍缺人工冻结集；
- 再叠加 131 条数值冲突 hard negatives 反而把精度压到 0.36、Acc 降到
  0.749–0.789（§5.24），说明继续扩大规则变体不是解法。

### 3.4 人工冻结测试集（已完成回收）

盲审包已从 `km_v0_1_clean.jsonl`（已剔除 14 行跨 split 重叠）重新导出，
verifier 与 aligner 各一份：

| 文件 | 任务 | 行数 | 语言 | 来源 | 隐藏标签分布 |
| --- | --- | ---: | --- | --- | --- |
| `human_gold_review.csv` | verifier | 300 | zh 146 / en 154 | multi_nli 154、zhwiki_deepseek 102、controlled 44 | supported 123、contradicted 126、insufficient 51 |
| `human_gold_review_aligner.csv` | aligner | 250 | zh 138 / en 112 | cmrc2018 138、squad_v2 112 | direct 108、related 106、mismatch 30、partial 6 |
| `hotpot_rule_review.csv` | aligner（规则核验） | 60 | en 60 | hotpot 60 | 全部为 partial_support，待人工确认 |

- Hotpot 60 条不进入 canonical 冻结集，只用于确认“单跳 supporting fact = partial”的规则；
  若人工不同意，这批数据只能作为诊断或负例，不能用于训练。

- 抽样：development 中按（标签, 来源）轮转，确定性（按 `id` 的 sha1 排序），
  命令 `python -m benchmarks.km_dataset --check <clean.jsonl> --export-review <csv> --split development --task <task> --sample <n>`；
- verifier 包的比例接近 dev 自然分布；aligner 包刻意纳入全部 6 条 `partial_support`
  与 30 条 `constraint_mismatch`，稀有类被过采样，验收时须同时报告 micro 与 macro；
- CSV 不含模型/原始标签，只给 `allowed_labels`；填写 `reviewer_id`、`reviewer_label`、
  `reviewer_note`，`reviewer_id` 会写入回收后的 `annotator`，便于追溯与双人标注；
- 包内条目全部来自 development、无增强样本，且与 train 的 40 字文本重叠为 0
  （`--check-review` 审计，报告见 `docs/benchmarks/km_review_packets_v0_1.md`）；
- 回收命令：
  `python -m benchmarks.km_dataset --check <data.jsonl> --import-review <filled.csv> --review-out <gold.jsonl> --split frozen_test`；
  只接受合法标签，写入 `human_verified`，空标签/未知 id 计入 skipped；
- 待人工完成后，才能转为 `frozen_test` + `human_verified`，在此之前不宣称有专项 Gold；
- **2026-12-02 二轮人工复核已回收**：verifier 300 + aligner 250 全部填写并通过
  `--check-review`（unknown/重复/与 train 重叠均为 0），已导入为
  `km_gold_verifier.jsonl` / `km_gold_aligner.jsonl`（`frozen_test`、
  `human_verified`、`annotator=user_attested_human`）；
  - 用户确认：判定由本人完成，AI 仅协助整理 CSV；二轮相对一轮改动 8 / 3 条；
  - `reviewer_id` 未提供，导入时用 `user_attested_human` 记录，追溯性弱于实名，
    后续可替换为具体标注者；
  - 6 条冻结裁决：人工全部判 insufficient（不改变原 frozen 标签；DeepSeek 对
    `000360/000362` 判 supported，与模型同错）；
  - Hotpot 规则包：49 partial / 11 related，规则一致率 0.817，仅诊断、不进 Gold；
  - Gold 门禁结果见 §5.33：95% 精度只有 0.79–0.85，**未达门槛**；
- `shiyuan.embedded.status()` 仍为 `not_configured`、`production_ready=False`；
- 2026-12-02 LLM 预审（`llm_verified`，非 Gold）：verifier 包 300 条一致率
  0.8633（supported 0.8374 / contradicted 0.8571 / insufficient 0.9412），
  aligner 包 250 条 0.908（direct 0.963 / related 0.8208 / mismatch 1.0 /
  partial 1.0），分歧条目与解释见 §5.29；人工回收时应优先复核这些条目，
  但预审结果不能写入 `reviewer_label`，也不能替代人工 Gold；
- 6 条冻结标签裁决包的 LLM 预审：4 条维持 insufficient，`000360/000362`
  （“little people” vs “children”）被判 supported，与模型犯同一个过度蕴含错误，
  因此这两条只能由人工裁决（§5.29）。

### 3.5 域外测试集许可证审计

为补 `out_of_domain_test` 检查了常见公开 NLI/事实核验集。多数因许可证或条款不满足
“可商用 + 可追溯”而排除，**HANS 例外**：

| 数据集 | 领域 | 许可证 | 结论 |
| --- | --- | --- | --- |
| SciTail | 科学 | 未声明许可证 | 不采用 |
| SciFact | 科学事实核验 | CC BY-NC 2.0 | 非商用，不采用 |
| ANLI | 对抗 NLI | CC BY-NC 4.0 | 非商用，不采用 |
| ContractNLI | 合同 | CC BY-NC-SA 4.0 | 非商用，不采用 |
| HANS | 句法启发式对抗 NLI | **MIT**（仓库 README 声明） | **采用作 out_of_domain_test** |

HANS 导入（`core/benchmarks/km_import_hans.py`）：

- 源文件 `heuristics_evaluation_set.jsonl`（30,000 条，entailment / non-entailment
  各 15,000，3 种启发式 × 各 5,000）；
- 按（标签, 启发式）每组抽 100 条，共 600 条，确定性（pairID 的 sha1 排序）；
- 映射：entailment→supported，non-entailment→insufficient；标签由数据集作者按模板
  人工构造，记为 `human_verified`，`annotator=hans_authors`，`license=MIT`；
- 合并后数据 `km_v0_1_ood.jsonl`（15,159 条），`km_dataset --check` 通过；
  与 train 的 40 字 shingle 重叠为 **0**（`km_leak_check_ood_v0_1.md`）；
- 局限：HANS 只有二分类，non-entailment 不等价于“中立”，因此**只报告
  `supported` 为正类的二分类 Precision / Recall**，不把三分类指标当结论；
  它也不是 SourceLoom 专项人工 Gold。

实测（`supported` 正类，二分类）：

| 模型 | 0.5 阈值 P / R | 95% 精度下最高召回（in-sample） | 该阈值 |
| --- | ---: | ---: | ---: |
| T0 零样本 mDeBERTa | 0.6534 / 0.9867 | 0.0800 | 0.9971 |
| T2-p 微调 | 0.6485 / 0.9900 | 0.3433 | 0.9978 |
| T3 全量（128 长度） | 0.6429 / 0.9900 | 0.0033 | 0.9913 |

三者在 0.5 阈值都有 35%–55% 假阳性（把句法相似但不支持的句子判成 supported）；
T2-p 在 95% 精度区间仅比 T0 好一些，T3 在 128 长度下几乎完全塌缩为 supported，
同样不可用于生产。报告：`km_ood_hans_v0_1.md`、`km_precision_t0_ood_v0_1.md`、
`km_precision_t2p_ood_v0_1.md`。

其余数据来源计划不变：

- 公开且许可允许的真实文档（CC BY / CC0 / Apache-2.0 / MIT 等）；
- 公开 NLI / 事实核验 / 信息抽取 / 排序数据（逐项核对训练与商用条款）；
- SourceLoom 真实失败案例的**模式**（不训练用户私人文件）；
- 确定性困难负样本与外部模型辅助标注（`llm_verified`，不冒充人工）；
- 200–400 条人工 Gold 冻结测试。

### 3.6 跨 split 文本重叠审计（新增）

`km_dataset.check` 只比较 doc_id / family_id，发现不了“不同来源但文本相同”的泄漏。
新增 `core/benchmarks/km_leak_check.py`：把 premise / claim / query 归一化后取 40 字
shingle 的 8 字节哈希，用 train 建池，逐条检查 development / frozen_test。

| split | 重叠行 | verifier | aligner | 主要来源 |
| --- | ---: | ---: | ---: | --- |
| development | 14 / 2,395 | 4 | 10 | cmrc2018×5、squad_v2×5、multi_nli×2、zhwiki_deepseek×2 |
| frozen_test | 0 / 500 | 0 | 0 | - |

其中 `zhwiki_270_p26_710/711` 各共享 31 个 shingle，`cmrc2018_development_0039_direct`
共享 46 个，属于实质重复段落，不是偶然短语。

影响复核（剔除 14 行后重评，CPU）：

| 模型 | dev（原） | dev（剔除重叠） | Δ |
| --- | ---: | ---: | ---: |
| T2 verifier | 0.9153 / 0.6741（909） | 0.9149 / 0.6739（905） | -0.0004 / -0.0002 |
| Aligner v3 | 0.8439 / 0.4710（1,486） | 0.8428 / 0.4705（1,476） | -0.0011 / -0.0005 |

结论：文本级泄漏真实存在，但对 dev 指标影响 <0.0012，不改变任何已有结论；
frozen_test 无重叠，最终验收不受影响。后续重建数据时应先跑 `km_leak_check`
并用 `--drop-out` 清理；当前保留原数据并在报告中标注，不追溯重跑全部历史 dev 结果。

### 3.7 HotpotQA 构造 partial_support（新数据源）

Aligner 的 `partial_support` 长期只有 30 条（train 24 / dev 6），规则增强三次失败。
改用 **HotpotQA**（CC BY-SA 4.0，validation distractor，7,405 条；bridge 5,918 /
comparison 1,487）构造“部分支持”：

- 只取 bridge 且至少两条 supporting fact、标题不重复的问题；
- 答案必须只出现在其中一条 fact 句中；取另一条**不含答案**的 fact 句作为 claim；
- claim 超过 320 字符丢弃；comparison 不生成；
- 标签含义：该句是问题推理链上必需的一跳，但不含最终答案 → `partial_support`；
  supporting_facts 是 HotpotQA 的人工标注，但 partial 标签由规则推导，记
  `rule_verified`，不是人工 Gold；
- 按 supporting 段落标题的连通分量切 80/20（同一段落的问题不会跨 split），
  再做 train→dev 的 40 字 shingle 过滤，防止同段落文本泄漏。

初版按问题 id 独立哈希切分，仍有 145/1,021 条 dev 行与 train 共享最长 360 个
40 字 shingle；改用段落连通分量后重生成，并丢弃 123 条与 dev 重叠的 train 行。

产出（`core/benchmarks/km_import_hotpot.py`）：

| 项 | 数量 |
| --- | ---: |
| 规则可用 partial 样本 | 4,890（过滤前） |
| 可用 partial 样本（干净切分） | 4,767（train 3,764 / dev 1,003） |
| train/dev 文本重叠丢弃 | 123 |
| 与 base dev/frozen/OOD 重叠 | 0 |
| 合并后数据 | `km_v0_1_hotpot.jsonl`（18,323 条，train 15,442） |
| 500 条剂量变体 | `km_v0_1_hotpot500.jsonl`（15,059 条，train 12,178） |
| 合并后 partial_support | 3,794（原 30 + Hotpot 3,764） |
| Hotpot 诊断 dev | `hotpot_partial_dev.jsonl`（1,003 条，仅 partial） |
| 人工规则核验 | `hotpot_rule_review.csv`（60 条，全部 partial，待回收） |

校验：`km_dataset --check` 通过（无 doc/family 泄漏）；
对 Hotpot train + Hotpot dev + base dev/frozen/OOD 的独立 `km_leak_check` 三类
重叠均为 0；报告 `docs/benchmarks/km_data_hotpot_v0_1.md`、
`km_leak_check_hotpot_v0_1.md`。

模型对照（aligner v3，mDeBERTa LoRA，干净切分）：

| 模型 | canonical dev Acc / Macro-F1 | Hotpot dev Acc / P-R-F1(partial) |
| --- | ---: | ---: |
| aligner v3（未见过 Hotpot） | **0.8439 / 0.4710** | 0.0 / 0-0-0（全部不判 partial） |
| v3 + Hotpot 全量 3,764 条 | 0.7988 / 0.3282 | 0.9511 / 1.000-0.951-0.975 |
| v3 + Hotpot 500 条（剂量） | 0.8076 / 0.3285 | 0.5693 / 1.000-0.569-0.726 |

- 未见过 Hotpot 的 v3 在 1,003 条 partial 上 **全部判错**，证明“partial 从未学会”；
- 干净切分下，全量与 500 条两种剂量都把 canonical dev 的 mismatch F1 从 0.6557
  打到 **0**，partial 也仍为 0；全量 canonical 掉 4.5 个 Accuracy、14.3 个
  Macro-F1，500 条掉 3.6 / 14.3，剂量缩小并没有换来 mismatch 保留；
- 旧版 500 条剂量报告“mismatch F1 仍保住 0.6182”是泄漏口径：当时 145 条 dev 行
  与 train 共享文本，clean 重跑后该结论不成立；
- 失败原因不是单纯的句式捷径。Hotpot 的 bridge 句是**推理链中间跳**，它既不满足
  最终问题的主体约束，也不含答案；把它标成 `partial_support` 与 SourceLoom
  “部分满足查询约束”的定义不一致（构念不匹配），模型只能学到“相关长句 → partial”，
  随后把 canonical 的 mismatch/direct 也误判过去；
- 结论：HotpotQA 的 bridge fact 不能作为当前 `partial_support` 标签的训练数据，
  仅保留为**诊断/负样本**；若要用多跳中间跳，应新增独立类别（如 bridge/intermediate）
  并同步修改标签规范，而不是塞进 partial。真正的 partial 数据需要“主体/部分约束匹配、
  但答案缺失”的候选句，并经人工或 LLM 复核。

失败案例（全量 Hotpot 混训模型，canonical dev 297/1,476 错；主要混淆对）：
`related_only→direct` 166、`direct→related` 53、`constraint_mismatch→direct` 27、
`related_only→partial` 23、`direct→partial` 19。典型样例：

- 年份冲突被忽略：问“赵鹏在 **2014** 年下半赛季没有出场的原因”，claim 写“他在
  **2015** 下半赛季并没有得到出场机会”，模型判 `direct_support`（应为
  `constraint_mismatch`）；
- 相关但不回答：问“戏曲锣鼓所运用的敲击乐器主要有什么类型”，claim 只列举“钹类有
  铙钹、大钹……”未给类型，模型判 `direct_support`（应为 `related_only`）；
- 实体相关但关系缺失：问“尚恩有什么爱好”，claim 写“他非常喜欢骑马”，模型判
  `related_only`（应为 `direct_support`），说明模型对“直接回答关系”与“同段相关句”
  的边界仍依赖表面相似度。

## 四、Phase A 任务状态

| 任务 | 状态 | 证据 |
| --- | --- | --- |
| 复用资产审计 | 完成 | 本文第一节 |
| 基础模型 config/许可证审计 | 完成 | `docs/benchmarks/km_model_probe_v0_1.md` |
| 轻量候选实测 | 完成（1 个） | `docs/benchmarks/km_candidate_v0_1.md` |
| 数据 schema/切分/清单 | 完成 | `core/benchmarks/km_dataset.py`、`docs/benchmarks/km_data_v0_1.md` |
| 跨 split 文本重叠 | 完成（dev 14 行，影响 <0.0012；frozen 0） | 3.6、`km_leak_check.py` |
| 域外测试集 | 完成（HANS 600 条，MIT，与 train 0 重叠；模型未通过） | 3.5、`km_import_hans.py`、`km_ood_hans_v0_1.md` |
| 44 条降级开发诊断 | 完成（LLM 抽检 23 条 contradicted 中 5 条实为 insufficient，标签过强） | `D:/ShiyuanData/evals/km_v0_1/seed.jsonl`、5.14 |
| 首批训练数据 | 完成（train 5,675；含 5,000 human_verified） | `docs/benchmarks/km_data_v0_1.md` |
| 中文/领域训练数据 | 部分完成（中文 6,798 条；wikipedia、cmrc2018） | `km_import_zhwiki.py`、`km_generate_zh_claims.py`、`km_import_qa_aligner.py` |
| 200–400 专项人工 Gold | 完成（verifier 300 + aligner 250 已导入 `human_verified`；`reviewer_id` 记为 `user_attested_human`） | `km_gold_verifier.jsonl`、`km_gold_aligner.jsonl`、3.4、5.33 |
| Aligner 数据 | 部分完成（7,489 条，rule_verified；partial 30 中 8 条实为 direct；mismatch 双峰：9 次训练 5 次 F1 0.64–0.69、4 次 0–0.065；boost 2 + 类别权重 3/3 seed 学到 mismatch 0.568–0.676，作为研究稳定化配方；数值冲突 hard negatives 失败（精度降到 0.36）；uncertain 0；250 条盲审已备；Hotpot 4,767 条 partial 诊断负迁移） | `km_import_qa_aligner.py`、`km_import_hotpot.py`、`km_llm_aligner_audit.py`、3.3、3.4、3.7、5.19–5.23 |
| T0 基线 | 完成 | `km_t0_frozen_v0_1.md`、`km_t0_dev_v0_1.md` |
| T1/T2/T3 | T1/T2 本地完成；T3 全量 128 长度 1 epoch 完成（19.2 min，frozen 0.8220）；192+ 长度仍需 Colab | 5.1、5.28、`km_t1/t2/a2c` 报告 |
| MiniLM 蒸馏 | verifier 变体最高 dev 0.8383 / frozen 0.686（T2p-cw），但 95% 门禁不可用；aligner 类别加权 0.4789（partial 仍 0） | 5.3、5.17、`km_minilm_distill_variants_v0_1.md` |
| ONNX / INT8 | fp32 可用；动态/选择性/静态 INT8 均可生成但精度崩溃（0.51/0.53/0.35）；整图 FP16 CPU 不可用；词嵌入 FP16 可把 MiniLM 压到 225 MiB 且预测不变 | 5.2、5.4、5.31 |
| 困难负样本 | 首轮失败（dev 0.9010，insufficient F1 下降） | 5.5、`km_mine_hard_negatives.py` |

### 4.1 Phase B–F 状态（2026-12-01）

| 阶段 | 状态 | 证据 |
| --- | --- | --- |
| B T3 全参数 | 本地全量 128 长度 1 epoch 完成（19.2 min，frozen 0.8220，dev 0.97 迁移 P 0.9593 / R 0.6782，Wilson 0.9084）；192 长度分页中止；384/多 epoch 与 QAT 仍需 Colab | 5.28、`km_v0_1_phase_b_colab.md` |
| B Aligner T3 全参数 | 2 seed 完成（mismatch F1 0.7714 / 0.8276，无崩溃；partial/uncertain 仍 0）；第三 seed 因显存分页中止 | 5.32 |
| C 困难负样本 | 失败（随机段落与最大重叠两轮，teacher 误判率 2.5% / 3.0%） | 5.5、5.11 |
| C 排序学习 | 完成（boost 两 seed pairwise 0.9273/0.9402，mismatch 0.577/0.769，不稳定，不采纳） | 5.6 |
| C 多任务消融 | 完成（两任务均优于单任务，verifier 增益小） | 5.8 |
| C Aligner partial 扩展 | 失败（数值规则与年份移除增强三次复训，partial F1 仍为 0） | 5.9、5.10 |
| C 逐字支持增强 | 单向混合（5.15）；T2-p dev/frozen 稳定，独立 95% 召回 0.429/0.238 不稳定 | 5.15、5.16 |
| D ONNX/量化/CPU | fp32 完成；INT8 不可用；整图 fp16 CPU 不支持；词嵌入 FP16 达成 225 MiB 且预测一致（学生质量未达门禁） | 5.2、5.4、5.31 |
| E Advisory 收益 | T2 失败（复核率 54.7%、旗标准确率 0.2759）；T2-p 小样本正收益（15.1% / 1.0，53 对） | 5.7 |
| F 生产决策 | 完成：不进入生产 | 第八节 |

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
- `docs/research/km_v0_1_phase_b_colab.md`：Colab 环境、数据、Verifier/Aligner 的 T0–T3 命令与记录要求；
- 本地 smoke：verifier 与 aligner 各用 16 train / 8 dev、冻结 Encoder、2 步跑通
  （aligner 新建 5 类头）；**smoke 指标不作为训练效果**。
- 正式 T3 全参数训练尚未完成：本机 4GB 的瓶颈是**时间**而不是内存——
  `--mode full --gradient-checkpointing --optim adafactor`、batch 1、max_length 192
  可跑通 5 步，峰值 **3,620 MB**，但约 13 s/step，按 6,963 步估算单 epoch ≈ 25 h，
  不具可操作性；T3 仍需 Colab 或大显存 GPU。

### 5.1 本地 T1/T2 与 Aligner T2 结果（RTX 3050 Ti 4GB，2026-12-01）

配置：verifier 7,084 条（train 5,675 / dev 909 / frozen 500），mDeBERTa-v3-base，
新建 4 类头，1 epoch，max_length 192，fp32（DeBERTa-v3 在 fp16 下不稳定），seed 20261201。

- T1 冻结 Encoder：batch 2，grad-accum 8，lr 1e-4，耗时 547 s；
- T2 LoRA：batch 1，grad-accum 16，lr 2e-4，耗时 1,556 s。

| 集合 | T0 Acc / Macro-F1 | T1 Acc / Macro-F1 | T2 Acc / Macro-F1 |
| --- | ---: | ---: | ---: |
| development（909） | 0.868 / 0.6364 | 0.8812 / 0.6443 | **0.9153 / 0.6741** |
| frozen_test（SNLI 500） | 0.818 / 0.6114 | 0.818 / 0.611 | 0.81 / 0.605 |

Aligner T2 三次尝试（dev 1,486，LoRA，1 epoch，lr 2e-4，class-weights）：

| 版本 | 输入 | 标签 | Acc | Macro-F1 | mismatch F1 |
| --- | --- | --- | ---: | ---: | ---: |
| v1 | query + claim + 证据，256 | 旧规则 | 0.5681 | 0.2304 | 0 |
| v2 | query + claim，128 | 旧规则 | 0.8216 | 0.3332 | 0 |
| v3 | query + claim，256 | 年份冲突规则 | **0.8439** | **0.4710** | **0.6557** |

v3 逐类：direct F1 0.8476、related 0.8514、mismatch 0.6557；partial 仍为 0
（训练仅 30 条、dev 仅 6 条），uncertain 未生成。模型已能预测 constraint_mismatch，
但仍只在 4 类上有效，**不能宣称五类可用，也不接入软件链路**。
v3 seed2 为 0.8367 / 0.4722（mismatch F1 0.6769）、seed3 为 0.8367 / 0.3387
（mismatch F1 0）；mismatch 在 3 个 seed 上是双峰的（0 / 0.656 / 0.677），
单 seed 结果不可靠，详见 §5.20。

关键修正：

- 旧标签把“答案数字改错”当 mismatch，但 query 不含该数字时无法从 query+claim 判定；
  改为仅在 query 与候选年份一致时构造冲突，标签才可学习；
- 长证据拼接会导致截断，改为只训练 query–claim 对齐，和 `align_atom` 保持一致。

结论（如实记录，不夸大）：

- verifier 收益集中在 in-domain dev（MultiNLI + 中文维基），T2 supported F1 0.9233、
  contradicted 0.9434、insufficient 0.8296；
- 对 SNLI frozen_test 没有提升（T1 持平、T2 略降），说明当前微调学到的是数据分布，
  而不是通用 NLI 能力；不能用 dev 提升宣称质量达标；
- aligner 从不可用提升到 4 类可用，但 partial 样本不足、标签为规则推导，
  下一步需人工抽检与补样本，不能当作生产指标；
- 训练环境为 RTX 3050 Ti Laptop 4GB，期间出现一次 Windows TDR（`CUDA error:
  launch timed out`）；已加入 `--save-steps`/`--resume` 按步检查点后重跑成功；
- 评测脚本曾把模型留在 CPU 却报告 `device=cuda`，已修复为显式 `.to(device)`；
  T0/T2/aligner 报告已在 GPU 上重跑（指标不变）；
- T3 全参数在 4GB 上内存可行（Adafactor + 梯度检查点，峰值 3,620 MB），但约 13 s/step，
  单 epoch 约 25 h；时间上不可行，仍等待 Colab/空闲 GPU；
- 训练产物：T2 verifier `D:/ShiyuanData/models/km_t2_lora_v0_1/merged`、
  aligner `km_a2c_lora_v0_1/merged`；T1 权重因磁盘不足已清理，指标保留在
  `D:/ShiyuanData/evals/km_v0_1/t1_metrics.json`；
  报告：`docs/benchmarks/km_t1_dev_v0_1.md`、`km_t1_frozen_v0_1.md`、
  `km_t2_dev_v0_1.md`、`km_t2_frozen_v0_1.md`、`km_a2_dev_v0_1.md`、
  `km_a2c_dev_v0_1.md`。

### 5.1.1 T3 pilot：同数据同步数的 LoRA vs 全参数（本地 4GB）

为判断“是否值得为 T3 付 25 h/epoch”，从 `km_v0_1_verbpair.jsonl` 的 verifier train
分层抽 1,999 条（supported 836 / contradicted 830 / insufficient 333），dev 909、
frozen 500 不变；两种模式都只跑 1 epoch、有效 batch 16、max_length 192、seed 20261201。

| 模式 | 优化器/学习率 | 步数 | 耗时 | dev Acc / Macro-F1 | frozen Acc / Macro-F1 | dev 最佳阈值→frozen P / R |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| LoRA | AdamW 2e-4 | 124 | 391 s | **0.8680 / 0.6345** | **0.8280 / 0.6176** | **0.9531 / 0.7011** |
| 全参数 | Adafactor 2e-5 + 梯度检查点 | 124 | 约 9 min | 0.8537 / 0.6296 | 0.8160 / 0.6088 | 0.9412 / 0.6437 |

- 同数据同步数下，LoRA 在 dev/frozen 都略高于全参数；全参数在 dev 最佳阈值迁移到
  frozen 时精度 0.9412，仍差 0.0088 才到 0.95，LoRA 则到 0.9531；
- 两者都明显低于全量 T2-p（dev 0.9153 / frozen 0.814），说明**数据量**比“全参数 vs
  LoRA”更关键；这个 pilot 不能证明全参数在充分训练后不会更好，只能说明“短步数下
  没有收益”；
- 全参数训练在保存最终模型时因 D 盘空间不足失败（`os error 112`），指标从
  `checkpoint-124` 直接评测得到；这是磁盘问题，不是训练失败；
- 结论：暂不把本地 25 h/epoch 的 T3 作为主线；Colab T3 仍应在人工 Gold 与数据修正
  之后再做，否则只是在同一批噪声标签上多花算力。pilot 指标只用于决策，不作为
  Phase B 的最终结论。

### 5.2 ONNX / 量化 / CPU 部署实测（T2 verifier，Phase D 前置）

设备：CPU（onnxruntime 1.23.2，CPU EP）；数据：development 300 条；max_length 192。

| 变体 | 体积 MB | 冷启动 s | P50 / P95 ms | Acc | Macro-F1 | 与 torch 一致率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| torch fp32 | 1,063.6 | - | 172 / 281 | 0.9333 | 0.6895 | - |
| ONNX fp32 | 1,064.4 | 3.47 | 268 / 304 | 0.9333 | 0.6895 | 1.00 |
| ONNX fp16 | 失败（CPU EP 不支持 float16） | - | - | - | - | - |
| INT8 动态 | 323.1 | 2.00 | 218 / 337 | 0.6567 | 0.4878 | 0.66 |
| INT8 选择性 | 874.6 | 3.54 | 257 / 395 | 0.6667 | 0.4951 | 0.67 |

结论：

- ONNX fp32 与 torch 预测完全一致，但 CPU 上更慢、体积 1.06 GB，**不满足 300 MB / 低延迟目标**；
- INT8 动态量化把体积降到 323 MB，但 Acc 从 0.9333 掉到 0.6567，一致率 0.66，
  与 v0.7 的 mDeBERTa INT8 失败结论一致，**不可用于生产**；
- CPU EP 不能跑 FP16；FP16 只对 GPU 部署有意义，本机未验证；
- QAT、选择性排除 attention 的更细粒度方案尚未做，需要 GPU 与额外训练；
- 量化临时目录必须用 ASCII 路径（`TMP/TEMP=D:\tmp`），否则 onnxruntime 会在中文用户名
  临时目录下报 `FileNotFoundError`；
- 报告：`docs/benchmarks/km_t2_onnx_v0_1.md`，原始 JSON
  `D:/ShiyuanData/evals/km_v0_1/t2_onnx.json`。

结论仍然是：要同时满足质量与体积，必须走 MiniLM 蒸馏路线，而不是继续压 mDeBERTa。

### 5.3 MiniLM 107M 蒸馏（teacher = T2 verifier）

配置：teacher `km_t2_lora_v0_1/merged`，student
`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`（107M），4 类头，
train 5,675 / dev 909，1 epoch，batch 4，grad-accum 8，lr 2e-5，max_length 192，
温度 2.0，alpha 0.7，fp16，耗时 130 s。

| 模型 | dev Acc / Macro-F1 | frozen Acc / Macro-F1 |
| --- | ---: | ---: |
| mDeBERTa T0（3 类原生头） | 0.868 / 0.6364 | 0.818 / 0.6114 |
| mDeBERTa T2 LoRA（teacher） | 0.9153 / 0.6741 | 0.81 / 0.605 |
| MiniLM 107M 零样本 | 0.7448 / 0.5498 | 0.688 / 0.5137 |
| **MiniLM 107M 蒸馏（T2）** | 0.8174 / 0.5766 | 0.622 / 0.4437 |
| **MiniLM 107M 蒸馏（T2-p + 类别加权）** | **0.8383 / 0.6138** | **0.686 / 0.5130** |

结论：

- 蒸馏相对零样本提升 +7.3 Acc / +2.7 Macro-F1，说明 KD 有效；
- 但仍低于 mDeBERTa T0（−5.1 / −6.0），且 SNLI frozen 反而下降 6.6 / 7.0，
  说明 teacher 的 in-domain 偏置被学生继承，**不能替换质量基线**；
- 训练与评测脚本：`core/benchmarks/km_distill.py`；报告
  `docs/benchmarks/km_minilm_distill_dev_v0_1.md`、`km_minilm_distill_frozen_v0_1.md`、
  `km_minilm_zero_dev_v0_1.md`、`km_minilm_zero_frozen_v0_1.md`。

蒸馏变体（2026-12-02，详见 `km_minilm_distill_variants_v0_1.md`）：

| 变体 | teacher / 数据 | 类别加权 | dev Acc / F1 | frozen Acc / F1 | dev 95% 召回 | 独立 95% 召回 | HANS 95% 召回 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| MiniLM-T2 | T2 / 基础数据 | 否 | 0.8174 / 0.5766 | 0.622 / 0.4437 | 0.6357 | 0.0952 | 不可达 |
| MiniLM-T2p | T2-p / verbpair | 否 | 0.7415 / 0.4064 | 未评测 | - | - | - |
| **MiniLM-T2p-cw** | T2-p / verbpair | 是 | **0.8383 / 0.6138** | **0.686 / 0.5130** | 0.5995 | 0.0952 | 0.0067 |

- T2-p teacher + 逐字数据 + 类别加权是 argmax 最好的学生（dev +2.1 Acc，
  frozen +6.4 Acc），但 **95% 精度门禁没有改善**：dev 召回从 0.636 降到 0.600，
  独立 claim 仍 0.095，HANS 仅 0.007；
- 学生的 `supported` 概率普遍低于 0.5（0.5 阈值几乎不判正），且 PR 排序在
  独立/域外样本上很差；温度缩放是单调变换，不能改变 PR 曲线，校准无法修复；
- 结论：MiniLM 学生不能作为 verifier 交付候选；T2p-cw 只作为“最佳 argmax
  轻量学生”研究产物保留，不进入 ONNX/量化交付与生产门禁评估。

### 5.4 MiniLM 蒸馏模型的 ONNX / INT8（Phase D）

数据：development 300 条；max_length 192；CPU EP。

| 变体 | 体积 MB | 冷启动 s | P50 / P95 ms | Acc | Macro-F1 | 与 torch 一致率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ONNX fp32 | 408.3 | 0.68 | 30.6 / 62.3 | 0.8533 | 0.5955 | 1.00 |
| ONNX fp16 | 失败（CPU EP） | - | - | - | - | - |
| INT8 动态 | 102.5 | 0.27 | 22.6 / 28.1 | 0.5133 | 0.3569 | 0.51 |

额外 INT8 配置实测（同一 300 条）：

| 配置 | 体积 MB | Acc | Macro-F1 |
| --- | ---: | ---: | ---: |
| per_channel=False | 102.4 | 0.5300 | 0.3616 |
| reduce_range=True | 102.5 | 0.5333 | 0.3698 |
| per_channel=False + reduce_range | 102.4 | 0.5400 | 0.4060 |
| 仅量化 MatMul | 377.6 | 0.5233 | 0.3593 |
| QInt8 | 102.4 | 0.4467 | 0.3028 |
| INT8 静态 QDQ（64 条校准） | 102.6 | 0.3500 | 0.2185 |
| 静态 QDQ：QUInt8 激活 + QInt8 权重，per-channel + reduce_range | 102.6 | 0.2100 | 0.1244 |
| 静态 QDQ：QInt8 激活 + QInt8 权重，同上 | 102.6 | 0.2100 | 0.1294 |
| 静态 QDQ：对称激活/权重 | 102.5 | 0.4333 | 0.1512 |
| 静态 QOperator：QUInt8/QInt8 | 102.5 | 0.2400 | 0.1472 |
| 静态 QDQ + SmoothQuant α=0.5 / 0.7 / 0.9 | 102.7 | 0.4333 | 0.1512 |
| 预处理图 + SmoothQuant α=0.5 | 102.7 | 0.4333 | 0.1512 |
| 静态 Percentile / Entropy 校准 | 失败 | - | - |

结论：

- fp32 ONNX 与 torch 完全一致，本次 CPU P50 30.6 ms，比 mDeBERTa fp32（268 ms）快约 8.8 倍
  （延迟随机器负载波动，历史一次为 47.9 ms），但体积 408 MB，仍高于 300 MB 目标；
- 所有 INT8 配置（动态 6 组、静态 6 组）都把 Acc 从 0.8533 打到 0.21–0.54，
  属于系统性崩溃（mDeBERTa 也复现），不是单模型问题；当前 ORT 1.23.2 + onnx 1.20.1
  环境下的量化不可直接用于交付；
- 静态 QDQ 能把体积压到 102.6 MB（达到 ≤300 MB 目标）、P50 33.2 ms，但 Acc 只有 0.35、
  与 torch 一致率 0.3033，说明体积目标可达而精度不可接受；
- 静态 6 组配置（MinMax / 对称 / QOperator）Acc 0.21–0.43；Percentile / Entropy
  在变长输入上因校准数组形状不一致直接失败，说明问题不是校准策略；
- SmoothQuant（neural-compressor 3.7.1，α=0.5/0.7/0.9，以及预处理图）结果完全相同
  （Acc 0.4333 / Macro-F1 0.1512），说明在这张 XLM-R 导出图上没有产生有效的
  平滑缩放；INT8 后训练量化到此已穷尽；
- 需要 QAT 或固定/降级 onnxruntime 版本后重测，不能宣称 INT8 可用；
- 报告：`docs/benchmarks/km_minilm_onnx_v0_1.md`、
  `docs/benchmarks/km_minilm_onnx_static_v0_1.md`。

2026-12-01 复核修正：

- 旧报告中 `int8` / `int8_selective` 记为 `MemoryError`，是在同一进程先做 FP16 转换后
  可用内存不足导致；隔离运行后两种动态量化都能正常生成（102.5 MB / 377.7 MB），
  因此“失败”更正为“可生成但精度崩溃”：Acc 0.5133 / 0.5267，与 torch 一致率
  0.5067 / 0.5133；
- 权重体检解释了崩溃原因：蒸馏学生存在极端离群权重
  （`encoder.layer.0.output.dense` absmax 9.07、`layer.3` 13.02、`layer.4` 4.90，
  而各层 std 仅约 0.06），同时 `layer.5` 的 `intermediate/output.dense` absmax
  只有 0.017/0.026、接近失效；逐通道 INT8 的 scale 被离群列主导，量化误差被放大；
- 因此 QAT 前需要先处理离群权重/层塌缩，否则单纯调量化参数无法恢复精度；
- QAT 工具链复核：torch 2.5.1 的 FX QAT 无法追踪 XLM-R（HF `fx` tracer 不支持该架构；
  直接 `symbolic_trace` 分别在 `inputs_embeds` 与 `seq_length` 上失败），ORT 1.23.2
  也没有 `onnxruntime.quantization.qat`；要做 QAT 需换 BERT 系学生、手工注入 QDQ，
  或安装 onnxruntime-training，本轮不具备条件。

### 5.5 困难负样本挖掘（Phase C，失败实验）

做法（`core/benchmarks/km_mine_hard_negatives.py`，只进 train，`augmented=True`）：

- 对 897 条 supported 中文维基训练 claim，各配 1 条同文章其他段落（same_family）
  与 1 条其他文章段落（cross_family），标 `insufficient`；
- 过滤字面高度重叠的候选，避免把真支持误标成负例；
- 得到 1,752 条（same 856 / cross 896），合并后 train verifier 7,427 条；
- 用 T2 对全部候选打分，只有 44/1,752（2.5%）被误判为 supported（p≥0.5），
  说明这批“负例”对 teacher 太容易，并不是真正的 hard negative。

重训 T2-HN（同超参，1 epoch，耗时 1,437 s）结果：

| 指标 | T2 | T2-HN |
| --- | ---: | ---: |
| dev Acc / Macro-F1 | **0.9153 / 0.6741** | 0.9010 / 0.6605 |
| dev insufficient F1 | **0.8296** | 0.7950（P 0.759） |
| frozen Acc / Macro-F1 | 0.810 / 0.605 | 0.814 / 0.6078 |

结论：简单增加“无关段落”负例会压低 insufficient 精确率、拖累 dev，
没有带来真实收益；44 条 teacher 误判样本太少，不足以单独重训。
下一步应从真实检索失败或约束冲突（主体/时间/单位）构造负例，而不是随机段落。

报告：`docs/benchmarks/km_t2_hn_dev_v0_1.md`、`km_t2_hn_frozen_v0_1.md`。

### 5.6 Aligner 排序学习（Phase C）

做法（`core/benchmarks/km_rank.py`，只读规则标签数据）：

- 按 query 分组，序数分 direct=3 / partial=2 / related=1 / mismatch=0；
- 组内 pairwise softplus 损失，每步把 8 个组（约 18 条候选）拼成一个 batch 前向；
- MiniLM 全参数训练 2 epoch、lr 2e-5、max_length 128，train 2,442 组 / dev 567 组；
- 对照：aligner v3 的 5 类期望分数 `3·p(direct)+2·p(partial)+1·p(related)`。

| 指标 | LTR（2 epoch） | aligner v3 期望分数 |
| --- | ---: | ---: |
| Pairwise Accuracy | 0.9208 | **0.9305** |
| NDCG@3 | **0.9842** | 0.981 |
| direct > related | **0.9482**（560 对） | 0.9357 |
| related > mismatch | 0.2692（26 对） | **0.7692** |
| direct > mismatch | 1.0（30 对） | 1.0 |

- 1 epoch 时 pairwise 0.9063 / NDCG 0.983，2 epoch 有提升但方向不变；
- 排序器在多数类顺序（direct > related）上更好，却把 `constraint_mismatch` 排到
  `related_only` 之后（0.2692），这是生产链路最需要避免的错误；
- 试图用 aligner v3（mDeBERTa 278M）全参数初始化排序头时，4GB 显存被占满
  （3,938/4,096 MiB）、25 step 无输出，已停止，与 T3 同一显存瓶颈。

标签对加权复测（2026-12-02，`--pair-weights`）：

train 的标签对计数极不均衡（direct>related 最多，related>mismatch 仅少量）。
两种加权方式：`balance` 同时压低多数对、提升少数对；`boost` 只用
`max(1, 逆频率)` 提升少数对，不压低多数对（cap=10）。

| 指标 | LTR（原） | balance | boost seed1 | boost seed2 | aligner v3 期望分数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pairwise Accuracy | 0.9208 | 0.9079 | **0.9402** | 0.9273 | 0.9305 |
| NDCG@3 | 0.9842 | 0.9719 | **0.9841** | 0.9824 | 0.981 |
| direct > related | 0.9482 | 0.9036 | 0.9464 | 0.9411 | 0.9357 |
| related > mismatch | 0.2692 | **0.9231** | 0.7692 | 0.5769 | 0.7692 |
| direct > mismatch | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| partial > related | 0.6667（3 对） | 0.6667 | 0.6667 | 0.6667 | 0.6667 |

- `balance` 把 mismatch 顺序从 0.269 拉到 0.923，但压低多数对后总体掉到 0.9079，
  得不偿失；
- `boost` 在两个 seed 上都提升了 pairwise（0.9402 / 0.9273 vs 原 0.9208）与
  direct>related（0.9464 / 0.9411 vs 0.9482 / 0.9357），NDCG 保持 0.982–0.984；
- **但 mismatch 排序不稳定**：seed1 0.7692（与基线持平），seed2 0.5769（低于基线）；
  26 个 dev 对上的方差过大，不能宣称修复了生产最关心的错误；
- 训练在 CPU 上完成（用户任务占用 GPU）：seed1 942.4 s、seed2 782.8 s；
- 结论：boost 加权是有效的训练信号（整体 pairwise 稳定优于原 LTR），但**不采纳**
  为生产重排器；mismatch 排序需要更多 seed/epoch、含 mismatch 的平衡分组与
  人工 Gold 才能定论；partial 只有 3 对，不能下结论；
- 报告：`docs/benchmarks/km_rank_pw_v0_1.md`（balance）、
  `docs/benchmarks/km_rank_pwb_v0_1.md`（seed1）、
  `docs/benchmarks/km_rank_pwb2_v0_1.md`（seed2）；权重已清理（磁盘），
  指标保留在 `ranker_pw*.json`。

### 5.7 Verifier Advisory 软件收益实验（Phase E）

做法（`core/benchmarks/km_advisory_eval.py`）：复用 `evidence_verification_eval`
的 rule_verified Gold Atom 证据对（dev 276 / test 53），确定性规则给最终结论，
T2 只在“与确定性不一致”时打旗标送人工复核；模型本身仍未过 `embedded` 门禁。

| 口径 | Accuracy | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: |
| 确定性规则 | **0.8491** | 0.7419 | **1.0** | **0.8519** |
| T2 直接判断 | 0.6038 | 1.0 | 0.087 | 0.16 |
| 确定性 AND T2（保守拒绝） | 0.6038 | 1.0 | 0.087 | 0.16 |

Advisory 旗标（确定性结论不变）：

| 数据 | 确定性错误 | 旗标 | 有效告警 | 误导旗标 | 错误覆盖率 | 旗标准确率 | 复核率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dev | 41 | 143 | 41 | 102 | 1.0 | 0.2867 | 0.5181 |
| test | 8 | 29 | 8 | 21 | 1.0 | 0.2759 | 0.5472 |

- 模型能把确定性规则的 8 个错误全部标出（覆盖率 1.0），但代价是 54.7% 的复核率与
  0.2759 的旗标准确率：每 4 次复核只有 1 次是真错误；
- 失败案例：测试集 23 条正例中 13 条是数值表格转储（数字/分隔符占比 > 50%），
  模型把“引文与陈述完全相同”的表格行判为 contradicted
  （概率 `[0.239, 0.639, 0.064, 0.057]`）；v0.7 同一测试集上零样本 mDeBERTa
  Accuracy 0.8868，说明 T2 微调在数值/表格型真实语料上明显回退；
- 内容门禁（数字/分隔符占比 > 50% 不交给模型）排除 31/53 测试对，保留的 22 对
  自然语言证据上模型 Acc 0.6364、10 个旗标只有 2 个真错误（旗标准确率 0.2），
  门禁也无法让 Advisory 变得划算；
- 延迟 P50 12.5–15.4 ms / P95 17.8–22.5 ms（两次运行，RTX 3050 Ti，batch 8，
  max_length 512）；
- 结论：覆盖率满分不代表有软件收益；作为全局 Advisory 复核器不划算，不接入。
  只有在“数值/表格分段后再核验”或人工标注的领域测试集上重测，才值得再评估。
  报告：`docs/benchmarks/km_advisory_v0_1.md`。

T2-p 复测（同一 Gold Atom、阈值 0.5、max_length 512）：

| 指标 | T2 | T2-p |
| --- | ---: | ---: |
| 直接判断 Acc / F1 | 0.6038 / 0.16 | **1.0 / 1.0** |
| test 旗标 / 误导 | 29 / 21 | **8 / 0** |
| test 旗标准确率 / 复核率 | 0.2759 / 54.7% | **1.0 / 15.1%** |
| 门禁后 test Acc / 旗标准确率 / 复核率 | 0.6364 / 0.2 / 45.5% | **1.0 / 1.0 / 9.1%** |

- 等量逐字/近复制对照修复了 T2 的“逐字支持被判负”问题：门禁仍排除 31/53
  数值表格对，保留的 22 对自然语言证据全部判对，8 个确定性错误全部被有效标出；
- 但该测试集只有 53 对（正例是原文引文、负例是规则变异，均非人工 Gold），
  只能说明“在明显改写下 Advisory 可能有收益”，不能据此接入；
- 95% Wilson 区间：test 旗标准确率 1.0 的下限只有 0.676（8 个旗标），
  复核率 15.1% 的区间约 7.9%–27.1%；dev 旗标准确率 0.911 的区间 0.793–0.965，
  复核率 16.3% 的区间 12.4%–21.1%；样本量不足以支撑接入决策；
- 结论更新：T2 下 Advisory 不划算；T2-p 在小样本上出现正收益，但样本量与
  标签等级不足，生产门禁仍关闭，需人工 Gold 与更大真实语料复测；
  报告：`km_advisory_t2p_v0_1.md`。

ins2（insufficient 2× 采样）在同一 53 对上复测：

| 阈值 | 直接 Acc / F1 | test 旗标 / 误导 | 旗标准确率 / 复核率 | 门禁后复核率 |
| ---: | ---: | ---: | ---: | ---: |
| 0.5 | 1.0 / 1.0 | 8 / 0 | 1.0 / 15.1% | 9.1% |
| 0.87 | 0.9057 / 0.878 | 13 / 5 | 0.6154 / 24.5% | 9.1% |

- 0.5 阈值下 ins2 与 T2-p 完全一致，没有带来额外收益；提高到 0.87 反而增加误导
  旗标与复核率；
- 说明当前 Advisory 的瓶颈是 53 对样本和标签等级，而不是 verifier 精度；
  更换更好的 verifier 不会自动变成软件收益；
- 仍不接入 Advisory；报告：`docs/benchmarks/km_advisory_ins2_v0_1.md`。

### 5.8 多任务消融（Phase C）

做法（`core/benchmarks/km_multitask.py`）：同一训练循环与超参下比较单任务单头与
共享编码器双头。MiniLM 107M 全参数、2 epoch、batch 32、lr 2e-5、max_length 256、
逆频率类别权重；多任务每步交替一个任务，按两任务 Macro-F1 均值保存最佳检查点。

| 训练方式 | verifier Acc / Macro-F1 | aligner Acc / Macro-F1 | 训练耗时 |
| --- | ---: | ---: | ---: |
| 只训 verifier | 0.8383 / 0.6135 | - | 229.2 s |
| 只训 aligner | - | 0.7934 / 0.4048 | 111.3 s |
| 共享编码器双任务 | **0.8471 / 0.6184** | **0.8277 / 0.4534** | **145.2 s** |

- 多任务在两个任务上都优于单任务：verifier +0.0049 Macro-F1，aligner +0.0486，
  总耗时约为两个单任务之和的 43%；
- verifier 的提升很小，不能说多任务解决了 insufficient 的类别不均衡；
- aligner 的提升集中在 direct/related/mismatch，`partial_support` 仍只有 6 条 dev、
  `uncertain` 为 0，稀有类依旧不可用；
- 单任务 verifier 第 2 epoch 回落（0.6135 → 0.6064），多任务仍上升
  （0.6050 → 0.6184），有轻微正则迹象，但只跑了 2 epoch，不能过度解读；
- 两者都低于 mDeBERTa 的 T2（0.9153 / 0.6741）与 aligner v3（0.8439 / 0.4710）；
- 报告：`docs/benchmarks/km_multitask_v0_1.md`。

### 5.9 Aligner v4：扩展数值约束 partial（失败实验）

做法：把 partial 规则从“问题带年份、候选句缺年份”扩展到“问题带任意两位以上数字、
候选句缺该数字”，其余构造不变；重建数据后 partial 从 30 增至 62（train 48 / dev 14），
再用与 v3 相同的 LoRA 超参复训。

| 模型 | dev 数据 | Accuracy / Macro-F1 | partial F1 | mismatch F1 |
| --- | --- | ---: | ---: | ---: |
| v3（扩展 dev 同口径） | 扩展规则 1,486 | **0.8392 / 0.4699** | 0 | **0.6557** |
| v4（batch 1 / grad 16） | 扩展规则 1,486 | 0.8230 / 0.3342 | 0 | 0 |
| v4b（batch 2 / grad 8，v3 同超参） | 扩展规则 1,486 | 0.8122 / 0.4454 | 0 | 0.5833 |

- 三次训练都没有预测出任何 `partial_support`；v4 把 mismatch 完全丢掉，v4b 恢复到
  0.5833 但仍低于 v3；
- 原因判断：把“回答了问题但缺一个数字”直接标 partial，会与 direct / mismatch 产生
  相互冲突的监督信号，模型退化为只预测 direct / related；
- 已回退该规则，`aligner_qa.jsonl` 恢复为 7,489 条（partial 30），v3 仍是 aligner 基线；
  v4/v4b 仅保留指标，不进入任何链路；
- 报告：本审计 §5.9；数据与重建见 `core/benchmarks/km_build_v0_1.py`。

### 5.10 Aligner v5：年份移除 partial 增强（失败实验）

做法：不新增规则标签，而是在 train 内把含年份的正确句去掉年份短语
（“张三于2001年获得博士学位” → “张三获得博士学位”），生成同分布的 partial
增强样本 78 条（`augmented=True`）；数据 7,567 条（partial 108，train 102 / dev 6），
复用 v3 的 LoRA 超参训练 1 epoch。

| 模型 | dev Accuracy / Macro-F1 | partial F1 | mismatch F1 | direct P / R |
| --- | ---: | ---: | ---: | ---: |
| v3（基线） | **0.8439 / 0.4710** | 0 | **0.6557** | 0.7963 / 0.9061 |
| v5（年份移除增强） | 0.7961 / 0.3224 | 0 | 0 | 0.7061 / 0.9318 |

- checkpoint-380 在 CPU 上完成 dev 评测（184.7 s）；partial 与 mismatch 再次全为 0，
  模型退化为 direct / related 二分类；
- 与 5.9 的数值规则扩展结论一致：给 aligner 增加 partial 监督会挤掉 mismatch，
  即使增强样本由同一条年份规则派生、语义上更一致；
- 已回退增强与数据（aligner 恢复 7,489 条、partial 30），v5 只保留指标；
- 结论：partial / uncertain 不能靠规则或规则派生增强解决，需要独立人工标注，
  或改变模型输入（把 premise / 约束显式编码，而不是只给 query–claim）。
- 报告：`docs/benchmarks/km_a2e_dev_v0_1.md`。

### 5.11 困难负样本第二轮：同家族最大重叠（失败实验）

第一轮随机段落负例太容易被 teacher 识别（2.5%）。本轮（`--select overlap`）改为从同家族
段落中选字面 bigram 重叠最高、但仍低于 0.5 的一段，更接近“检索排在前面的错误段落”：

- 候选 1,772 条（same_family 876 / cross_family 896）；
- T2 打分后只有 **53 条（2.99%）** 被判为 supported，随机策略为 44/1,752（2.5%）；
- 结论：提高字面重叠没有产生 teacher 会误判的样本，困难负例的来源不是“主题相近”，
  而是近似支持、跨句聚合或约束冲突；该批数据不足以重训（上一轮 1,752 条已使
  insufficient F1 从 0.8296 降到 0.7950，本轮不再重训）；
- 数据：`hard_negatives_overlap.jsonl`、`hard_negatives_overlap_mined.jsonl`；
  日志 `km_hn_overlap.log`。

### 5.12 95% Precision 门禁的 PR 可行性（Phase F 证据）

做法（`core/benchmarks/km_precision_eval.py`）：以 `supported` 为正类，在 dev / frozen
上扫描阈值（in-sample），并把 dev 选出的阈值迁移到 frozen。标签仍非人工 Gold，
因此只用于判断“门禁在当前数据上是否可达”。

| 模型 | split | 95% 精度下最高召回（in-sample） | 阈值 | 0.5 阈值 P / R |
| --- | --- | ---: | ---: | ---: |
| T0 零样本 | dev | 0.8010 | 0.9561 | 0.8728 / 0.8863 |
| T0 零样本 | frozen | **0.7644** | 0.8944 | 0.9064 / 0.8908 |
| T2 微调 | dev | **0.8837** | 0.9533 | 0.9137 / 0.9302 |
| T2 微调 | frozen | 0.6839 | 0.9890 | 0.8920 / 0.9023 |
| T2-p seed1 | dev | 0.8760 | 0.9289 | 0.9154 / 0.9225 |
| T2-p seed1 | frozen | 0.7241 | 0.9627 | 0.9000 / 0.8793 |
| T2-p seed2 | dev | 0.8811 | 0.9325 | 0.9182 / 0.9276 |
| T2-p seed2 | frozen | **0.7644** | 0.9542 | 0.8977 / 0.9080 |

阈值迁移（development → frozen_test）：

- T2：dev 最佳阈值 0.9533 用到 frozen，Precision **0.9315**、Recall 0.7816，**未达 0.95**；
- T2-p 两个 seed：dev 阈值 0.9289 / 0.9325 用到 frozen，Precision **0.9424 / 0.9459**、
  Recall 0.7529 / 0.8046，均未达 0.95；frozen in-sample 95% 精度召回 0.7241 / 0.7644
  （T2 为 0.6839）；
- T0：dev 最佳阈值 0.9561 用到 frozen，Precision **0.9669**、Recall 0.6724，达标但召回仅 0.67。

- T2 微调把 dev 的 95% 精度召回从 0.801 提到 0.884，但在 frozen 上反而低于 T0
  （0.684 vs 0.764），与 5.1 的 frozen 结论一致：收益是 in-domain 的；
- in-sample 阈值迁移会掉精度：只有 T0 能跨 split 保住 0.95，但代价是三分之一的正例被拒；
- 结论：当前模型/数据无法同时满足“95% 精度 + 可接受召回”，生产门禁保持关闭；
  报告：`km_precision_t2_v0_1.md`、`km_precision_t0_v0_1.md`。

精度余量扫描（T2-p 两个 seed，dev 上按更高目标精度选阈值，再看 frozen）：

| dev 目标精度 | seed1 dev 阈值 | seed1 frozen P / R | seed2 dev 阈值 | seed2 frozen P / R |
| ---: | ---: | --- | ---: | --- |
| 0.95 | 0.9289 | 0.9424 / 0.7529 | 0.9325 | 0.9459 / 0.8046 |
| 0.96 | 0.9464 | 0.9481 / 0.7356 | 0.9410 | 0.9444 / 0.7816 |
| 0.97 | 0.9832 | 0.9667 / 0.6667 | 0.9797 | 0.9453 / 0.6954 |
| 0.98 | 0.9918 | 0.9817 / 0.6149 | 0.9911 | **0.9823 / 0.6379** |
| 0.99 | 0.9965 | 0.9737 / 0.4253 | 0.9926 | 0.9817 / 0.6149 |

- 要把 frozen 精度抬到 ≥0.95：seed1 需要 dev 0.97（frozen 0.9667），seed2 需要
  dev 0.98（frozen 0.9823）；**dev 0.95/0.96 在兩個 seed 上都不达标**；
- 0.97 不是稳妥阈值（seed2 只有 0.9453）；跨 split 至少要预留 +3 个百分点（dev 0.98），
  代价是 frozen 召回降到 0.61–0.64；
- 这说明“dev 上刚过 0.95”不足以支撑生产；也说明单 seed 的余量结论会高估或低估
  0.01–0.02，必须用多 seed/人工冻结集确认；
- 该结论仍基于 rule/llm 标签，不是人工 Gold；门禁最终判定需在人工冻结集上复算。

### 5.13 中文/英文与独立 claim 的 PR 差异

同一 T2 模型，按语言与来源拆分 development（`--language` / `--domain`）：

| 子集 | 样本 | positive | 阈值 0.5 的 P / R | 95% 精度下最高召回 | 阈值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 中文 dev 全部 | 409 | 213 | 0.9543 / 0.9812 | 0.9812 | 0.808 |
| 中文 zhwiki | 365 | 192 | 0.9746 / 1.0 | 1.0 | 0.808 |
| 中文独立 claim | 44 | 21 | 0.7727 / 0.8095 | **0.2381** | 0.998 |
| 英文 MultiNLI dev | 500 | 174 | 0.8629 / 0.8678 | 0.7759 | 0.968 |

- 中文整体 0.9543 / 0.9812 看似达标，但 365/409 来自与训练同源的 zhwiki；
- 44 条独立 claim（21 supported / 23 contradicted，更接近真实写作）在 0.5 阈值下
  Precision 只有 0.7727；要达到 95% 精度只能保 23.8% 召回；
- 英文 dev 也是同源 MultiNLI，95% 精度下召回 0.776；
- 结论：不能把“中文 dev 0.95”当作生产达标；同源 dev 明显高估泛化，人工冻结集
  必须覆盖独立写作/真实文档。报告：`km_precision_t2_zh_v0_1.md`、
  `km_precision_t2_zh_wiki_v0_1.md`、`km_precision_t2_zh_controlled_v0_1.md`、
  `km_precision_t2_en_v0_1.md`。

### 5.14 中文独立 claim 的失败案例（44 条诊断集）

对 44 条独立 claim（21 supported / 23 contradicted）逐条导出概率
（`--rows-out`），错误集中在四类：

| 类型 | 陈述 | 证据 | T2 P(supported) | 问题 |
| --- | --- | --- | ---: | --- |
| 逐字支持被判负 | B 品种平均亩产 580 公斤。 | 原文含同句 | 0.0734 | 相似即负例的捷径 |
| 逐字支持被判负 | 项目于 2023 年 3 月启动。 | 原文以同句开头 | 0.1197 | 同上 |
| 数值推理 | A 品种平均亩产比 B 品种高 40 公斤。 | 620 / 580 | 0.0020 | 需减法，未覆盖 |
| 比较方向 | B 品种平均亩产高于 A 品种。 | 620 > 580 | 0.8532 | 方向判断失败 |
| 术语替换 | 3 号泵于 2024 年 5 月完成中修。 | 原文为“大修” | 0.9917 | 近义词被当支持 |
| 术语替换 | 大修更换了叶轮和密封件。 | 原文为“轴承” | 0.9618 | 部件替换被当支持 |
| 分组数值 | 试验组有 240 例受试者。 | 试验组 120 例、总 240 例 | 0.9977 | 总量/分组混淆 |

- 逐字陈述被判 contradicted：现有 zhwiki 训练集中 supported 全是改写、
  contradicted 是“保留原句只改一个事实”的近复制，模型可能学到“高相似 = 负例”；
- 数值比较/术语替换是语义型错误，规则变异数据没有覆盖；
- T0 在同一 44 条上 0.5 阈值 P 0.6957 / R 0.7619，T2 为 0.7727 / 0.8095：
  微调有提升但都远未达标，95% 精度下 T0 召回 0.095、T2 0.238；
- DeepSeek 抽检这 44 条（`km_llm_verifier_audit.py`）：supported 21/21 一致，
  contradicted 只有 18/23 一致，5 条被判 insufficient。典型是“剩余预算**计划**用于
  设备采购”被判 contradicted“已全部用于”、“大修更换轴承”被判 contradicted
  “更换叶轮”、“三个试验点”被判 contradicted“全国所有稻区”——这些是**信息不足/
  过度概括**，不是矛盾。23 条 contradicted 里约 5 条标签过强；
- 所以 44 条诊断集的 P/R 本身带标签噪声：它仍能暴露模型短板，但不能当作最终盲测或
  95% 门禁的 Gold；报告 `docs/benchmarks/km_verifier_label_audit_v0_1.md`；
- 报告：`km_precision_t0_zh_controlled_v0_1.md`、`independent_rows*.jsonl`。

### 5.15 逐字支持增强（T2-v，混合结果）

针对 5.14 的“逐字陈述被判负”假设，新增 `core/benchmarks/km_build_verbatim.py`：
从 CMRC2018 / SQuAD2 的 direct_support 训练记录构造 1,400 条 verifier 样本
（zh 1,000 / en 400），`premise` 是上下文窗口、`claim` 是包含答案的原句（归一化后是
premise 的子串），标签 supported、`augmented=True`，只进 train。合并后 verifier train
5,675 → 7,075，其余 split 不变；用与 T2 相同的 LoRA 超参训练 1 epoch（1,725.8 s）。

| 模型 | dev Acc / Macro-F1 | frozen Acc / Macro-F1 | 独立 claim 0.5 P / R | 95% 精度下独立召回 |
| --- | ---: | ---: | ---: | ---: |
| T2（基线） | **0.9153 / 0.6741** | **0.810 / 0.605** | 0.7727 / 0.8095 | 0.2381 |
| T2-v（逐字增强） | 0.9032 / 0.6666 | 0.808 / 0.6039 | 0.5882 / 0.9524 | **0.3333** |

- 逐字正例确实把 supported 召回拉满（独立 claim 0.8095 → 0.9524），但精度从
  0.7727 掉到 0.5882，dev / frozen 也小幅下降——简单加正例让模型整体偏向 supported；
- 在固定 95% 精度下，独立 claim 召回从 0.238 提到 0.333，仍远不可用；
- 结论：捷径假设部分成立，但当前增强方式不是解法，不替换 T2 基线；下一步需要
  **等量**的逐字正例与“近复制负例”对照采样（控制 supported 先验），或显式数值比较特征；
- 报告：`km_t2v_frozen_v0_1.md`、`km_t2v_controlled_v0_1.md`。

### 5.16 等量逐字/近复制对照（T2-p，dev/frozen 稳定，独立提升不稳）

T2-v 的问题是一次性加了 1,400 条 supported，先验偏向正类。本轮改为**等量对照**：
`km_build_verbatim --paired-contradicted --require-pair` 只保留含数字的逐字正例，
并为每条生成“同句数字 +1”的 contradicted 对照；得到 1,288 条（644 supported /
644 contradicted，zh 928 / en 360），合并后 verifier train 5,675 → 6,963；
同超参 LoRA 1 epoch（1,675.6 s）。

| 模型 | dev Acc / Macro-F1 | frozen Acc / Macro-F1 | 独立 0.5 P / R | 95% 精度独立召回 |
| --- | ---: | ---: | ---: | ---: |
| T2（基线） | 0.9153 / **0.6741** | 0.810 / 0.605 | **0.7727** / 0.8095 | 0.2381 |
| T2-v（单向加正例） | 0.9032 / 0.6666 | 0.808 / 0.6039 | 0.5882 / **0.9524** | 0.3333 |
| T2-p seed1（等量对照） | **0.9153** / 0.6735 | 0.814 / 0.6078 | 0.7407 / **0.9524** | **0.4286** |
| T2-p seed2 | 0.9098 / 0.6704 | **0.816 / 0.6090** | 0.7143 / **0.9524** | 0.2381 |

- dev/frozen 在两个 seed 上稳定（dev 0.9153 / 0.9098，frozen 0.814 / 0.816），
  等量对照没有伤害主指标；
- **但独立 claim 与 HANS 的提升不稳定**：独立 95% 精度召回 seed1 0.4286、
  seed2 0.2381；HANS 95% 召回 seed1 0.3433、seed2 0.2133；单 seed 的“提升”
  不能作为采纳依据；
- PR 复核：frozen in-sample 95% 精度召回 0.7241 / 0.7644（T2 0.6839）；dev 阈值
  迁移到 frozen 的精度 0.9424 / 0.9459（T2 0.9315），仍低于 0.95；
- dev 整体 0.9153 被同分布子集抬高：按来源拆开是 multi_nli 0.8780 / 0.6572、
  wikipedia 0.9781 / 0.4910、controlled 0.8182 / 0.4083；与 frozen（SNLI 0.814）
  可比的应是 multi_nli 的 0.878，而不是 0.9153；
- 只拿 multi_nli dev 重新校准阈值，得到的阈值与全 dev 相同（0.9289），frozen 精度
  仍是 0.9424；wikipedia/controlled 校准反而更差。说明 0.05 的精度缺口是真实分布
  差异，不是混合 dev 造成的校准伪影；
- 0.5 阈值下独立 claim P 0.7407 / 0.7143、R 0.9524；要到 95% 精度需阈值约 0.998，
  只保住 5–9/21 个正例；
- 结论：T2-p 的 dev/frozen 主指标稳定，可作为后续研究基线；但“修复独立 claim
  召回”的结论不成立（seed 方差与 T2 相同），生产门禁仍以多 seed + 人工冻结集为准；
- 复现：先 `km_build_verbatim --paired-contradicted --require-pair`，再用
  `km_train` 训练 verifier LoRA；数据为 `verbatim_paired.jsonl` /
  `km_v0_1_verbpair.jsonl`（只进 train）。
- 报告：`km_t2p_frozen_v0_1.md`、`km_t2p_controlled_v0_1.md`、
  `km_t2ps2_frozen_v0_1.md`、`km_precision_t2ps2*.md`。
- 类别加权复测见 5.18（未采纳）。

### 5.17 Aligner 蒸馏（无加权失败，类别加权救回）

`km_distill` 扩展为 verifier/aligner 通用：teacher = aligner v3（mDeBERTa），
student = MiniLM 107M，5 类，query–claim 输入；train 6,003 / dev 1,476，
2 epoch，lr 2e-5，max_length 192，T=2.0，alpha=0.7，GPU fp16。

| 模型 | dev Acc | dev Macro-F1 | mismatch F1 | partial F1 |
| --- | ---: | ---: | ---: | ---: |
| Teacher（aligner v3） | 0.8439 | 0.4710 | 0.6557 | 0.0 |
| 多任务 MiniLM | 0.8277 | 0.4534 | - | - |
| MiniLM 蒸馏（无加权） | 0.8388 | 0.3403 | 0.0 | 0.0 |
| **MiniLM 蒸馏（类别加权）** | **0.8469** | **0.4789** | **0.6909** | **0.0** |

- 无加权时 6 条 partial 与 30 条 mismatch 全部被判成 direct/related，Macro-F1 掉到
  0.3403；打开 CE 逆频率加权（partial 50.0、mismatch 7.9、uncertain 1,200）后，
  mismatch F1 升到 0.6909（略高于 teacher），Macro-F1 0.4789、Acc 0.8469，
  耗时 211 s（batch 4 × accum 8）；
- partial 仍为 0：train 只有 24 条、dev 只有 6 条；uncertain 全数据 0 条；
- 结论：类别加权是 aligner 蒸馏的必要条件；student 可作为轻量研究候选，
  但 partial/uncertain 仍需独立人工数据，不进入生产与 ONNX 流程；
- 报告：`km_minilm_aligner_distill_v0_1.md`。

### 5.18 Verifier 类别加权（T2-pc，混合结果，未采纳）

T2-p 的 `insufficient` 仍是短板（dev F1 0.8258）。在完全相同的数据与 LoRA 超参上
打开 `km_train --class-weights`（权重 supported 0.598 / contradicted 0.602 /
insufficient 1.501 / ambiguous 1,740.75），1 epoch、耗时 2,018 s。

| 指标 | T2-p | T2-pc |
| --- | ---: | ---: |
| dev Acc / Macro-F1 | **0.9153 / 0.6735** | 0.9087 / 0.6686 |
| frozen Acc / Macro-F1 | 0.814 / 0.6078 | **0.816 / 0.6094** |
| 独立 claim 0.5 P / R | **0.7407 / 0.9524** | 0.6786 / 0.9048 |
| 独立 claim 95% 精度召回 | **0.4286** | 0.3810 |
| HANS 0.5 P / R | **0.6485 / 0.9900** | 0.6443 / 0.9900 |
| HANS 95% 精度召回 | **0.3433** | 0.2167 |
| dev 最佳阈值→frozen P / R | 0.9424 / 0.7529 | 0.9424 / 0.7529 |
| dev 0.96 目标→frozen P / R | 0.9481 / 0.7356 | **0.9545 / 0.7241** |

- 类别加权把 frozen 在 dev 0.96 余量下推过 0.95（0.9545，召回 0.7241），
  T2-p 则要到 dev 0.97 才过（0.9667 / 0.6667）；这是唯一的正向变化；
- 代价是 dev、独立 claim 与 HANS 的精度/召回全面下降（独立 95% 召回 0.429 → 0.381，
  HANS 0.343 → 0.217）；dev 0.95 阈值迁移仍是 0.9424，没有解决门禁；
- 结论：类别加权只改变了误差分布，没有解决跨 split 泛化；不采纳，T2-p 仍为
  verifier 研究基线；权重已清理（磁盘），指标保留在 `t2pc_train_metrics.json`；
- 报告：`km_precision_t2pc_v0_1.md`、`km_t2pc_frozen_v0_1.md`、
  `km_precision_t2pc_controlled_v0_1.md`、`km_precision_t2pc_ood_v0_1.md`。

### 5.19 Aligner 规则标签的 LLM 抽检（发现 partial 标签噪声）

用 DeepSeek Flash 对 aligner 规则标签做 5 类抽检：全部 30 条 `partial_support`，
另各抽 20 条 `constraint_mismatch` / `related_only` / `direct_support`，共 90 条；
只发送 query + claim，不发送规则标签；结果记 `llm_verified`，不是人工 Gold。
脚本 `core/benchmarks/km_llm_aligner_audit.py`，结果
`D:/ShiyuanData/evals/km_v0_1/llm_rule_label_audit_v2.jsonl`。

| 规则标签 | 抽样 | 与 LLM 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| direct_support | 20 | 19 | 0.95 |
| partial_support | 30 | 20 | 0.667 |
| related_only | 20 | 13 | 0.65 |
| constraint_mismatch | 20 | 20 | 1.00 |
| 总体 | 90 | 72 | 0.80 |

主要混淆：`partial→direct` 8、`partial→related` 1、`partial→mismatch` 1；
`related→partial` 4、`related→mismatch` 2、`related→direct` 1。

- `partial_support` 的 30 条里，有 8 条被 LLM 判为 direct。典型原因是“问题含年份、
  候选句不重复年份”并不等于部分支持：查询“2008–09 赛季有多少球队参加”，候选句
  “本届赛事有多达 13 队参加”已经回答了问题，只是用“本届”指代年份；规则却把它
  标成 partial。这类样本与 direct 直接冲突，是 partial 学不出来的重要原因；
- `related_only` 也只有 0.65 一致率，其中 4 条被判 partial、2 条被判 mismatch；
  说明 dev 上的 Macro-F1 有一部分在度量标签噪声，不能当作真实语义能力；
- `constraint_mismatch` 规则与 LLM 完全一致（20/20），年份冲突标签可信；
- LLM 复核本身也不稳定：同一批 dev partial（如 `0205`、`0357`）在不同批次组合下，
  会在 direct 与 partial 之间来回判；所以上表只能证明“规则 partial 边界不唯一”，
  不能把 LLM 标签当成修正后的真值；
- 结论：30 条 rule partial 不能继续作为训练标签；在人工 Gold 之前，aligner 的
  `partial` 指标（F1 0）应标注为“标签不可靠”，而不是“模型能力不足”。v3 基线仍
  只用于 direct / related / mismatch 的对照；250 条人工盲审包应优先覆盖 partial
  与 related 的边界，并在标注规范里明确“指代年份（本届/该赛季）算不算满足年份约束”，
  回收后再重建 aligner 训练/验收集；
- 报告：`docs/benchmarks/km_aligner_label_audit_v0_1.md`。

### 5.20 Aligner partial 标签移除与 seed 稳定性（v6）

§5.19 证明 30 条 rule partial 中有约三分之一标签过强。一个直接的问题是：能不能把这
30 条删掉？构造 `km_v0_1_nopartial.jsonl`（去掉 24 train + 6 dev partial），用与 v3
完全相同的 LoRA 超参训练 v6，并跑两个 seed。

| 模型 | 训练 partial | seed | Acc | Macro-F1 | direct F1 | related F1 | mismatch F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| v3 | 24 | 20261201 | 0.8439 | 0.4710 | 0.8476 | 0.8514 | 0.6557 |
| v3 | 24 | 20261202 | 0.8367 | 0.4722 | 0.8479 | 0.8362 | 0.6769 |
| v3 | 24 | 20261203 | 0.8367 | 0.3387 | 0.8337 | 0.8596 | **0.0000** |
| v6 | 0 | 20261201 | 0.8286 | 0.3355 | 0.8397 | 0.8380 | **0.0000** |
| v6 | 0 | 20261202 | 0.8117 | 0.4654 | 0.8230 | 0.8093 | 0.6944 |

- mismatch 是**双峰**的：6 次训练里 3 次学到 0.656–0.694，3 次完全不预测（F1 0）。
  v3 自己也有一个 seed 崩到 0，所以“v3 在 4 类上稳定可用”不成立；
- 删除 partial 既不是崩溃的充分条件（v6 seed2 仍有 0.694），也不是必要条件
  （v3 seed3 在保留 partial 时也崩）。partial 移除与 mismatch 崩溃没有稳定因果关系；
- direct/related 在 5 次非崩溃和 3 次崩溃中都保持 0.81–0.86，是稳定的；不稳定集中
  在只有 152 条 train / 30 条 dev 的 `constraint_mismatch`；
- 这 24 条 partial 标签本身仍不可靠（§5.19），但也不应为了解决 mismatch 而保留它们；
  partial 与 mismatch 是两个问题：前者缺人工 Gold，后者缺训练稳定性/样本量；
- 因此当前 aligner 只能作为**研究基线**：direct/related 可参考，mismatch 必须报告
  多 seed 分布（0 / 0.66 / 0.69），partial 指标不可用；
- 已试 `--weight-cap 20`：3 个 seed 里仍有 1 个 mismatch 接近崩溃（0.0645），
  cap 不是修复（§5.21），2 epoch 也没修复（§5.22）；boost 2 采样已消除崩溃
  （§5.23），但 mismatch 精度仍只有 0.42–0.57，需要更多 hard negatives/人工 Gold
  提升精度；在这些完成前不进入生产；
- 这也修正了 §5.1 的“mismatch 0.656–0.677”说法：那只是两次未崩溃的 seed；
- 指标：`km_a2np_metrics.json`、`km_a2np_s2_metrics.json`、
  `km_a2c_s2_metrics.json`、`km_a2c_s3_metrics.json`；
  数据：`km_v0_1_nopartial.jsonl`（只用于本实验，不替换 canonical 数据）；
- 复现：从 `km_v0_1_clean.jsonl` 过滤 `task==aligner and label==partial_support`
  生成 `km_v0_1_nopartial.jsonl`，再用 v3 的 LoRA 超参（batch 2 / grad 8 / lr 2e-4 /
  max_length 256 / 1 epoch / class-weights / seed 20261201 与 20261202）训练。

### 5.21 类别权重截断（`--weight-cap 20`）没有解决 mismatch 双峰

一个可能原因是类别权重极值：`uncertain` 只有 1 条 train，逆频率权重约 1,200；
`partial` 权重约 50。单条样本的巨型梯度可能在某些 seed 上把模型推离 mismatch。
`km_train` 新增 `--weight-cap`（纯函数 `class_weights(counts, labels, cap)`，默认 0
不截断），在 aligner v3 的完全相同数据/超参上把上限设为 20，跑 3 个 seed。

| 模型 | cap | seed | Acc | Macro-F1 | mismatch F1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| v3 | 0 | 20261201 | 0.8439 | 0.4710 | 0.6557 |
| v3 | 0 | 20261202 | 0.8367 | 0.4722 | 0.6769 |
| v3 | 0 | 20261203 | 0.8367 | 0.3387 | **0.0000** |
| v7 | 20 | 20261201 | 0.8503 | 0.4742 | 0.6571 |
| v7 | 20 | 20261202 | 0.8096 | 0.4533 | 0.6364 |
| v7 | 20 | 20261203 | 0.8388 | 0.3524 | **0.0645** |

- 截断后仍是 3 个 seed 里 1 个接近崩溃（0.0645，30 条 mismatch 只判对 1 条）；
- 于是目前 8 次 aligner 训练（v3 3 次、v6 2 次、v7 3 次）里，5 次 mismatch
  F1 0.64–0.69、3 次 0–0.065，双峰没有消失；
- cap 不是有效修复：它既没有稳定 mismatch，也没有稳定提升 Acc/Macro（v7 seed2
  Acc 0.8096 低于 v3 seed2 0.8367）。极端权重不是主因；
- 结论：不把 `--weight-cap` 作为默认配方；保留该参数供后续实验。2 epoch 也已试过
  （§5.22），mismatch 仍为 0；boost 2 采样（§5.23）已消除双峰（3/3 seed），
  但精度仍只有 0.42–0.57；下一步应增加年份/数值冲突 hard negatives 或人工 Gold
  提升精度；在这些完成前，aligner 的 mismatch 只能报告多 seed 分布，不能报单次 F1；
- 代码：`core/benchmarks/km_train.py` 的 `class_weights` 与 `--weight-cap`，
  测试 `tests/test_km_train.py::test_class_weights_and_cap`；
- 指标：`km_a2cap_s1_metrics.json`、`km_a2cap_s2_metrics.json`、
  `km_a2cap_s3_metrics.json`。

### 5.22 Aligner 2 epoch：direct/related 提升，mismatch 仍为 0

用 v3 的相同数据/超参再跑 2 epoch（seed 20261201）：

| 模型 | epoch | Acc | Macro-F1 | direct F1 | related F1 | mismatch F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| v3 | 1 | 0.8439 | 0.4710 | 0.8476 | 0.8514 | 0.6557 |
| v8 | 2 | **0.8726** | 0.3534 | **0.8865** | **0.8806** | **0.0000** |

- 多跑一个 epoch 把 direct / related 各提高约 3–4 个点，但 mismatch 仍完全不预测；
- 说明 mismatch 不是“训练不够”，继续加 epoch 只会强化 direct/related 的主导地位；
  Macro-F1 反而因 mismatch/partial/uncertain 全 0 而下降；
- 结合 §5.20/§5.21：partial 移除、权重截断、2 epoch 都未消除双峰；boost 2 采样
  可以消除崩溃（§5.23），但精度仍只有 0.42–0.57。要提升精度必须从数据入手
  （更多年份/数值冲突 hard negatives、人工 Gold 或独立 mismatch 头），而不是继续
  调 epoch；
- 因此 v3 1 epoch 仍作为 direct/related 的研究基线；mismatch 指标必须报多 seed
  分布（0–0.69），不能报单次结果；
- 指标：`km_a2e2_metrics.json`。

### 5.23 Mismatch 稀有类采样加权：3/3 seed 不再崩溃

类别权重只改变“抽到 mismatch 时”的损失权重，但 batch 2 下多数 step 根本抽不到
mismatch（152/6,003 ≈ 2.5%）。新增 `--sampler-boost-label` /
`--sampler-boost-factor`：用 `WeightedRandomSampler` 提高指定标签的采样频率，
其余样本保持自然频率。纯函数 `sampling_weights(labels, boost_label, factor)`。

| 配置 | seed | Acc | Macro-F1 | mismatch P | mismatch R | mismatch F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| v3 基线 | 1 | 0.8439 | 0.4710 | 0.6452 | 0.6667 | 0.6557 |
| v3 基线 | 2 | 0.8367 | 0.4722 | 0.6286 | 0.7333 | 0.6769 |
| v3 基线 | 3 | 0.8367 | 0.3387 | 0.0000 | 0.0000 | 0.0000 |
| boost 5 + 类别权重 | 1 | 0.7649 | 0.4286 | 0.4500 | 0.9000 | 0.6000 |
| boost 5 + 类别权重 | 2 | 0.7940 | 0.4382 | 0.4355 | 0.9000 | 0.5870 |
| boost 5（无类别权重） | 1 | 0.7913 | 0.4349 | 0.4219 | 0.9000 | 0.5745 |
| boost 5（无类别权重） | 2 | 0.7412 | 0.4161 | 0.4308 | 0.9333 | 0.5895 |
| **boost 2 + 类别权重** | 1 | 0.8327 | 0.4510 | 0.4154 | 0.9000 | 0.5684 |
| **boost 2 + 类别权重** | 2 | 0.8191 | 0.4649 | 0.5682 | 0.8333 | 0.6757 |
| **boost 2 + 类别权重** | 3 | 0.8266 | 0.4494 | 0.4386 | 0.8333 | 0.5747 |

- boost 5 的 4 次（含/不含类别权重）全部学到 mismatch，boost 2 的 3 次也全部学到；
  这是目前唯一消除了“0 / 0.66”双峰的干预；
- boost 5 过度预测 mismatch（P 0.42–0.45，R 0.90–0.93），direct/related 被压到
  0.72–0.81，Acc 掉 4–9 个点；去掉类别权重并没有解决过预测，说明主因是采样频率；
- **boost 2 + 类别权重**是目前的折中点：3 个 seed 的 mismatch F1 为
  0.568 / 0.676 / 0.575（均值 0.606，方差远小于 v3 的 0 / 0.656 / 0.677），
  Acc 0.819–0.833，仅比 v3 低约 1 个点；代价是 mismatch 精度仍只有 0.42–0.57；
- 结论：把 boost 2 + 类别权重作为 aligner 的**研究稳定化配方**（不是生产配方）；
  仍需 3+ seed、更多 mismatch dev（当前仅 30 条）和人工 Gold 才能确认；
  boost 5 只用于证明频率不足是崩溃主因，不采纳；
- 代码：`km_train.sampling_weights`、`--sampler-boost-label`、
  `--sampler-boost-factor`；测试 `test_km_train.py::test_sampling_weights_boost_one_label`；
- 指标：`km_a2boost_s1/s2_metrics.json`、`km_a2boost5nw_s1/s2_metrics.json`、
  `km_a2boost2_s1/s2/s3_metrics.json`。

### 5.24 数值冲突 hard negatives（失败实验）

boost 2 把 mismatch 的召回稳定在 0.83–0.90，但精度只有 0.42–0.57。为了提升精度，
从 aligner train 的 2,906 条 direct 中抽取“query 与 claim 共享非年份数字”的记录，
把 claim 中该数字 +1，构造 131 条 `constraint_mismatch` hard negatives
（zh 103 / en 28，`augmented=True`，只进 train），再叠加 boost 2 + 类别权重训练。

| 模型 | seed | Acc | Macro-F1 | mismatch P | mismatch R | mismatch F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| boost 2（基线） | 1 | 0.8327 | 0.4510 | 0.4154 | 0.9000 | 0.5684 |
| boost 2（基线） | 2 | 0.8191 | 0.4649 | 0.5682 | 0.8333 | **0.6757** |
| + 数值冲突 | 1 | 0.7886 | 0.4220 | 0.3611 | 0.8667 | 0.5098 |
| + 数值冲突 | 2 | 0.7493 | 0.4070 | 0.3590 | 0.9333 | 0.5185 |

- 两个 seed 都变差：mismatch 精度从 0.42–0.57 降到 0.36，Acc 掉 3–7 个点；
- 原因：模型把“任何数字不同”都当成 mismatch，而 dev 的 mismatch 主要是年份冲突，
  数字冲突把边界推向“过度报警”，direct/related 被误判为 mismatch；
- 与 Hotpot 的教训一致：规则生成的 hard negatives 如果与目标构念不完全一致，
  增加数量只会放大错误边界，不能提升精度；
- 结论：不采纳数值冲突 hard negatives；boost 2 + 类别权重仍是当前最好的稳定化配方，
  但 mismatch 精度仍不足以进入生产。要提升精度，需要人工确认的冲突样本或显式约束
  输入，而不是继续扩大规则变体；
- 代码：`core/benchmarks/km_build_numeric_conflicts.py`、
  `tests/test_km_build_numeric_conflicts.py`；报告
  `docs/benchmarks/km_numeric_conflicts_v0_1.md`；指标 `km_a2nc_s1/s2_metrics.json`。

### 5.25 T0 + T2-p 集成门禁与 Wilson 区间

95% 精度一直按点估计报告。为判断是否“统计上证明”，用 `km_precision_eval
--rows-out` 导出 T0 与 T2-p 的逐行概率，在 dev 上调阈值、到 frozen 上复核，并计算
Wilson 95% 置信区间。脚本 `core/benchmarks/km_ensemble_eval.py`。

| 策略 | dev P / R | frozen P / R | frozen Wilson 低 | 接受数 |
| --- | --- | --- | ---: | ---: |
| T0 | 0.9509 / 0.8010 | 0.9669 / 0.6724 | 0.9181 | 121 |
| T2-p | 0.9549 / 0.8760 | 0.9424 / 0.7529 | 0.8905 | 139 |
| min（AND） | 0.9516 / 0.8630 | 0.9338 / 0.8103 | 0.8824 | 151 |
| **max（OR）** | 0.9518 / 0.8682 | **0.9531 / 0.7011** | 0.9015 | 128 |
| avg 0.25 | 0.9510 / 0.8527 | 0.9324 / 0.7931 | 0.8801 | 148 |
| avg 0.50 | 0.9539 / 0.8553 | 0.9324 / 0.7931 | 0.8801 | 148 |
| avg 0.75 | 0.9518 / 0.8682 | 0.9333 / 0.8046 | 0.8816 | 150 |

- **max 集成**（任一模型高分即接受）在 dev 0.95 下 frozen 点估计 0.9531 / 0.7011，
  比 T0 的召回 0.6724 高约 2.9 个点，且点估计过 0.95；T2-p 单独只有 0.9424，不过线；
- 但 Wilson 95% 下界只有 **0.9015**，没有统计证明 0.95；T0 单独是 0.9181；
- max 集成把 dev 目标提到 0.96 时，frozen 0.9828 / 0.6552，Wilson 下界 0.9393，
  仍 <0.95；0.97 时 0.9811 / 0.5977，下界 0.9338；
- 原因：frozen 只有 500 条，接受约 120 条；即使 100/100 全对，Wilson 下界也只有
  0.963。要让下界过 0.95，需要约 120 条接受且 0 错，或更大的冻结集；
- 剩余的错不是标签噪声，而是高置信的过度蕴含（§5.26），无法靠阈值剔除；
- 结论：max 集成是当前最好的“点估计过线”方案，但**没有统计证明**；不能把 0.9531
  当作生产达标。后续所有门禁必须同时报告 Wilson 下界；人工冻结集若只有 200–400 条，
  也需要保证接受样本数足够；
- 代码：`km_ensemble_eval.py`、`tests/test_km_ensemble_eval.py`；报告
  `docs/benchmarks/km_ensemble_gate_v0_1.md`。

### 5.26 95% 门禁剩余的假阳性：过度蕴含

把 T0 在阈值 0.9561、max 集成在 0.9683 的 frozen 假阳性逐条导出，全部是 SNLI 的
`insufficient`（neutral）被高置信判成 supported：

| id | premise | claim | T0 / T2-p | 问题 |
| --- | --- | --- | ---: | --- |
| 000123 | An old woman watches a man look down at some balls | An elderly female is stalking a male | 0.958 / 0.985 | “stalking” 原文未出现 |
| 000215 | This child is on the library steps | The child is on the steps inside the library | 0.959 / 0.985 | “inside” 原文未出现 |
| 000308 | Group of people wearing black shirts riding in an open top vehicle | Froends ride in an open top vehicle together | 0.949 / 0.972 | “friends” 原文未出现 |
| 000351 | People are on an escalator waiting ... | The people are going up on the escalator | 0.913 / 0.976 | 方向未说明 |
| 000360 | A birthday party for many little people to enjoy | Children enjoying a birthday party | 0.994 / 0.998 | “little people” 是否等于 children 有歧义 |
| 000362 | A birthday party for many little people to enjoy | Children at a birthday party | 0.993 / 0.998 | 同上 |

- 这些不是标签噪声，而是模型**过度蕴含**：claim 补了原文没有的细节（stalking /
  inside / friends / 方向），或把歧义表述当成等价；
- 两个 0.99 的 case（000360/000362）无法靠提高阈值剔除：dev 目标 0.98 时 frozen
  接受数直接为 0，说明真阳性也在同一区间，阈值无法分离；
- 这也解释了 Wilson 下界为什么过不了 0.95：剩下的错误是高置信的语义错误，不是
  阈值校准问题；
- 要缩小这个缺口，需要“欠指定/过度概括”型 hard negatives（人工或高质量生成），
  而不是继续调阈值或加同分布样本；当前 95% 门禁仍不满足。

### 5.27 Insufficient 2 倍采样：点估计首次过 0.95

§5.26 的假阳性都是 neutral→supported 的过度蕴含。用 `--sampler-boost-label
insufficient --sampler-boost-factor 2` 提高 insufficient 采样频率（不加类别权重），
其余与 T2-p 相同（batch 1 / grad 16 / lr 2e-4 / max_length 192 / 1 epoch）。

dev 目标 0.95 时：

| 模型 | seed | dev Acc / Macro-F1 | dev 阈值 | frozen P / R | Wilson 低 | 接受数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| T2-p | 1 | 0.9153 / 0.6735 | 0.9289 | 0.9424 / 0.7529 | 0.8905 | 139 |
| T2-p | 2 | 0.9098 / 0.6704 | — | 0.9459 / — | — | — |
| **ins2** | 1 | 0.9010 / 0.6640 | 0.8708 | **0.9549 / 0.7299** | 0.9051 | 133 |
| **ins2** | 2 | 0.9076 / 0.6678 | 0.9200 | **0.9500 / 0.7644** | 0.9004 | 140 |
| **ins2** | 3 | 0.9120 / 0.6725 | 0.8730 | 0.9342 / 0.8161 | 0.8831 | 152 |

dev 目标提高到 0.97（保守阈值）：

| 模型 | seed | frozen P | frozen R | tp / fp | Wilson 低 |
| --- | ---: | ---: | ---: | ---: | ---: |
| ins2 | 1 | 0.9813 | 0.6034 | 105 / 2 | 0.9344 |
| ins2 | 2 | 0.9821 | 0.6322 | 110 / 2 | 0.9372 |
| ins2 | 3 | 0.9752 | 0.6782 | 118 / 3 | 0.9296 |

- dev 0.95 时 ins2 是 **2/3 seed** 过点估计（0.9549 / 0.9500 / 0.9342），
  不是 3/3；seed3 的阈值迁移失败，说明只报单 seed 或只跑两个 seed 会高估稳定性；
- 把 dev 目标提高到 **0.97**，三个 seed 都过点估计（0.975–0.982），代价是召回
  降到 0.60–0.68；这是目前最稳定的 verifier 工作点；
- 但 Wilson 下界仍只有 0.929–0.937：每个 seed 仍有 2–3 个高置信假阳性
  （§5.26 的过度蕴含/歧义标签），阈值无法剔除；
- 结论：ins2 + dev 0.97 是“点估计稳定、统计未证明”的研究配方；
  要真正过 0.95，需要人工裁决这 2–3 条歧义样本，或把冻结集扩到能容纳 0 错的
  100+ 接受样本；在此之前不能作为生产 verifier；
- 指标：`km_t2p_ins2_metrics.json`、`km_t2p_ins2_s2_metrics.json`、
  `km_t2p_ins2_s3_metrics.json`、`precision_t2p_ins2*.json`；
  报告 `docs/benchmarks/km_ensemble_ins2_gate_v0_1.md`、
  `km_ensemble_ins2_s2_gate_v0_1.md`。

### 5.28 全量 T3 全参数（本地 128 长度，2026-12-02）

这是唯一真正跑完的**全量 T3**（不是子集 pilot）：train 6,963（`km_v0_1_verbpair.jsonl`）、
dev 909、frozen 500；1 epoch、有效 batch 16（batch 2 × grad 8）、lr 2e-5、
max_length **128**、fp16 + Adafactor + 梯度检查点、435 步、耗时 1,154.6 s（19.2 分钟）、
峰值显存 3,629 MB、seed 20261201。模型 `D:/ShiyuanData/models/km_t3_full128_v0_1`。

| 指标 | dev | frozen_test |
| --- | ---: | ---: |
| Accuracy | 0.9021 | 0.8220 |
| Macro-F1（含空类 ambiguous） | 0.6630 | 0.6145 |
| supported F1 | 0.9135 | 0.8851 |
| contradicted F1 | 0.9322 | 0.8246 |
| insufficient F1 | 0.8063 | 0.7484 |

dev 调阈值 → frozen：

| dev 目标 | dev 阈值 | frozen P / R | tp / fp | Wilson 低 |
| ---: | ---: | ---: | ---: | ---: |
| 0.95 | 0.9256 | 0.9371 / 0.7701 | 134 / 9 | 0.8847 |
| 0.96 | 0.9497 | 0.9474 / 0.7241 | 126 / 7 | 0.8953 |
| 0.97 | 0.9724 | **0.9593 / 0.6782** | 118 / 5 | 0.9084 |
| 0.98 | 0.9804 | 0.9725 / 0.6092 | 106 / 3 | 0.9222 |

T0 + T3 集成（`km_ensemble_eval`，dev 0.95）：

| 策略 | frozen P / R | Wilson 低 | 接受数 |
| --- | ---: | ---: | ---: |
| max | **0.9737 / 0.6379** | 0.9255 | 114 |
| t0 单独 | 0.9669 / 0.6724 | 0.9181 | 121 |
| t3 单独 | 0.9371 / 0.7701 | 0.8847 | 143 |

真实语料 Advisory（137 Gold Atom，53 对测试，max_length 128）：模型直接判断
Acc 0.9623 / P 1.0 / R 0.913（21 / 23 正例，2 个漏判）；旗标 10、有效 8、误导 2，
旗标准确率 0.8、复核率 0.1887；T2-p 在同一测试集是 R 1.0、旗标准确率 1.0、
复核率 0.1509，T3 略差。说明 T2-p 的同句对照已修复“同句判 contradicted”的回退，
T3 没有额外收益。

44 条独立 claim（development / controlled，T3 128）：0.5 阈值 P 0.7037 / R 0.9048；
in-sample 95% 精度阈值 0.9907 时 11 TP / 0 FP、召回 **0.5238**（T2-p 两 seed 为
0.429 / 0.238），是当前最好的独立召回；但阈值是在同一 44 条内选的，样本小且乐观，
不能当泛化结论。

dev 0.97 阈值下 frozen 的 5 个假阳性（全部 SNLI，均为 `insufficient` 被判 supported）：

| id | premise → claim | 问题 |
| --- | --- | --- |
| 000123 | 老妇人看着男人低头看地上的球 → “An elderly female is stalking a male.” | 过度推断（“看”被推成“跟踪”），也接近标签歧义 |
| 000308 | 一群穿黑衣坐敞篷车的人 → “Froends ride in an open top vehicle together.” | SNLI 原始标签噪声（语义一致却被标 neutral，claim 还有拼写错误） |
| 000351 | 人们在扶梯上等待、看玻璃外 → “The people are going up on the escalator.” | 把“等待到达”过度推断为“向上” |
| 000360 | 侏儒的生日聚会 → “Children enjoying a birthday party.” | 把 “little people” 过度等同为 children |
| 000362 | 同上 → “Children at a birthday party.” | 同上 |

5 条中 4 条是过度蕴含（000123/000351/000360/000362），1 条（000308）更像原始标签
噪声；它们正好覆盖 `frozen_label_adjudication.csv` 的盲审样本。阈值无法把这类
高置信错误与真正例分开，必须靠人工裁决或更细的标签规范。

结论：

- 全量 T3 在 1 epoch / 128 长度下 dev 0.9021 / frozen 0.8220，与 T2-p（dev 0.9153 /
  frozen 0.814）同一量级，**没有出现全参数应有的增益**，与 pilot 的“数据量比训练模式
  更关键”一致；
- dev 0.97 时 frozen 点估计 0.9593 过线，但 Wilson 下界只有 0.9084；T0+T3 max 集成
  0.9737 / 0.6379 的 Wilson 也只有 0.9255，仍未统计证明；
- 192 长度在 4 GB 卡上不可行：内存贴合上限触发 WDDM 分页，13 步后步时恶化到
  50–114 s（推算约 7 h/epoch），已中止；384 长度 / 多 epoch 的正式 T3 仍需 Colab；
- 域外 HANS 600：0.5 阈值 P 0.6429 / R 0.99，95% 精度下召回仅 0.0033（1 TP / 0 FP），
  128 长度下模型几乎完全预测 supported，比 T2-p（0.3433）更差；T3 的 in-domain
  收益没有转化为域外能力；
- 该结果受 128 截断、1 epoch、fp16/Adafactor 限制，不是收敛结果，只作为“本地能做到
  什么程度”的可复现证据；
- 产物：`D:/ShiyuanData/models/km_t3_full128_v0_1/metrics.json`、
  `D:/ShiyuanData/evals/km_v0_1/{km_t3full128_frozen,precision_t3full128,precision_t3full128_independent,ensemble_t3full128,advisory_t3full128,km_t3full128_ood,precision_t3full128_ood}.json`；
  报告 `docs/benchmarks/km_t3_full128_{frozen,precision,independent,ensemble,advisory,ood}_v0_1.md`、
  `km_t3_full128_precision_ood_v0_1.md`。

### 5.29 人工盲审包的 LLM 预审（300 + 250，非 Gold）

在人工回收前，用 DeepSeek Flash 对已导出的盲审包做独立预审：只发送 premise + claim
（verifier）或 query + claim（aligner），不发送隐藏标签；结果为 `llm_verified`，
**不能转为 frozen_test，也不改任何门禁**。目的只是估计包内标签噪声、给人工标注
排出重点复核条目。

Verifier 包（300 条，总体一致率 **0.8633**）：

| 隐藏标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| supported | 123 | 103 | 0.8374 |
| contradicted | 126 | 108 | 0.8571 |
| insufficient | 51 | 48 | 0.9412 |

| 来源 | 条数 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| multi_nli | 154 | 129 | 0.838 |
| zhwiki_deepseek | 102 | 92 | 0.902 |
| independent_claims_v0_7 | 44 | 38 | 0.864 |

主要分歧：supported→insufficient 20（multi_nli 12、zhwiki 8）、
contradicted→insufficient 17（multi_nli 10、独立 claim 6、zhwiki 1）、
insufficient→supported 2、contradicted→supported 1、insufficient→ambiguous 1。
44 条独立 claim 中 6 条 contradicted 被 LLM 判为 insufficient，与此前抽检
（23 条中 5 条）方向一致，进一步说明“只改一个事实”的负例标签过强。

Aligner 包（250 条，总体一致率 **0.908**）：

| 隐藏标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| direct_support | 108 | 104 | 0.963 |
| related_only | 106 | 87 | 0.8208 |
| constraint_mismatch | 30 | 30 | 1.0 |
| partial_support | 6 | 6 | 1.0 |

| 来源 | 条数 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| cmrc2018 | 138 | 130 | 0.942 |
| squad_v2 | 112 | 97 | 0.866 |

主要分歧：related_only→constraint_mismatch 8（全部 squad_v2）、related→partial 6、
related→direct 3、related→uncertain 2、direct→partial 3、direct→related 1。
**30 条 mismatch 与 6 条 partial 全部一致**，说明包内 mismatch 标签本身是可读的；
此前 mismatch 训练双峰更可能是采样/优化不稳定，而不是这 30 条标签噪声。

另外两个小包：

- **冻结标签裁决包（6 条）**：4 条 insufficient 一致；`000360/000362`
  （“little people” vs “children”）被 LLM 判为 supported，与微调模型犯的是同一个
  过度蕴含错误。说明 LLM 无法裁决这两条，必须人工；也解释了为什么不能用 LLM
  预审去“修正”冻结标签。
- **Hotpot 规则核验包（60 条中 59 条可在 Hotpot 数据中匹配）**：单跳 supporting fact
  的 partial 规则一致率 0.8305（49/59），7 条被判 related、2 条 direct、1 条 mismatch；
  规则方向大致成立但不精确，与 §3.7 的“partial 构念不一致导致负迁移”结论一致。

结论与限制：

- 一致率不是准确率，LLM 复核偏保守（把 supported/contradicted 降为 insufficient）；
  但分歧集中在“是否强到可判支持/反驳”，恰好是人工最需要裁决的部分；
- verifier 包若直接用机器预审转冻结集，会有约 13.7% 分歧；aligner 约 9.2%，
  集中在 related；因此**不能**用 LLM 预审替代人工 Gold；
- 人工回收时应优先复核上述分歧条目；包内隐藏标签分布、盲化格式不变；
- 报告：`docs/benchmarks/km_packet_{verifier,aligner,adjudication,hotpot}_llm_audit_v0_1.md`；
  原始逐条结果在
  `D:/ShiyuanData/evals/km_v0_1/packet_{verifier,aligner,adjudication,hotpot}_llm_audit.jsonl`。

### 5.30 SNLI 冻结集的 LLM 预审（500 条，标签噪声估计）

冻结集是 95% 精度门禁的唯一 500 条参照，必须知道它本身的标签质量。用同一 DeepSeek
Flash 流程对全部 500 条 blind 复核（只发 premise + claim），结果 `llm_verified`：

| 隐藏标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| supported | 174 | 151 | 0.8678 |
| contradicted | 164 | 97 | **0.5915** |
| insufficient | 162 | 154 | 0.9506 |

未返回 2 条（`000225`、`000342`）；总体一致率 0.804。主要混淆：

| 规则 → LLM | 数量 |
| --- | ---: |
| contradicted → insufficient | **67** |
| supported → insufficient | 21 |
| supported → ambiguous | 2 |
| insufficient → supported | 4 |
| insufficient → contradicted | 2 |

抽样看 contradicted→insufficient 的前几条：

| id | premise → claim | 问题 |
| --- | --- | --- |
| 000005 | 笑着的绿头巾女人 → “The woman has been shot.” | 原文完全没提枪击，不是“矛盾”而是“不足以判断” |
| 000008 | 老人拿包裹在广告前摆姿势 → “A man walks by an ad.” | 原文未说走过，属不充分 |
| 000014 | 路虎驶过河流 → “A sedan is stuck in the middle of a river.” | 车型/状态均未出现，属不充分 |
| 000015 | 男子在舞台弹电吉他 → “A man playing banjo on the floor.” | 乐器/地点不同，但原文未排除，属不充分 |

这正是 SNLI 的 contradiction 与 SourceLoom `contradicted` 的定义差异：SNLI 标注中
存在大量“not entailed → contradiction”的样本，而 SourceLoom 要求“与原文明确冲突”。
后果：

- 4 类 verifier 在 SNLI 上学习 contradicted/insufficient 边界时，会看到大量
  “不充分”被标成“矛盾”的样本，这与真实业务的标签定义不一致；
- 但 95% 精度门禁以 `supported` 为正类，主要受 supported 侧标签影响；
  supported 的一致率 0.8678，21/174 被判 insufficient，说明仍有约 12% 的
  参照正例可争议；
- 用 LLM 参照做敏感性检查（**不是 Gold**）：T3 在 dev 0.97 的 123 条接受中，
  金标精度 0.9593，但按 LLM 参照只有 0.9106（7 条金标 supported 被 LLM 判
  insufficient）；ins2 seed1 的 107 条接受中，金标 0.9813、LLM 参照 0.9346。
  标签不确定性足以把点估计拉低 2–5 个点；
- Wilson 95% 区间只覆盖抽样误差，不覆盖标签误差；因此现有 0.953–0.981 的
  点估计不能证明“真实精度 ≥0.95”，人工 Gold 仍是必要条件；
- LLM 参照偏保守（67 条 contradicted→insufficient），不能用来改写冻结标签；
  报告 `docs/benchmarks/km_frozen_llm_audit_v0_1.md`，逐条结果
  `D:/ShiyuanData/evals/km_v0_1/frozen_llm_audit.jsonl`。

### 5.31 词嵌入 FP16：225 MiB 且与 fp32 预测完全一致（Phase D）

INT8 全图量化崩溃后，换一个只压缩词嵌入表的路径：MiniLM 107M 的
`roberta.embeddings.word_embeddings.weight` 是 250,002 × 384，fp32 占 384 MiB，
而 transformer 只有约 11M 参数。把该 initializer 转 float16，并在 `Gather` 之后
插入 `Cast(to=FLOAT)`，其余层保持 fp32（`core/benchmarks/km_onnx_embed_fp16.py`）。

| 版本 | 体积 MiB | 冷启动 s | P50 / P95 ms | dev Acc / F1 | frozen Acc / F1 | 与 torch 一致率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ONNX fp32 | 408.3 | 0.43 | 17.8 / 30.1 | 0.870 / 0.635 | 0.686 / 0.513 | 1.0 |
| **嵌入 FP16** | **225.2** | **0.23** | 18.0 / 19.0 | **0.870 / 0.635** | **0.686 / 0.513** | **1.0** |

- dev 300 与 frozen 500 上，嵌入 FP16 与 fp32 的预测逐条一致（consistency 1.0，
  混淆矩阵相同）；延迟不变，冷启动从 0.43 s 降到 0.23 s；
- **体积首次达到 ≤300 MiB 目标**，且没有 INT8 那种 0.35–0.54 的精度崩溃；
- 但学生本身质量未变：frozen 0.686 / Macro-F1 0.513，95% 精度门禁仍不可用；
  该结果只关闭“体积”这一项技术验证，不改变生产结论；
- mDeBERTa 的词嵌入是 250k × 768（fp32 768 MiB），同样处理只能到约 730 MiB，
  仍高于 300 MiB；质量基线无法靠这一招进入端侧；
- 报告里的 RSS 是同一进程先后加载两个 session 的总量（约 846 / 812 MiB），
  不是单模型 RSS，不能直接引用；
- 复现：
  `python -m benchmarks.km_onnx_embed_fp16 --model <minilm> --data <verbpair.jsonl> --split development --limit 300 --max-length 192 --output <dir> --json ... --report ...`；
- 报告：`docs/benchmarks/km_minilm_embedfp16_dev_v0_1.md`、
  `km_minilm_embedfp16_frozen_v0_1.md`；JSON 在
  `D:/ShiyuanData/evals/km_v0_1/minilm_embedfp16{,_frozen}.json`。

### 5.32 Aligner T3 全参数：mismatch 不再双峰（2 seed，2026-12-02）

配置：mDeBERTa 全参数，train 6,003 / dev 1,486，1 epoch、batch 2×8、lr 2e-5、
max_length 128、fp16 + Adafactor + 梯度检查点 + 类别权重，
seed 20261201 / 20261202，各约 11 分钟（660.7 s / 715.4 s）。

| seed | dev Acc | Macro-F1 | direct F1 | related F1 | mismatch P / R / F1 | cmrc mismatch F1 | squad mismatch F1 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.8863 | 0.5106 | 0.8886 | 0.8930 | 0.6750 / 0.9000 / **0.7714** | 0.9200 | 0.4000 |
| 2 | 0.8647 | 0.5124 | 0.8641 | 0.8703 | 0.8571 / 0.8000 / **0.8276** | 0.8571 | 0.6667 |

对照 LoRA：v3 三个 seed 的 mismatch F1 为 0 / 0.6557 / 0.6769；boost 2 + 类别权重
为 0.568–0.676（P 0.42–0.57）。全参数两 seed 的 mismatch F1 **0.7714 / 0.8276**，
P 0.675 / 0.857，且 Acc（0.8647–0.8863）高于 LoRA v3 的 0.8439，**没有出现双峰**。

- 第三个 seed（20261203）在 319/375 步因 GPU WDDM 分页中止：步时从 1.8 s 恶化到
  108 s，未产出模型；这是本地 4 GB 卡的资源限制，不是训练代码错误；
- partial 仍为 0（dev 只有 6 条），uncertain 未生成；无 aligner frozen_test，
  dev 标签是 rule_verified，因此只能作为“研究稳定化”证据，不能进生产；
- 两个 seed 的 mismatch 精度仍有差距（0.675 vs 0.857），squad_v2 子集只有 4 条
  mismatch，域内数字波动大；需要第三 seed 或人工冻结集确认；
- 解释：全参数更新让 encoder 真正适配 query–claim，LoRA 在 152 条 mismatch 上
  优化不稳定；这与“数据量比训练模式更关键”的 verifier 结论不矛盾——aligner 的
  瓶颈是稀有类优化，不是数据总量；
- 报告：`docs/benchmarks/km_a3_full128_dev_v0_1.md`、
  `km_a3_full128_s2_dev_v0_1.md`；JSON 在
  `D:/ShiyuanData/evals/km_v0_1/a3_full128{,_s2}_dev.json`。

### 5.33 人工 Gold 回收与门禁复算（2026-12-02）

二轮人工复核 CSV 已回收并导入：verifier 300、aligner 250，全部
`frozen_test + human_verified`（`annotator=user_attested_human`）。用户确认判定
由本人完成、AI 仅协助整理 CSV；`reviewer_id` 未提供，因此用
`user_attested_human` 记录，追溯性弱于实名。二轮相对一轮：verifier 改 8 条、
aligner 改 3 条。与原隐藏标签一致率：verifier 0.8567、aligner 0.824。

Verifier Gold（300；supported 106 / contradicted 99 / insufficient 89 / ambiguous 6）：

| 模型 | Acc | Macro-F1 | supported P/R | dev 0.95→Gold P/R | Wilson 低 |
| --- | ---: | ---: | ---: | ---: | ---: |
| T0 | 0.7933 | 0.5973 | 0.7742 / 0.9057 | 0.8087 / 0.8774 | 0.7273 |
| T2-p | **0.8100** | **0.6046** | 0.7769 / 0.9528 | 0.7840 / 0.9245 | 0.7040 |
| ins2 | 0.8033 | 0.6027 | 0.7519 / 0.9434 | 0.7795 / 0.9340 | 0.6998 |
| T3（128） | 0.8000 | 0.5991 | 0.7615 / 0.9340 | **0.8067 / 0.9057** | 0.7266 |

- **阈值修正**：Gold 的 300 条来自 development，阈值改为在 dev 去掉 Gold 后的 609 条上
  重选；dev 0.97 时 Gold P/R 为 T0 0.8365 / T2-p 0.7917 / ins2 0.7903 / T3 0.8120；
- Gold 不是独立冻结集：文档/家族与剩余 dev 重叠，只能算 in-domain 人工复核集；
- 300 条内选 95% 阈值时，最高召回只有 T3 0.566 / ins2 0.585（各 3 个假阳性）；
- ambiguous 仍全部漏判；insufficient 召回 0.58–0.62 是主要短板；
- controlled（44 条独立 claim）Accuracy 只有 0.66–0.73，wikipedia 仍有 0.89–0.92；
- 结论：**人工 Gold 上的 95% 精度只有 0.78–0.84，远未达 0.95**；之前 SNLI frozen
  的 0.95+ 不能外推。

Aligner Gold（250；direct 100 / related 80 / mismatch 53 / partial 15 / uncertain 2）：

| seed | Acc | Macro-F1 | direct F1 | related F1 | mismatch P/R/F1 | partial R | uncertain R |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.7960 | 0.4807 | 0.8532 | 0.8444 | 0.9375 / 0.5660 / 0.7059 | 0 | 0 |
| 2 | 0.7720 | 0.4568 | 0.8370 | 0.8315 | 0.9600 / 0.4528 / 0.6154 | 0 | 0 |

- **partial / uncertain 召回均为 0**（15 + 2 条全部错判），五分类仍不可用；
- mismatch 精度 0.94–0.96，但 Gold 上召回只有 0.45–0.57；dev 的 F1 0.77–0.83
  偏乐观；
- 冻结裁决 6 条人工全部维持 insufficient：不改变原 frozen 标签，也说明
  `000360/000362` 的过度蕴含是真实模型错误；DeepSeek 在这两条与模型同错；
- Hotpot 规则包 49 partial / 11 related（一致率 0.817），单跳 supporting fact
  与 partial 定义仍不完全一致；
- 报告：`docs/benchmarks/km_gold_verifier_v0_1.md`、`km_gold_aligner_v0_1.md`、
  `km_gold_{t0,t2p,ins2,t3,a3_s1,a3_s2}_v0_1.md`；Gold 数据
  `D:/ShiyuanData/evals/km_v0_1/km_gold_{verifier,aligner}.jsonl`。

## 六、风险

- **模板过拟合**：v0.7 合成 test 0.99 但真实 P 0.85，不能继续扩大同模板数据；
- **LLM 生成偏易**：维基 claim 以“改写正例 + 改一个事实的负例”为主，dev Acc 0.8959，
  说明难度低于真实业务；只能补中文覆盖，不能当作困难负样本或验收依据；
- **许可证**：公开数据集需逐项核对商用条款，XNLI/OCNLI 等非商用数据不能直接进入产品训练；
- **用户数据**：未经授权不得上传 Colab/外部模型/公共仓库；
- **部署**：mDeBERTa ONNX fp32 1.06 GB / CPU RSS 246 MB；MiniLM 蒸馏 ONNX fp32 408 MiB、
  P50 48 ms；两者 INT8 均崩溃（0.51–0.66），整图 FP16 在 CPU EP 不可用，需要 QAT 或换
  ORT 版本；只把词嵌入转 FP16 可把 MiniLM 压到 225 MiB 且预测不变（§5.31），
  但学生质量未达门禁，mDeBERTa 同法只能到约 730 MiB；
- **人工 Gold**：DeepSeek 复核只是 `llm_verified`，不能替代人工测试集；
- **Aligner 规则标签**：direct/related 由“答案是否出现在候选句”推导，mismatch/partial
  只覆盖数字与年份，存在捷径与类别不均衡，需人工抽检；
- **Aligner 仅 4 类可用**：v3 的 mismatch F1 0.6557、direct/related ~0.85，但 partial 为 0
  （train 30 / dev 6）、uncertain 未生成；规则标签未经人工抽检，不能进入软件链路；
- **排序器丢失 mismatch 顺序**：LTR 在 direct>related 上 0.9482（高于基线 0.9357），
  但 related>mismatch 只有 0.2692（基线 0.7692），总体 pairwise 0.9208 < 0.9305；
- **数值/表格型证据回退**：真实语料测试集 23 条正例中 13 条是数值表格转储，T2 把
  完全相同的引文判为 contradicted（Accuracy 0.6038），低于零样本 mDeBERTa 的 0.8868；
  Advisory 复核率 54.7%、旗标准确率 0.2759，暂不接入；
- **partial 规则不可扩展**：把 partial 从年份扩到任意数字后，两次复训的 partial F1 仍为 0，
  mismatch 从 0.6557 降到 0.58/0；改用“年份移除”同分布增强（v5）后 partial 仍为 0、
  mismatch 也为 0；三次尝试均回退，partial/uncertain 需要人工标注或显式约束输入；
- **95% 精度的召回代价**：同源 zhwiki dev 在 0.5 阈值下 P 0.9746 / R 1.0，但中文独立
  claim 只有 P 0.7727；要达 95% 精度只能保 23.8% 召回。T2 在 frozen 上 in-sample
  95% 精度召回 0.684，dev 阈值迁移后精度仅 0.931；T0 迁移后精度 0.967、召回 0.672。
  生产门禁不能靠降低阈值获得，需要更多人工 Gold 与真实域内数据。
- **相似度捷径**：zhwiki supported 全为改写、contradicted 是“保留原句只改一个事实”的
  近复制，模型会把逐字证据判为 contradicted；等量“逐字/近复制”对照（T2-p）把独立
  claim 在 95% 精度下的召回从 0.238 提到 0.429，但仍不可用，需要显式数值比较与更多
  人工 Gold。

## 七、结论

Phase A 已建立可审计的数据与模型入口：verifier 7,084 条（train 5,675），aligner 7,489 条
（train 6,003 / dev 1,486），中文覆盖 6,798 条；本地 T1/T2 verifier 已完成，dev 提升到
0.9153 / 0.6741，但 SNLI frozen_test 没有提升（0.81 / 0.605），说明收益是 in-domain 的
（SNLI 的 contradiction 把“not entailed”也算矛盾，与 SourceLoom 定义不一致：
LLM 预审一致率仅 0.804、contradicted 仅 0.592，§5.30）；
全量 T3（128 长度、1 epoch、19.2 分钟）frozen 0.8220 / Macro-F1 0.6145，dev 0.97 迁移
P 0.9593 / R 0.6782（Wilson 0.9084），没有超过 T2-p/ins2，192+ 长度仍需 Colab；
95% 精度门禁下，T2 在 frozen 的 in-sample 召回只有 0.684，dev 阈值迁移后精度跌到 0.931；
T0 能保住 0.967 精度，但召回仅 0.672；T0+T2-p 的 max 集成点估计 0.9531 / 0.7011，
但 Wilson 下界只有 0.9015；insufficient 2× 采样的 ins2 三个 seed 为
0.9549 / 0.7299、0.9500 / 0.7644、0.9342 / 0.8161（dev 0.95 时 2/3 过线）；
dev 目标 0.97 时三个 seed 为 0.975–0.982 / 0.60–0.68（3/3 点估计过线），但
Wilson 仍只有 0.93–0.94，未统计证明；
同源 zhwiki 在 0.5 阈值 P 0.9746，而中文独立
claim 只有 P 0.7727（95% 精度下召回 0.238）；单向逐字增强（T2-v）未采用，等量
“逐字/近复制”对照（T2-p）的 dev/frozen 稳定，但独立 95% 召回在两个 seed 上
为 0.429 / 0.238，提升不可复现；
aligner v3 的 direct/related 稳定，mismatch 在 3 个 seed 上是双峰的：
0 / 0.6557 / 0.6769（dev 0.8439 / 0.8367 / 0.8367），partial 仍为 0；
LLM 抽检发现 30 条 rule partial 中 8 条实为 direct（一致率 0.667），related 也只有
0.65，说明 partial 指标首先受标签噪声污染，不能归因于模型能力；去掉 partial 的
v6 也是 0 / 0.6944，weight-cap 20 的 v7 仍有 0.0645 崩溃，2 epoch 的 v8 仍为 0；
9 次训练 5 次正常、4 次崩溃，证明 mismatch 双峰不是 partial、极端权重或轮数造成的，
而是 152 条 mismatch 样本下的训练不稳定；boost 2 + 类别权重在 3/3 seed 上都学到
mismatch（F1 0.568–0.676，均值 0.606），把双峰变成可复现区间，但精度仍只有
0.42–0.57，不能作为生产指标；全参数 T3 两个 seed 把 mismatch F1 提到
0.7714 / 0.8276（§5.32），但只有两 seed 且缺人工冻结集；再叠加 131 条数值冲突 hard negatives 把精度压到
0.36（§5.24），该增强不采纳；
用 HotpotQA 构造的 4,767 条干净 partial 在 v3 上全部判错，混入训练后 canonical dev
降到 0.7988/0.3282（全量）或 0.8076/0.3285（500 条），mismatch F1 均归零；
旧 qid 切分下的 0.7093/0.2901、0.8069/0.4526 含 145 条 dev 文本泄漏，已作废；
Hotpot bridge 句与“部分满足查询约束”的 partial 构念不一致，未采纳；
MiniLM 蒸馏到 0.8174 / 0.5766，仍低于 T0，且 frozen 下降到 0.622；改用 T2-p teacher +
类别加权后 argmax 升到 0.8383 / 0.686，但 95% 精度门禁没有改善（独立 0.095、HANS 0.007）；
aligner 蒸馏无加权 0.3403、类别加权 0.4789（partial 仍 0）；ONNX fp32 408 MiB，
INT8 全部崩溃；只把词嵌入转 FP16 可压到 225 MiB 且 dev/frozen 预测与 fp32 完全一致
（§5.31），但学生质量未达门禁；域外 HANS（MIT，600 条）上 T0 与 T2-p 的
0.5 阈值精度都只有约 0.65；
困难负样本两轮（随机段落、最大重叠）teacher 误判率仅 2.5% / 3.0%，
首轮重训使 dev 降到 0.9010、insufficient F1 反而下降，第二轮不再重训。
Phase C 的 LTR 原版把 constraint_mismatch 排到 related 之后（pairwise 0.9208 < 0.9305）；
按标签对 boost 加权后两个 seed 的 pairwise 为 0.9402 / 0.9273，整体优于原版，
但 mismatch 排序在 0.577–0.769 间波动，不能稳定超过基线的 0.7692，因此不采纳；
多任务消融中共享编码器同时优于两个
单任务（verifier 0.6184 / aligner 0.4534 Macro-F1，训练耗时约为两次单任务之和的 43%），
但 verifier 提升很小，仍低于 mDeBERTa；扩展 partial 数值规则的两次复训、以及
“年份移除”同分布增强（v5）均失败（partial F1 仍为 0，mismatch 下降），已回退；Phase E 的
Advisory 实验在真实语料上暴露 T2 的数值/表格回退（0.6038 对零样本 0.8868），
复核代价 54.7% 且旗标准确率 0.28，不建议接入；T2-p 在同一 53 对小样本上未加门禁
即为 Acc 1.0 / R 1.0（T2 只有 0.087），门禁后复核率 9.1%，说明逐字/近复制对照修复了
“同句判 contradicted”的回退；但测试对是规则变异、无独立陈述正例、非人工 Gold，
样本与标签等级不足，仍不接入。
**人工 Gold 已回收（300 verifier / 250 aligner），但模型远未达标**：Verifier 在 Gold 上
dev 阈值迁移的 95% 精度只有 0.78–0.84（Wilson 0.70–0.75），in-sample 最高召回
0.57–0.58；Aligner Gold 的 partial/uncertain 召回为 0，mismatch F1 0.62–0.71；
Gold 来自 development 子集、与 dev 文档重叠，不是独立冻结集；
轻量部署体积已到 225 MiB 但学生质量未达门禁；域外 HANS 仍未通过。
下一步：在 Colab 用 384 长度重训 T3/ins2 与 aligner，补 partial/uncertain 人工样本；
优先修复 insufficient 召回与数值/表格回退；QAT/INT8 仍无可用路径。

## 八、生产门禁决策（Phase F）

**结论：v0.1 不进入生产，也不以 Advisory 方式接入。** `core/shiyuan/embedded.py`
的门禁保持默认拒绝，模型不可被加载；软件继续只使用确定性能力。

| 门禁项 | 要求 | 当前证据 | 结论 |
| --- | --- | --- | --- |
| 人工 Gold 精度 | Precision ≥ 0.95 | verifier 300 + aligner 250 已回收并导入（`human_verified`，`annotator=user_attested_human`，§5.33）；Verifier Gold 的 dev 阈值迁移精度 **0.78–0.84**（dev 去掉 Gold 重选阈值，Wilson 0.70–0.75），in-sample 95% 最高召回 0.57–0.58；Aligner Gold 的 partial/uncertain 召回 0 | 不满足 |
| 95% 精度的召回 | 保留可接受召回 | T2-p 两 seed：独立 95% 召回 0.429 / 0.238，frozen 0.724 / 0.764；dev 阈值迁移后 frozen 精度 0.942 / 0.946（<0.95）；T0+T2-p 的 max 集成点估计 0.9531 / 0.7011，Wilson 下界仅 0.9015；insufficient 2× 采样的 ins2 三个 seed 为 0.9549 / 0.7299、0.9500 / 0.7644、0.9342 / 0.8161（dev 0.95 时 2/3 过线）；dev 0.97 时三个 seed 为 0.975–0.982 / 0.60–0.68（3/3），但 Wilson 仅 0.93–0.94，未统计证明；剩余为 2–3 条高置信错误（§5.26/§5.27）；全量 T3（128 长度 1 epoch）dev 0.97 迁移 0.9593 / 0.6782，Wilson 0.9084，T0+T3 max 0.9737 / 0.6379，Wilson 0.9255；独立 44 条 in-sample 95% 召回 0.5238（11/0，§5.28）；**人工 Gold 300 条上 dev 阈值迁移 P 仅 0.78–0.84，in-sample 95% 召回 T3 0.566 / ins2 0.585（各 3 FP）**（§5.33） | 不满足（人工 Gold） |
| 冻结测试集 | 人工核验、≥200 条 | verifier 300 + aligner 250 专项人工 Gold 已建（§5.33）；但与 dev 同源（文档/家族重叠），不是独立留出；SNLI 500 仍是非专项 | 部分满足（非独立） |
| 域外泛化 | out_of_domain_test 非空且不回退 | HANS 600（MIT）已建；0.5 阈值 P：T0 0.653、T2-p 0.649、T3 0.643；95% 精度召回 0.080 / 0.343 / 0.003（T3 在 128 长度下塌缩为 supported） | 不满足 |
| in-domain 收益 | 优于 T0 | dev 上 T2 0.9153/0.6741 vs T0 0.818/0.6114；人工 Gold 上 T2-p 0.8100/0.6046 vs T0 0.7933/0.5973（增益仅 +0.017 Acc） | 部分满足（增益小） |
| 真实语料泛化 | 不明显回退 | Gold Atom 53 对：T2 0.6038 / R 0.087（把同句判 contradicted），零样本 0.8868；T2-p 与 ins2 均为 Acc 1.0 / R 1.0，说明逐字对照修复了该回退，但测试对由规则变异构造、无独立陈述正例、非人工 Gold | 部分满足（证据弱） |
| 部署体积 | ≤ 300 MB | MiniLM ONNX fp32 408 MiB；INT8 静态 102.6 MiB 但 Acc 0.35；词嵌入 FP16 225 MiB，dev/frozen 与 fp32 预测一致率 1.0（§5.31） | 部分满足（轻量学生体积达标，学生质量未达门禁） |
| 量化可用 | INT8 可用 | 动态/选择性/静态 INT8 全部崩溃（Acc 0.35–0.54）；词嵌入 FP16 不是量化，INT8 仍不可用 | 不满足 |
| 软件收益 | Advisory 净收益为正 | T2：复核率 54.7%、旗标准确率 0.2759；T2-p：test 复核率 15.1%、旗标准确率 1.0（53 对、非人工 Gold）；ins2 在同一样本上仍为 15.1% / 1.0，无额外收益 | 部分满足（样本不足） |
| 排序收益 | 优于 aligner 期望分数 | boost 两 seed：pairwise 0.9273/0.9402（基线 0.9305），mismatch 0.5769/0.7692（基线 0.7692） | 不满足（不稳定） |

后续只有同时满足以下条件才重新评估：回收并冻结 300 条人工 Gold；补 aligner 人工冻结集与
可商用域外测试集；真实语料（尤其数值/表格型）不再明显回退；端侧模型 ≤300 MB 且量化
可用；软件级 A/B 实验显示净收益为正。在此之前，不得把任何 KM 模型写入 manifest 的
production 状态，也不得用 dev 指标对外宣称质量达标。
