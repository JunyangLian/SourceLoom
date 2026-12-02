# 人工审查包审计

- 审查包为标签盲化 CSV：不含模型/原始标签，标签由人工填写；
- 审计项：ID 是否存在、是否重复、是否来自 development、是否含增强样本、是否与 train 存在 40 字文本重叠；
- 复现：`python -m benchmarks.km_dataset --check <data.jsonl> --check-review <csv...> --review-report <本文件>`；

| 文件 | 行数 | 已填 | 任务 | 语言 | 隐藏标签 | 问题 |
| --- | ---: | ---: | --- | --- | --- | --- |
| `human_gold_review.csv` | 300 | 300 | {'verifier': 300} | {'zh': 146, 'en': 154} | {'supported': 123, 'contradicted': 126, 'insufficient': 51} | 无 |
| `human_gold_review_aligner.csv` | 250 | 250 | {'aligner': 250} | {'zh': 138, 'en': 112} | {'constraint_mismatch': 30, 'direct_support': 108, 'related_only': 106, 'partial_support': 6} | 无 |
| `hotpot_rule_review.csv` | 60 | 60 | {'aligner': 60} | {'en': 60} | {'partial_support': 60} | 无 |
| `frozen_label_adjudication.csv` | 6 | 6 | {'verifier': 6} | {'en': 6} | 隐藏（盲化） | 无 |

> **2026-12-02 回收状态**：二轮复核已填写并通过 `--check-review`；verifier 300 与
> aligner 250 已导入为 `frozen_test + human_verified`（`annotator=user_attested_human`）。
> 用户确认判定由本人完成，AI 仅协助整理 CSV；未提供实名 `reviewer_id`。
> 二轮相对一轮改动：verifier 8 条、aligner 3 条。裁决包 6 条全部维持 insufficient；
> Hotpot 49 partial / 11 related。Gold 门禁结果见 `docs/benchmarks/km_gold_verifier_v0_1.md`、
> `km_gold_aligner_v0_1.md`。

## 明细

### human_gold_review.csv

- 来源：{'independent_claims_v0_7': 44, 'multi_nli': 154, 'zhwiki_deepseek': 102}；
- 原始标注等级：{'rule_verified': 44, 'human_verified': 154, 'llm_verified': 102}；
- 与 train 重叠：0 条

### human_gold_review_aligner.csv

- 来源：{'cmrc2018': 138, 'squad_v2': 112}；
- 原始标注等级：{'rule_verified': 250}；
- 与 train 重叠：0 条

### hotpot_rule_review.csv

- 来源：{'hotpot': 60}；
- 原始标注等级：{'rule_verified': 60}；
- 与 train 重叠：0 条

## 标注规则

| 任务 | 合法标签（只能从 `allowed_labels` 中选） |
| --- | --- |
| verifier | ambiguous, contradicted, insufficient, supported |
| aligner | constraint_mismatch, direct_support, partial_support, related_only, uncertain |

## 人工标注操作步骤（2026-12-02 起）

### 文件与优先顺序

| 顺序 | 文件 | 行数 | 任务 | 用途 |
| ---: | --- | ---: | --- | --- |
| 1 | `frozen_label_adjudication.csv` | 6 | verifier | 裁决 SNLI 冻结集剩余高置信假阳性，决定 95% 精度/Wilson 是否需重算 |
| 2 | `hotpot_rule_review.csv` | 60 | aligner | 确认“单跳 supporting fact = partial”规则是否成立 |
| 3 | `human_gold_review_aligner.csv` | 250 | aligner | aligner 人工冻结集（含全部 6 条 partial 与 30 条 mismatch） |
| 4 | `human_gold_review.csv` | 300 | verifier | verifier 人工冻结集 |

前两个是“规则/标签裁决”包，不直接作为冻结集；后两个才是 200–400 条专项人工
Gold 的来源。

### 填写规则

- 用 Excel / LibreOffice 打开，UTF-8；**不要增删行、不要改 id 或顺序**；
- 只填 `reviewer_id`、`reviewer_label`、`reviewer_note` 三列；
- `reviewer_label` 必须从该行 `allowed_labels` 中选，字符串完全一致（含下划线）；
  - verifier：`supported` / `contradicted` / `insufficient` / `ambiguous`；
  - aligner：`direct_support` / `partial_support` / `related_only` /
    `constraint_mismatch` / `uncertain`；
- 判断顺序：原文是否直接回答/蕴含 → 是否明确冲突 → 是否只满足部分约束 →
  否则 related/insufficient；确实无法判定才用 ambiguous/uncertain，并在 note 说明；
- 不要参考 DeepSeek 预审结果或任何模型输出；包内不含原始标签；
- 建议两遍：第一遍全量，第二遍只复核 note 非空与稀有类
  （mismatch / partial / uncertain）。

### 回收与校验（本地 CPU，不需要 GPU）

```bash
# 1) 两个主包：结构、盲化、与 train 重叠审计（预期 ok=true, exit=0）
python -m benchmarks.km_dataset \
  --check D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --check-review D:/ShiyuanData/evals/km_v0_1/human_gold_review.csv \
                 D:/ShiyuanData/evals/km_v0_1/human_gold_review_aligner.csv \
  --review-report D:/ShiyuanData/evals/km_v0_1/review_check_main.md

# 2) 导入为 frozen_test + human_verified（verifier / aligner 分开）
python -m benchmarks.km_dataset \
  --check D:/ShiyuanData/evals/km_v0_1/km_v0_1_clean.jsonl \
  --import-review <filled.csv> \
  --review-out D:/ShiyuanData/evals/km_v0_1/km_gold_<task>.jsonl \
  --split frozen_test
```

- 导入只接受合法标签；空标签/未知 id 会计入 skipped，**主包必须 skipped=0**；
- 6 条裁决包本身就是 frozen_test：`--check-review` 会报 `not_development:6`，
  这是预期；只要 `unknown_ids`/`duplicate_ids` 为 0 即可，导入后**不要直接覆盖
  原 frozen**，先看裁决结果，再决定是否更新那 6 条并重算 Wilson；
- Hotpot 包是诊断包：其中 `hotpot_5a83a7e15542992ef85e2347` 已不在当前 Hotpot
  数据文件中（历史导出），对 `hotpot_packet_union.jsonl` 检查会报 1 条 unknown；
  它只用于判断 partial 规则，不进入 Gold，导入时 skipped=1 可接受；
- 导入后用 `km_eval --data <gold.jsonl> --split frozen_test` 与
  `km_precision_eval` 重跑门禁；Gold 文件与 dev 用
  `km_dataset --combine <dev.jsonl> <gold.jsonl> --out <combined.jsonl>` 合并后
  才能做 dev→frozen 阈值迁移。

## 说明

- 隐藏标签分布只用于审计抽样覆盖，不能展示给标注者；
- 与 train 重叠的条目必须剔除后再用于验收；
- 本检查只读本地数据。

## 补充说明（2026-12-02）

- LLM 抽检（`docs/benchmarks/km_aligner_label_audit_v0_1.md`）发现 30 条规则
  `partial_support` 中约三分之一被判为 direct/related，且 LLM 自身在 direct 与
  partial 之间也会漂移；说明“问题有年份、候选句没重复年份”不足以定义 partial。
- 标注 aligner 包时请按以下口径判断 partial：
  - direct：候选句已经回答了查询所问的关系/数值/实体，即使没有重复年份；
  - partial：候选句明确满足至少一个查询约束（主体/时间/类型），但缺少回答所需的
    关键信息；仅用“本届/该赛季”等上下文指代、且语义上已完整回答的，不算缺失；
  - related：同主题但不满足约束，也不回答；
  - mismatch：候选句的事实与查询约束明确冲突（如年份差一年）。
- 这 6 条 partial 与 60 条 Hotpot 规则样本的标注结果，将用于决定 partial 标签是否
  保留；在回收前，aligner 的 partial 指标不作为质量结论。

## LLM 预审（2026-12-02，`llm_verified`，非 Gold）

在人工填写前，用 DeepSeek Flash 对两个主包做了盲化预审（只发 premise/query + claim，
不发隐藏标签），用于估计包内标签噪声并为人工排出重点复核条目：

| 包 | 条数 | 总体一致率 | 主要分歧 |
| --- | ---: | ---: | --- |
| verifier | 300 | 0.8633 | supported→insufficient 20、contradicted→insufficient 17、insufficient→supported 2 |
| aligner | 250 | 0.908 | related→mismatch 8（squad_v2）、related→partial 6、related→direct 3、related→uncertain 2；30 条 mismatch 与 6 条 partial 全部一致 |
| 冻结标签裁决 | 6 | 0.6667 | 4 条 insufficient 一致；000360/000362 被判 supported，与模型同错（LLM 无法裁决） |
| Hotpot 规则核验 | 59 | 0.8305 | partial→related 7、direct 2、mismatch 1（规则不精确） |

- 预审结果保存在 `D:/ShiyuanData/evals/km_v0_1/packet_{verifier,aligner,adjudication,hotpot}_llm_audit.jsonl`，
  报告见 `km_packet_verifier_llm_audit_v0_1.md`、`km_packet_aligner_llm_audit_v0_1.md`、
  `km_packet_adjudication_llm_audit_v0_1.md`、`km_packet_hotpot_llm_audit_v0_1.md`；
- 一致率不是准确率，LLM 对“是否强到可判支持/反驳”偏保守；分歧条目才是人工应优先
  裁决的对象；
- **不得**把预审结果写入 `reviewer_label` 或转成 frozen_test；人工 Gold 仍是唯一门禁。

## frozen_label_adjudication.csv（6 条）

- 用途：裁决 T0/ins2 在 SNLI 冻结集上仅剩的 6 个高置信假阳性（如
  `000360/000362` 的 “little people” vs “children”）；
- 已盲化：CSV 不含模型预测、原始标签与来源标签，只给 premise + claim 与
  `allowed_labels`；
- 这 6 条**只用于修冻结标签**，不进入训练；裁决后重新计算 95% 精度与 Wilson 下界；
- 如果 `000360/000362` 被判 supported 或 ambiguous，当前 ins2+T0 max 的 119 条
  接受、0 错场景可能让 Wilson 下界过 0.95；如果仍判 insufficient，则说明模型确实
  过度蕴含，需要更多训练数据。
- **2026-12-02 回收结果**：6 条全部判 insufficient（含 `000360/000362`），因此
  **不修改** SNLI frozen 标签；此前 ins2/T0 的 Wilson 下界仍按原标签计算，模型在
  这两条上的过度蕴含是真实错误。
