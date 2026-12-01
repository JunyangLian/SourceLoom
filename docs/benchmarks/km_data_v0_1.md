# SourceLoom-KM v0.1 数据清单（Phase A）

- 样本：7084；切分：{'train': 5675, 'development': 909, 'frozen_test': 500}；
- 任务：{'verifier': 7084}；标签：{'insufficient': 1473, 'supported': 2829, 'contradicted': 2782}；
- 来源等级：{'human_verified': 5000, 'rule_verified': 44, 'llm_verified': 2040}；语言：{'en': 5000, 'zh': 2084}；
- 许可证：{'CC-BY-3.0': 4500, 'CC-BY-SA-4.0': 2540, 'AI-authored-controlled': 44}；增强样本：0；
- 人工核验：5000；
- 文档泄漏：0；家族泄漏：0；
- 校验：通过

## 数据缺口

- 尚无 aligner 数据，Aligner 训练未开始

## 说明

- 44 条独立集仅作为 development 诊断，不是最终盲测集；
- frozen_test / out_of_domain_test 必须 human_verified，模型复核不能替代；
- 增强样本只能进入 train，且必须在文档切分之后生成。
