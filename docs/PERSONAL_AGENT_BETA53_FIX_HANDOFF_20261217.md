# 拾源 Personal Agent Beta 5.3 修复任务书

2026 年 12 月 17 日 · 交给反重力 · 基线 v0.10.0 / 3285d4e / PostgreSQL Schema v16

## 可直接复制的执行指令

> 在拾源当前工作区执行本文件。先按第 1 节复现 5 个用例，再依次修复彻底删除残留、改版摘记错配。每项都补齐接口、存储、历史数据和界面回归。最后跑第 4 节，提交实际结果、失败项、截图和回退方法。修复范围限于 Personal Agent 及其必要的迁移与测试。保留用户的工作区改动，使用隔离数据库与合成资料。到本地验收报告为止。版本发布和 Beta 5.4 分别另行安排。

**本轮验收目标**　用户彻底删除一条记忆后，Agent 存储的派生内容随之清除。原件改版后，自动更新只作用于唯一对应的同一条规则。原检索和智能检索继续只读原资料。

## 1. 从发布版复现

[随附 pytest 用例](fixtures/test_personal_agent_beta53_review.py.txt)复用仓库的 [Beta 5.3 测试环境](../core/tests/test_personal_agent_maintenance.py)。在隔离 PostgreSQL 18.7 上实跑耗时 21.48 秒，**1 项通过、4 项失败**。以下 5 项是新增补测，原有 5 项维护测试另计。

| 用例 | v0.10.0 实测 | 修复验收 |
|---|---|---|
| 删除自动偏好 | 详情返回 404，5 个检查位置仍命中正文标记 | 派生位置全部清零，用户原话可查 |
| `single-control` | 仅有 45 秒规则，正确更新，两次检查均为第 2 版 | 保持通过 |
| `second-rule` | 7 天回收上限排在 45 秒排除标准前面，摘记被改成 7 天 | 同一条记忆更新为不足 45 秒，定位第二条 |
| `no-match` | 删除排除标准，只剩 7 天，仍被改成 7 天 | 原 30 秒正文和修订号保留，状态转为待复核 |
| `ambiguous` | 同一条件下出现 45 秒和 60 秒，直接采用 45 秒 | 保留原文与修订号，待用户复核 |

### 复跑命令

在 PowerShell 从仓库根目录执行。使用专用临时 PostgreSQL，设置 `SHIYUAN_DATABASE_URL` 和独立的 `SHIYUAN_HOME`。可参考[上一轮任务书第 8 节](PERSONAL_AGENT_BETA51_TO_53_HANDOFF_20261217.md)。临时目录复制原测试文件以复用 fixture，pytest 只执行随附文件。首轮预期退出码为 1，修复后为 0。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) {
    throw '请先设置隔离测试数据库和独立应用目录'
}
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    $review = Join-Path ([System.IO.Path]::GetTempPath()) ('pa53-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_maintenance.py -Destination $review
    $probe = Join-Path $review 'test_personal_agent_beta53_review.py'
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta53_review.py.txt -Destination $probe
    python -B -m pytest -q -s $probe --tb=short
    $reviewExit = $LASTEXITCODE
} finally {
    Pop-Location
}
Write-Output "补测退出码 $reviewExit"
```

将用例纳入长期回归时可并入 `core/tests/test_personal_agent_maintenance.py` 并复用现有 fixture，或提取共享 fixture。原始补测留作独立复跑。禁止跳过失败项、放宽检查、针对样例词写特例，或通过关闭自动维护使测试通过。

## 2. 优先修复彻底删除

### 2.1 确认删除边界

用户主动输入的聊天记录、知识库原件、独立任务决定、同轮其他记忆归各自功能管理。删除单条记忆时保留这些内容。按记忆 ID、来源事件、消息和版本关系查找派生副本。全局按文本替换会误伤同一句话出现在两个项目里的情况。

| 实测命中位置 | 处理要求 |
|---|---|
| `actions_api` | `GET /maintenance/actions` 移除对应内容。旧撤销和冲突按钮失效，历史操作 ID 无法重建已删除记忆 |
| `actions_storage` | 清理 `pa_maintenance_actions` 的摘要、前后值、候选正文、摘录和关联可执行提案。需要留痕时只保留无正文元数据 |
| `message_cache` | 本例命中 `pa_messages.maintenance_json`。同步处理 `memories_json`、`created_memories_json` 和跨会话产生的记忆卡片 |
| `queue` | 清理 `pa_maintenance_events.payload_json` 的用户文本或摘录副本。已完成事件尽早释放正文。待处理事件重试前检查删除状态，保留同轮其他有效工作 |
| `suppression` | `normalize_memory_key` 会拼接归一化正文，原值写入 `suppressed_norm_key` 仍可读。改用有版本前缀的稳定摘要，统一处理彻删、忘记、撤销的写入与匹配 |

### 2.2 实现顺序

1. 从 [memories.py](../core/shiyuan/personal_agent/memories.py) 的 `purge_memory`、`_is_suppressed` 查起。事务内先收集来源与关联动作，按统一锁顺序处理事件、记忆及派生数据，最后完成主表级联删除与抑制标记。异常整体回滚。旧事件重复处理、多个窗口并发、删除后迟到的写入均不得重新带回正文。
2. 检查 [conversations.py](../core/shiyuan/personal_agent/conversations.py) 的历史投影、重复请求回放和 `_load_recent_valid_context`。跨会话召回会把记忆拼入 `blocks_json` 及 `content`。补一轮先召回再删除的用例。使用稳定 ID 重建受影响的记忆块和摘要，保留其余卡片与引用。历史消息、下一轮模型输入和重启后的页面都要复核。
3. [MemoryPanel](../desktop/src/personal-agent/MemoryPanel.tsx) 完成彻删后刷新最近变更、冲突计数及选中详情，并使 [ConversationPanel](../desktop/src/personal-agent/ConversationPanel.tsx) 中的缓存失效。回收站仍支持恢复，彻删沿用现有确认流程。
4. **已有安装也要修复。** 用 v16 隔离库先制造旧残留。根据 `pa_memory_events` 中的 `purge` 记录及关联 ID 做一次幂等清理，迁移旧明文抑制键，涵盖 `undo` 和忘记路径。已删除的来源行可能已被级联清掉，应利用动作、事件键和消息关联回溯。无法可靠归属的记录报告数量和处理方式，避免误删用户资料。若追加迁移，使用下一个空闲编号并同步 [db.py](../core/shiyuan/db.py) 与[迁移登记](../core/shiyuan/migrations/__init__.py)，保留旧迁移校验值。

**额外验收**　同轮创建两条记忆只删除一条。重启并重放旧事件，已删项保持消失，另一项仍可读。重新明确要求“记住”时允许新建。模拟清理中途失败后重试，验证完整回滚。验收统计只记录位置和数量。

## 3. 再修复原件更新错配

[maintenance.py](../core/shiyuan/personal_agent/maintenance.py) 的 `scan_source_changes` 目前取新版首个 chunk，截取前 500 个字符。`_extract_doc_fact` 取首个命中的数字规则，`_apply_source_change_in_tx` 再将它用于更新。排在前面的“回收期限”因此会覆盖“样本排除标准”。

### 3.1 匹配与处置

1. 从原摘记、旧版引用和上下文还原要追踪的规则。以“星桥研究，第一轮问卷，作答时间不足 30 秒排除”为例，项目、轮次、对象、指标、比较关系、单位和处理动作共同限定规则。数值是允许变化的部分。保留“第一轮”“对照组”等区分条件，不能简单抹掉所有数字。旧版标题可能和正文连在一起。
2. 在同一资产已确认的当前版本中枚举可能位置，按页或片段分批处理。结合标题、段落和原位置查找候选，处理分片重叠、换行和多条规则同段出现。只有同一出处的重复片段可直接去重。扫描未完成时保持待复核。跨项目、组别变化、单位不明、方向改变或上下文缺失时保守处理。
3. 建议把匹配函数拆成可独立测试的纯函数，返回候选位置、命中条件及原因。按下表执行。新建摘记与改版更新共用规则识别逻辑，避免同资产同主题下第二条不同规则被当成重复项。

| 判断 | 正文与修订 | 用户看到什么 |
|---|---|---|
| 同一条规则，含义和值都相同 | 仅刷新引用与核验状态 | 仍可打开新版对应段落 |
| 唯一匹配，数值改变，允许自动更新 | 同一 ID 新增一版，保留旧版，刷新派生标题和搜索字段 | 显示 30 秒 → 45 秒及正确出处 |
| 唯一匹配但已锁定、手工编辑或用户确认 | 保留原决定及原值，生成一条冲突记录 | 可保留原值、采用新版或分开保存 |
| 未找到、存在冲突、证据不足 | 原摘记保持旧正文与修订号，标记 `needs_review` 并退出有效事实召回 | 解释原因，可打开新版人工核实 |

### 3.2 证据和并发一致性

- 以命中规则所在 chunk 的归一化文本计算 `start/end` 和 `quote_hash`，用 [evidence.py](../core/shiyuan/personal_agent/evidence.py) 的 `normalize_ws_v1`、`compute_quote_hash` 和 `verify_references` 验证。新版详情须打开并高亮对应规则，历史版本保留当时的引用身份。更新时按记忆修订和来源定位，避免批量覆盖该资产的全部历史来源。
- 新增历史引用后，核对 `_sync_live_verification` 如何选取当前有效来源。旧版失效不应连带停用已核验的新版。撤出、取消选择、来源受限或索引未完成时沿用原可用性限制。
- 写入前重新检查当前文档版本、记忆修订、用户锁定、暂停和删除状态。冲突解决及撤销走同样检查。用户在等待时已改过记录，返回刷新提示。若文档从 v2 又变成 v3，丢弃迟到的 v2 提议。重复检查保持版本数和冲突数稳定。
- 同时验证手动“检查来源更新”和完成对话后触发的维护路径。当前 `conversations.py` 会处理一批待执行事件，聊天提示只能关联本轮动作。针对 v0.10.0 已经错误更新的记录，利用历史版本和来源重新核验，证据不足时列为待复核，用户决定由用户处理。

**额外验收**　目标位于第二个 chunk、超过首 500 字、两次扫到重叠段落、同名项目不同组、比较方向改变、锁定项冲突后源文件再次更新。除单元测试外，至少通过一次真实浏览器预览确认定位和高亮。

## 4. 验收与交付

按顺序完成下列检查。修复两个缺陷的用例应能各自独立失败和通过。

1. 重跑第 1 节，目标 **5/5**。补跑原维护、记忆、对话测试和本任务新增的升级、恢复、并发用例。按[原任务书第 8 节](PERSONAL_AGENT_BETA51_TO_53_HANDOFF_20261217.md)跑全套 PA 与旧入口回归、桌面端 Vitest 和生产构建。记录本次实际数量和失败原因。
2. 用独立 PostgreSQL 验证新装、含旧残留的 v16 升级、二次启动和事务失败恢复。用随机标记复核普通检索、智能检索及 MCP 的 PA 表读取次数为 0，同一组原件的排序稳定。复跑不需要真实外部模型，报告实际使用的模型路径。
3. 真实浏览器走两条路径。第一条从自动记录偏好、跨会话召回、彻删，到重启后查看最近变更与历史消息。第二条从改版后找到第二条 45 秒规则并打开原文，到增加 60 秒冲突并显示待复核。截图放 `docs/assets/personal-agent-beta53-fixes/`，保留合成样例。
4. 输出 `docs/benchmarks/personal_agent_beta53_fixes.md`。列出修复前后对照、删除残留位置计数、旧数据升级结果、规则与原文定位、实际命令、截图、遗留问题、回退步骤及 `git diff --check` 结果。清理本轮临时服务。验收时标明本地代码与已发布 v0.10.0 的差异。

## 5. 修复验收后的推进顺序

| 顺序 | 要验证的事 | 决策依据 |
|---|---|---|
| 1 | 候选安装包从 v0.10.0 覆盖升级，重启后复跑两条浏览器路径 | 通过后再安排补丁发布 |
| 2 | 用已授权的外部模型和合成资料核对多轮追问、记忆纠正、彻删后上下文 | 核对实际输入与引用，避免把替身结果计作联网实测 |
| 3 | 选 3–5 个真实任务试用一周，覆盖两个容易混淆的项目 | 记录需要重复交代背景的次数、跨项目误用、误更新、原文定位失败和手工纠正成本 |

出现已删记忆回流、错误覆盖用户决定或跨项目错误改写，优先修复并复测。试用后再决定是否进入 Beta 5.4 的多步规划。
