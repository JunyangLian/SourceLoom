# Personal Agent（Beta 4.1）个人试用前可靠性修复与本地试用包验收报告

- **日期**：2026-12-16
- **源码基线**：`HEAD cc22a680fe421b6f88d03a7bebfd796e9278d7e0`（含工作区未提交的 Beta 1–4.1 隔离改动）
- **版本与存储边界**：规则版本升级为 **`beta4.1.v1`**（兼容保留历史 `beta4.v1` 记录标识）；数据库维持 Schema **13**（`pa_decisions`）未新增迁移；桌面应用版本号维持 `0.9.0`；全程 **0 次新增模型调用**。
- **核心目标**：仅解决已观测到的决策确认绕过、来源型约束失真、方案 ID 位置错配、同单位不同事项误判及历史正文残存问题；不扩展到 Beta 5、不自动执行、不发布上传、不覆盖现有安装环境。

---

## 1. 基线与修复前后对照

### 1.1 定向诊断集 `T01–T20` 与回归集 `P41-01–06`

| 用例集 | 修复前实测 | 修复后实测 | 关键变化说明 |
| --- | --- | --- | --- |
| [`personal_agent_beta4_trial_audit.py`](../fixtures/personal_agent_beta4_trial_audit.py)（`T01–T20`） | `13/20` 通过（exit `1`）；`T11, T12, T14, T15, T16, T18, T19` 误判 `pass`，`T13` 碰巧 `interval_ambiguous` | **`20/20` 通过**（exit `0`） | `T11/12/13/15` 精确返回 `end_event_mismatch`（含修正 `T13` 原因码）；`T14` 返回 `start_event_mismatch`；`T16` 返回 `quantity_scope_mismatch`；`T18` 返回 `non_binding_reference`；`T19` 返回 `metric_mismatch` |
| [`test_personal_agent_beta41.py`](../../core/tests/test_personal_agent_beta41.py)（`P41-01–06` + 新增正反例） | `0/6` 通过（`6 failed`） | **原 6 项 + 新增 4 项正反例全部通过** | 修复方案顺序错配、缺绑定/约束确认 fail-closed、来源型约束篡改与错误选区 `422`、以及保存后取消入库零旧摘录正文 |

### 1.2 逐项 P0 修复与旧数据兼容性评估

1. **选材料与确认用途严格分离（[`models.py`](../../core/shiyuan/personal_agent/models.py) · [`decision.ts`](../../desktop/src/personal-agent/decision.ts) · [`DecisionPanel.tsx`](../../desktop/src/personal-agent/DecisionPanel.tsx) · [`DecisionEvidencePicker.tsx`](../../desktop/src/personal-agent/DecisionEvidencePicker.tsx)）**
   - 取消前端初始预填并自动确认的「80 万元」条件，改为占位空值与显式「填入采购示例（待确认）」入口；新增 `draft_version: 2`（加载缺确认来源的旧版本地草稿时强制取消勾选并提示重新确认，且按 `task_id` 隔离并给 `DecisionPanel` 绑定 `key={taskId ?? "none"}`，防止切换任务串用确认状态）。
   - 初选材料、切换候选数值、改变预算关系均将绑定重置为 `confirmed: false`（显示「已选材料，待确认用途」与数值预览，绝不出现「满足」「不满足」「符合已列条件」），且移除按约束名含「预算」自动勾选 `quote_against_budget` 的逻辑。
   - 改动约束方向、阈值、计量口径、含税、起算点或适用范围时自动撤销本条约束及对应 A/B 绑定的确认状态；仅修改「选择理由」或「下一步计划」不撤销既有确认。
   - 后端 `DecisionBindingInput.confirmed` 默认 `False`；`DecisionConstraintInput.confirmed` 在 `source_mode="evidence"` 时默认 `False`，显式传入 `False` 统一返回 `constraint_unconfirmed` / `binding_unconfirmed`。
2. **来源型约束原文真实性核验（[`decision_rules.py`](../../core/shiyuan/personal_agent/decision_rules.py) `verify_evidence_constraint`）**
   - 当 `source_mode="evidence"` 时，在服务端已核验规范化摘录内按 Unicode 码点校验 `source_span`（或唯一定位数值），拒收越界/非单数值选区（`422 invalid_constraint_span`）及否定/约数/参考价表述；逐项比对单位口径（允许同口径换算如 `800000 元 == 80 万元`）、比较算子（不允许 `<=` 擅自变为 `<` 或 `==`）、含税口径、数量范围、起算点与完成事项，不一致时返回 `422 constraint_evidence_mismatch` 并引导改用「用户设定」。
3. **方案名称与数值按 `option_id` 对齐（`decision_rules.py` · `decision.ts`）**
   - `evaluate_matrix` 生成 `comparison_note` 与 `makeDecisionMarkdown` 均按 `option_id` 映射单元格，并在前端底部选择按钮同步遍历 `draft.options`，交换 A/B 顺序或改名均严格对齐。
4. **同单位不同事项与范围语义区分（`decision_rules.py`）**
   - 拆分 `签约后` 与 `合同生效后`、`收到预付款后`；在时长约束核对中增加截止/完成事项识别（`_END_EVENT_SPECS`：区分到货、发货、完成设计、完成安装、开具发票等）与非交期活动区分（`_DURATION_ACTIVITY_SPECS`：区分连续运行与现场培训等）；金额约束双向检查 `每套/单套` 与 `整批/合计`（未明套数或方向相反均待核实）；同句/同分句内识别「参考价/仅供参考/不作为正式报价」限定语，并通过 `cx._context_regions(text, cand, all_cands)` 保证前句参考价不污染后句正式报价。
5. **历史正文与原件分离及旧记录读取安全投影（[`decisions.py`](../../core/shiyuan/personal_agent/decisions.py) `_archive_evaluation`）**
   - 写入 `pa_decisions.evaluation_json` 时执行严格字段白名单，仅留结构化数值、区间、状态、规则版本及文件/版本定位，不写入 `citation.snippet`、`extracted.quote`、`selected_span.quote`、完整 `candidates` 或磁盘路径；`evaluate_cell` 的 `reason` 亦改用结构化格式化数值，不再拼接原句片段。
   - **存量旧数据兼容评估**：在 `list_decisions` 读取任意历史行时同步执行 `_archive_evaluation(...)` 并对非 `current`（或 `scope_issue`）条目清除 `snippet / saved_snippet / path / current_preview`，故不需执行高风险存量表数据改写或删除用户笔记/选择，即可同时保护 Beta 4 存量行（保留原 `rule_version="beta4.v1"` 标注）与 Beta 4.1 新行；未直接触碰任何真实个人数据库。

---

## 2. 浏览器端真实双流程 E2E 联调结果

在 `http://127.0.0.1:1420/?view=personal-agent` 连接隔离 FastAPI（端口 `8737`）与隔离 PostgreSQL `18.7`（端口 `56890`，库 `pa_beta41_e2e`）完成联调（**0 控制台/页面报错**），四帧证据截图保存于 [`docs/assets/personal-agent-beta41/`](../assets/personal-agent-beta41/)：

1. **选材料未确认态（[`01-unconfirmed.png`](../assets/personal-agent-beta41/01-unconfirmed.png)）**：选择 `参考方案X.md` 后呈现 `待核实 · 已选材料，待确认用途`，数值预览 `78 万元`，`确认用于本约束` 与 `报价对照预算` 复选框均保持未勾选，页面无「满足」或「符合已列条件」。
2. **手动确认后双方通过与修改阈值撤销确认（[`02-confirmed-pass.png`](../assets/personal-agent-beta41/02-confirmed-pass.png)）**：分别为甲点选 `78 万元`、为乙确认 `79 万元` 后双侧显示 `满足` 与 `符合已列条件`（`我的选择` 三枚按钮均为未选）；将阈值从 `80` 改为 `75` 后约束与绑定确认自动撤销；恢复并保存后刷新页面（reload）完整恢复 `历史决定记录（1）`（`规则 beta4.1.v1`）。
3. **保存后撤出库 → 历史待复核且零旧正文回显（[`03-unselected-stale-no-snippet.png`](../assets/personal-agent-beta41/03-unselected-stale-no-snippet.png)）**：将数据库 `asset_locations.selected` 置为 `0` 后，服务端 `/decisions` 与界面历史卡片同步转为 `依据已变化，待复核` 并禁用 `依据待复核（不可作为推荐附入）`，卡片仅分栏展示 `78 万元 / 79 万元` 与版本号；`DB_LEAK=[]`、`API_LEAK=[]`、交接预览 `previewLeaks=[]`、剪贴板复制被门禁拦截并提示「仅复制个人笔记」。
4. **双方材料不充分 → 暂缓 → 只复制个人笔记（[`04-insufficient-defer-notes-only.png`](../assets/personal-agent-beta41/04-insufficient-defer-notes-only.png)）**：联调期间暴露并修复了「两任务直接切换时 `DecisionPanel` 残留前任务表单状态」及「正常库态下缺少直接『只复制个人笔记』入口」两处真实缺陷；确认 `参考方案X.md`（参考价 -> `待核实 · 参考/非正式`）与 `参考方案Y.md`（未写含税 -> `待核实 · 未税`）后无任何满足结论，选「暂缓决定」保存历史并点击常驻操作栏「只复制个人笔记」，`交接稿正文` 仅含 `（本次仅复制个人笔记与核对清单，未附原文摘录。）` 与个人进度/下一步，零摘录正文与盘路径。

---

## 3. 全套 §6.2 自动化回归与构建结果

| 验证项目 | 实测结果 | 耗时 | 退出码 | 代码状态节点 |
| --- | --- | --- | --- | --- |
| `docs/fixtures/personal_agent_beta31_audit.py`（`D01–D24`） | `24/24 passed` | — | `0` | 最终后端代码态 |
| `docs/fixtures/personal_agent_decision_readiness.py`（`Q01–Q20`） | `20/20 passed` | — | `0` | 最终后端代码态 |
| `docs/fixtures/personal_agent_beta4_trial_audit.py`（`T01–T20`） | `20/20 passed` | — | `0` | 最终后端代码态 |
| 后端 Personal Agent 全 7 套件（`test_personal_agent*.py`，含 `beta41`） | `47 passed` | `98.05s` | `0` | 最终后端代码态 |
| 后端既有 9 组回归（`test_task_context.py` 等 9 个文件） | `101 passed` | `257.86s` | `0` | 最终后端代码态 |
| 前端全量 Vitest（8 文件，含 `DecisionPanel.test.tsx`） | `77 passed` | `13.95s` | `0` | 最终前端代码态（含常驻「只复制个人笔记」与跨任务隔离） |
| 前端类型检查与构建（`tsc --noEmit && vite build`） | `86 modules`（`Workspace-CF-4pp19.js` `85.75 kB`） | `1.52s` | `0` | 最终前端代码态 |
| `git -c core.safecrlf=false diff --check` | 无空白/冲突错误 | — | `0` | 最终全工作区代码态 |

---

## 4. 本地 Windows x64 试用安装包与打包核心实测

- **试用包路径**：`D:\1_yanjiusheng\实习项目\拾源\dist\pa-beta41-trial\SourceLoom_0.9.0-pa-beta41-trial_x64-setup.exe`
- **精确字节数**：`241,613,270` 字节（`230.42 MiB`）
- **SHA256**：`BD388973D2C5FC265FABDA6C4CA8016FFD1A69A2152A2D1950F8C76CD96CBFE0`
- **构建时间**：`2026-12-16T18:48:50.6679297+08:00`
- **配套元数据**：[`SHA256SUMS.txt`](../../dist/pa-beta41-trial/SHA256SUMS.txt) · [`BUILD_INFO.txt`](../../dist/pa-beta41-trial/BUILD_INFO.txt)
- **旧版包保护核验**：原有 `dist/v0.9.0/SourceLoom_0.9.0_x64-setup.exe`（`241,436,809` 字节，`SHA256: 65CE4B0088A37FFE7D31F7EA0936DFBA4795E68D917978C02AF8C41E7ADC0D4A`）未修改、未覆盖；未执行上传、GitHub Releases 发布或宿主机覆盖安装。
- **打包侧车（`shiyuan-core.exe`）独立进程实测**：
  - 使用 PyInstaller `shiyuan-core.spec`（`PYI_EXIT = 0`）构建后，在 D 盘独立 `SHIYUAN_HOME`、独立端口 `18737` 与隔离 PostgreSQL 库 `pa_beta41_exe` 中启动运行：
  - `GET /api/health` 返回 `{'status': 'ok', 'version': '0.9.0', 'db': 'postgresql'}`；
  - 令牌鉴权生效（匿名 `401` / 持令牌 `200`）；经 `POST /api/libraries` 与 `POST /api/libraries/{library_id}/files` 真实入库 5 份文档后，全部命中 `P41-01`（按 ID 对齐 + `beta4.1.v1`）、`P41-02`（未确认返回 `binding_unconfirmed`）、`P41-04`（篡改来源阈值返回 `422`）、`T11`（`end_event_mismatch`）、`T18`（`non_binding_reference`）与 `P41-06`（保存后 `selected=0` 时历史与 DB 均零旧摘录正文）；最后经 `POST /api/system/shutdown` 优雅退出（退出码 `0`）。
  - 编译产出的前端 bundle `Workspace-CF-4pp19.js` 已验证包含本轮新增的 `已选材料，待确认用途` 与 `只复制个人笔记` 交互文案。

### 尚未在本轮实测的边界声明

1. **未在目标机器执行原生 Windows NSIS 安装程序（`SourceLoom_0.9.0-pa-beta41-trial_x64-setup.exe`）的安装与覆盖升级测试**（避免覆盖用户当前工作环境；上述可执行验证仅针对打包内核心 `shiyuan-core.exe` 独立启动与源码/前端构建产物）。
2. **未接入真实个人日常知识库开展真实业务试用，未测试万级以上真实文档库规模与并发延迟**。
3. **当前决策计算仅支持金额与时长两条硬约束类目**；其余定性/技术参数指标仍需人工核对并作为定性考虑记录；不涉及自动执行、定时巡检或主动提醒。

---

## 5. 首周个人试用指南与记录表

### 安全试用步骤

1. **如需保留旧环境独立验证**：建议先确认现有知识库备份；安装包位于 `dist/pa-beta41-trial/SourceLoom_0.9.0-pa-beta41-trial_x64-setup.exe`，切勿在未准备好的生产目录覆盖安装，或先从已知低风险的两个备选项目（如两份设备报价、会议场地比选、外包报价确认）开始。
2. 进入左侧 **「Personal Agent（Beta）」→「比较方案」**：
   - 自行填入硬约束条件或点击「填入采购示例（待确认）」后逐条核对并勾选确认；
   - 绑定各方案依据后先核对摘录正文与目标数值（特别是候选数值芯片），确认无误后再勾选「已核对对象与口径，确认用于本约束」；
   - 系统仅标注「满足 / 不满足 / 待核实 / 符合已列条件」，不会代替选定最终方案；证据不齐时可选择「暂缓决定」并写明待核实事项，或使用「只复制个人笔记」。

### 七天个人试用记录表

优先选择真实、低风险且容易自己核对的两项选择。每天只在自然遇到任务时记录一行，不为凑满天数编造场景。

| 日期 | 实际问题 | 原本要翻哪些资料 | 节省时间或增加的操作 | 是否误判满足 | 是否指出遗漏 | 次日能否还原理由 | 最想改善的一点 |
| --- | --- | --- | --- | --- | --- | --- | --- |
|  |  |  |  |  |  |  |  |
