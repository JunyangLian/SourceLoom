# 表格题评测集 v0.1（机器选题，待人工核对）

## 口径

- 只使用固定试点 30 篇 PDF；表格由 `Table N` 标题定位、按词坐标重建，不读取 `tables.json` 的图形误检结果；
- 题目答案必须能在重建表格里由（行标签，完整列路径）唯一定位；多列表头按 `组名 + 子列` 连接，如 `UA-GEC P`；
- 当前 `verification=machine_checked`，**尚未人工核对**，因此单元格取值准确率/出处正确率标记为待定；

## 表格检出

- 试点论文：30 篇；行首 `Table N:` 标题覆盖：20 篇、149 页；其中重建出可用表格的论文 10 篇；
- 坐标重建成功的表格页：17 页，覆盖标题页 15/149（页级检出率 0.1007）；
- 重建表格：22 张；生成待核对题：30 道（multi_level 10, same_metric 10, simple 10）；
- 机器唯一定位：30/30；页面文本交叉核对（答案与行标签出现在所引页）：30/30；

## 待人工核对后填写

- 单元格取值准确率 = `value_ok=1` 的题数 ÷ 已核对题数；
- 出处正确率 = `provenance_ok=1` 的题数 ÷ 已核对题数（页码 + 表号是否与该 PDF 一致）；
- 核对表：`D:\paper_pilot_data\gold\paper_table_questions_review.csv`；填写 `value_ok(1/0)`、`provenance_ok(1/0)`、必要时填 `corrected_value`；
- 复核命令：`python -m benchmarks.paper_pilot --command table-verify --human-review <核对表>`。

## 与默认检索的关系

表格题独立评测，不接入默认检索链路：正文诊断已确认 32 道可答 Gold 中没有一题的答案只存在于表格单元格里，贸然接入表格证据会挤掉正文证据。
