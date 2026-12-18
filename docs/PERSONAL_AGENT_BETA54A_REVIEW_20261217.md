# 拾源 Personal Agent Beta 5.4A 独立评审与修复交接

2026 年 12 月 17 日 · 本地 Schema v18 工作区，HEAD 为 3285d4e，包含尚未提交的 5.3 修复与 5.4A 实现

**建议暂缓向用户推送发现。** 在隔离 PostgreSQL 18.7 中独立复跑本轮 17 项专项，全部通过，耗时 56.44 秒。另设计的 7 个场景均复现了问题，最终随附版本运行耗时 26.72 秒。模型请求由测试替身响应，用量数字是本地账本条数。此前的 244 项与桌面端结果见[原验收报告](benchmarks/personal_agent_beta54a_followups.md)。本次评审范围为后端专项与代码检查。

> 给执行 Agent 的指令  
> 保留当前工作区。按第 3 节先复现，再按 P0、P1 顺序处理 7 个问题，补齐下列相邻场景。将补测合入长期回归，保留现有通过项的保护意图。用隔离合成数据交付修复前后结果及回退步骤。范围截至 5.4A 后端，交付后再评估 5.4B 提示界面。

## 1. 实测结果与修复标准

以下行号对应评审时的 [followups.py](../core/shiyuan/personal_agent/followups.py)。

| 优先级 | 补测 | 实测结果 | 修复后应看到 |
|---|---|---|---|
| P0 | `selected_second_ref` | 两段分别为 30 秒和 45 秒。替身选择 C2，摘要为 45 秒，原文仍为 30 秒 | 摘要、原文、页码、标题路径与高亮均指向 C2 |
| P0 | `deleted_task_stops_scoped_search` | 跟进限定在甲库任务。通过 API 删除任务后，后台从乙库送出 1 条发现 | 任务删除时关停其跟进，旧结果失效，停止后续检索与送模 |
| P0 | `withdraw_during_review` | 第二连接在模型响应前撤出原文。运行结果及数据库均记录 1 条 ready。默认列表复核后为 0 条，跟进详情仍含旧摘录 | 交付前拦截，详情与历史只保留失效原因和必要身份，清除派生正文 |
| P1 | `batch_progress` | 先导入 21 份无关文件，再导入目标。连续 4 轮游标相同，目标命中 0 次 | 有限批次持续前进，目标最终命中 1 次 |
| P1 | `disagreement_charged_once` | 同一资料，替身始终选空。3 次检查产生 3 次模型调用和 3 条用量记录 | 候选保持静默，同一输入只调用并记账 1 次 |
| P1 | `inline_round` | 跟进第一轮，正文明确第二轮。系统将其当作“未标明轮次”并出卡 | 展示静默原因 `cohort_mismatch`，有效发现 0 条 |
| P1 | `gap_is_not_answer` | “样本排除标准尚未确定，等待导师确认”被视为缺口已得到依据 | 缺口保持开放，记录未定原因，等正式依据再出卡 |

### P0 实现要点

- **引用绑定**　L600–666 过滤了 `chosen`，随后却按数量截取 `refs`，所有证据复用同一份位置元数据。建议在调用前把每个候选编号绑定到自己的片段、引用和位置，选择后整体投影。补测 C2 单选、C1+C3 非连续多选、不同标题及页码。模型非法编号仍走原有本地降级。
- **范围和生命周期**　L197、845、1018 与[删除任务入口](../core/shiyuan/personal_agent/tasks.py)联查。显式限定任务时，缺任务、任务被删或来源失效必须阻断，避免空范围退化成全部资料。保留普通新跟进默认跨库的能力。检查 v18 已有孤立项、无 task_id 的 task 范围、同一缺口改范围后复用旧幂等键。已验证删除对话原有级联用例通过，删除预览还需列出受影响的跟进数。
- **时序和失效**　L616 之后的模型等待会让已核验的状态过期。调用结束后、写入前重新检查跟进状态与 revision、后台开关、依赖、当前来源和引用。只在短事务中完成最终校验和写入。L989、1063–1134 的详情、候选、反馈及已解决条目走统一失效投影。原件撤出后，摘要、摘录、模型说明和未决项均须清理。补测复核中取消、暂停、替换版本及已关闭卡片回放。

### P1 实现要点

- **批量扫描**　L801–806 每次回退 15 分钟并取最早 20 项，批次填满后可能重复处理相同前缀。将正向进度与回看补查分开。建议使用稳定的复合游标，如可用时间、版本 ID 和位置 ID，同一时间戳也要翻页。有界补查单独分预算。L931 首查最多 200 项后直接把游标设为现在，另测目标位于 201 之后且早于回看窗口的情况，以及延迟确认、断点重启和重入库。
- **重复调用**　L409 写入候选的去重键含静默原因，L458 预检却使用缺省原因。给同一输入建立稳定的复核身份，状态与原因作为结果保存。模型调用前原子占用，避免手动和后台重叠调用。测试相左后重启、同内容副本和并发两连接。账本按实际请求记录，不能靠删除账本行去重。
- **判断能否直接回答**　L290 轮次只取标题，L323 词面命中后即可返回成功。联合检查正文与标题的项目、轮次和适用对象。明确冲突进候选。对“尚未定、拟讨论、待批复、仅提出问题”区分提及和已给出答案。保留“已明确不再排除”等已确定的否定结论及原有过期报价提示。加入正反例，防止误拦有效原文。

## 2. 接入界面前的行为约定

`due_at`、`completion.once` 当前主要被保存和返回。将“找到材料”“用户已解决”“关闭整项跟进”分别写明，在界面提供期限或一次性选项之前落实其停止条件。测试删除对话预览、已处理后迟到的响应、错误关联反馈后的重复版本。保留原检索、智能检索及 MCP 读取 PA 表为零的隔离断言。

## 3. 独立复跑

[下载补测文件](fixtures/test_personal_agent_beta54a_review.py.txt)。从仓库根目录运行。先准备专用临时 PostgreSQL 和独立应用目录。原有测试 fixture 使用独立 schema。以下两次 pytest 分开启动，以便各自使用对应目录的 fixture。

```powershell
$ErrorActionPreference = 'Stop'
if (-not $env:SHIYUAN_DATABASE_URL -or -not $env:SHIYUAN_HOME) {
    throw '请先配置隔离测试数据库和独立的应用目录'
}
$env:SHIYUAN_WATCH = '0'
Push-Location core
try {
    python -B -m pytest -q tests/test_personal_agent_beta54a_semantics.py tests/test_personal_agent_beta54a_followups.py --tb=short
    $baseExit = $LASTEXITCODE
    $review = Join-Path $env:TEMP ('pa54-review-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $review | Out-Null
    Copy-Item -LiteralPath tests/conftest.py -Destination $review
    Copy-Item -LiteralPath tests/test_personal_agent_beta54a_followups.py -Destination $review
    $probe = Join-Path $review 'test_personal_agent_beta54a_review.py'
    Copy-Item -LiteralPath ../docs/fixtures/test_personal_agent_beta54a_review.py.txt -Destination $probe
    python -B -m pytest -q -s $probe --tb=short
    $reviewExit = $LASTEXITCODE
} finally {
    Pop-Location
}
Write-Output "原专项退出码 $baseExit，独立补测退出码 $reviewExit"
if ($baseExit -ne 0 -or $reviewExit -ne 0) { throw '5.4A 仍有失败项，见上方断言' }
```

评审时原专项退出码为 0，独立补测退出码为 1。修复后两者均应为 0。最后复跑原验收报告中的 PA 与旧入口套件，记录触发次数、有效发现数、实际模型调用与账本条数。回退时注意 5.3 与 5.4A 有多处共享的未提交改动，先保存可恢复的工作区快照。
