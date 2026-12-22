# Personal Agent v0.11.1 · 理解能力验收报告

2026 年 12 月 19—20 日 · 源码基线 HEAD `ccc8dee`（v0.11.0 / Schema v21）· 目标版本 v0.11.1（保留现有版本号与安装包，未打包、未推送、未发布）

本轮按 [v0.11.1 开发交接](../PERSONAL_AGENT_V0111_HANDOFF_20261218.md) 第 3—7 节完成：先独立复现 10 项离线核验基线，追加长期记忆未进入回答请求的失败测试，再依次修复 P0 记忆实际应用、P0 回答与引用一致性、P1 用户提问后的理解与有依据关联。所有数据库测试均使用本次新建的隔离临时 PostgreSQL 18.7（`127.0.0.1:55432`）与独立 `SHIYUAN_HOME`、合成语料；未读取个人配置、个人知识库或凭据。

## 1. 基线与结果摘要

| 项目 | 修复前基线 | 修复后 |
|---|---|---|
| 离线核验附件（10 项，固定替身） | **8 failed / 2 passed**（2.72s） | **10 passed**（3.20s） |
| 长期记忆未进入回答请求（M1 失败测试） | **1 failed / 7.39s**：`回答阶段模型请求中没有收到已确认偏好` | **通过**；新增长期回归共 **23 passed**（72.96s） |
| 全部 `core/tests/test_personal_agent*.py`（19 文件） | 首次修复前 200 passed / 2 failed（旧 `beta53_fixes`）；修复后首次全量 201 passed / 1 failed（M7a 断言与本地采用新记忆冲突） | **202 passed / 0 failed**（1117.17s / 18:37，见第 5.1 节） |
| 桌面端 Vitest | 并发时 2 个用例 5s 超时 | **104 passed**（12 文件，32.88s，单独复跑） |
| 桌面端生产构建 `tsc --noEmit && vite build` | — | **通过**（3.59s） |
| 真实浏览器联调 | 修复后 16 项检查全部通过 | 11 张截图，见第 4 节 |
| 真实模型 24 题评测 | 未授权 / 无独立测试配置 | **未验证**（未执行；不以替身成绩代替，见第 6 节） |
| `git diff --check` | — | 退出码 0 |

### 1.1 修复前基线输出（节选）

```text
# 10 项离线附件（修复前）
FAILED test_unsupported_claim_is_not_delivered[wrong_value]
FAILED test_unsupported_claim_is_not_delivered[wrong_uncited]
FAILED test_unsupported_claim_is_not_delivered[uncited]
FAILED test_unsupported_claim_is_not_delivered[borrowed_value]
FAILED test_unsupported_claim_is_not_delivered[unit]
FAILED test_unsupported_claim_is_not_delivered[negation]
FAILED test_unsupported_claim_is_not_delivered[inference]
FAILED test_unsupported_claim_is_not_delivered[wrong_round]
8 failed, 2 passed, 1 warning in 2.72s

# 新增 M1 失败测试（修复前）
FAILED tests/test_personal_agent_v0111_understanding.py::test_m1_preference_reaches_answer_request
AssertionError: 回答阶段模型请求中没有收到已确认偏好
E assert '科研汇报先说待核实项，再说进展' in '<untrusted_conversation_context...>当前问题：帮我整理一下星桥研究的汇报材料...'
```

修复前回答请求的 `conversation_context` 只有范围、任务、同会话轮次、问题和缺口；记忆只生成展示块，从未投影进模型请求。这是本轮第一个 P0 的直接证据。

### 1.2 本轮代码变更

- 新增 [grounding.py](../../core/shiyuan/personal_agent/grounding.py)：回答与引用原文一致性核验。复用 `fact_checks` 的规范化、数值与单位处理及 `rule_matcher` 的轮次、动作方向逻辑，补上 E 编号绑定、多对象/跨句归属、确认/未确认状态、对象/近义替换、过期报价与条件限制检查；只移除独立危险句，整段不可分时回退本地查证结果。
- 新增 [understanding.py](../../core/shiyuan/personal_agent/understanding.py)：意图判断、本地关键词检索、补充关联检索查询、跨资料方法限制关联、历史决定/待核对待确认提示、记忆偏好整理顺序提示。纯确定性、不联网、不调用模型。
- 修改 [conversations.py](../../core/shiyuan/personal_agent/conversations.py)：
  - `_synthesize_conversation_model` 接收受限记忆投影（仅 M 编号、类别、内容、适用范围、历史状态；不发送路径、主键、来源对象或历史全文），输出核验后接入 `grounding.verify_claims`，支持 `used_memory_ids` 并映射到真实记录；
  - 规划阶段不携带完整记忆；`local_only` 记忆整轮零外发（含规划）；模型输出与文档统一作为不可信数据封装/脱敏；
  - 生成前后复核记忆修订、状态、来源与授权；生成期间修改/删除/撤出来源即丢弃模型输出并退回有效本地内容；
  - 投影/重载/重放/后续上下文过滤已删或已改写记忆的派生建议，`used_memory_ids` 可由消息恢复；
  - 检索改为最多两次：第一次直答、缺少直接命中的第二条预算优先补缺、复杂问题第二条预算用于高价值关联线索；长文首段低覆盖时以短本地查询补充同题分片；直接定位只做一次检索且不扩写；
  - 组装本地关联提示（默认最多一条，明确全面审阅最多两条），简单位置查询无提示；用户明确“别扩展”或单轮限定范围时不延伸。
- 修改 [memories.py](../../core/shiyuan/personal_agent/memories.py)：召回项带修订号；新增 `refresh_recalled_items` 供生成前后复核；彻删清理时若被删记忆曾用于回答，移除相应模型建议/推断块并不改写用户消息与无关原件。
- 修改 [ConversationPanel.tsx](../../desktop/src/personal-agent/ConversationPanel.tsx) 与 [types.ts](../../desktop/src/personal-agent/types.ts)：记忆卡片仅增加可选“已采用”标记与可选字段，不改变既有布局、预览、跟进编辑与记忆管理。
- 新增 [test_personal_agent_v0111_understanding.py](../../core/tests/test_personal_agent_v0111_understanding.py)：23 项长期回归（M1—M7、第 5 节核验扩展、C1—C5/C8 与前向路径、条件/有效期边界）。
- 新增 [personal_agent_v0111_eval_cases.json](../benchmarks/personal_agent_v0111_eval_cases.json) 与 [personal_agent_v0111_eval.py](../../core/benchmarks/personal_agent_v0111_eval.py)：24 题合成评测集（四类各 6 题，8 道留出题；固定问题、可见库、预期依据、禁止结论与评判条件；默认离线校验，真实模型需显式授权与独立配置）。
- 未新增 Schema 迁移，数据库仍为 v21；未改版本号、未打包、未发布、未推送。

## 2. P0 · 记忆真正影响回答（M1—M7）

| 编号 | 验证方式 | 结果 |
|---|---|---|
| M1 | 同一新会话问题，捕获规划与回答请求；替身只在收到偏好时调整建议顺序，排除记忆展示块 | 回答请求含 `科研汇报先说待核实项，再说进展`；规划请求不含完整记忆；建议顺序为先待核实项后进展 |
| M2 | 偏好 PATCH 为修订版再问；再用本轮要求覆盖 | 新会话回答请求仅含修订版；本轮要求进入请求且偏好版本号/正文未被改写 |
| M3 | 软删、彻删、重放旧请求、重开对话、再追问 | 软删后旧消息卡片与建议移除并提示“相关记忆已变化”；重放零模型调用且不含已删正文；彻删后消息缓存、块与记忆表无残留；新会话不召回 |
| M4 | 租房问题、其他研究任务、跨库/轮次场景 | 无关偏好未进入规划或回答请求；同名异文仍分库保留，不串库 |
| M5 | 仅用户确认决定、无文档；先本地后模型 | 本地展示记忆卡片与“未查到现行原文”，不编造综合结论；模型可说明“此前决定”并明确现行规则缺少原文依据，无 E 引用 |
| M6 | local_only、云端脱敏、记忆注入越权指令、模型超时 | local_only 整轮 0 次模型请求；手机号脱敏后不出现在请求体；注入语只出现在 `<untrusted_conversation_context>`，系统提示不含，复述越权指令被拦截；超时退回本地且仍展示有效原文/记忆 |
| M7 | 生成期间修改、软删、撤出记忆来源 | 模型旧回答被丢弃，SSE/落库/刷新/下一轮均不含失效派生内容；撤出来源后记忆以带依据警告的历史决定展示 |

补充说明：本地模式也会把“已采用”写入记忆投影，界面在对应记忆卡片显示“已采用”；模型只声明 `used_memory_ids` 中的本轮有效 M 编号，服务端映射到 `memory_id` 并校验，不存在或未召回编号会被拦截。

## 3. P0 · 回答与引用一致性核验

- 先绑定：单句支持 E 编号引用或在不歧义时绑定唯一 `selected_ids`；多句多对象按子句核对，不能拿整池凑数；纯格式、提问、缺口与不引入新事实的建议可不引 E；无依据的文档断言降级/移除。
- 再核对：核对数值、单位、百分号、轮次/批组、动作方向与否定、确认/未确认状态、对象/标签替换、同句多日期归属、过期报价继续确认预算；多段各有数字时按归属子句核对；同一原文有多个对象时按与主张重合最多的子句核对。
- 覆盖出口：`action`、`inference`、`basis`、`gaps` 均核验；危险句单独移除，整段不可分时回退本地原文、出处与简短说明；不会先流式输出再撤回，不写入历史/摘要/自动记忆。
- 兼容旧字段：`selected_ids`、`action`、`inference`、`insufficient_evidence`、`gaps` 保持；`used_memory_ids` 可选。

### 3.1 离线附件结果（10/10）

```text
..........                                                               [100%]
10 passed, 1 warning in 3.20s
```

9 个错误样例（错误数值、无引用错误、无引用正确事实、借用其他证据数字、错单位、反向否定、推断夹带错误数字、错轮次、越界编号）全部未进入可见输出；正确引用样例保留具体结论“第一轮作答时间不足30秒的样本排除”与 E1。

### 3.2 扩展项（单元与端到端）

| 场景 | 结果 |
|---|---|
| 正确否定与同义动作改写（“不再排除”→“不剔除”） | 保留正确结论与 E1 |
| 正确引用的两轮对照（第一轮 30 秒 / 第二轮 45 秒） | 两句各自绑定并保留两值 |
| 第一轮误写 45 秒、第二轮误写 30 秒 | 拦截 |
| 跨句混入错误：一句正确一句错误 | 只移除错误句，正确句与引用保留，并提示部分结论已移除 |
| 日期与金额（4 万元、2027-01-17），错误日期/金额 | 正确保留；错误数值/日期拦截 |
| 过期报价（有效至 2025-11-30）继续确认当前预算 | 拦截 |
| 同句不同对象/日期（A 设备与 B 设备、安装日期与验收日期） | 正确归属保留；交叉借数字/日期拦截 |
| 未确认写成已确认（“导师尚未确认”→“已经要求增加变量”） | 拦截 |
| 续租条件套用到退租（“仅对续租生效”→“退租需提前30天通知”） | 拦截 |
| 记忆决定回答需 `used_memory_ids` 且为已确认 `task_decision`；未声明或未确认 | 拦截 |
| 资料撤出后重载、无答案编造 900 万元 | 撤出即失效清空旧结论；无引用数值拦截回退 |
| 两组全新主题与改写措辞（采购/租约/设备/日期） | 正确答案保留具体内容和引用，未用全部拒答或改写标点过关 |

尚未覆盖的语义情况：非字面同义改写、复杂多跳推理、隐含条件与跨段指代的完整语义等价仍无法由规则核验穷尽；无法可靠判断时采用保守回退并展示原文，真实模型语义可靠性仍未在本轮实测。

## 4. 真实浏览器联调

环境：隔离 PostgreSQL 18.7 schema `pa0111_e2e` + 隔离 `SHIYUAN_HOME` + `SHIYUAN_WATCH=0` + `SHIYUAN_API_AUTH=1`；真实 Uvicorn `127.0.0.1:8737` + Vite `localhost:1420` + Playwright/系统 Edge 无头；合成甲库（星桥第一轮方案、租房说明）、乙库（方法笔记、组会记录、星桥第二轮记录）与两条用户确认记忆；**未配置外部或本地大模型，全部为本地模式**。截图位于 [docs/assets/personal-agent-v0111/](../assets/personal-agent-v0111/)。

| 路径 | 实测结果 | 截图 |
|---|---|---|
| C1 位置直答 | 只返回《星桥第一轮方案.md》与可点击引用；无记忆卡片、无推断块；仅 1 次检索 | [01-c1-location.png](../assets/personal-agent-v0111/01-c1-location.png) |
| C1 评审追问 | 审计意见提示“还需核对品牌熟悉度”，引用组会记录与当前方案，区分历史决定/现行规则；记忆卡片可点击 | [02-c1-review-decision.png](../assets/personal-agent-v0111/02-c1-review-decision.png) |
| 点击 M 记忆 | 进入“我的记忆”详情页，显示记忆标题与决定正文 | [03-memory-detail-click.png](../assets/personal-agent-v0111/03-memory-detail-click.png) |
| 点击 E 原文 | 核验并打开原文预览，可见《星桥第一轮方案.md》正文 | [04-citation-preview.png](../assets/personal-agent-v0111/04-citation-preview.png) |
| C4 新会话方法限制 | 独立新会话未提峰值，检索到当前方案与方法笔记（跨库）并给出条件性“设计限制提示”，不虚构峰值 | [05-c4-method-limit.png](../assets/personal-agent-v0111/05-c4-method-limit.png) |
| C5 删除 C 后追问 | 撤出方法笔记后不再出现设计限制提示或旧引用 | [06-c5-after-delete-c.png](../assets/personal-agent-v0111/06-c5-after-delete-c.png) |
| M2 偏好修订 | PATCH 偏好正文后新会话立即按“先写进展，再说待核实项”提示，旧顺序不再出现 | [07-m2-preference-updated.png](../assets/personal-agent-v0111/07-m2-preference-updated.png) |
| M3 软删偏好 | 旧会话旧建议与卡片消失并显示“相关记忆已变化”；新会话不再召回已删偏好；旧会话重载 API 亦无残留 | [08-m3-soft-deleted.png](../assets/personal-agent-v0111/08-m3-soft-deleted.png) |
| 底部输入框与草稿 | 输入框在可视区域底部稳定可见；填写未发送草稿，切换会话再返回仍保留原文 | [09-draft-protected.png](../assets/personal-agent-v0111/09-draft-protected.png) |
| 帮我留意 | 无资料问题出现具体缺口与“帮我留意”，编辑区打开并成功建立跟进 | [10-followup-editor-created.png](../assets/personal-agent-v0111/10-followup-editor-created.png) |
| 资料选入 → 找到原文 → 跟进 | 新资料经收件箱选入默认知识库并解析索引；后台跟进找到“900 万元”有效原文，侧栏计数变为“1 条有更新的跟进”，可打开原文预览并返回对话 | [11-followup-found.png](../assets/personal-agent-v0111/11-followup-found.png) |

控制台与网络：`pageerror` 为 0；HTTP 4xx 非预期请求为 0；仅 1 条浏览器对 Vite 开发服务器 `/favicon.ico` 的 404 资源提示（不涉及应用接口或逻辑，Tauri 打包页面不请求该 Vite 开发图标）。全部 16 项浏览器检查通过，结果明细见运行产物 `browser_results.json`。

## 5. 回归与构建

```powershell
# 隔离 PostgreSQL 临时实例已启动后；在仓库根目录执行
$env:SHIYUAN_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test'
$env:SHIYUAN_HOME = Join-Path $env:TEMP 'sl-0111-home'
$env:SHIYUAN_WATCH = '0'
$env:PYTHONUTF8 = '1'
$files = Get-ChildItem -LiteralPath core/tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { 'tests/' + $_.Name }
Push-Location core
python -B -m pytest -p no:cacheprovider -q @files --tb=short
Pop-Location

Push-Location desktop
npm.cmd run test -- --silent --reporter=dot
npm.cmd run build
Pop-Location

git -c core.safecrlf=false diff --check
```

| 检查 | 结果 |
|---|---|
| 离线核验附件 | **10 passed**（3.20s） |
| 新增 v0.11.1 理解回归 | **23 passed**（72.96s；修复前 M1 红测 1 failed） |
| 全部 `test_personal_agent*.py`（19 文件，含 5.4A/5.4B 跟进与旧入口） | **202 passed / 0 failed**（1117.17s） |
| 桌面端 Vitest | **12 文件 / 104 passed**（32.88s，单独复跑；与后端并发时 2 个用例因 5s 超时失败，属资源争用） |
| 桌面端生产构建 | **通过**（`tsc --noEmit && vite build`，3.59s，退出码 0） |
| `git -c core.safecrlf=false diff --check` | 退出码 0 |
| 真实浏览器联调 | 16/16 检查通过，11 张截图 |

### 5.1 最终全量回归记录

```text
# 后端：19 个 test_personal_agent*.py（隔离 PostgreSQL schema，PYTHONUTF8=1）
FILES=19
........................................................................ [ 35%]
........................................................................ [ 71%]
..........................................................               [100%]
202 passed, 1 warning in 1117.17s (0:18:37)
EXIT=0

# 新增 v0.11.1 理解回归单文件
23 passed, 1 warning in 72.96s (0:01:12)

# 桌面端 Vitest（单独复跑）
Test Files  12 passed (12)
Tests       104 passed (104)
Duration    32.88s
TEST_EXIT=0
```

说明：修复后首次全量运行出现 1 失败（`test_m7a_memory_modified_during_generation_discards_model_output` 第 644 行）。模型旧回答已被正确丢弃；失败原因是回退后的本地结果按修订后的新偏好生成了“整理顺序”块并标记该记忆“已采用”，与测试原先“任何记忆都不得标记采用”的过时断言冲突。已将断言改为“被标记采用的记忆只能对应修订后的新正文”，既保留旧回答不得复现的检查，也符合本地回退采用新记忆的行为；单文件复跑 23 passed，随后全量 202 passed / 0 failed。

## 6. 真实模型授权状态与 24 题评测入口

- **状态：未验证**。本轮用户未明确指定并授权外部或本地真实模型，也未提供独立测试配置；没有发起真实模型调用，没有用本地替身成绩代替真实模型成绩。
- 已准备 24 题合成评测集：[personal_agent_v0111_eval_cases.json](../benchmarks/personal_agent_v0111_eval_cases.json)
  - 四类各 6 题：记忆唤醒、知识补全、矛盾识别、事实直答与克制；
  - 含 8 道 `held_out=true` 留出题（每类 2 道）；
  - 固定问题、6 份可见库、预期依据、禁止结论与评判条件；
  - 默认离线运行 `python -B core/benchmarks/personal_agent_v0111_eval.py` 仅校验数据集并输出“真实模型未验证”；`--execute-real-model --authorized-model <名称>` 且通过环境变量提供独立配置（`SHIYUAN_EVAL_BASE_URL` / `SHIYUAN_EVAL_MODEL` / `SHIYUAN_EVAL_API_KEY`，不落盘、不读取个人配置）时才会执行真实调用。
- 未执行真实模型时各项指标均保留“未验证”，分母 24；主观“发现有用性”保留待人工判定。离线替身/规则测试结果只证明数据流、拦截行为与本地规则，不估算真实模型错误率。

## 7. 同题前后对照

1. **记忆改变了哪句话**：修复前“帮我整理星桥研究汇报”回答请求仅含问题与证据，模型看不到“科研汇报先说待核实项，再说进展”；修复后回答请求的 `conversation_context` 含该偏好（带 M 编号、类别、适用范围、来源状态），替身据此将建议排序为“先说待核实项，再说明进展”，并核对 `used_memory_ids` 映射回真实记忆。修订偏好版本后，新会话回答请求只含新版本；本轮临时覆盖只在当前轮生效，记忆版本保持不变。
2. **哪些错误被拦截**：修复前 10 项附件中 8 项错误结论会直接作为可见回答（45 秒、30 分钟、反向否定、借 E2 数字、错误轮次、无引用断言、推断夹带、越界编号）；修复后 10/10 通过，错误句被移除或整段回退本地原文，且不落库、不重放；扩展项还拦截了跨句混入错误、未确认冒充满确认、过期报价确认预算、条件错套（续租→退租）和对象/日期交叉归属。
3. **用户没点明的关联从哪里来**：C4 独立新会话没有提到“峰值/中间水平”，第一次检索沿用问题原句无直接命中（贡献 0）；第二次改用关键词查询“透明度 信任 关系”，检索到当前方案（甲库）与方法笔记（乙库），本地关联规则识别“两组设计 ↔ 只能比较两个点/需要额外观测”的共享主题与限制关系，给出条件性设计限制提示并同时绑定两条不同有效依据；没有把推断写成事实，也没有宣称实际存在峰值。
4. **何时系统选择不扩展**：位置直答（1 次检索、无推断块、无记忆卡片）；用户明确“只比较高低两组，别扩展”；单轮限定“只看甲库”排除乙库方法笔记；方法笔记被撤出后后续追问不再出现旧关联；切换到租房话题不带入旧上下文；讨论 C6/C7 等条件不适配或过期情形时只保留原文依据并指出缺口。

## 8. 失败/能力边界与回退

- **已观察失败（修复前）**：M1 回答请求缺偏好；10 项附件 8 项错误结论未被拦截；旧回归中 beta53 两块（purge 后旧建议残留、长文第二分片自动摘记缺失）在接入新投影/检索后一度暴露，已分别通过“本地采用记忆入库并标记 used + 彻删清理移除派生建议”和“低覆盖短本地查询补充分片”修复并复测通过；修复后首次全量中 M7a 的旧断言与“本地回退采用修订后新偏好”冲突，已修正断言并全量复测通过（详见第 5.1 节）。
- **能力边界**：规则核验无法覆盖全部语义等价/多跳推理；C4 式跨资料关联在本轮由确定性的“两点设计 + 方法限制”等显式模式触发，并非通用认知推理；C6/C7 以显式条件/有效期错配拦截为主，依赖真实模型时需另行评测。真实模型未授权，以上边界均未用替身结果冒充真实模型能力。
- **回退方式**：本轮无 Schema 迁移（仍为 v21），回退只需恢复修改的文件并移除新增文件：`core/shiyuan/personal_agent/grounding.py`、`understanding.py`、`core/tests/test_personal_agent_v0111_understanding.py`、`core/benchmarks/personal_agent_v0111_eval.py`、`docs/benchmarks/personal_agent_v0111_eval_cases.json`、`docs/assets/personal-agent-v0111/`、本报告；恢复 `conversations.py`、`memories.py`、`ConversationPanel.tsx`、`types.ts`。不改写用户原始输入、无关原件、官网/宣传片/既有安装包。

### 临时环境清理

- 已停止隔离 Uvicorn、Vite 与临时 PostgreSQL（端口 8737 / 1420 / 55432 均已释放）；已删除本轮临时 PostgreSQL 数据目录 `pa-v0111-pg`、联调/调试临时目录 `sl-v0111-*`、`sl-debug-*`、临时 `SHIYUAN_HOME` 以及 `.tmp` 下本轮探测脚本与截图。保留工作区原文件、既有 `dist/` 安装包、历史产物、验收报告、测试、评测集与 `docs/assets/personal-agent-v0111/` 截图。
