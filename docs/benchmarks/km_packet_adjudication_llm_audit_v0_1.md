# 冻结标签裁决包（6 条）LLM 预审

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：6 条；未返回 0 条；总体一致率 0.6667
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 premise + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| insufficient | 6 | 4 | 0.6667 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| insufficient->insufficient | 4 |
| insufficient->supported | 2 |

## 全部不一致样例

| id | 规则 | LLM | premise | claim |
| --- | --- | --- | --- | --- |
| snli_frozen_test_000360 | insufficient | supported | A birthday party for many little people  | Children enjoying a birthday party. |
| snli_frozen_test_000362 | insufficient | supported | A birthday party for many little people  | Children at a birthday party. |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
