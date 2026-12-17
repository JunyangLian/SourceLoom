# Personal Agent（Beta 3）两份原文对照验收报告

- **日期**：2026-12-16
- **目标范围**：仅在 Personal Agent（Beta）已保存任务内增加只读两段原文对照（`POST /api/personal-agent/compare` + `Comparison.tsx`），完成 BC01–BC14 验收、两轮浏览器实测、三张界面截图及全量前后端回归
- **模型调用与存储**：全程 **0 次模型调用**，保持 PostgreSQL Schema **12** 不变，不新增持久化表

---

## 1. 架构与接口摘要

- **后端实现**：
  - [`core/shiyuan/personal_agent/models.py`](../../core/shiyuan/personal_agent/models.py)：新增 `TextSpanInput` 与严格校验 `CompareRequest`（`extra="forbid"`，禁止 `left_ref == right_ref`，`focus` 限 1–100 字）。
  - [`core/shiyuan/personal_agent/compare.py`](../../core/shiyuan/personal_agent/compare.py)：在 `readonly_snapshot(conn)` 内校验证明两段引用均属于 `pa_tasks` 指定检查点且经 `verify_references` 均处于 `current` 后，执行精确十进制（`Decimal`）确定性提取与区间求交，返回 `numeric_consistent / numeric_different / scope_different / version_evolution / possible_conflict / insufficient_data / needs_selection` 七类状态、逐字对齐的 Unicode 字符区间及不可篡改指纹 `fingerprint`。
  - [`core/shiyuan/personal_agent/router.py`](../../core/shiyuan/personal_agent/router.py)：注册 `POST /api/personal-agent/compare`，沿用本地桌面访问令牌鉴权，不开放给外部 Agent 令牌（`403`）。
- **前端实现**：
  - 新增 [`desktop/src/personal-agent/Comparison.tsx`](../../desktop/src/personal-agent/Comparison.tsx) 与 [`desktop/src/personal-agent/Comparison.test.tsx`](../../desktop/src/personal-agent/Comparison.test.tsx)，更新 `types.ts`、`api.ts`、`brief.ts`、`Workspace.tsx`、`workspace.css`。
  - 使用按 Unicode 码点切片的 `sliceCodePoints` 与后端索引严格对齐；支持宽屏双栏与 `960×640` 垂直自适应；换版/改词/切任务立即使旧对照失效并在复制与加入交接预览前复用 Beta 2.1 最终复核闸门。

---

## 2. BC01–BC14 独立验收总表

| 编号 | 场景与左右材料 | 候选与引文对齐 | 判定状态与通过表现 | 证据 |
| --- | --- | --- | --- | --- |
| BC01 | 72 小时 / 4,320 分钟（真实 PG 端到端） | 精确选出 `72 小时` 与 `4,320 分钟`；逐字对齐 | `numeric_consistent`；保留原单位与引文；明示不代表整份文件一致 | [`test_personal_agent_compare.py`](../../core/tests/test_personal_agent_compare.py) |
| BC02 | 至少 72 小时 / 至少 96 小时 | 识别双侧下限 `>=` 72 / 96；逐字对齐 | `numeric_different`；满足较严格门槛可同时满足，**不报冲突** | `test_bc01_to_bc04_*` + 浏览器实测 [`compare-diff.png`](../assets/personal-agent-beta3/compare-diff.png) |
| BC03 | 至少 96 小时 / 最多 72 小时（含缺适用期降级测试） | 同条件同阶段精准匹配 `≥96` 与 `≤72` | 同对象+同适用期下返回 `possible_conflict` 并列双方出处；缺适用期变体降级为 `numeric_different` 并提示缺口 | [`test_personal_agent_compare.py`](../../core/tests/test_personal_agent_compare.py) |
| BC04 | 至少 72 / 最多 72；另测严格大于 72 / 最多 72 | 识别闭区间/开区间操作符 | 前者存在公共点 `72` 判 `numeric_different`；后者无交集判 `possible_conflict` | [`test_personal_agent_compare.py`](../../core/tests/test_personal_agent_compare.py) |
| BC05 | 设备 A 的 72 小时 / 设备 B 的 96 小时 | 提取 `设备 A` 与 `设备 B` | `scope_different`（适用对象不同），不误报冲突 | `test_bc05_to_bc09_*` |
| BC06 | 明示「自 2025 年 6 月起生效并取代旧版」；另测仅文件名含 `v2_2026_最新` 与时间更新 | 前者抽取生效/取代引文；后者不采信文件名 | 仅前者支持 `version_evolution`；后者仍按数值门槛差异处理 | `test_bc05_to_bc09_*` |
| BC07 | 工作日 / 自然日；含税 / 未税；提升 5% / 提升 5 个百分点 | 各自保留原生单位及口径标签 | 均标 `scope_different`，明示口径不同且禁止强行换算 | `test_bc05_to_bc09_*` |
| BC08 | 年份 2024、预算 50 万元与验收时长 72 小时同段；另测主机 72h / 备机 48h 歧义段 | 前者避开年份与预算自动选 `72 小时`；后者不猜首个 | 歧义段返回 `needs_selection` 供点选目标；传 `left_span` 后完成对照 | `test_bc05_to_bc09_*` + [`Comparison.test.tsx`](../../desktop/src/personal-agent/Comparison.test.tsx) |
| BC09 | 「并未规定…72 小时」 / 「至少 96 小时」 | 左侧 `negated=True, operator="negated"` | 被否定数字不作有效门槛；返 `insufficient_data`，不误报冲突 | `test_bc05_to_bc09_*` |
| BC10 | 同引用、外库 B 引用、未保存任务引用、匿名与外部令牌 | 422 / 409 / 404 / 401 / 403 全拦截 | 不执行跨界比较、零泄露 `BETA_SCOPE_CANARY_42`；同源多片段标注「同源文档不同位置」 | `test_bc10_bc11_*` + [`Comparison.test.tsx`](../../desktop/src/personal-agent/Comparison.test.tsx) |
| BC11 | 对照显示并加入预览后，合同换版 | 服务端 409 且不含旧文；前端复制前重核清除旧对照 | 阻断带旧对照复制并刷新「需要复核（版本已变）」；仍可「仅复制个人笔记」 | `test_bc10_bc11_*` + 浏览器实测 [`compare-needs-review.png`](../assets/personal-agent-beta3/compare-needs-review.png) |
| BC12 | 任务 A 对照请求延迟返回，用户已切换至任务 B | 序号与 `{taskId, revision, editEpoch}` 拦截 | 迟到结果被丢弃，不污染任务 B | [`Comparison.test.tsx`](../../desktop/src/personal-agent/Comparison.test.tsx) |
| BC13 | 2021-2023 年 vs 2024-2025 年样本期；论文总体样本 +3.2% vs 华东子样本 -1.5% | 提取双方样本期/子样本范围 | 均判 `scope_different`，避免把样本或时期差异误报为冲突 | `test_bc13_bc14_*` |
| BC14 | 纯文字观点无数值（含「方案甲 / 方案乙」） | 无可核对数值优先判资料不足 | 返回 `insufficient_data`、保留原文且不编造 0 | `test_bc13_bc14_*` |

**自然表达迁移与四字节字符验证**：在第二套未含 BC 样例词组的文本（`🧪2025 年正式验收阶段，机组 X1 载荷不得低于 1.5 千克` vs `载荷上限为 1,200 克`，以及 `不得少于 / 不少于` 跨单位换算）中同样保持 `start/end` Unicode 码点逐字对齐且判定准确；前端 `sliceCodePoints` 单测确认四字节 Emoji 下标零偏移。

---

## 3. 浏览器实测关键画面

1. **两份原文对照与差异说明**（[`compare-diff.png`](../assets/personal-agent-beta3/compare-diff.png)）
   ![两份原文对照差异说明](../assets/personal-agent-beta3/compare-diff.png)
2. **合同换版后旧对照失效与待复核拦截**（[`compare-needs-review.png`](../assets/personal-agent-beta3/compare-needs-review.png)）
   ![换版后旧对照失效与待复核](../assets/personal-agent-beta3/compare-needs-review.png)
3. **交接稿二次确认（仅保留合格依据并列出待复核项）**（[`handoff-confirm.png`](../assets/personal-agent-beta3/handoff-confirm.png)）
   ![交接稿二次确认画面](../assets/personal-agent-beta3/handoff-confirm.png)

另在 `960×640` 窗口下核对 `scrollWidth <= innerWidth`，未出现横向滚动条或按钮遮挡；在搜索、知识库页停用与切换期间，未出现任何 Beta 对话框或 `/api/personal-agent` 越界请求。

---

## 4. 全量回归验证结果

| 检查命令 / 范围 | 测试数量 | 耗时 | 退出码 |
| --- | --- | --- | --- |
| 既有后端 9 组回归（`test_task_context.py` 等 9 个文件） | `101 passed` | `249.86s` | `0` |
| 后端 Personal Agent 全部 3 个套件（`test_personal_agent*.py`） | `27 passed` | `63.48s` | `0` |
| 前端全量 Vitest（7 个文件，含 PA17–27 与 Comparison） | `72 passed` | `14.40s` | `0` |
| 前端类型检查与构建（`tsc --noEmit && vite build`） | 83 模块（`Workspace` 55.13 kB 懒加载） | `1.54s` | `0` |
| `git -c core.safecrlf=false diff --check` | 格式与冲突标记扫描通过 | — | `0` |

---

## 5. 未覆盖范围与临时环境清理

- **失败案例**：最终版本下全部前后端自动化回归与两轮浏览器 E2E 均为 `0` 失败。
- **尚未验证范围**：
  - 未重新打包及安装原生 Windows x64 安装包（`SourceLoom_0.9.0_x64-setup.exe`）；
  - 未在万级以上真实个人生产文档库中压测检索及长文本并发延迟；
  - Beta 4（决策建议生成）、Beta 5（外部 MCP 接入 Beta 任务）、Beta 6（后台主动定时重审提醒）按阶段边界未启动。
- **临时环境清理**：已优雅终止隔离 Vite、Uvicorn 与端口 `56887` 的临时 PostgreSQL 18.7 实例，并清理全部临时测试目录（`D:\Temp\pa-beta3-*`）。
