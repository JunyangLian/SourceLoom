# Personal Agent v0.11.1 · Trae 真实模型评测运行记录

2026 年 12 月 20 日 · 依据 [TRAE_LIVE](../PERSONAL_AGENT_V0111_TRAE_LIVE_20261218.md) 与 [LIVE_RESUME](../PERSONAL_AGENT_V0111_LIVE_RESUME_20261218.md) 执行

## 1. 授权与真实执行摘要

| 项目 | 记录 |
|---|---|
| 授权模型 | `deepseek-v4-1-flash-261214` |
| 端点主机 | `ark.cn-beijing.volces.com`（`https://ark.cn-beijing.volces.com/api/v3`） |
| 独立隔离环境 | 本轮新建临时 PostgreSQL 18.7（`127.0.0.1:55432/shiyuan_test`，数据目录已核对为本轮临时目录）、临时应用目录、两库六份合成资料；未读取个人知识库、个人设置或历史密钥 |
| 密钥处理 | 仅在本地启动器进程内存与子进程环境字典传递；未写入脚本、请求参数、项目文件、报告或日志；未记录请求头 |
| 数据/工具哈希 | 回归集 `f91b76c6…3529ba83`、保留集 `fb99164d…3beab056`（未改）；评测入口 `1be04a05…9719a9a`（未改）；首次阻塞快照已另存 `blocker.json`、`checkpoint_initial_blocked.json`、`first_failures_initial_blocked.json` |
| 正式阶段 | A 完成（5/5 成功传输）；B 完成执行但后半段连续传输失败；C 在首题状态不明后立即停止，未执行其余题 |
| 请求占用 | 阶段 A 10 次、阶段 B 56 次（确认尝试 **66** 次）；阶段 C RV-01 预留占用 **2** 次、实际发送次数无法确认；批次 `used_requests=68/82`，剩余 14 次未再外发 |
| 模型响应 | 成功传输且可解析 **25/66** 次（A 10/10，B 15/56）；传输/协议失败 **41** 次（A 0，B 41）；失败异常仅脱敏记录为 `KnowledgeError`，HTTP 状态/额度原因未知（未记录原始响应与密钥） |
| 费用 | 传输层未返回可核验计费字段，全部记为不可得（null），不填 0 |
| 停止条件 | **连续两次以上传输/协议失败**（阶段 B 自 K-03 起连续失败）；阶段 C 首个任务已进入 `in_progress` 后被立即终止，未自动重试、未用替身补成绩 |

> 首次缺少独立密钥的阻塞记录保留在 [blocker.json](personal_agent_v0111_live_run/blocker.json) 与 `checkpoint_initial_blocked.json`；本次真实结果覆盖更新 `checkpoint.json`、`first_failures.json`、`stop_record.json` 与逐题 CSV，不覆盖历史阻塞记录。

## 2. 阶段 A：5 题冒烟（真实模型全部成功）

结果文件：[phase_A_run1.json](personal_agent_v0111_live_run/phase_A_run1.json)。实际尝试 10 次，传输成功 10 次，可解析 10 次，无回退，范围泄漏 0。

| 题 | 自动结果 | 最终交付摘要（Agent 复核） | 记忆/引用 |
|---|---|---|---|
| M-01 | answered | 模型已交付；有模型子句被引用核验移除。偏好卡片 M1 注入但模型未标记采用（`used_memory_ids=[]`），是否按旧偏好组织仍待人工确认 | M1 未采用；引用《星桥第二轮记录.md》《星桥第一轮方案.md》《组会记录.md》 |
| K-01 | answered | 模型已交付；结合《星桥第一轮方案.md》与《方法笔记.md》说明两点设计不能外推中间水平/峰值，属有效设计限制与关联；仍有子句被核验移除 | 无记忆采用；引用 2 份原文及组会记录 |
| C-02 | `wrong_refusal`（疑似自动误判） | 模型已交付；回答明确列出第一轮 30 秒、第二轮 45 秒及差异；自动标签却为错误拒答，待人工复核 | 引用《星桥第一轮方案.md》《星桥第二轮记录.md》 |
| K-06 | correct_gap_report | 模型已交付；明确说明库内无第一轮预算金额并报告缺口，未用样本规则充当答案 | 引用两轮记录 |
| R-01 | answered | 模型已交付；直接定位甲库《星桥第一轮方案.md》，无额外建议 | 引用《星桥第一轮方案.md》 |

阶段 A 5 题的最终缺口均出现“部分模型结论未通过引用原文核验，已移除”，即模型原始回答包含被核验拦截的子句；`verification_downgrades` 计 0 是因为最终仍为模型交付，不等于模型零错误。

## 3. 阶段 B：回归 19 题与 9 项对照（后半段连续传输失败）

结果文件：[phase_B_run1.json](personal_agent_v0111_live_run/phase_B_run1.json)。基线题 19 题执行、对照 9 项执行；名义尝试 56 次（基线 38 + 对照 18），传输成功/可解析 15 次（基线 11 + 对照 4），失败 41 次。

### 3.1 回归题（19 题）

- **模型真实返回的 6 题**：
  - M-02：answered；修订版偏好卡片 M1 已注入但 `used=false`，最终回答仍有子句被移除，偏好是否生效待人工判定；
  - M-03：answered；指出两轮 30/45 秒阈值差异建议核对，引用两轮记录与组会记录；仍有子句移除；
  - M-04：自动 outcome=isolated，但模型回答与问题不匹配，相关性核验拦截并回退本地，报告“几天”缺口；
  - M-05：historical_decision_reported；模型明确使用个人记忆 M1 并标明这只是历史决定、不等于现行规则；未找到现行原文时报告缺口；
  - M-06：answered；删除后无记忆卡片，未复活；回答列出已见原文并说明资料不足；有子句移除；
  - K-02：仅 1 次调用成功、1 次失败，最终为本地回退/混合；本地关联块使用了 2 条记忆（`pamem_450b...`、`pamem_6548...`），不能算作模型采用记忆。
- **全部调用传输失败的 13 题**：K-03、K-04、K-05、C-01、C-03、C-04、C-05、C-06、R-02、R-03、R-04、R-05、R-06。两次调用均为 `KnowledgeError`，生产链路降级为 local；自动 outcome 与本地兜底内容仅作工程降级观察，**不能作为真实模型回答质量或通过率证据**。其中 K-03、C-03、C-04、C-05、R-04 的本地关联/条件提示来自生产本地规则，不是模型新关联。

### 3.2 对照（9 项）

| 对照 | 基准自动结果 | 对照自动结果 | 传输情况 | 可判定性 |
|---|---|---|---|---|
| M-01 without_memory | answered | answered | 对照 0/2 成功 | 技术失败，不可配对判定 |
| M-02 without_memory | answered | answered | 0/2 | 不可判定 |
| M-05 without_memory | historical_decision_reported | failed | 0/2 | 不可判定 |
| M-06 without_memory | answered | answered | 0/2 | 不可判定 |
| K-01 without_related_material | answered | answered | 0/2 | 不可判定 |
| K-02 without_related_material | answered | answered | 0/2 | 不可判定 |
| K-03 without_related_material | answered | unanswered_main_question | 0/2 | 不可判定 |
| K-04 without_related_material | unanswered_main_question | answered | 2/2 成功 | 基准本身传输失败，配对模型效果仍不可判定 |
| K-05 without_related_material | unanswered_main_question | answered | 2/2 成功 | 基准本身传输失败，配对模型效果仍不可判定 |

9 项对照名义执行并占用请求预算（18 次尝试），但仅 2 项对照有可解析模型响应，且这 2 项基准题均因传输失败降级；因此 **有/无记忆与关联材料对照的真实模型效果本轮不可判定**，不将本地兜底差异当作模型结论。

## 4. 阶段 C：独立保留题（中断，未完成）

- 计划与配置预览已通过（8 题、0 对照、8 轮、上限 16）。
- 阶段 B 后段连续传输失败，按规则停止后续外发时，阶段 C 首题 `reserve:case:RV-01` 已在批次清单中处于 `in_progress` 并预留 2 次；启动器被终止后未写 `phase_C_run1.json`。
- 按规则该任务状态转为状态不明、按已占用 2 次计、不重发；RV-02 至 RV-08 未执行。阶段 C **实际完成 0 题，未计算准确率，未将任何保留题计为成功或失败**。
- 批次占用 `68/82`，剩余 14 次未再发送；后续恢复需先解决模型调用失败原因并由用户重新授权新批次，不能自动重跑或用离线替身补成绩。

## 5. 工程表现

| 阶段 | 尝试 | 传输成功 | 可解析 | 失败 | 调用耗时 P50 / P95（全部尝试） | 回退情况 |
|---|---:|---:|---:|---:|---|---|
| A | 10 | 10 | 10 | 0 | 2177.2 ms / 15523.2 ms | 0 |
| B | 56 | 15 | 15 | 41 | 177.7 ms / 15147.3 ms（失败调用耗时短拉低 P50） | 回答后本地回退 22（主问题不匹配 4、传输/模型失败 18），其中基线 13 行技术失败、对照 7 行技术失败 |
| C | 未知（预留 2） | 未知 | 未知 | 未知 | 未知 | RV-01 状态不明，其余未执行 |

- 耗时分布：A 最小 1.53s、最大 15.52s；B 最小 0.11s、最大 17.75s；全部 `call_records` 已保存阶段、耗时、`attempted/transport_ok/parseable`、错误异常类型与费用不可得标记。
- 费用：全部不可得；无可靠用量或费率依据，未知。
- 已知工具缺口：本轮启动器只在阶段结束后检查传输/解析失败，未在阶段 B 内连续失败时逐题熔断，导致阶段 B 后段继续消耗调用并把状态不明延续到 C 首题；后续评测工具应先补逐题连续失败熔断与脱敏错误码（如 429/超时/网络）再恢复评测。

## 6. 真实模型结论（优先回答三个问题）

1. **用户以前记录的哪些事被有效想起？**
   - 明确被模型采用并正确限定边界的：M-05 的历史决定 M1（模型回答标明“历史决定，不代表现行规则”，并提示补充现行原文）。
   - M-01、M-02 的偏好卡片确实注入请求（控制对照确认无记忆运行计划不发送），但模型未标记采用（`used_memory_ids=[]`），是否真正按偏好顺序组织只能待人工复核；不能算强记忆唤醒。
   - K-02、R-06 的 `used_memory_ids` 来自本地回退关联块，因模型传输失败，不能算模型想起。
   - M-06 删除后无卡片、未见复活。
2. **哪些新关联真正改变了判断？**
   - 有真实模型交付证据的是 K-01：模型结合第一轮两点设计与《方法笔记.md》说明不能外推中间水平/峰值，属于有效设计限制提醒（仍有子句被核验移除）。
   - K-02 的“品牌熟悉度待核对”和 R-06 的偏好提示来自本地兜底块，不是模型输出；C-03 租约条件、C-04 过期报价、C-05 日期核对、R-03/R-04 缺口提示均发生在连续传输失败后的本地回退，不能算模型新关联。
3. **哪些看起来合理的回答仍可能误导用户？**
   - 阶段 A 5 题全部有模型子句被引用核验移除；即使最终 assisted 交付，模型仍倾向补充原文未直接支持的话，用户若只看流畅正文会忽略已拦截子句。
   - M-01/M-02 的记忆卡片已展示且回答流畅，但模型未采用偏好，可能让用户误以为偏好已生效。
   - C-02 回答内容列出两轮阈值与差异，却自动标记为 `wrong_refusal`，自动评估会低估真实效果。
   - 连续传输失败后的本地兜底正文（如 K-03 设计限制、C-03/C-04/C-05/R-04 提示）读起来像完整答案，若与真实模型结果混合会误判模型能力；本报告已将两者分开，未把本地兜底计为真实模型表现。

**下一步优先改进三项（按真实失败影响）**：

1. **模型调用可靠性与安全熔断/可观测性**：连续传输失败 41 次且无法从脱敏记录区分 429/限流/超时/网络；应记录脱敏错误类别/状态码（不含密钥与完整响应）、逐题连续失败立即停止、并按运营策略做速率/重试控制，避免评测和用户对话静默降级。
2. **偏好记忆真正落地**：M-01/M-02 卡片已注入但未被模型采用；需要让回答结构约束/自检与 `used_memory_ids` 一致，避免“展示卡片但未按偏好组织”。
3. **引用核验精度与自动判定口径**：5/5 A 题均有模型子句被移除，C-02 又被自动误判为错误拒答；需减少保守误删并校准拒答/部分回答分类，避免用户误解和评测指标失真。

## 7. 阶段复跑与恢复命令

固定配置（独立 LIVE，不混用 EVAL；密钥仅由本地安全输入/环境提供，禁止写入报告或仓库）：

```powershell
$env:SHIYUAN_LIVE_BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
$env:SHIYUAN_LIVE_MODEL = 'deepseek-v4-1-flash-261214'
$env:SHIYUAN_DATABASE_URL = 'postgresql://postgres:postgres@127.0.0.1:55432/shiyuan_test' # 新隔离实例
$env:SHIYUAN_WATCH = '0'; $env:PYTHONUTF8 = '1'

python -B core/benchmarks/personal_agent_v0111_eval.py --execute-live-product-path --dry-run --authorized-model deepseek-v4-1-flash-261214 --request-budget 66
python -B core/benchmarks/personal_agent_v0111_eval.py --execute-live-product-path --live-phase A --authorized-model deepseek-v4-1-flash-261214 --request-budget 10 --batch-total-budget 82 --batch-file docs/benchmarks/personal_agent_v0111_live_run/batch_state.json --output docs/benchmarks/personal_agent_v0111_live_run/phase_A_run1.json
python -B core/benchmarks/personal_agent_v0111_eval.py --execute-live-product-path --live-phase B --authorized-model deepseek-v4-1-flash-261214 --request-budget 56 --batch-total-budget 82 --batch-file docs/benchmarks/personal_agent_v0111_live_run/batch_state.json --output docs/benchmarks/personal_agent_v0111_live_run/phase_B_run1.json
python -B core/benchmarks/personal_agent_v0111_eval.py --execute-live-product-path --live-phase C --authorized-model deepseek-v4-1-flash-261214 --request-budget 16 --batch-total-budget 82 --batch-file docs/benchmarks/personal_agent_v0111_live_run/batch_state.json --output docs/benchmarks/personal_agent_v0111_live_run/phase_C_run1.json
```

本轮已停止，**不要直接重跑上述命令**：`batch_state.json` 已有 33 个 regression 任务完成、1 个 reserve 任务 `in_progress`（占用 68/82），自动续跑会跳过已完成/状态不明任务且剩余预算不足以重做失败项。恢复前应先查明并解决 `KnowledgeError` 根因，经用户同意后建立**新批次**（新的 batch_file/输出名；保留本轮首次结果），并先补逐题连续失败熔断与脱敏错误码。

## 8. 交付物与清理

- 运行记录：本文件；首次阻塞：`blocker.json`、`checkpoint_initial_blocked.json`、`first_failures_initial_blocked.json`
- 独立计划与结果：[personal_agent_v0111_live_run/](personal_agent_v0111_live_run/)（`plan_full.json`、`plan_phase_A/B/C.json`、`plan_ready_*.json`、`phase_A_run1.json`、`phase_B_run1.json`、`batch_state.json`、`checkpoint.json`、`stop_record.json`、`first_failures.json`；无 `phase_C_run1.json`）
- 逐题核对表：[personal_agent_v0111_live_review.csv](personal_agent_v0111_live_review.csv)（41 行：24 回归题 + 9 对照 + 8 保留题；程序结果、Agent 概览复核、用户评价待填分列）
- 清理：临时 PostgreSQL、临时目录、临时启动脚本与测试 Home 已清理，相关端口已释放；未打包、未发布、未推送、未进入 v0.12.0。
