# SNLI 冻结集（500 条）LLM 预审

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：500 条；未返回 2 条；总体一致率 0.804
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 premise + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| supported | 174 | 151 | 0.8678 |
| contradicted | 164 | 97 | 0.5915 |
| insufficient | 162 | 154 | 0.9506 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| contradicted->contradicted | 97 |
| contradicted->insufficient | 67 |
| insufficient->None | 2 |
| insufficient->contradicted | 2 |
| insufficient->insufficient | 154 |
| insufficient->supported | 4 |
| supported->ambiguous | 2 |
| supported->insufficient | 21 |
| supported->supported | 151 |

## 全部不一致样例

| id | 规则 | LLM | premise | claim |
| --- | --- | --- | --- | --- |
| snli_frozen_test_000005 | contradicted | insufficient | A woman with a green headscarf, blue shi | The woman has been shot. |
| snli_frozen_test_000008 | contradicted | insufficient | An old man with a package poses in front | A man walks by an ad. |
| snli_frozen_test_000012 | supported | insufficient | A land rover is being driven across a ri | A Land Rover is splashing water as it crosses a river. |
| snli_frozen_test_000014 | contradicted | insufficient | A land rover is being driven across a ri | A sedan is stuck in the middle of a river. |
| snli_frozen_test_000015 | contradicted | insufficient | A man playing an electric guitar on stag | A man playing banjo on the floor. |
| snli_frozen_test_000019 | contradicted | insufficient | A blond-haired doctor and her African am | A man is eating pb and j |
| snli_frozen_test_000020 | insufficient | supported | A blond-haired doctor and her African am | A doctor is studying |
| snli_frozen_test_000021 | contradicted | insufficient | One tan girl with a wool hat is running  | A boy runs into a wall |
| snli_frozen_test_000041 | contradicted | insufficient | A person wearing a straw hat, standing o | A person is burning a straw hat. |
| snli_frozen_test_000047 | contradicted | insufficient | During calf roping a cowboy calls off hi | A man ropes a calf successfully. |
| snli_frozen_test_000058 | contradicted | insufficient | A man standing in front of a building on | two girls walk through a hall |
| snli_frozen_test_000067 | insufficient | supported | A snowboarder on a wide plain of snow | A snowboarder gliding over a field of snow |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
