# KnowledgeAtom 质量评测（Task 44 开发集）

> 自动生成；当前 Gold 为 rule_verified 开发集，不是人工 Gold。

- 数据集：D:/ShiyuanData/evals/real_world_set.jsonl
- 数据库快照：临时副本（评测结束已删除）
- Gold 数量：137（{"rule_verified": 137}）
- 抽取原子：1079（仅 gold 资产上的 active 原子）
- 抽取耗时：160.67 s

## 指标

| 指标 | 严格匹配 | 合理等价匹配 |
| --- | ---: | ---: |
| Knowledge Precision（Gold 不完整，仅下界） | 0.0009 | 0.0009 |
| Knowledge Recall | 0.0073 | 0.0073 |
| Knowledge F1 | 0.0016 | 0.0016 |
| Value Accuracy | 1.0 | 1.0 |
| Unit Accuracy | None | None |
| Evidence Accuracy | 1.0 | 1.0 |
| Subject Accuracy | None | None |
| Predicate Accuracy | None | None |
| Qualifier Preservation | not_measured | not_measured |
| Polarity Accuracy | not_measured | not_measured |
| Modality Accuracy | not_measured | not_measured |
| Wrong Merge Rate | not_measured | not_measured |
| Unsupported Claim Rate | 0.0 | 0.0 |

## 说明

- 当前 Gold 来自已有 llm_verified 问题集的 required_facts + gold_evidence，
  仅校验“值能在引文中找到”，因此是 rule_verified 开发集；
  不是人工 Gold，Recall 不代表全库真实召回。
- Gold 只标注问题要求的 facts，不是 gold 资产上的全量知识；
  因此 Precision 只是**下界**（未标注的正确原子会被算作未匹配），
  不能当作知识准确率。
- subject / predicate / qualifier / polarity / modality 没有 Gold 标注，
  对应指标为 not_measured，不填 1.0 或 0。
- 开发集只覆盖问题涉及的 gold 资产，不是 50–150 份文档的完整标注。
- 要得到最终 Knowledge Precision / Recall，必须完成人工 Gold 标注后复跑；
  当前结果只能用于发现抽取器缺陷和回归。

## 失败类型（开发集观察）

- 表格单元格 / 邻接值：当前 `table_extraction` 只抽表头字段，不逐单元格；
  xlsx 资产常见 25 条左右表头/元数据原子，但问题要求的单元格值不会被抽出。
- 空格/制表符分隔的 txt 表格：没有“为 / 是 / 达到”等句式，只产生文档元数据原子。
- 句子中的数值陈述：能被 `numeric_statement_extractor` 抽出，但开发集中占比较低。
- 本次 Gold 匹配数只有 1 / 137，说明现有抽取器覆盖不了
  以表格单元格和邻接数值为主的问题；这是 Task 45 的直接输入，不是评测器故障。
