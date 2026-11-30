# 三模式对照 Benchmark（K0 / K1）

> 自动生成；K2–K5 未配置模型/Agent，标记 untested。

- 数据集：120 题（top=10）
- 数据库快照：临时 SQLite 备份（评测结束已删除，未改动活库；活库当时为 schema v3）
- 知识抽取：gold 资产 100 个，新增原子 1079 条，耗时 183.05 s
- 知识覆盖：{"documents": 13069, "extracted": 100, "pending": 12969}

## 指标

| 指标 | K0 | K1 |
| --- | ---: | ---: |
| hit@1 | 0.43 | 0.43 |
| hit@10 | 0.74 | 0.74 |
| MRR | 0.5421 | 0.5421 |
| Fact Coverage（检索片段） | 0.365 | 0.365 |
| Pack Fact Coverage | — | 0.4333 |
| Pack Gold Asset Coverage | — | 0.48 |
| Pack facts / evidence 平均条数 | — | 4.32 / 7.92 |
| 无答案准确率 | 1.0 | 1.0 |
| P50 / P95 ms | 859.0 / 1844.0 | 875.0 / 4609.0 |

## 说明

- **测量环境**：2026-11-30 最终复跑；同机仍有用户的本地模型评测任务
  （`scripts/run_small_model_eval.py`，PID 19376）持续占用 CPU/GPU。
  本轮 K0 P95 1.844 s、K1 P95 4.609 s，不能与空闲基线直接比较；
  K0/K1 是同一次运行、同一快照，二者差值才有意义。
- K1 相对 K0：P50 +16 ms（859→875），P95 +2.77 s（1.844→4.609 s）。
  Knowledge Pack 已复用同一次检索，但慢查询的候选窗口仍会放大开销。
  **1.5 s P95 目标在 K1 仍未达成**，属于负结果，需要在空闲环境复测并优化慢查询路径。
- K1 的检索指标与 K0 相同：本阶段 Knowledge Pack 是独立增强通道，尚未进入默认排序；
  把知识通道接入排序需要单独消融，不能直接假定有收益。
- Pack Fact Coverage 统计 required_facts 出现在知识包事实/原文/证据中的比例；
  未标注 required_facts 的题记为 null，不按 0 计入。
- 只抽取评测涉及的 gold 资产，不代表全库知识覆盖；全库覆盖见 knowledge_coverage。
- knowledge quality（Precision/Recall、限定条件保留率）没有 gold 原子标注，本轮不测，
  不能用这些数字声称知识准确率。
- K2–K5 需要本地/外部模型或 Agent，本机未配置，保留 untested。
