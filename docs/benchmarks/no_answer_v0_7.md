# 无答案与证据不足评测（Task 47）

> 合成受控语料；问题与预期为规则设计，不是人工 Gold。

- 问题数：59（9 可答 / 50 无答案或证据不足）
- 标注状态：rule_generated

## 总体

| 指标 | 值 |
| --- | ---: |
| 无答案准确率 | 1.0 |
| False Support Rate | 0.0 |
| 可答题误拒绝率 | 0.0 |
| 支持判断 Precision | 1.0 |
| 支持判断 Recall | 1.0 |
| 支持判断 F1 | 1.0 |
| TP / FP / FN / TN | 9 / 0 / 0 / 50 |

## 分类

| 类别 | 题数 | 可答 | 无答案准确率 | False Support | 误拒绝 |
| --- | ---: | ---: | ---: | ---: | ---: |
| answerable | 9 | 9 | None | None | 0.0 |
| false_premise | 6 | 0 | 1.0 | 0.0 | None |
| negation | 6 | 0 | 1.0 | 0.0 | None |
| property_missing | 8 | 0 | 1.0 | 0.0 | None |
| related_only | 6 | 0 | 1.0 | 0.0 | None |
| scope_limited | 4 | 0 | 1.0 | 0.0 | None |
| wrong_object | 8 | 0 | 1.0 | 0.0 | None |
| wrong_stage | 6 | 0 | 1.0 | 0.0 | None |
| wrong_time | 6 | 0 | 1.0 | 0.0 | None |

## 状态分布

```json
{
  "supported": 9,
  "insufficient_evidence": 45,
  "related_only": 5
}
```

## 说明

- 语料是独立合成的受控测试，不包含用户私有资料；
- 预期答案由规则设计，不是人工核验 Gold；
- 本测试只验证“该拒绝时是否拒绝”，不能替代真实项目上的任务成功率；
- 可答题控制组用于防止系统通过过度拒绝获得虚高无答案准确率。
