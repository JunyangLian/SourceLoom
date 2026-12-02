# Hotpot 规则核验包（59 条）LLM 预审

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：59 条；未返回 0 条；总体一致率 0.8305
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 query + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| partial_support | 59 | 49 | 0.8305 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| partial_support->constraint_mismatch | 1 |
| partial_support->direct_support | 2 |
| partial_support->partial_support | 49 |
| partial_support->related_only | 7 |

## 规则 partial_support 被判为其他类的样例

| id | LLM | query | claim |
| --- | --- | --- | --- |
| hotpot_5a7b81715542997c3ec971d4 | related_only | The author of the "The Dagger and the Co | Daniel James Abraham (born November 14, 1969), pen names M.  |
| hotpot_5a76f5b155429972597f1400 | constraint_mismatch | What American composer born in 1937 pion | Stephen Michael Reich ( or ; born October 3, 1936) is an Ame |
| hotpot_5ae2c696554299495565db32 | related_only | What political office was held by two su | Sir Richard Maitland of Lethington and Thirlstane (1496 – 1  |
| hotpot_5a84c4bb5542991dd0999dec | direct_support | Who was involved in observing the natura | The Tuskegee Study of Untreated Syphilis in the Negro Male,  |
| hotpot_5a90719b5542995b442420b7 | direct_support | What are the subdivisions of Neringa Mun | Neringa ( ) or Neringa Municipality (Lithuanian: "Neringos s |
| hotpot_5adc1af75542994650320c75 | related_only | In which year was this single by Cher, w |  The album includes many of Cher's most popular songs, such  |
| hotpot_5abc0aba55429959677d6a00 | related_only | Did Ed Sullivan ever work anywhere other |  It was founded in 1919, and was the first U.S. daily printe |
| hotpot_5ae26b5f5542992decbdccf8 | related_only | What was the occupation of the man who p | Bazooka is the common name for a man-portable recoilless ant |
| hotpot_5a7149595542994082a3e76f | related_only | Who starred in Love and other drugs and  | Love & Other Drugs is a 2010 American erotic romantic drama  |
| hotpot_5ae27b535542996483e649b6 | related_only | The chorus of "On the Radio" contains re | "On the Radio" is the first single from Regina Spektor's fou |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- 稀有类一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
