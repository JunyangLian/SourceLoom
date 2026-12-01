# Verifier 规则标签 LLM 抽检

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：44 条；未返回 0 条；总体一致率 0.8864
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 premise + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| supported | 21 | 21 | 1.0 |
| contradicted | 23 | 18 | 0.7826 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| contradicted->contradicted | 18 |
| contradicted->insufficient | 5 |
| supported->supported | 21 |

## 全部不一致样例

| id | 规则 | LLM | premise | claim |
| --- | --- | --- | --- | --- |
| km_dev_042 | contradicted | insufficient | 项目于 2023 年 3 月启动，合同金额 480 万元。截至 2024 年 1 | 剩余预算已全部用于设备采购。 |
| km_dev_011 | contradicted | insufficient | 2022 年在三个试验点开展水稻品种比较试验。A 品种平均亩产 620 公斤，B | 施肥越多，亩产越高。 |
| km_dev_043 | contradicted | insufficient | 项目于 2023 年 3 月启动，合同金额 480 万元。截至 2024 年 1 | 项目合同金额为 480 万元，振动值为 2.1 mm/s。 |
| km_dev_020 | contradicted | insufficient | 3 号泵于 2024 年 5 月完成大修，累计运行 1,200 小时。大修更换了 | 大修更换了叶轮和密封件。 |
| km_dev_012 | contradicted | insufficient | 2022 年在三个试验点开展水稻品种比较试验。A 品种平均亩产 620 公斤，B | 该品种适合在全国所有稻区推广。 |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
