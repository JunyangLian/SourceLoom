# 拾源 v0.11.1 收尾 · 回答是否解决了用户的问题

交给反重力执行。保留当前工作区、[前轮修复](benchmarks/personal_agent_v0111_review_fixes.md)和原始评测结果。本轮只处理回答相关性、比较完整性、评测有效性。沿用现有模型预算与隔离策略，不增加后台行为或自动开聊，不打包、不改版本、不发布。

## 1. 从现有结果复现

[产品路径结果](benchmarks/personal_agent_v0111_review_eval_product_path.json)使用离线替身。下表是对记录中 assistant_claims、gaps 和原始问题的人工检查。原文卡片作为查证入口单独计，不能替代回答。下列三条的 first_failure 均为 null。真实模型发生频率未知。

| 题号 | 现有表现 | 合格行为 |
|---|---|---|
| K-06 | 询问预算，输出作答不足 30 秒的排除规则，没有缺口 | 明确当前材料未提供第一轮预算，不引入样本阈值作为答案。可手动跟进 |
| R-04 | 限定乙库问第一轮规则，输出第二轮 45 秒和另一项组会待确认内容 | 说明乙库未查到第一轮排除标准。范围正确与问题得到回答分别评分 |
| C-02 | 原文区同时找到两轮，回答只复述第二轮 | 同时写清第一轮不足 30 秒、第二轮不足 45 秒及各自出处。缺一轮时明确标为部分回答 |

先跑三份附件。原 21 项独立通过。[新增 6 项](fixtures/test_personal_agent_v0111_relevance.py.txt)直接向回答生成函数提供三组好坏对照。当前合计 24 passed、3 failed。以下在独立 PowerShell 会话从仓库根目录运行，使用本地模型替身。数据库回归另开已配置隔离库的会话。

```powershell
$ErrorActionPreference='Stop'
$work=Join-Path ([System.IO.Path]::GetTempPath()) ('sl-v111-check-'+[guid]::NewGuid().ToString('N'))
New-Item -Path $work -ItemType Directory | Out-Null
$env:SHIYUAN_HOME=Join-Path $work 'home'
$env:SHIYUAN_WATCH='0'
$env:PYTHONUTF8='1'
$env:SHIYUAN_DATABASE_URL='postgresql://invalid@127.0.0.1:1/no_database'
Write-Output $work
$paths=foreach ($name in @('grounding','review','relevance')) {
    $file="test_personal_agent_v0111_$name.py"
    $dest=Join-Path $work $file
    Copy-Item -LiteralPath "docs/fixtures/$file.txt" -Destination $dest
    $dest
}
Push-Location core
try {
    python -B -m pytest -q -p no:cacheprovider --confcutdir=$work --tb=no @paths
} finally {
    Pop-Location
}
```

## 2. 产品修复

1. 在 [conversations.py](../core/shiyuan/personal_agent/conversations.py) 和 [grounding.py](../core/shiyuan/personal_agent/grounding.py) 追踪用户问句、可用证据、模型结论和最终交付。当前 verify_claims 接收 message 却未用于校验主问题。保留原文一致性检查，再判断结论是否覆盖明确对象、轮次、所问属性，比较题是否覆盖双方。同主题的其他事实不能冒充回答。
2. 对明确不匹配或缺一方的回答，在交付前移除无关建议，保留独立成立的相关事实，并给出用户能看懂的缺口。不得仅设置 insufficient_evidence 布尔值。复查本地回退、自动关联与后续上下文，确保不会重新拼入错轮次结论。简单定位维持短答，数字、有用的历史决定和正确比较均须保留。
3. 在真实 API + 隔离 PG 下走检索、替身、SSE、落库、重放和追问。每类增加一组非科研领域的对照，如采购金额与交付天数、不同批次保修期、方案甲乙成本。允许同义改写。不要按题号或样例字符串分支，不靠全拒答或只改替身通过。仅对可以可靠识别的问题做拦截，剩余模糊情形记录为需判断。

## 3. 修正评测口径

- [评测脚本](../core/benchmarks/personal_agent_v0111_eval.py)用全部 citations 的文件名算 expected_evidence_hit。保留为候选覆盖，单独统计回答块实际绑定的编号、可定位性和内容是否支持结论。保留块类型、文本与 citations 的映射，包括本地块。model_selected 只能辅助判断。
- 现有 19 题要求命中文档，全部命中。其余 5 题的预期文件列表为空，包含不同任务。按查证、拒答、偏好隔离、历史决定等分别给分母。missed_answer 目前只统计预期文件未命中，改名并另算未回答主问题、部分回答、错误拒答、正确报告缺口。不能用预期文件为空自动标记应拒答。无法自动评定的给出人工核对栏，不得默认通过。记录 K-06、R-04、C-02 修复前后逐句对照。
- 修订歧义用例。R-05 新会话的“这份材料”没有指明第一轮。给出选中文件或上轮上下文再要求纠错，另测无指代时澄清。M-05 要测无文档时的历史决定，需实际移除对应资料。对照组显式指定移除哪一份关联资料，保留其他干扰文档，避免用评分标签筛出唯一正确文件。
- CLI 的 --execute-product-path 目前只走替身，--execute-real-model 走独立直答。两开关同时传入不能静默走独立直答。至少明确报错并在帮助中说明，后续若支持真实产品路径，复用生产调用与授权检查。本轮仅离线验证，保留新题不用于调参。

## 4. 停止条件

原 21 项与新 6 项通过，新增原问题及跨领域对照纳入正式回归。复跑 24 题和对照，在独立文件保留结果。按[上轮交接第 5 节](PERSONAL_AGENT_V0111_REVIEW_20261218.md)复跑 PA 与旧入口、前端测试及构建，浏览器核对至少一条明确缺口和一条完整比较。输出 docs/benchmarks/personal_agent_v0111_relevance.md，分开写规则、替身和未验证的真实模型表现。清理本轮临时环境后停止。满足这些条件后，建议转入真实试用，根据真实失败排序，避免继续无限扩充合成规则。
