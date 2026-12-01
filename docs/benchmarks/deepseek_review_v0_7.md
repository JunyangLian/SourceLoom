# DeepSeek Flash 模型复核（Phase C）

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 复核：84/84；错误 0；与构造标签不一致 1；
- 标注状态：`llm_verified`，**不是人工 Gold**；
- 不改变内嵌 Provider 的 human_gold 门禁，也不作为生产依据。

## 与构造标签不一致（最多 20 条）

| id | 类别 | 构造 | 复核 | 陈述 |
| --- | --- | ---: | ---: | --- |
| rev_063 | supported_arithmetic | 1 | 0 | 项目剩余预算为 537 万元。 |

## 说明

- 输入只含原文与陈述，不含 proposed_label/category；
- 结果可用于发现构造错误与训练数据质量问题，但不能替代人工复核；
- 若后续需要人工 Gold，仍需人工逐条确认。
