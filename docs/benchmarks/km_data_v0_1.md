# SourceLoom-KM v0.1 数据清单（Phase A）

- 样本：44；切分：{'development': 44}；
- 任务：{'verifier': 44}；标签：{'supported': 21, 'contradicted': 23}；
- 来源等级：{'rule_verified': 44}；语言：{'zh': 44}；
- 许可证：{'AI-authored-controlled': 44}；增强样本：0；
- 人工核验：0；
- 文档泄漏：0；家族泄漏：0；
- 校验：通过

## 数据缺口

- train 少于 5,000，Phase A 数据仍未达标
- human_verified 为 0，不能作为最终盲测或生产依据
- frozen_test 少于 200，统计不确定性过高
- 尚无 aligner 数据，Aligner 训练未开始
- 来源/许可证过于单一，需补公开授权语料

## 说明

- 44 条独立集仅作为 development 诊断，不是最终盲测集；
- frozen_test / out_of_domain_test 必须 human_verified，模型复核不能替代；
- 增强样本只能进入 train，且必须在文档切分之后生成。
