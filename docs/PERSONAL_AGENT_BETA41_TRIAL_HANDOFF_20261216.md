# SourceLoom · Personal Agent Beta 4.1 试用前修复与交付

2026-12-16 · 给 Antigravity 的任务书 · `D:\1_yanjiusheng\实习项目\拾源`

> 请直接接续当前工作区，先运行 T01–20 和 P41-01–06 复现问题，再完成修复、回归、浏览器联调和本地 Windows 试用包。保留现有基础功能和历史数据。此次只处理已经观察到的决策可靠性问题。通过后停止扩建合成题库，进入个人低风险试用，不开始 Beta 5、自动执行或后台巡检。
>
> 用户要知道“这份材料能不能证明这个方案满足这项约束”。数字可换算只是其中一步。先核对要求来自哪里、材料具体承诺了什么，以及用户是否确认了数字的用途，再允许计算和保存。

## 1. 接手资料

- [原 Beta 4 开发任务书](PERSONAL_AGENT_BETA4_HANDOFF_20261216.md) · [Beta 3.2 报告](benchmarks/personal_agent_beta32.md) · [Beta 4 报告](benchmarks/personal_agent_beta4.md) · [隔离 PostgreSQL 环境说明](PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md)
- 新增 [20 个规则诊断案例](fixtures/personal_agent_beta4_trial_audit.py) 和 [6 个数据库与 API 回归用例源码](fixtures/test_personal_agent_beta41.py.txt)。先读脚本输入和预期，实测命令见第 6 节。
- 复核时 HEAD 为 `cc22a68`，Beta 4 大量代码仍未提交。先看 `git status --short`。保留全部原始改动和未跟踪文件。不要用只拉取该提交的新目录开工。不要重置、清理无关文件或改动网站、宣传视频。
- 保持新业务在 [core/shiyuan/personal_agent](../core/shiyuan/personal_agent/) 和 [desktop/src/personal-agent](../desktop/src/personal-agent/)。不改基础检索、智能检索、知识库的版本治理、旧任务、模型默认策略和 MCP 权限。现有 schema 为 13，表为 `pa_decisions`。本轮不需要增加新的模型调用。

### 独立核验基线

| 组别 | 本次实测 | 如何解释 |
| --- | ---: | --- |
| D01–24 / Q01–20 | 24/24、20/20 | 上一轮原文比较和细粒度指标的已知问题通过回归 |
| 前端 Vitest 全套 | 8 文件，76 项通过 | 现有测试通过，不能代替下面的新场景 |
| T01–20 | 13/20 通过 | 7 个本应待核实的单元格被判满足，详见第 3 节 |
| P41-01–06 | 0/6 通过 | 在临时 PostgreSQL 18.7、真实入库和 FastAPI TestClient 中复现。失败均为业务断言，不是环境启动失败 |

这两组新增用例是定向构造的风险检查，不代表总体正确率。原交付中的 Beta 后端 37 项、旧后端 101 项、构建及浏览器流程为上轮报告结果。此轮复核未重复执行全部旧后端、生产构建和真实安装。没有使用个人知识库或云端模型。

## 2. P0 先保证系统没有代用户确认或篡改证据的含义

### 2.1 用户选择材料和确认用途必须是两个动作

现有 [DecisionPanel.tsx](../desktop/src/personal-agent/DecisionPanel.tsx) 在选择引用时构造 `confirmed: true`，材料是金额且约束名含“预算”时还自动设置 `quote_against_budget`。对应的 [DecisionEvidencePicker.tsx](../desktop/src/personal-agent/DecisionEvidencePicker.tsx) 展示为已经勾选。后端 [models.py](../core/shiyuan/personal_agent/models.py) 也将缺失的 confirmed 默认为 true。[decision_rules.py](../core/shiyuan/personal_agent/decision_rules.py) 检查了部分绑定状态，但未阻止约束本身明确为 false 时继续计算。

- 初选、换材料、换数字、换对应关系时均回到未确认。显示“已选材料，待确认用途”。可以自动预览数值，但不能出现满足、不满足或“符合已列条件”。预算对报价属于特殊关系，不能凭约束名称自动勾选。
- 用户改动约束的方向、阈值、计量口径、含税、起算点、适用范围，相关 A/B 两格重新确认。只修改理由不得清掉其他确认。避免切换任务让确认跨任务复用。
- 新请求缺少绑定确认时，默认未确认或拒绝 422。显式 false 必须生效。明确区分“用户手填阈值”和“原文给出的阈值”，避免把系统预填的 80 万示例当作用户已确认的要求。用占位符或显式示例填充操作。旧草稿中没有可验证确认来源的状态，加载后提示重新确认，不能静默自动打勾。
- 保留纯笔记和“暂缓决定”。可记录不满足情况下的个人选择，但系统不得把用户的选择反推为证据已确认。更新旧测试中的模拟操作，真实点击确认，不能删除原断言。
- API 复现见 P41-02、03。另加 UI 自动化验证初始未选、主动勾选、换数值后撤销确认、保存后重新打开。不要仅靠前端禁用按钮。

### 2.2 来源型约束不能仅核对文件存在

实测中，要求原文是“每套设备含税总价不超过 80 万元”。同一合法 source_ref、同一真实“80”选区，传入 `source_mode=evidence` 和 `value="70"` 后，接口返回 200，并将 78 万、79 万都判为不满足。把选区改到标题中无关文字，仍可返回 200 和“满足”。这两项通过请求接口复现，不能推断正常界面已经允许用户这样操作。

检查 [decisions.py](../core/shiyuan/personal_agent/decisions.py) 的 `_collect_all_refs / _compute_in_snapshot` 和 [decision_rules.py](../core/shiyuan/personal_agent/decision_rules.py) 的 `_constraint_spec`。引用属于当前检查点且 hash 正确，只能证明来源身份；仍需证明填写的约束与所选原文相符。

**建议实施**

1. `user_defined` 继续允许用户手动设定，不声称来自文件。`evidence` 先从任务当前检查点核对 ref，取服务端已验证的规范化摘录，在该摘录内按 Unicode 码点校验 source_span，定位唯一目标数值。无合法数字、越界、被否定、多候选未选、约数或状态不合格时拒绝或待核实。
2. 核对运算符、阈值、区间上下限、单位、原文限定、数量及含税/起算点。单位换算后语义等价才认可；“不超过 80 万”不能变成“低于 80 万”或“等于 80 万”。条件与原文不一致时返回 422 或待核实，指明冲突项，不默默采用任意一方。允许用户主动改为“用户设定”，保留区别。
3. 若首版没有完整实现以原文定义约束的入口，宁可在接口明确拒绝尚不支持的 evidence 模式，并说明范围，也不能继续接收但忽略。若声明支持，必须补正例，证明合法原文模式可评估和保存。
4. 评估和保存复用同一规则。保存时重取当前版本，不信任前端计算值；指纹覆盖解析后的标准值、来源区间、双方确认状态及比较口径。若行为变化，升级规则编号，历史结果标注原规则，不将其伪装成新规则复核过的结果。

### 2.3 方案名称和数值必须按 option_id 关联

P41-01 把合法 options 顺序从 A、B 调整为 B、A。单元格仍为甲 78、乙 79，但 `comparison_note` 显示“乙 78，甲 79”。原因是 `evaluate_matrix` 取单元格用 ID，取名称用数组位置。按 ID 建立映射或全程按同一个 option 遍历，令单元格、summary、历史和交接稿语义一致。一起验证显示名称修改、约束顺序交换、两侧均通过及一侧待核实。不能只规定调用者必须按 A、B 顺序发送。

## 3. P0 防止同单位、不同事项被判“满足”

| 用例 | 实际材料 | 错误及预期 |
| --- | --- | --- |
| T11 | 签约后 18 个工作日内发货 | 不证明 20 个工作日内到货，需确认运输与到货时间 |
| T12、T15 | 签约后 12 工作日完成设计、18 工作日开票 | 单位与起算点一样，终点却是设计或发票，不是到货 |
| T14 | 合同生效后 18 个工作日内到货 | 不能假定签署与生效同日，除非有明确适用依据 |
| T16 | 整批含税上限 80 万，材料每套 78 万 | 数量未明时不能按一套推整批。反向情形 T17 目前已能阻断 |
| T18 | 含税总价 78 万，明确为参考价、不作为正式报价 | 数字是参考信息，不证明正式报价满足预算 |
| T19 | 现场培训持续 100 小时 | 不证明设备能连续运行至少 96 小时 |

审查 `_extract_start_event / _extract_quantity_scope / evaluate_cell`。时间要求要分别记录“起算事件、截止事件、时长、日历口径”。金额要分别保留“价格角色、数量基数、含税、币种、是否承诺”。缺决定性字段时返回待核实，不能因只有一个数字就确认。对于“每套”和“整批”，检查两个方向。没有明确数量和包含范围时不自行乘除。对于参考价等限定语，要查看与该数值同一陈述的后置说明，防止一条否定污染其他材料。

T13 当前状态为待核实，但原因是“期限范围可能越界”，真正的问题是“完成安装”无法证明“到货”。新增 reason_code 校验，防止碰巧给对状态。示例提示应具体到“原文只给出了发货期限，请补充到货期限”。保留可判定的正例，如明确 18 个工作日到货、每套含税总价 78 万、明确连续运行至少 120 小时。

## 4. P0 历史摘录与原件分离

P41-06 在隔离库保存了一次测试决定，然后将原文件取消入库。历史接口已正确标记 `needs_review=true`，但 `recorded.evaluation.cells[].citation.snippet` 仍返回两个各 42 字符的旧摘录。该现象在本机 API 内复现，未观察到向外部发送或实际 UI 自动复制。原任务书规定只存定位和计算事实，因此需要修正存储与读取两处。

- 评估响应可临时展示当前核验通过的原文。保存 `pa_decisions.evaluation_json` 时，采用明确字段白名单保留用户原文笔记、规则编号、来源身份、标准数值、区间、状态和必要解释。不归档原始 snippet、完整候选、绝对路径或把原句反复拼进说明。不要靠删除字符串键来假定所有嵌套位置都安全。
- 历史响应对旧结构同样执行安全投影。已移除、已变化或核验失败时，不在记录、交接预览或剪贴板回显原文正文。仍可显示“当时的选择、理由、结构化数值和出处标识”，与“当前是否有效”分栏。
- 旧记录处理需独立评估。不要自动清空历史、删除用户笔记或重写用户选择。先兼容旧数据读取；若要做去除冗余摘录的存量迁移，在隔离副本验证幂等、失败回滚及记录数一致，说明升级与恢复方式。未获授权不直接操作真实个人库。
- 检查保存时指纹、重开、附入交接稿和最终重核使用相同的语义字段。材料状态变化后不能用存储下来的快照文本作为当前证据。

## 5. 限制返工范围，进入个人试用

1. 先做确认语义、证据来源、方案 ID、旧正文四项，再修 T 集中的语义判定。每一类问题有正例、反例和交互复测即可。不要再建立新一轮大型指标体系或全库图谱。
2. 本阶段只要求金额与时长可靠。不支持的输入要明确待核实。对硬约束计算继续使用 Decimal，保留非空区间包含、无交集、部分重叠及严格边界的既有处理。
3. 判断理由、待核实问题、评估摘要、已保存决定和 Markdown 必须一致。遇到证据不足，用户可以暂缓或留下人工选择理由。禁止自动做决定。
4. 不引入后台执行、外部 Agent 写权限、全局模型开关或主动提醒。下一阶段是否需要外部 Agent 协作，等用户实际使用后再定。

## 6. 复跑命令和通过条件

### 6.1 准备新增测试

从根目录运行。首次运行 T 预期退出 1，P41 预期 6 项业务失败。保留原始样例，新增源码复制到测试目录后作为正式回归维护。P41 复用已有采购测试夹具，原文件路径若调整，需同步改为共用 fixture，不能让测试依赖个人目录。

```powershell
Set-Location -LiteralPath 'D:\1_yanjiusheng\实习项目\拾源'
$env:PYTHONUTF8='1'
git status --short
$dst = 'core/tests/test_personal_agent_beta41.py'
if (-not (Test-Path -LiteralPath $dst)) {
    Copy-Item -LiteralPath 'docs/fixtures/test_personal_agent_beta41.py.txt' -Destination $dst
}
python -B docs/fixtures/personal_agent_beta4_trial_audit.py
Write-Output "T exit = $LASTEXITCODE"
```

### 6.2 最终回归

后端使用隔离 PostgreSQL 18.7，参照 [环境说明](PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 第 10 节，不要把日常用户数据库当作测试库。T 为纯计算、P41 为真实数据库和 API；两组均须跑。若内部分层改变，测试应调用等价的生产入口，保留原始输入与预期。开发期间可先跑 P41 单文件。

```powershell
if (-not $env:SHIYUAN_DATABASE_URL) { throw '请先配置专用测试库' }
python -B docs/fixtures/personal_agent_beta31_audit.py
$d = $LASTEXITCODE
python -B docs/fixtures/personal_agent_decision_readiness.py
$q = $LASTEXITCODE
python -B docs/fixtures/personal_agent_beta4_trial_audit.py
$t = $LASTEXITCODE
Push-Location core
try {
    $files = @(Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    if (-not (Test-Path -LiteralPath 'tests/test_personal_agent_beta41.py')) { throw 'P41 测试未放入测试目录' }
    python -m pytest -q @files --tb=short
    $beta = $LASTEXITCODE
    python -m pytest -q tests/test_task_context.py tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_knowledge.py tests/test_api_auth.py tests/test_v0_8_1_foundation.py tests/test_mcp.py tests/test_selection_versions.py tests/test_projects.py --tb=short
    $base = $LASTEXITCODE
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    $ui = $LASTEXITCODE
    npm.cmd run build
    $build = $LASTEXITCODE
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
$diff = $LASTEXITCODE
git status --short
[pscustomobject]@{ D=$d; Q=$q; T=$t; Beta=$beta; Base=$base; UI=$ui; Build=$build; Diff=$diff }
```

- 通过条件为原 D24、Q20 不退化，T20 和 P41 六项均通过，PA 与 DA 旧行为继续通过，T13 补正确原因码。P41-01 目前检查现有摘要格式；若更换文案，保留“按 ID 对齐具体方案及金额”的语义验证。P41-02 至 05 允许明确拒绝无效输入或进入待核实，不能通过全部拒绝有效输入规避，须另测合法正例。
- 浏览器至少验证一次“选材料未确认 → 手动确认 → 修改摘录 → 失去确认 → 重核 → 保存 → 重启 → 撤出库 → 历史待复核 → 不能带出旧正文”。另跑一次“双方材料不充分 → 暂缓 → 只复制个人笔记”。保留可核对的截图和接口断言。
- 不依赖端到端测试中模拟响应来证明实际安装包可用。未经实测不要声称已验证 Windows 安装、真实资料或万级文档性能。

## 7. 最后交付本地 Windows 试用包

通过第 6 节之后再打包。工作区里已有 `dist/v0.9.0/SourceLoom_0.9.0_x64-setup.exe`，它早于这次个人助理迭代。不要把旧文件当作新产物，也不要覆盖它。

- 参照 [README](../README.md) 的 PyInstaller onedir → Tauri NSIS 流程，先核实当前版本、打包脚本和 sidecar 目录。确保生成的桌面安装包实际包含本轮前后端。使用 D 盘独立构建、缓存和暂存目录，注意检查磁盘空间。保留旧包、原数据和既有构建配置。
- 输出至独立目录，例如 `dist/pa-beta41-trial/`，附 SHA256、字节数、构建时间和源码基线。不要擅自更新公开版本、发布、上传或覆盖安装用户机器。如果原生安装尚未验证，在报告中明确写出。用隔离数据验证核心启动、专用接口存在和关键反例。
- 写 `docs/benchmarks/personal_agent_beta41_trial.md`，记录前后对照、服务端和界面实测、遗留边界、安装包绝对路径、试用步骤。不更改已完成的历史报告。回复用户时分别说明“已修复并验证”“可以开始试用的范围”“仍需人工核实的情况”。

### 首周个人试用

优先选择真实、低风险且容易自己核对的两项选择，例如两份会议场地报价或两份设备租赁方案。每天只在自然遇到任务时记录一行。不要为凑满天数编场景。先验证节省查找和重看材料的时间，再考虑新增功能。

| 日期 | 实际问题 | 原本要翻哪些资料 | 节省时间或增加的操作 | 是否误判满足 | 是否指出遗漏 | 次日能否还原理由 | 最想改善的一点 |
| --- | --- | --- | --- | --- | --- | --- | --- |
|  |  |  |  |  |  |  |  |

若没有实际材料，先用采购夹具检查流程，不把合成案例当成真实使用结论。用户自行决定是否采用结果。试用阶段不自动采集日志、扫描私人目录或传送个人材料。
