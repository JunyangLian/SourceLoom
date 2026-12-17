# Personal Agent（Beta 4）双方案硬约束取舍与决策历史验收报告

- **日期**：2026-12-16
- **目标范围**：在 Beta 3.2 基础上交付首版 Personal Agent 方案取舍辅助能力（仅隔离在 Personal Agent 模块内），覆盖 2 个候选方案、1–4 条金额/时长硬约束、逐格依据绑定与确定性区间计算、缺失追问、用户选择/理由持久化、历史依据变版复核、交接稿防绕过拦截、双流程 Chromium E2E 与全量回归
- **模型调用与存储**：全程 **0 次模型调用**，PostgreSQL 增量升级至 Schema **13**（`0013_personal_agent_decisions` 只追加表 `pa_decisions`，外键级联 `pa_checkpoints(task_id, revision)`）

---

## 1. 工程结构、迁移与接口设计

- **数据库与迁移**：
  - [`core/shiyuan/migrations/__init__.py`](../../core/shiyuan/migrations/__init__.py) 与 [`core/shiyuan/db.py`](../../core/shiyuan/db.py)：新增迁移 `0013_personal_agent_decisions`（`pa_decisions` 表，含 `decision_id / task_id / task_revision / request_id / request_hash / options_json / constraints_json / bindings_json / evaluation_json / rule_version / fingerprint / choice / rationale / next_step / created_at`），保持 Schema 9–12 迁移原样不动。
- **后端核心模块**：
  - [`core/shiyuan/personal_agent/decision_rules.py`](../../core/shiyuan/personal_agent/decision_rules.py)：`RULE_VERSION = "beta4.v1"`，严格执行「非空且非倒置 `Decimal` 区间包含」判定（`V ⊆ R -> 满足`，`V ∩ R = ∅ -> 不满足`并列可换算差额，`V ∩ R ≠ ∅ 且 V ⊈ R -> 待核实`）；识别约数/预计表达、不同起算节点（`签约后` vs `发货后`）、含税口径、每套/整批口径以及单段多候选未选（`needs_selection`）；汇总严格按「不满足 → 待核实 → 满足」排列，`recommended_option` 永远为 `None`；仅所有已列硬约束均通过时标注 `符合已列条件`。
  - [`core/shiyuan/personal_agent/decisions.py`](../../core/shiyuan/personal_agent/decisions.py)、[`models.py`](../../core/shiyuan/personal_agent/models.py)、[`router.py`](../../core/shiyuan/personal_agent/router.py)：提供只读 `POST /api/personal-agent/decisions/evaluate`、经确认才写入的 `POST /api/personal-agent/decisions`（`request_id` 幂等、`base_revision` 与 `fingerprint` 双重防过期 `409`）及分页历史 `GET /api/personal-agent/tasks/{task_id}/decisions`（分离「当时的决定」与「当前依据状态」，变更仅标记待复核而不篡改原纪录）；保持本机桌面令牌鉴权（匿名 `401`，外部令牌 `403`）。
- **前端模块**：
  - 新增 [`DecisionEvidencePicker.tsx`](../../desktop/src/personal-agent/DecisionEvidencePicker.tsx)、[`DecisionPanel.tsx`](../../desktop/src/personal-agent/DecisionPanel.tsx)、[`decision.ts`](../../desktop/src/personal-agent/decision.ts) 与 [`DecisionPanel.test.tsx`](../../desktop/src/personal-agent/DecisionPanel.test.tsx)，最小化集成至 [`Workspace.tsx`](../../desktop/src/personal-agent/Workspace.tsx)、[`EvidenceReview.tsx`](../../desktop/src/personal-agent/EvidenceReview.tsx)、[`brief.ts`](../../desktop/src/personal-agent/brief.ts)、[`review.ts`](../../desktop/src/personal-agent/review.ts) 与 [`workspace.css`](../../desktop/src/personal-agent/workspace.css)。
  - 复制或预览包含已附带决定的交接稿时，通过 `/decisions` 对决策所依赖的全部引用重核；任一依据不再 `current` 即自动移出推荐并触发暂停提示，保留「仅复制个人笔记」。

---

## 2. 联调期发现并修复的真实缺陷

1. **React 18 `mutateBinding` 异步状态读旧值问题**：`DecisionPanel.tsx` 初版在 `setDraft(updater)` 内回写局部变量并紧接触发 `runEvaluate`，在 React 18 批处理下读取到空草稿；改为先基于当前草稿同步构造 `computedNext` 再 `setDraft` 与计算，已通过单测验证。
2. **SavedRefMeta 多余字段触发 `RefInput` 422**：真实浏览器 Flow 1 首轮联调捕获前端向 `/decisions/evaluate` 传出含 `name / page / sheet` 的引用对象，触发后端严格校验 `extra="forbid"` 返回 `422`；已在 `DecisionPanel.tsx` 所有绑定、评估与保存入口统一使用 `pickRefInput` 仅透传 9 个定位字段，并在 `DecisionPanel.test.tsx` 补充严格字段断言。
3. **不刷新页面时历史卡片状态未实时同步**：真实浏览器 Flow 1 Part C 发现，页面不刷新直接触发复制拦截后，主任务与交接稿虽已正确移出旧推荐，但 `DecisionPanel` 卡片内部仍展示旧的 `依据当前有效` 标签；已在 `DecisionPanel.tsx` 增加随 `open / checkedAt / hasUnverifiedSavedRef` 与 `409` 自动重拉 `/decisions` 的同步机制，并经二次浏览器复测验证卡片即时转为 `依据已变化，待复核` 且禁用「附入交接稿」。

---

## 3. DA01–DA16 验收结果总表（均为真实合成语料 + 隔离 PostgreSQL 18.7 验证）

| 编号 | 场景与验收要求 | 验证结果与证据 |
| --- | --- | --- |
| DA01 | 采购首轮：甲价格满足/交期不满足（超 5 工作日），乙价格满足/交期待核实（自然日），无自动选中 | PASS（[`test_personal_agent_decisions.py`](../../core/tests/test_personal_agent_decisions.py) `test_da01_and_da02_*` + 实测 [`decision-round1.png`](../assets/personal-agent-beta4/decision-round1.png)） |
| DA02 | 确认乙方补充说明后只更新乙交期，甲保持原值，乙显示「符合已列条件」，仍需人选 | PASS（`test_da01_and_da02_*` + [`DecisionPanel.test.tsx`](../../desktop/src/personal-agent/DecisionPanel.test.tsx) + 浏览器 Flow 1B） |
| DA03 | 预算 `<=80 万`，报价 `800,000 元` 同口径换算通过并保留原单位 | PASS（`test_da03_to_da09_*`） |
| DA04 | 严格 `<80 万` 时 `80 万` 不满足；改为 `<=80 万` 后满足 | PASS（`test_da03_to_da09_*`） |
| DA05 | 报价区间 `75–85 万` 对上限 `<=80 万` 判待核实，有交集不得判通过 | PASS（`test_da03_to_da09_*`） |
| DA06 | 要求至少 `96 小时`，承诺至少 `72 小时` 判待核实；明确仅 `72 小时` 判不满足 | PASS（`test_da03_to_da09_*`） |
| DA07 | 预算含税，报价未税或未写含税口径均判待核实，不默认补税率 | PASS（`test_da03_to_da09_*`） |
| DA08 | 签约后 `20 工作日` vs 发货后 `18 工作日` 因起算点不同判待核实；「预计/左右」亦判待核实 | PASS（`test_da03_to_da09_*`） |
| DA09 | 同段含设备费与总价且未传 `span` 时返回 `needs_selection`，点选候选后精确计算 | PASS（`test_da03_to_da09_*` + [`DecisionPanel.test.tsx`](../../desktop/src/personal-agent/DecisionPanel.test.tsx)） |
| DA10 | 明知甲存在不满足项仍选择甲并填理由，记录如实保留不满足汇总并给出页面警告 | PASS（`test_da10_to_da16_*` + [`DecisionPanel.test.tsx`](../../desktop/src/personal-agent/DecisionPanel.test.tsx)） |
| DA11 | 材料改版后旧指纹保存返回 `409`；历史仅标 `依据已变化，待复核`；交接复制触发暂停并清出旧推荐 | PASS（`test_da10_to_da16_*` + `DecisionPanel.test.tsx` + 实测 [`decision-stale-review.png`](../assets/personal-agent-beta4/decision-stale-review.png)） |
| DA12 | 快速切换任务时，早先任务延迟返回的评估响应被序号与上下文双校验丢弃 | PASS（`DecisionPanel.test.tsx`） |
| DA13 | 相同 `request_id` 幂等重放不重复写库；重载后历史按原检查点恢复，读取零写入 | PASS（`test_da10_to_da16_*` + 浏览器 reload 实测 [`decision-saved-history.png`](../assets/personal-agent-beta4/decision-saved-history.png)） |
| DA14 | 外库跨范围引用 `409`、客户端伪造 `all_passed` `422`、匿名 `401` 与外部令牌 `403` | PASS（`test_da10_to_da16_*`） |
| DA15 | 零绑定证据状态下选择「暂缓决定」并写下一步可保存，不给出虚假满足状态 | PASS（`test_da10_to_da16_*` + [`DecisionPanel.test.tsx`](../../desktop/src/personal-agent/DecisionPanel.test.tsx) + Flow 2 实测） |
| DA16 | 删除 Beta 任务仅级联清理所属 `pa_decisions`，保留原知识库文件、其他任务及旧版 `task_decisions` | PASS（`test_schema_upgrade_12_to_13_*` + `test_da10_to_da16_*`） |

---

## 4. 浏览器端双流程真实交互实测

在 `http://127.0.0.1:1420/?view=personal-agent` 连接隔离 FastAPI（`8737`）与隔离 PostgreSQL `18.7`（`56889`，Schema `pa_beta4_demo`）完成两条端到端流程（**0 控制台报错**）：

1. **流程 1A · 首轮采购双约束对比与无自动选择（[`decision-round1.png`](../assets/personal-agent-beta4/decision-round1.png)）**
   - 甲呈现 `含税总价：满足 · 78 万元` 与 `签约后到货：不满足 · 25 工作日（超出 5 工作日）`；乙呈现 `含税总价：满足 · 79 万元` 与 `签约后到货：待核实 · 自然日`；「还需确认」列出乙方工作日承诺问题；「我的选择」三枚按钮 `aria-pressed` 均为 `false`。
   ![流程1首轮对比](../assets/personal-agent-beta4/decision-round1.png)

2. **流程 1B · 补充乙方说明、保存决定与刷新持久化恢复（[`decision-saved-history.png`](../assets/personal-agent-beta4/decision-saved-history.png)）**
   - 仅将乙方交期改绑为新保存的 `乙方补充说明.md` 后，乙变为 `符合已列条件`（`满足 · ≤ 18 个工作日`），甲仍保留失败；用户选择乙并保存后执行浏览器 `reload`，重开任务仍完整恢复 `历史决定记录（1）`（`当时的决定：方案乙（第 2 版） · 依据当前有效`），附入交接稿后 `交接稿正文` 呈现 `## 方案取舍记录（已由用户确认）`。
   ![流程1保存与刷新恢复](../assets/personal-agent-beta4/decision-saved-history.png)

3. **流程 1C · 依据磁盘改版后实时复核拦截（[`decision-stale-review.png`](../assets/personal-agent-beta4/decision-stale-review.png)）**
   - 将 `乙方补充说明.md` 从 `18 个工作日` 改为 `22 个工作日` 并重索引后，未刷新页面点击「复制 Markdown」即暂停复制并移出附带推荐；顶部呈现 `需要复核（1）`（`版本已变`），历史记录卡片转为 `依据已变化，待复核` 并禁用 `依据待复核（不可作为推荐附入）` 按钮，`交接稿正文` 已去掉旧决策推荐并列明 `## 待复核`。
   ![流程1换版待复核与拦截](../assets/personal-agent-beta4/decision-stale-review.png)

4. **流程 2 · 双方案均不合格 → 暂缓决定 + 原导航检查 + 480×800 窄屏 + 仅复制个人笔记（[`decision-defer-narrow.png`](../assets/personal-agent-beta4/decision-defer-narrow.png)）**
   - 在 `高价备选暂缓评估` 中备选 X（`95 万元`）与备选 Y（`90 万元`）双双超出 `80 万元` 上限且无自动推荐，用户选定「暂缓决定」并保存历史；左侧导航完整保留既有 7 项入口且顺序未变；`480×800` 视口下矩阵卡片自动纵向堆叠、`body` 与 `main` 宽度均保持 `480px` 无页面横向溢出；触发「仅复制个人笔记」后 `交接稿正文` 仅含目标、进度、下一步与核对清单，零摘录与路径。
   ![流程2暂缓决定与480px窄屏笔记复制](../assets/personal-agent-beta4/decision-defer-narrow.png)

---

## 5. 全量 §C 回归验证结果（最终提交前代码态）

| 检查命令 / 范围 | 测试数量 | 耗时 | 退出码 |
| --- | --- | --- | --- |
| `docs/fixtures/personal_agent_beta31_audit.py`（D01–D24） | `24/24 passed` | — | `0` |
| `docs/fixtures/personal_agent_decision_readiness.py`（Q01–Q20） | `20/20 passed` | — | `0` |
| 后端 Personal Agent 全部 6 个套件（`test_personal_agent*.py`） | `37 passed` | `79.14s` | `0` |
| 既有后端 9 组回归（含 `test_task_context.py` 等 9 个文件） | `101 passed` | `257.37s` | `0` |
| 前端全量 Vitest（8 个文件，含 `DecisionPanel.test.tsx`） | `76 passed` | `16.81s` | `0` |
| 前端类型检查与构建（`tsc --noEmit && vite build`） | 86 模块（`Workspace-DJ-iDMYi.js` 81.61 kB / gzip 26.82 kB） | `2.05s` | `0` |
| `git -c core.safecrlf=false diff --check` | 格式与冲突标记检查通过 | — | `0` |

注：`core/tests/test_task_context.py::test_migration_from_9_keeps_existing_sources` 与 `core/tests/test_personal_agent.py::test_migration_from_11_preserves_data_and_is_idempotent` 均已将预期迁移版本号序列同步包含至 `13`，未删除任何断言或改写历史迁移 9–12。

---

## 6. 未测范围与临时环境清理

- **尚未验证范围**：
  - 未重新打包与安装原生 Windows x64 安装包（`SourceLoom_0.9.0_x64-setup.exe`），上述所有验证均在开发源码环境与隔离服务下完成；
  - 尚未在真实个人采购/业务文档中开展低风险试用（当前样例均为人工构造合成材料）；
  - 尚未测试万级以上真实文档库性能与并发检索延迟；
  - 本阶段未涉及非金额/时长类硬约束（如纯定性或物理实验单位约束），且未启动后台主动定时重审提醒或外部执行动作（Beta 5 / 6 范围）。
- **环境与空间清理**：已清除 C 盘临时 Rust 编译中间缓存（保留 `C:\Temp\shiyuan_cargo_target\release\bundle`，释放空间后 C 盘可用约 `4.73 GB`）；已优雅终止隔离 Vite、Uvicorn 与端口 `56889` PostgreSQL 18.7 实例，并确认 `D:\Temp\pa-beta4-*` 临时目录均已删除。
