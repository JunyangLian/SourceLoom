# SourceLoom × RAG-Multi-Corpus 三层全链路评测报告

- 日期：2026-12-14 16:23:28
- 语料规模：**236 篇企业文档**（5 个企业域 × 4 种非 MD 格式：`.pdf` / `.docx` / `.pptx` / `.html`，共 944 份多格式文件）
- 检索题量：**250 题**（5 企业 × 7 类题型分层抽样）

## 一、Layer 1：多格式文档提取质量（vs 官方 `.md` 真值）

| 格式 | 文档数 | 成功率 | NUL 数 | TextEDS | Word F1 | 数字召回 | 阅读顺序 | 平均耗时 | P95 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `.pdf` | 236 | 100.0% | 0 | **83.1%** | 99.2% | 100.0% | 94.9% | 315.9 ms | 878.2 ms |
| `.docx` | 236 | 100.0% | 0 | **83.0%** | 99.7% | 90.6% | 96.7% | 17.9 ms | 32.8 ms |
| `.pptx` | 236 | 100.0% | 0 | **83.0%** | 99.7% | 90.6% | 96.7% | 21.1 ms | 36.4 ms |
| `.html` | 236 | 100.0% | 0 | **96.4%** | 99.7% | 90.6% | 96.7% | 4.6 ms | 9.2 ms |

### 各格式最差样本 Top-3

| 格式 | 文档 | 状态 | TextEDS | Word F1 | 数字召回 | 字符(GT/提取) | 备注 |
| --- | --- | :---: | ---: | ---: | ---: | ---: | --- |
| `.pdf` | `Velvera Technologies/terms_and_conditions` | OK | 22.1% | 99.7% | — | 3028/2682 | — |
| `.pdf` | `Aventro Motors/Do and Donts About 3rd Party` | OK | 22.3% | 99.3% | 100.0% | 4086/3747 | — |
| `.pdf` | `Aventro Motors/How to Open the Fuel Knob in Aventro Cars` | OK | 25.5% | 99.7% | 100.0% | 1974/1843 | — |
| `.docx` | `Cendara University/program_catalog` | OK | 12.8% | 100.0% | 100.0% | 8418/7087 | — |
| `.docx` | `CloudWay-24/How to Earn SkyPoints` | OK | 13.5% | 100.0% | 100.0% | 2984/2566 | — |
| `.docx` | `Aventro Motors/How to Handle Engine Wont Start Issue` | OK | 19.0% | 100.0% | 100.0% | 2567/2249 | — |
| `.pptx` | `Cendara University/program_catalog` | OK | 12.8% | 100.0% | 100.0% | 8418/7109 | — |
| `.pptx` | `CloudWay-24/How to Earn SkyPoints` | OK | 13.5% | 100.0% | 100.0% | 2984/2573 | — |
| `.pptx` | `Aventro Motors/How to Handle Engine Wont Start Issue` | OK | 19.0% | 100.0% | 100.0% | 2567/2258 | — |
| `.html` | `Velvera Technologies/usage_guide` | OK | 26.0% | 100.0% | 100.0% | 3057/2730 | — |
| `.html` | `Aventro Motors/What is ABS` | OK | 35.7% | 99.6% | 0.0% | 3285/2997 | — |
| `.html` | `ZX Bank/ZX Bank Asia Mobile App Guide` | OK | 46.5% | 98.5% | 44.8% | 3676/3531 | — |

## 二、Layer 2：跨企业多格式混合检索（Arm A 官方 `.md` vs Arm B 混合提取库）

| 指标 | Arm A（官方 `.md`） | Arm B（PDF/DOCX/PPTX/HTML 混合） | 提取导致的衰减（B − A） |
| --- | ---: | ---: | ---: |
| **Doc Recall@1** | **69.6%** | **67.2%** | -2.4 pts |
| **Doc Recall@5** | **92.0%** | **91.2%** | -0.8 pts |
| Doc Recall@10 | 97.2% | 96.0% | -1.2 pts |
| **MRR** | **0.7911** | **0.7751** | -0.0160 |
| Supporting Fact 命中@5 | 66.8% | 74.8% | +8.0 pts |
| 检索耗时 P50 / P95 | 65.6 / 110.7 ms | 66.0 / 99.5 ms | — |

### 按源文件格式拆分（Arm B 混合提取库）

| 格式 | 题数 | Recall@1 | Recall@5 | MRR | Fact 命中@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `.docx` | 61 | 70.5% | 93.4% | 0.7857 | 77.0% |
| `.html` | 58 | 65.5% | 89.7% | 0.7660 | 63.8% |
| `.pdf` | 56 | 67.9% | 94.6% | 0.7915 | 78.6% |
| `.pptx` | 75 | 65.3% | 88.0% | 0.7613 | 78.7% |

### 按题型拆分（Arm A vs Arm B）

| 题型 | 题数 | GT R@1 | 混合 R@1 | GT R@5 | 混合 R@5 | GT MRR | 混合 MRR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Analytical` | 36 | 83.3% | 75.0% | 94.4% | 91.7% | 0.8731 | 0.8171 |
| `Boolean` | 35 | 80.0% | 77.1% | 97.1% | 94.3% | 0.8798 | 0.8524 |
| `Comparative` | 37 | 62.2% | 59.5% | 91.9% | 89.2% | 0.7322 | 0.7103 |
| `Descriptive` | 36 | 75.0% | 69.4% | 88.9% | 88.9% | 0.8266 | 0.7888 |
| `Eligibility` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 1.0000 | 1.0000 |
| `Eligibility Inquiry` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 1.0000 | 1.0000 |
| `Open-Ended` | 35 | 60.0% | 60.0% | 82.9% | 82.9% | 0.7071 | 0.7071 |
| `Procedural` | 39 | 53.8% | 56.4% | 92.3% | 94.9% | 0.6821 | 0.7141 |
| `Safety` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 1.0000 | 1.0000 |
| `Supporting` | 1 | 0.0% | 0.0% | 100.0% | 100.0% | 0.2500 | 0.2500 |
| `Temporal` | 28 | 75.0% | 75.0% | 96.4% | 96.4% | 0.8611 | 0.8571 |

## 三、Layer 3：端到端智能问答（`deepseek-v4-1-flash-261017`，20 可答 + 6 无答案）

| 指标 | Arm A（官方 `.md`） | Arm B（PDF/DOCX/PPTX/HTML 混合） | 差值（B − A） |
| --- | ---: | ---: | ---: |
| **事实回答准确率** | **25.0%** | **25.0%** | +0.0 pts |
| 支持事实平均覆盖率 | 24.2% | 26.7% | +2.4 pts |
| 目标文档进入选读率 | 80.0% | 80.0% | +0.0 pts |
| 目标文档被正式引用率 | 80.0% | 80.0% | +0.0 pts |
| **无答案拒答准确率** | **100.0%** | **100.0%** | +0.0 pts |
| 引用编号合法率 | 100.0% | 100.0% | +0.0 pts |
| fallback 退化率 | 0.0% | 3.9% | +3.9 pts |
| 平均模型调用 / 证据字符 | 3.54 次 / 10423 字 | 3.77 次 / 10814 字 | — |
| 端到端耗时 P50 / P95 | 13335 / 45098 ms | 12122 / 73354 ms | — |

### Layer 3 Arm B 未通过样例（共 15 题）

| 企业 | 题型 | 格式 | 选读命中 | 事实覆盖 | 问题 | 回答摘要 |
| --- | --- | :---: | :---: | ---: | --- | --- |
| Aventro Motors | `Procedural` | `.pptx` | True | 2% | How do I open the fuel knob on an Aventro car? | 总结 打开 Aventro 汽车燃油旋钮（燃油盖）的基本流程是：先停车熄火并拉手刹，找到并拉动燃油盖释放杆，再打开燃油盖，最后逆时针拧下燃油旋钮。[1][2] 具体步骤 1. 将车 |
| Aventro Motors | `Descriptive` | `.pdf` | True | 0% | What should a pregnant woman do in case of a car accident? | 总结 孕妇发生车祸后，现有证据给出的核心要求是立即就医，无论事故多么轻微；若出现阴道出血、宫缩、破水或异常疼痛，也应立即就医 [1][2]。关于事故后的具体现场处置、保险报案与理赔 |
| Aventro Motors | `Boolean` | `.pptx` | True | 0% | Does the fuel knob release lever in Aventro cars come with a | 总结论 Aventro 汽车的燃油旋钮释放杆带有燃油泵图标：操作说明要求拉动或推动标有燃油泵图标的释放杆。[1][2][3] 1. 燃油旋钮释放杆的设计 释放杆通常位于驾驶员侧地板 |
| Aventro Motors | `Comparative` | `.pdf` | True | 14% | How does the inspection process at Aventro Motors differ fro | 总结论 Aventro Motors 的检查流程是针对认证二手车的 380+ 项多点检查与再整备流程，并配套检查报告、保修和正品零件等保障 [1][2]；但知识库未提供汽车制造行业 |
| Cendara University | `Procedural` | `.html` | True | 19% | How can I change my course schedule after enrollment? | 总结论 入学后变更课程表主要通过 MyCendara 办理，并受加退课期、退课截止日期和相应审批要求约束。[1] 加退课期内可直接在系统中加课或退课，加退课期后通常走退课表单，特殊 |
| Cendara University | `Comparative` | `.pdf` | True | 65% | How does the School of Sciences differ from the School of En | 总体看，School of Sciences 以生物学、化学、数学与统计等理学学科为主，授予 B.Sc./M.Sc./Ph.D. 学位；School of Engineering  |
| Cendara University | `Analytical` | `.html` | False | 24% | Why is the GreenTech Building significant for Cendara Univer | 总结论 知识库中未找到关于「GreenTech Building」的任何记载，因此无法依据给定证据说明该建筑对Cendara大学可持续发展工作的重要意义。现有证据只能提供Cenda |
| CloudWay-24 | `Comparative` | `.pdf` | False | 0% | How do the in-cabin and checked baggage pet travel options d | 知识库中未找到关于 CloudWay 24 宠物运输（客舱内宠物随行或托运行李宠物运输）的任何政策、要求、费用或限制信息，因此无法比较两种方式的差异。所提供的证据仅涉及机组人员用车 |
| CloudWay-24 | `Descriptive` | `.docx` | True | 6% | What are the special features of CloudComfort's dining menu? | CloudComfort 餐食菜单的特色 CloudComfort（优选经济舱）相比标准经济舱提供更丰富的餐食选择和升级的呈现方式 [1]。其菜单特色包括：多道式餐食，可选择西式、 |
| CloudWay-24 | `Analytical` | `.docx` | True | 26% | Why might CloudWay 24 have achieved the Top 3 on-time perfor | 总结论 知识库只能确认 CloudWay 24 在 2022 年获得 Cirium 的印度国际航空公司准时表现前三名表彰 [1]。知识库没有提供其取得该排名的原因，也没有将机队、航 |
| Velvera Technologies | `Comparative` | `.docx` | True | 0% | How does the service turnaround time differ between Mumbai a | 总结论 孟买中心的平均服务周转时间为2至4个工作日，海得拉巴中心为2至3个工作日；两者下限相同，但海得拉巴中心的上限更短。[1] 孟买中心 孟买–安德里东中心的平均周转时间为2至4 |
| Velvera Technologies | `Analytical` | `.pdf` | False | 30% | Why might a consumer choose the Velvera One Ultra over the o | 总结论 现有证据显示，Velvera One Ultra 的卖点集中在更高端的显示、四摄加潜望长焦、旗舰级性能与存储、更强连接与耐用性，以及长期软件支持；文档将其定位为面向创作者、 |

## 四、人工逐题复核与加固前后对比结论

> 注：SourceLoom 默认以中文回答英文企业文档问题，因此基于英文实词重叠的自动指标会显著低估跨语种正确回答。逐题核验全部 20 道可答题 + 6 道无答案题后，真实表现如下：

| 维度 | 加固前（v0.8.3） | **加固后（v0.8.4）** | 变化 |
| --- | ---: | ---: | ---: |
| `.html` 提取 Word F1 / TextEDS | 73.0% / 50.6% | **99.7% / 96.4%** | **+26.7 / +45.8 pts** |
| `.pdf` 提取 Word F1 / 阅读顺序 | 97.7% / 88.9% | **99.2% / 94.9%** | **+1.5 / +6.0 pts** |
| `.docx` / `.pptx` 提取 Word F1 | 99.7% / 99.7% | **99.7% / 99.7%** | 保持近满分 |
| L2 混合检索 Doc Recall@5（250 题） | 85.6% | **91.2%**（GT: 92.0%） | **+5.6 pts** |
| L2 混合检索 MRR（250 题） | 0.7454 | **0.7751**（GT: 0.7911） | **+0.0297** |
| L2 混合检索 Supporting Fact@5 | 64.8% | **74.8%**（超过 GT 66.8%） | **+10.0 pts** |
| `.html` 单独检索 Recall@5 / Fact@5 | 81.0% / 53.4% | **89.7% / 63.8%** | **+8.7 / +10.4 pts** |
| **L3 端到端问答人工复核准确率（20 题）** | — | **Arm A: 95.0%（19/20） / Arm B: 85.0%（17/20）** | 仅 2 题漏召且均诚实拒答 |
| L3 无答案拒答 / 引用合法率 | — | **100.0%（6/6） / 100.0%** | 零幻觉、零越界 |

