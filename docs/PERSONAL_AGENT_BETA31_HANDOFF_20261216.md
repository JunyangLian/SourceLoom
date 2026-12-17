# SourceLoom · Personal Agent Beta 3.1 开发与验收任务书

2026-12-16 · 给 Antigravity 的下一轮任务 · `D:\1_yanjiusheng\实习项目\拾源`

> 在当前工作区直接接续。先运行随附脚本复现原文对照的边界问题，再修复比较引擎、前端说明与交接稿，完成同题回归和独立验收。本轮只解决一件事：让系统先判断两段话能否比较，再判断数值和约束关系。不要把对照结果自动升级为决策建议。
>
> 新逻辑继续放在 Personal Agent（Beta）中，保持基础检索、智能检索、知识库、收件箱、小精灵、已有任务、MCP 及模型配置独立。不得用题号、完整句子、文件名或数值对打补丁。请交付真实代码、测试、界面验证和可复跑报告。

## 1. 开工前的基线

- [Beta 2.1 与 Beta 3 原任务书](PERSONAL_AGENT_BETA21_AND_BETA3_HANDOFF_20261216.md) · [交接验收报告](benchmarks/personal_agent_beta21_review.md) · [对照验收报告](benchmarks/personal_agent_beta3_compare.md) · [24 个离线定向案例和执行脚本](fixtures/personal_agent_beta31_audit.py)
- 复核时 HEAD 为 `cc22a68`。先执行 `git status --short`。大量 Beta 源码和测试未跟踪，单独拉取 HEAD 会缺文件。保护已改及未跟踪文件，不执行整仓恢复或清理，不改无关网站和宣传目录。
- 原交付报告记载后端 101 + 27、前端 72 通过。此次独立复跑 `desktop/src/personal-agent` 四个前端测试文件，26/26 通过，其中 `Workspace.handoff.test.tsx` 的 13 项通过。保留 PA17–PA27 的离线阻断、身份核对、二次确认、过期响应隔离及时间一致性。
- 另用真实 [compare.py](../core/shiyuan/personal_agent/compare.py) 的 `analyze_excerpts`，输入模拟已核验的两段原文，得到 **11/24 通过、13/24 未通过**。脚本还核对摘录与引用区间。这是刻意挑选的错误边界和正向对照，不能据此推算产品总体准确率。它没有覆盖真实索引、数据库、鉴权或 UI。
- 当前应用数据库已到 Schema 12。Beta 3.1 不需要新表、写入历史或连接外部模型。`POST /api/personal-agent/compare` 必须继续要求任务当前检查点内两条不同的 current 引用，保留范围校验和短只读快照。

### 首次复现

```powershell
Set-Location -LiteralPath 'D:\1_yanjiusheng\实习项目\拾源'
$env:PYTHONUTF8='1'
git status --short
python -B docs/fixtures/personal_agent_beta31_audit.py
Write-Output "Audit exit = $LASTEXITCODE"
```

当前脚本应以 1 退出并列出 13 项失败。修复后应以 0 退出。用普通 Python 运行，不启用优化模式。保留原脚本作为审查基线，把覆盖行为的测试纳入 `core/tests/test_personal_agent_compare*.py`。避免在 pytest 中 import 交接脚本或依赖个人目录。

## 2. 逐项处置清单

| 编号 | 已复现的行为 | 应有的产品行为 |
| --- | --- | --- |
| D01 | 同设备同年，连续运行至少 96 小时与响应时间最多 2 小时被报为可能冲突 | 两个指标都以小时计，但含义不同。显示指标不同或无法直接比较 |
| D02 | 准确率 95% 和合格率 95% 被判一致 | 不同指标的数字恰好相同，不能据此说一致 |
| D03 | 核对事项为验收时长，两侧只有预算，系统比较了金额并提示冲突 | 告知未找到对应指标，要求重选摘录或核对事项 |
| D04、D05 | -5% 与 5%、-20 ℃ 与 20 ℃ 都丢了负号 | 识别符号与完整单位，无法支持时保留原文并说明，不得报一致 |
| D06、D07 | “准备替代方案”“不取代旧版”触发版本演进 | 排除普通名词、否定及假设；继续判断可比较的数字 |
| D08 | 设备 B 单方面写明生效日期，覆盖了 A、B 不同的事实 | 对象差异优先。只有生效日期不能建立两份材料的替代关系 |
| D12 | 2025 年初验与终验只识别出相同年份，判可能冲突 | 核对验收阶段。年份相同不能抵消阶段差异 |
| D14 | “不必连续运行 96 小时”被当成 96 小时的有效要求 | 标记明确免除，保留原句，不能拿该值计算冲突 |
| D15 | 平均响应时间与未注明统计口径的响应时间被判冲突 | 标明哪侧缺少统计口径，允许补充依据 |
| D16 | 1 TB 与 1 GB 仅识别成两个无单位的 1，判数值一致 | 能核定单位时才换算。暂不支持时标资料不足，不能忽略单位 |
| D19 | 原文先写 2024 年 48 小时，再写 2025 年 72 小时。用户选中 72 后仍绑定 2024 年 | 用选中数值所在陈述的 2025 年，与右侧同年同值匹配。断言左侧时间引文与区间 |

**已通过的控制项也要保护。** D09 合同编号、D10 小数换算、D11 多期需要选择、D13 区间公共边界、D17 两个兼容下限、D18 真正互斥的上下限、D20 明确版本替代、D21 不同对象、D22 明确免除、D23 等值边界、D24 严格不等式。禁止把所有比较都改成“资料不足”。

## 3. 后端实现建议

### 3.1 先选数，再给这个数绑定语境

现有 `_extract_time_and_excluded_spans` 在选择数值前就提取了时间；`_extract_metric`、`_extract_qualifiers`、`_extract_entity`、`_extract_sample_scope` 的搜索范围不完全相同。`analyze_excerpts` 虽展示指标，却未先核对左右指标就可能进入区间求交。`_select_candidate` 在只有一个数值时会直接选中。请沿这条路径复现，避免只补展示标签。

建议把流程拆成以下步骤，必要时在 `core/shiyuan/personal_agent/` 内拆小文件。保持现有函数对外参数和返回兼容。

1. 先识别所有时间、对象、结构编号及受保护区间。保留其原文位置；先不要决定哪个年份代表整段。
2. 提取候选数值，每项带符号、大小、原始单位、范围、上下界、否定、显示引文和局部句段范围。日期、编号、型号不能无依据地当数值候选。
3. 按用户 focus 与显式 span 选择。多值歧义继续返回 `needs_selection`。单值也要验证与目标有关，尤其是货币与时间明显错位时。用户选择了一个数，只说明想看这个数，不意味着它与另一侧一定可比。
4. 以所选数值为中心绑定对象、指标、样本、时期、统计口径和否定。优先同分句，再同句紧邻的标题或前置限定语。允许“2025 年二期验收阶段，设备 A …”这样的共同前缀。不得越过另一套明确对象、时间或独立陈述借用第一个年份。多种归属无法区分时请用户选择或列为未知。
5. 先判相关性与可比性，再分析版本关系、数值和区间。所有可显示字段都要能从规范化 snippet 按 Unicode 码点切片逐字取回。派生值单列，不伪造原文。

### 3.2 指标和口径检查

- 新增或抽取单独的可比性判断，明确区分“已确认同类”“明确不同”“信息不足”。只有第一种可直接判数值一致或可能冲突。以证据为准，不能用用户输入的 focus 反向填充两侧缺失的指标。
- 受控同义词可以把“连续运行时长”和“连续运行时间”归为同类，不能把“响应时间”“停机时间”一起合并。相同单位族不代表同一业务指标。若通用 focus 只是“时间”“比例”，仍需核对具体指标。
- 为单侧 `stat_basis` 增加缺失检查，至少覆盖平均、最大、最小和分位数。延续含税/未税、人均/总量、计划/实际以及工作日/自然日差异检查。不同实验组、年度、初验/终验、复验阶段应先说明范围差异。
- 两侧只要有一项明确不可比，输出具体差异。信息不足时明确缺什么。例如“左侧是平均响应时间，右侧没写平均值还是最大值”。若只知道两个数字不同，可展示原始值，但不能宣称要求互斥。
- 同对象、指标、单位、时间和关键口径一致且约束确实无交集，才允许 `possible_conflict`。描述性统计与规范性上下限分开；即使两个实测值不同，也不直接等同于两项强制要求冲突。

### 3.3 数值和单位

- 审核 `_NUMBER_RE / _RANGE_RE / _detect_operator / _parse_decimal / _unit_meta`。保留 ASCII 负号、Unicode 负号、显式正号和小数。负号不能与区间连接符混淆。新增 -5 至 -2、-5 至 2、-0.5%、1,200.50 等测试。原文区间包含关系词、符号及单位。
- 单位缺失分为真实无量纲和未支持单位。只要邻近文本存在疑似单位却无法解析，就不能用两侧均为 None 判断等价。继续使用 Decimal；先覆盖已支持的精确换算。温度、存储容量超出支持范围时可直接提示不支持。若支持存储换算，区分 GB、TB、GiB、TiB 和大小写，记录换算依据。
- 区分“不得少于”“不超过”等有效方向词与“不必”“并未规定”“无需”等豁免。不要让一句否定扩散到所有数字，也不要从否定的数字派生生效门槛。

### 3.4 版本关系

- 当前 `_VERSION_RELATION_RE` 中部分版本宾语可省略，命中“替代”“废止”即可能触发。改为核对主语、动作、被替代对象、否定和生效范围。
- “替代方案”“替代材料”“不取代旧版”“拟废止旧版”“如新规替代旧版”不能单独证明已发生版本演进。单方生效日期只做时间证据。新增反例“旧版仍有效”“取代其他设备规范”。
- 明确替代文本若确实针对同一对象和规范，可提示版本演进，同时保留所依据的原文。不能证明左侧就是被替代版本时，不下“左侧已废止”的结论。

## 4. 界面与交接稿

- 沿用 [Comparison.tsx](../desktop/src/personal-agent/Comparison.tsx)、[review.ts](../desktop/src/personal-agent/review.ts)、[brief.ts](../desktop/src/personal-agent/brief.ts) 和 [Workspace.tsx](../desktop/src/personal-agent/Workspace.tsx)。无需重做页面或另开导航。
- 给每个判断一条具体解释、两侧出处与可执行的下一步。例如“左侧为连续运行，右侧为响应时间，请选择同一指标”。如果不能直接比较，不在醒目位置出现“违反”“不合格”或未经证实的冲突。
- 多候选重选后同步更新指标、对象、年份、单位、数值、摘要和交接预览。不得只更新高亮数字。对照指纹覆盖实际影响结论与复制内容的字段和选区，不要将单纯的核验时间变化当成内容变动。
- 如已有状态足以表达，沿用 `scope_different / insufficient_data / needs_selection` 等，不随意扩展枚举。新增机器原因码可使用可选字段，同时保证旧界面可读。文案区分“无法判断”和“已经证实没有冲突”。
- “加入交接预览”“复制带出处的对照”“复制 Markdown”仍走同一最终核验。左右任一引用不再 current、任务 revision 改变或核对事项被编辑，旧结果不得沿用。保留“仅复制个人笔记”。不把自动判断写入正式用户决定。

## 5. 回归、独立验证与交付

### 5.1 测试顺序

1. 保存 D01–D24 的修复前明细，逐组写回归，复测 24/24。原 BC01–BC14 和 PA17–27 继续通过。
2. 针对 D01、D04、D07、D19 各做至少一个真实临时原文入库 → 选择引用 → 保存任务 → 调用 /compare 的 API 测试。检查真值、引文切片、检查点和任务 revision 不变。脚本输入只模拟已核验材料，不能替代该环节。
3. 加入左右交换一致性、相同结论的等价单位变化、显式 span 再选择、输入插入无关年份、emoji 前缀以及 0 值测试。交换左右后可调整说明方向，不应凭空改变是否有冲突。
4. 冻结至少 12 对未参与修复的自然表达，覆盖办公、科研和技术资料。尽量用独立的授权脱敏样本，不能得到时明示采用合成材料。真实用例和人工构造分表列出。先定预期再运行，不在看到结果后把旧题继续称为盲测。
5. 单列“错误冲突、错误一致、错误版本替代、漏掉真实冲突、要求选择、资料不足、出处错位”的题号与分母。新集合若仍有高风险误判，记录并继续修复，再换独立样本复核。对所有保守退回人工核对的案例也要抽查，防止全部放弃判断。
6. UI 联调至少跑两条流程。第一条选中 D19 的 2025 年数字，核实年份、判断和复制稿。第二条将已加入交接稿的一侧资料换版，确认旧对照移出并暂停复制。使用隔离环境，保留点击过程或截图。

### 5.2 命令

测试数据库使用 [Beta 2 开发文档第 10 节](PERSONAL_AGENT_BETA2_DEVELOPMENT_20261216.md) 的专用隔离实例，当前代码 Schema 12。不要连接个人生产库。以下命令从项目根目录执行。

```powershell
$env:PYTHONUTF8 = '1'
python -B docs/fixtures/personal_agent_beta31_audit.py
$auditExit = $LASTEXITCODE
if (-not $env:SHIYUAN_DATABASE_URL) { throw '请先配置专用测试库' }
Push-Location core
try {
    $files = @(Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    if ($files.Count -lt 3) { throw '个人助理测试文件不完整' }
    python -m pytest -q @files --tb=short
    $betaExit = $LASTEXITCODE
    python -m pytest -q tests/test_task_context.py tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_knowledge.py tests/test_api_auth.py tests/test_v0_8_1_foundation.py tests/test_mcp.py tests/test_selection_versions.py tests/test_projects.py --tb=short
    $baseExit = $LASTEXITCODE
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    $uiExit = $LASTEXITCODE
    npm.cmd run build
    $buildExit = $LASTEXITCODE
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
$diffExit = $LASTEXITCODE
git status --short
[pscustomobject]@{ Audit=$auditExit; Beta=$betaExit; Base=$baseExit; UI=$uiExit; Build=$buildExit; Diff=$diffExit }
```

### 5.3 完成定义

- 实际代码、测试及 `docs/benchmarks/personal_agent_beta31.md` 一起交付。写明测试环境、判定顺序、支持与不支持的单位和表达、逐题前后结果、独立样本、失败项、实际回归与未测范围。更新 [Beta 使用说明](architecture/PERSONAL_AGENT_BETA.md)，避免向用户承诺“所有矛盾都能识别”。
- 不改动 Beta 2.1、Beta 3 原验收报告及其截图。新截图放入独立目录。若只验证了开发环境，不能写成正式 Windows 安装包已通过。
- 最终回复回答三个问题。哪些原来会误判的材料已经能可靠区分？遇到不够明确的原文，用户可以如何补充或重新选择？目前的证据是否足以把结果交给后续决策模块？

## 6. Beta 4 的进入条件和范围建议

本轮先不实现 Beta 4。等上述误判得到修复并通过新样本复核后，首个决策场景建议是“根据已确认的证据，在两个可选方案之间记录取舍”。最小输入为用户目标、硬约束、选项 A/B、确认过的依据和未知项。最小输出为每条约束的满足情况、支持与反对证据、待验证问题及一个最小试验。只有用户明确确认的决定才进入记录。不要让未复核对照、版本已变的材料或模型建议直接成为下一次任务的事实。
