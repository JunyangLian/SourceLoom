# SourceLoom-KM v0.1 数据清单（Phase A）

- 样本：5044；切分：{'development': 544, 'train': 4000, 'frozen_test': 500}；
- 任务：{'verifier': 5044}；标签：{'supported': 1740, 'contradicted': 1831, 'insufficient': 1473}；
- 来源等级：{'rule_verified': 44, 'human_verified': 5000}；语言：{'zh': 44, 'en': 5000}；
- 许可证：{'AI-authored-controlled': 44, 'CC-BY-3.0': 4500, 'CC-BY-SA-4.0': 500}；增强样本：0；
- 人工核验：5000；
- 文档泄漏：0；家族泄漏：0；
- 校验：通过

## 数据缺口

- train 少于 5,000，Phase A 数据仍未达标
- 尚无 aligner 数据，Aligner 训练未开始

## 说明

- 44 条独立集仅作为 development 诊断，不是最终盲测集；
- frozen_test / out_of_domain_test 必须 human_verified，模型复核不能替代；
- 增强样本只能进入 train，且必须在文档切分之后生成。
