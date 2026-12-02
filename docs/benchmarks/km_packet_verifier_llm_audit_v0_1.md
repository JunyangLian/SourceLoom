# Verifier 盲审包（300 条）LLM 预审

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：300 条；未返回 0 条；总体一致率 0.8633
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 premise + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| supported | 123 | 103 | 0.8374 |
| contradicted | 126 | 108 | 0.8571 |
| insufficient | 51 | 48 | 0.9412 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| contradicted->contradicted | 108 |
| contradicted->insufficient | 17 |
| contradicted->supported | 1 |
| insufficient->ambiguous | 1 |
| insufficient->insufficient | 48 |
| insufficient->supported | 2 |
| supported->insufficient | 20 |
| supported->supported | 103 |

## 全部不一致样例

| id | 规则 | LLM | premise | claim |
| --- | --- | --- | --- | --- |
| multi_nli_development_000056 | supported | insufficient | But when the cushion is spent in a year  | The cushion will likely be spent in under two years. |
| multi_nli_development_000085 | contradicted | insufficient | Prototyping, for example, may act as par | Prototyping is not important, testing with the actual finish |
| multi_nli_development_000086 | supported | insufficient | The regime's response of ferocious repre | France was ruled by Napoleon's nephew after they won a revol |
| multi_nli_development_000142 | insufficient | supported | Fixing current levels of damage would be | The damage could never be fixed by an artisan. |
| multi_nli_development_000179 | supported | insufficient | Reportedly the biggest payment made in s | The biggest payment they made barely hurt their profits. |
| multi_nli_development_000181 | contradicted | insufficient | um pardon me | I don't apologize. |
| multi_nli_development_000183 | supported | insufficient | We hate them because they are smarter, o | We hate them out of jealousy for being smarter than us. |
| multi_nli_development_000188 | supported | insufficient | 32 Under the RSA proposal, a worker betw | Most workers could contribute up to $1,000 each year. |
| multi_nli_development_000191 | contradicted | insufficient | of course you could annex Cuba but they  | Annexing Cuba is a great idea. |
| multi_nli_development_000193 | supported | insufficient | ( sums up the millennium coverage from a | (The millennium coverage from around the globe is summed up  |
| multi_nli_development_000199 | supported | insufficient | Benchmarked by U.S. | Benchmark in America. |
| multi_nli_development_000205 | supported | insufficient | We were playing all sorts of sports, and | We have played football, basketball, baseball and soccer and |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
