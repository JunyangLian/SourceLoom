# v0.5 文档层级索引与消融（Task 16）

> 日期：2026-11-29  
> 代码：`core/shiyuan/sections.py`、`core/benchmarks/build_sections.py`  
> 数据库：真实库（697,140 chunks，4,661 个含正文的内容版本）

## 一、结构

```text
Asset
└── DocumentVersion（content_versions）
    └── Section（document_sections）
        ├── parent_section_id / level
        ├── title / ordinal
        ├── page_start / page_end / sheet
        └── chunk_sections → chunks（原文与字符区间）
```

- `document_sections`：章节 ID、父子关系、层级、序号、页码区间、工作表、chunk 数。
- `chunk_sections`：chunk → section 映射；删除 chunk 的触发器会同步清理。
- `section_id` 由 `version_id + ordinal + title` 哈希得到，同内容重建保持稳定。

## 二、构建方式（不重新解析原文）

按当前版本 chunk 的 `(page, sheet, ordinal)` 顺序扫描：

| 文件类型 | 分组方式 |
| --- | --- |
| Markdown / 文本 / PDF | 识别 `#` 标题、`第X章/节`、`一、`、短编号标题；无标题时归入「正文」 |
| Excel / CSV / TSV | 按工作表分组，标题为工作表名（无工作表时为「正文」） |
| PPTX | 按页分组，标题为「第 N 页」 |

标题识别保持保守：表格行（含 `|`）、长句、以句号/逗号结尾的行、纯数据行都不当标题。
父子关系用层级栈：遇到同级或更低层级先出栈，再挂到最近的更低层级节点下。

真实库回填结果（`python -m benchmarks.build_sections`）：

| 项 | 数值 |
| --- | ---: |
| 处理版本 | 4,661 |
| 生成章节 | 16,560（level 0: 3,131 / 1: 9,274 / 2: 2,532 / 3: 1,623） |
| 映射 chunk | 697,140（覆盖率 100%） |
| 耗时 | 60.0 s |
| 数据库增长 | +83,890,176 B（+80.0 MiB，约 +2.0%） |

新解析文件会在 `indexer._write_artifact` 后自动建层级；L2 OCR 追加 chunk 后会强制重建。

## 三、检索与读取能力

- `search(..., use_sections=True)`：
  - 正文命中附带 `section_id`、`section_title`、`section_level`；
  - `section_context` 提供同章节前后各 1 个 chunk 的邻近上下文；
  - 章节标题命中查询词时加 40 分/命中（最多 3 个）。
- MCP 新增两个只读工具：
  - `list_sections(location_id | path)`：列出章节树、页码区间、chunk 数；
  - `get_section(section_id, max_chars)`：读取章节原文，保留页码/工作表/字符区间，
    自动去掉相邻 chunk 的重叠区。
- 两个工具都经过绑定项目可见性检查，行为与 `get_evidence` 一致。

## 四、层级检索消融（126 题）

同一真实库、关闭向量、默认通道，控制变量只改 `--sections`：

| 指标 | 关闭层级 | 开启层级 | 变化 |
| --- | ---: | ---: | ---: |
| Hit@1 | 0.5000 | 0.4918 | **-0.0082** |
| Hit@10 | 0.8033 | 0.8033 | 0 |
| Recall@10（多目标） | 0.6594 | 0.6594 | 0 |
| MRR | 0.5940 | 0.5890 | -0.0050 |
| P50 | 234.8 ms | 433.9 ms | +199.1 ms |
| P95 | 505.0 ms | 1,691.6 ms | +1,186.6 ms |

结论：

1. **章节标题加成没有带来收益，反而让 Hit@1 和 MRR 略降**。原因可能是标题命中
   与文件名/正文命中高度重复，加成把同章节的长文档抬到更靠前的位置。
2. 邻近上下文没有参与本次排序，只增加构造成本，因此延迟接近翻倍。
3. 按任务书“收益不足的模块记录负结果并停止扩大”：**默认关闭 `use_sections`**，
   不把它接入默认检索链路，也不继续调标题权重。
4. 层级本身仍有独立价值：`list_sections` / `get_section` 提供章节级原文定位，
   供 Agent 在命中后读取完整章节；这部分不改变排序，保留为只读能力。

## 五、待验证

- 章节上下文若只在 `get_evidence` 阶段按需展开，而不是每个候选都构造，可能
  既保留上下文又不增加排序延迟；本轮未实现。
- 标题识别对扫描版 PDF 无效；这类文件目前只有「正文」一个 level-0 章节。
- 需要真实评测集（Task 14）确认章节读取是否提升 Agent 回答完整度，而不只是检索名次。
