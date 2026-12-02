# 人工审查包审计

- 审查包为标签盲化 CSV：不含模型/原始标签，标签由人工填写；
- 审计项：ID 是否存在、是否重复、是否来自 development、是否含增强样本、是否与 train 存在 40 字文本重叠；
- 复现：`python -m benchmarks.km_dataset --check <data.jsonl> --check-review <csv...> --review-report <本文件>`；

| 文件 | 行数 | 已填 | 任务 | 语言 | 隐藏标签 | 问题 |
| --- | ---: | ---: | --- | --- | --- | --- |
| `human_gold_review.csv` | 300 | 0 | {'verifier': 300} | {'zh': 146, 'en': 154} | {'supported': 123, 'contradicted': 126, 'insufficient': 51} | 无 |
| `human_gold_review_aligner.csv` | 250 | 0 | {'aligner': 250} | {'zh': 138, 'en': 112} | {'constraint_mismatch': 30, 'direct_support': 108, 'related_only': 106, 'partial_support': 6} | 无 |
| `hotpot_rule_review.csv` | 60 | 0 | {'aligner': 60} | {'en': 60} | {'partial_support': 60} | 无 |
| `frozen_label_adjudication.csv` | 6 | 0 | {'verifier': 6} | {'en': 6} | 隐藏（盲化） | 无 |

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

## frozen_label_adjudication.csv（6 条）

- 用途：裁决 T0/ins2 在 SNLI 冻结集上仅剩的 6 个高置信假阳性（如
  `000360/000362` 的 “little people” vs “children”）；
- 已盲化：CSV 不含模型预测、原始标签与来源标签，只给 premise + claim 与
  `allowed_labels`；
- 这 6 条**只用于修冻结标签**，不进入训练；裁决后重新计算 95% 精度与 Wilson 下界；
- 如果 `000360/000362` 被判 supported 或 ambiguous，当前 ins2+T0 max 的 119 条
  接受、0 错场景可能让 Wilson 下界过 0.95；如果仍判 insufficient，则说明模型确实
  过度蕴含，需要更多训练数据。
