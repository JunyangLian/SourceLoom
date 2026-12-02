# Aligner 盲审包（250 条）LLM 预审

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：250 条；未返回 0 条；总体一致率 0.908
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 query + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| direct_support | 108 | 104 | 0.963 |
| partial_support | 6 | 6 | 1.0 |
| related_only | 106 | 87 | 0.8208 |
| constraint_mismatch | 30 | 30 | 1.0 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| constraint_mismatch->constraint_mismatch | 30 |
| direct_support->direct_support | 104 |
| direct_support->partial_support | 3 |
| direct_support->related_only | 1 |
| partial_support->partial_support | 6 |
| related_only->constraint_mismatch | 8 |
| related_only->direct_support | 3 |
| related_only->partial_support | 6 |
| related_only->related_only | 87 |
| related_only->uncertain | 2 |

## 规则 partial_support 被判为其他类的样例

| id | LLM | query | claim |
| --- | --- | --- | --- |
| — | — | — | 无 |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
