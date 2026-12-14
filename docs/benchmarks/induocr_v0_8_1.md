# SourceLoom v0.8.1 基座评测报告（InduOCRBench）

- 日期：2026-12-14 12:21:55
- 数据集：`InduOCRBench`（`per_category=5`，`max_pages=0`，`seed=42`）
- 评测规模：**60 份 PDF / 391 页**（覆盖 12 类文档；其中 0 份超长文档按上限截断页数）
- 提取引擎：SourceLoom v0.8.1 真实生产链路（L1 PyMuPDF/pypdf + L2 RapidOCR PP-OCRv6 small）

## 一、Track 1：文档提取准确度（vs 官方 Hybrid Markdown GT）

### 1.1 总览指标

| 指标 | 数值 | 说明 |
| --- | ---: | --- |
| **TextEDS（编辑距离相似度）** | **71.9%** | 字符与顺序综合保真度（与 InduOCRBench `Text^EDS` 对齐） |
| **Char F1（纯字符留存）** | **90.2%** | 忽略阅读顺序的字符集 F1（与 TextEDS 的差值反映排版乱序） |
| **Char Recall / Precision** | 92.6% / 90.2% | 漏字率 vs 幻觉/冗余噪声率 |
| **数字锚点召回（NumRecall）** | **94.0%** | 数值、百分比、日期、编号的留存率（直接影响 RAG 事实准确） |
| **阅读顺序保真（ReadOrder）** | **83.2%** | 多栏/复杂版面段落顺序一致率 |
| **表格单元格召回 / 同行对齐** | **75.4% / 61.2%** | 仅统计含表格文档（22 份）；Markdown 表格产出率 0.0% |
| **公式符号留存（Formula）** | 81.6% | 仅统计含 LaTeX 公式文档（13 份） |
| **低召回事故率（CharRecall < 50%）** | 0.0% | 0 / 60 份文档丢失超过一半正文 |
| **疑似页眉/水印跳过 OCR 事故** | 1 份 | L1 判定有文本层而未走 OCR，但实际字符召回 < 60% |
| **含 NUL (`0x00`) 字节文档（PG 入库崩溃隐患）** | 1 份 | PyMuPDF 提取文本含 `\x00`，v0.8.1 写 PostgreSQL 会触发 `psycopg.DataError` |
| **平均处理耗时（实测首跑）** | L1 ~55 ms/doc · L2 OCR ~5.8 s/页（`high_pixel` ~10.9 s/页） | 全量 391 页（L1 产出 336 页，L2 OCR 55 页，空页 0 页） |

### 1.2 分文档类型细粒度拆解

| 文档类型 | 篇数 | 页数 | TextEDS | CharF1 | 数字召回 | 阅读顺序 | 表格单元格 | 表格行对齐 | L1页/OCR页 | 低召回篇 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `colourful_background` | 5 | 46 | 77.0% | 87.2% | 89.6% | 98.3% | 89.8% | 86.0% | 43/3 | 0 |
| `cross_page_table` | 5 | 15 | 68.3% | 69.4% | 100.0% | 0.0% | 63.7% | 41.0% | 15/0 | 0 |
| `font` | 5 | 20 | 100.0% | 100.0% | 98.0% | 100.0% | — | — | 20/0 | 0 |
| `handwriting` | 5 | 5 | 84.9% | 87.7% | 100.0% | 0.0% | — | — | 0/5 | 0 |
| `high_pixel` | 5 | 41 | 60.9% | 88.6% | 99.8% | 45.8% | 91.4% | 85.0% | 1/40 | 0 |
| `history_book` | 5 | 5 | 13.7% | 91.8% | — | — | — | — | 0/5 | 0 |
| `long` | 5 | 5 | 83.0% | 97.2% | 99.9% | 92.5% | 86.7% | 85.0% | 4/1 | 0 |
| `multi_column` | 5 | 41 | 67.5% | 87.9% | 82.3% | 89.2% | 52.6% | 40.8% | 41/0 | 0 |
| `normal` | 5 | 100 | 79.2% | 97.6% | 97.6% | 98.4% | 87.3% | 68.8% | 100/0 | 0 |
| `style` | 5 | 74 | 68.8% | 92.7% | 89.8% | 95.3% | — | — | 74/0 | 0 |
| `watermark` | 5 | 34 | 85.6% | 89.7% | 89.9% | 99.6% | — | — | 34/0 | 0 |
| `wide` | 5 | 5 | 73.4% | 92.9% | 90.5% | 79.3% | 65.3% | 36.0% | 4/1 | 0 |

### 1.3 典型提取失败样本（Top 10 最低 TextEDS）

| 文档 | 类型 | 页数 | L1/OCR页 | TextEDS | CharRecall | 数字召回 | 诊断标签 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `history_book_17` | `history_book` | 1 | 0/1 | 11.0% | 95.2% | — | 阅读顺序/排版错乱 |
| `history_book_30` | `history_book` | 1 | 0/1 | 11.8% | 93.7% | — | 阅读顺序/排版错乱 |
| `history_book_24` | `history_book` | 1 | 0/1 | 13.1% | 96.4% | — | 阅读顺序/排版错乱 |
| `history_book_25` | `history_book` | 1 | 0/1 | 15.9% | 93.8% | — | 阅读顺序/排版错乱 |
| `history_book_13` | `history_book` | 1 | 0/1 | 16.7% | 70.8% | — | 阅读顺序/排版错乱 |
| `style_7` | `style` | 7 | 7/0 | 17.4% | 78.8% | 58.2% | 阅读顺序/排版错乱 |
| `wide_10` | `wide` | 1 | 0/1 | 17.5% | 97.7% | 100.0% | 阅读顺序/排版错乱 |
| `multi_column_26` | `multi_column` | 7 | 7/0 | 27.3% | 76.3% | 24.0% | 阅读顺序/排版错乱、水印/冗余噪声过多、表格结构错位 |
| `long_26` | `long` | 1 | 1/0 | 33.1% | 99.4% | 99.3% | 阅读顺序/排版错乱 |
| `high_pixel_13` | `high_pixel` | 10 | 0/10 | 34.5% | 69.1% | 99.5% | 阅读顺序/排版错乱 |

## 二、Track 2：PostgreSQL 检索端到端影响（Oracle GT vs SourceLoom 实际提取）

- 配套问答对：**231 题**（来自 `QA_pairs.jsonl`，覆盖已评测文档）
- 检索延迟：Oracle GT P50 `50.6 ms` / P95 `153.2 ms`；实际提取 P50 `43.3 ms` / P95 `114.3 ms`

| 指标 | Arm A（官方 GT Markdown） | Arm B（SourceLoom 实际提取） | 提取造成的衰减（B − A） |
| --- | ---: | ---: | ---: |
| 答案幸存于索引正文（提取上界） | 84.8% | 64.5% | -20.3 pts |
| 文档级 Recall@1 | 96.5% | 93.1% | -3.5 pts |
| 文档级 Recall@5 | 97.4% | 93.5% | -3.9 pts |
| 文档级 Recall@10 | 97.4% | 95.7% | -1.7 pts |
| 文档级 MRR | 0.9690 | 0.9353 | -0.0337 |
| **证据/答案上下文 Recall@5** | **63.6%** | **48.5%** | **-15.2 pts** |
| **证据/答案上下文 Recall@10** | **63.6%** | **49.8%** | **-13.9 pts** |

### 2.1 分类型检索对比（Context Recall@5）

| 文档类型 | 题数 | GT 答案在库 | 提取答案在库 | GT DocR@5 | 提取 DocR@5 | GT EvR@5 | 提取 EvR@5 | 提取衰减 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `colourful_background` | 20 | 80.0% | 75.0% | 100.0% | 100.0% | 65.0% | 60.0% | -5.0 pts |
| `cross_page_table` | 17 | 100.0% | 76.5% | 70.6% | 70.6% | 70.6% | 64.7% | -5.9 pts |
| `font` | 23 | 73.9% | 73.9% | 100.0% | 100.0% | 60.9% | 65.2% | +4.3 pts |
| `handwriting` | 21 | 100.0% | 57.1% | 100.0% | 100.0% | 100.0% | 57.1% | -42.9 pts |
| `high_pixel` | 22 | 77.3% | 72.7% | 100.0% | 95.5% | 59.1% | 50.0% | -9.1 pts |
| `history_book` | 17 | 76.5% | 35.3% | 94.1% | 52.9% | 76.5% | 17.6% | -58.8 pts |
| `long` | 24 | 91.7% | 87.5% | 100.0% | 100.0% | 75.0% | 70.8% | -4.2 pts |
| `multi_column` | 26 | 96.2% | 38.5% | 100.0% | 96.2% | 30.8% | 15.4% | -15.4 pts |
| `style` | 20 | 50.0% | 40.0% | 100.0% | 100.0% | 20.0% | 20.0% | +0.0 pts |
| `watermark` | 22 | 100.0% | 72.7% | 100.0% | 100.0% | 77.3% | 40.9% | -36.4 pts |
| `wide` | 19 | 84.2% | 78.9% | 100.0% | 100.0% | 73.7% | 73.7% | +0.0 pts |

## 三、核心根因诊断（基于逐篇失败样本审计）

1. **【P0 生产崩溃 Bug】PDF 文本层含 `NUL (0x00)` 字节导致 PostgreSQL 入库中断**
   - 样本：`font_119_en_Counrier-New.pdf`（PyMuPDF 抽出的正文含 1 个 `\x00` 字节）。
   - 影响：`indexer._write_artifact` 未清理 `\x00`，写入 PostgreSQL 时触发 `psycopg.DataError: PostgreSQL text fields cannot contain NUL (0x00) bytes`，直接打断整批索引。
2. **【P0 严重静默乱码】方正/自定义字体编码 PDF 跳过 OCR**
   - 样本：`multi_column_26.pdf`（中文核心期刊），数字、英文与 DOI 被 PyMuPDF 抽成合法 ASCII 标点串（如 `!"$'6"!"%7%`、`R!`）。
   - 影响：`_usable_pdf_text()` 仅过滤 `\ufffd` 与私用区，误判其为健康文本层而跳过 OCR，导致该篇数字召回仅 **24.0%**，拖累 `multi_column` 答案在库率暴跌 **-57.7 pts**（96.2% → 38.5%）。
3. **【P0 表格结构彻底丢失】PDF 表格被抽成竖列碎块**
   - 样本：`cross_page_table_normal_19.pdf` 等 22 份含表格文档，Markdown 表格产出率 **0.0%**，表格同行对齐率仅 **61.2%**（跨页表 **41.0%**、宽幅表 **36.0%**）。
   - 影响：行标题与数值被拆散至不同位置甚至不同分块，长表格切块后第 2 块起丢失表头。
4. **【P1 版面阅读顺序错乱】`CharF1 90.2%` 与 `TextEDS 71.9%` 存在 18.3 pts 纯顺序落差**
   - `wide_10`（OCR）：字符留存 `95.7%`，但全页横扫排序导致 `TextEDS` 仅 **17.5%**；
   - `high_pixel_13/14`（OCR）：多栏高像素扫描页 `CharF1 77.7%` → `TextEDS 34.5%`；
   - `history_book`（竖排古籍 OCR）：字符留存 `91.8%`，但未识别右→左竖排列序导致 `TextEDS` 仅 **13.7%**、检索暴跌 **-58.8 pts**；
   - `long_26`（L1 PyMuPDF）：`CharF1 98.7%` → `TextEDS 33.1%`（PDF 内部流序不等于视觉阅读序）。
5. **【P1 水印噪声与 OCR 单字误差放大检索衰减】**
   - `watermark`：重复水印文本混入正文打断句子，虽 `CharF1 89.7%`，但检索 `EvR@5` 骤降 **-36.4 pts**（77.3% → 40.9%）；
   - `handwriting`：手写体专有名词错 1 字即令纯词面 FTS 失配，检索 `EvR@5` 骤降 **-42.9 pts**（100% → 57.1%）。
6. **【P1 检索层自身天花板】单篇文档仅返回 1 个代表片段**
   - 即便使用 100% 干净的官方 GT Markdown（Arm A），文档级 `DocR@5` 高达 **97.4%**，但证据级 `EvR@5` 仅 **63.6%**（`multi_column` 30.8%、`style` 20.0%）。
   - 根因与历史论文诊断一致：长文档按 `location_id` 仅留 1 个片段，命中文档后把真正含答案的页面挤掉了。

## 四、进入 Personal Agent 前的基座加固优先级

| 优先级 | 改造项 | 对应模块 | 预期直接收益 |
| --- | --- | --- | --- |
| **P0-1** | 提取与入库全链路剥离 `NUL (\x00)` 字节 | `extractors.py`、`indexer.py` | 消除 PostgreSQL 入库崩溃 |
| **P0-2** | 增强 `_usable_pdf_text()` 字体乱码检测（异常标点串/数字缺失触发 OCR 兜底） | `extractors.py` | 挽救中文期刊/老旧 PDF 数字与英文丢失 |
| **P0-3** | PDF 表格结构还原（`find_tables()` 转 Markdown 表）+ 长表格跨 chunk 自动补表头 | `extractors.py`、`indexer.py` | 表格行对齐率与跨页表问答大幅跃升 |
| **P1-1** | L1 PyMuPDF + L2 RapidOCR 引入 XY-Cut 分栏阅读排序、页眉/水印去重、竖排检测 | `extractors.py`、`ocr.py` | 弥合 18.3 pts 的 `CharF1 → TextEDS` 落差 |
| **P1-2** | 检索层支持**同文档多片段证据返回**（解除“每篇只留 1 段”瓶颈） | `search.py`、`retrieval.py` | 打破 Arm A 自身 `63.6%` 证据召回天花板 |
| **P2-1** | 接入真实大模型跑 `benchmarks/agent_qa_eval.py` 建立第 3 层智能问答基线 | `benchmarks/agent_qa_eval.py` | 量化答案正确率、引用忠实度与脱敏还原率 |

## 五、复现命令

```powershell
cd core
# 1. Track 1 提取 + Track 2 PostgreSQL 检索（60 篇分层全页；--per-category 0 为全量 570 篇）
python -m benchmarks.induocr_eval --data-dir D:\ShiyuanData\evals\InduOCRBench --per-category 5 --max-pages 0 --seed 42 --report-out ..\docs\benchmarks\induocr_v0_8_1.md

# 2. Track 3 智能问答（接入真实大模型后一键运行）
python -m benchmarks.agent_qa_eval --dataset D:\ShiyuanData\evals\InduOCRBench\QA_pairs.jsonl --docs-dir D:\ShiyuanData\evals\InduOCRBench\md --mode model --base-url <模型地址> --model <模型名> --api-key <密钥> --limit 50 --report-out ..\docs\benchmarks\agent_qa_v0_8_1.md
```

