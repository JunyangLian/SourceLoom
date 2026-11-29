# v0.5 结构化查询（Task 19）

> 日期：2026-11-29  
> 代码：`core/shiyuan/structured.py`  
> 接口：MCP `query_table`、`intersect_tables`

## 一、范围与读取方式

- 支持 `xlsx / xlsm / csv / tsv`；`xls` 会返回明确的“需转换”错误（openpyxl 不支持旧格式）。
- 查询时只读原始文件，不修改原件；单文件上限 80 MB、单表最多读取 5,000 行。
- 表头默认取第一行；重复列名自动加后缀，空列名补为“列N”。
- Excel 可指定 `sheet`；不指定时读取第一个工作表。

返回结果必须带覆盖说明：

```json
{"coverage": {"sheet": "甲表", "rows_scanned": 120, "row_limit": 5000,
 "statement": "只覆盖本次读取的工作表与行数，不代表整个文件或全库总数。"}}
```

## 二、能力

| 能力 | 参数 | 说明 |
| --- | --- | --- |
| 字段定位 | `select` / `filters[].field` | 字段名必须存在，否则返回可用字段列表 |
| 条件过滤 | `filters[{field, op, value}]` | `eq/ne/gt/ge/lt/le/contains/in`；数值列按数字比较 |
| 计数 | `aggregate=count` | 匹配行数 |
| 去重计数 | `aggregate=count_distinct` + `order_by=字段` | 某字段的不同值数量 |
| 聚合 | `sum/avg/min/max` + `order_by=数值字段` | 返回匹配行的聚合值 |
| 分组 | `group_by` + `select=[数值字段]` | 每组返回行数与 `字段_sum/字段_avg` |
| 排名 | `order_by` + `order=asc/desc` + `limit` | 数值优先，其次按文本排序 |
| 集合交集 | `intersect_tables` | 两张表各取一列，返回交集与两侧不同值数量 |

所有查询都是参数化的；不拼接用户 SQL。

## 三、真实库验证

在同一真实库上直接查询（不是抽样）：

| 文件 | 查询 | 结果 |
| --- | --- | --- |
| `SSR_distribution_result.csv` | `sum(Count)` | 102,298（扫描 3 行） |
| `SSR_summary_by_repeat_class.tsv` | 按 `repeat_unit_length` 分组 | 5 组；2 碱基重复 61,665、3 碱基 19,593、4 碱基 11,020… |
| 同上 | `class contains "di"` 后按 `count` 排序 | 命中 1 行：`di`，61,665 |

这些数字只覆盖对应文件读取到的工作表/行，不宣称是整库统计。

## 四、评测与测试

- 新增 `tests/test_structured.py`：过滤、计数、排名、分组、聚合、交集、工作表选择、
  未知字段报错、MCP 调用；CSV 与真实 xlsx 生成文件均覆盖。
- 后端全量 **355 passed**。
- 结构化题在 126 题回归集中只有 2 题，样本不足，本轮不做 hit 指标；
  以能力测试 + 真实文件结果为准。

## 五、限制

- 多行表头、合并单元格、标题行不在第一行的表格需要人工指定，当前不自动识别。
- 旧版 `.xls` 需先转换为 `.xlsx/.csv`。
- 超过 5,000 行或 80 MB 会截断/拒绝，响应中标记 `truncated`。
- 只做“字段级”操作，不推断单位、口径或跨表关联键；跨表交集需调用方指定同义字段。
- MCP 绑定项目时，文件必须先通过 `_ensure_visible` 检查；不支持传入任意本地路径。
