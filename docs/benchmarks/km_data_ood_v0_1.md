# SourceLoom-KM v0.1 数据清单（Phase A）

- 样本：15159；切分：{'train': 11678, 'development': 2381, 'frozen_test': 500, 'out_of_domain_test': 600}；
- 任务：{'verifier': 7680, 'aligner': 7479}；标签：{'insufficient': 1773, 'supported': 3128, 'contradicted': 2779, 'direct_support': 3560, 'related_only': 3707, 'constraint_mismatch': 182, 'partial_support': 30}；
- 来源等级：{'human_verified': 5598, 'rule_verified': 7523, 'llm_verified': 2038}；语言：{'en': 8368, 'zh': 6791}；
- 许可证：{'CC-BY-3.0': 4498, 'CC-BY-SA-4.0': 10017, 'AI-authored-controlled': 44, 'MIT': 600}；增强样本：0；
- 人工核验：5598；
- 文档泄漏：0；家族泄漏：0；
- 校验：通过

## 数据缺口

- aligner 冻结测试集不足 200（当前 0），需要人工 Gold

## 说明

- 44 条独立集仅作为 development 诊断，不是最终盲测集；
- frozen_test / out_of_domain_test 必须 human_verified，模型复核不能替代；
- frozen_test 的 500 条是 SNLI 原始人工标签，不是 SourceLoom 专项人工 Gold；
- 增强样本只能进入 train，且必须在文档切分之后生成；
- 文档/家族泄漏按 id 统计；跨来源文本重叠需另行运行 `benchmarks.km_leak_check`。
