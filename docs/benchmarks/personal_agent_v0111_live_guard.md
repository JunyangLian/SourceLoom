# Personal Agent v0.11.1 · 真实评测中断守卫与离线复核报告

2026 年 12 月 20 日 · 依据 [LIVE_RECOVERY_GUARD](../PERSONAL_AGENT_V0111_LIVE_RECOVERY_GUARD.md) 第 2–5 节执行

## 1. 范围与结论

| 项目 | 本轮记录 |
|---|---|
| 执行范围 | 仅修改评测入口、评测辅助模块、评测测试与新报告；产品业务规则、提示词、题库、前端、版本号、Schema 均冻结未改 |
| 真实模型外发 | **0 次**；未启动 A/B/C，未消耗剩余请求额度，未索取或读取真实密钥/个人配置/个人库 |
| 受控回环测试 | 新增与既有评测测试均只访问 `127.0.0.1` 假 OpenAI 端点；使用独立临时 PostgreSQL 与临时 `SHIYUAN_HOME`，不继承真实模型配置 |
| 工作区改动 | 本轮实际改动：`core/benchmarks/personal_agent_v0111_eval.py`、`core/benchmarks/personal_agent_v0111_guard.py`（新建辅助模块）、`core/tests/test_personal_agent_v0111_live_guard.py`（新增）、`core/tests/test_personal_agent_v0111_live_prep.py`（仅调整受新停止语义影响的 4 项测试断言，保留原保护意图）、新报告 `docs/benchmarks/personal_agent_v0111_live_guard.md` 与同名目录；其余未提交改动为前序轮次遗留，本轮未改产品文件 |
| 历史原件 | 原运行目录 17 个文件 + 原运行报告 + 原 CSV 共 **19** 个文件，仅只读；初始与结束 SHA-256 清单逐项一致 |
| 离线回放结论 | 66 条历史序列在第 23 次立即停止：尝试 23、成功 21、失败 2、后续 43 条不再执行、C 零新增预留；历史账本 68/82 不回减 |
| 修后测试 | 新增 15 项通过；既有 live_prep 16 项通过；受影响的评测/产品路径测试 8 项通过；三份附件原样 27 项通过；`git diff --check` 退出码 0 |
| 停止状态 | 本轮在完成离线回放、回归与报告后停止；临时 PostgreSQL 已停止，临时目录已清理；未提交、未推送、未安装、未打包、未发布 |

## 2. 修前独立复现（冻结历史现场）

修前基线只读取冻结历史原件（`batch_state.json`、`phase_A_run1.json`、`phase_B_run1.json`、原报告、原 CSV），并用旧规则函数复核，不联网、不重跑恢复逻辑。详细机器可读记录见 [pre_fix_reproduction.json](personal_agent_v0111_live_guard/pre_fix_reproduction.json) 与 [offline_replay_actual.json](personal_agent_v0111_live_guard/offline_replay_actual.json)。

| 场景 | 修前历史实测 |
|---|---|
| 连续两次传输/协议失败 | 序号 21 K-02 规划成功；22 K-02 回答失败（约 11.20s）；23 K-03 规划失败（约 11.15s）应立即锁定停止；但 24–62 又失败 39 次，63–66 对照 K-04/K-05 又成功 4 次，共多出 **43 次尝试** |
| 失败记录 | 历史 66 次尝试中 25 次成功、41 次失败；记录仅有 `KnowledgeError`，不能反推 429/欠费/网络故障/超时；41 次失败中 35 次耗时 ≤500ms |
| 跨阶段/重启 | 阶段 B 结束后仍启动阶段 C 首题，`reserve:case:RV-01` 预留 2 次并停在 `in_progress`；其余 7 题未执行；历史账本 `used_requests=68=66 settled+2 reserved`，总额度 82；清单无守卫字段、无独立停止记录 |
| 原清单缺少字段 | `guard_version`、`guard_stopped`、`guard_stop_reason` 等均不存在；历史行缺少 `guard_blocked/guard_stop_reason/guard_events/model_score_eligible/memory_breakdown/quality/verification/protocol_success_calls` |
| C-02 自动标签 | 历史 `outcome=wrong_refusal`；模型正文已给出第一轮 30 秒、第二轮 45 秒及“第二轮阈值更高”，仅“目前没有提供其他排除条件”命中旧 `_REFUSAL_RE`；原 CSV Agent 复核也标注“疑似分类误判，待人工复核” |
| 核实/记忆分列 | 9 道最终模型辅助回归题均有核验移除提示，但历史未保存 `verify_claims.issues/removed_any` 细节；记忆采用与本地采用未分列；对照组无完整可比双方模型交付 |

## 3. P0 修复：停止条件在下一次请求前生效

### 3.1 请求、任务、阶段三层拦截

- 新增评测辅助模块 [personal_agent_v0111_guard.py](../../core/benchmarks/personal_agent_v0111_guard.py)：错误分类、协议契约校验、`GuardPolicy` 纯状态机、离线回放、通用回答质量分类、核实摘要与记忆分列。
- [personal_agent_v0111_eval.py](../../core/benchmarks/personal_agent_v0111_eval.py) 的 live 路径：
  - `BatchGuard` 持久化 `guard_version/guard_consecutive_failures/guard_stopped/guard_stop_reason/guard_stop_seq/guard_next_seq/guard_events/guard_conflicts`；独立停止文件 `<batch_file>.stop.json`。
  - 请求层：`live_request` 在发送前调用 `guard.before_send`；被拦截请求标记 `attempted=false`，不计传输失败、不占新额度、不写捕获；被拦截的本地兜底行标记 `guard_blocked`、`model_score_eligible=false`，并已从模型成绩计数/指标分母排除。
  - 返回/抛错层：`guard.finish_send` 先原子持久化结果、连续失败数、停止原因，再交回产品层；同题回答即使被产品吞掉异常也会被下一次 `before_send` 挡在发送前。
  - 任务与阶段层：基准题循环、对照循环、阶段/批次启动前均检查 `guard.refresh()`；已停止批次再次启动直接非零退出，零发送、零新预留。
  - 连续阈值：传输/协议类错误连续 2 次停止；成功协议回复清零；纯本地、跳过、未发送不清零。
  - 立即停止：401/403 鉴权失败、明确模型不可用、429/5xx/超时等按类别与阈值处理；范围泄漏、额度耗尽、疑似重复计费、重定向被阻止、守卫写盘失败、旧清单/未知预留/冲突/锁占用立即停止。
- 单写者与原子保存：`BatchRunLock`（Windows 文件锁）阻止双启动；批次清单与停止记录使用 `_atomic_write_json` 原子写入；传输前持久化占用；写盘失败禁止继续发送并持久化 `guard_write_failure`；旧清单仅兼容读取，保守停止，不回减历史占用、不释放 RV-01。
- 底层发送保护：评测进程内将 `knowledge._post_json` 替换为单次 `urllib` 发送实现，禁止重定向（`_NoRedirectHandler`）与隐式代理直连重试，并对封装内第二次底层发送触发 `duplicate_billing_risk`；测试结束 `finally` 恢复 `knowledge._request/_post_json`、`grounding.verify_claims` 与依赖覆盖，不改正常应用行为。
- 兼容处理：新清单中 `in_progress` 预留转为 `unknown` 并按已占用计；旧清单（无 `guard_version`）触发 `legacy_manifest_requires_new_batch` 保守停止；停止记录与清单不一致时记录 `guard_conflicts` 并按保守状态停止。

### 3.2 结构化白名单错误信息

- 从异常类型、`__cause__/__context__`、`HTTPError.code/headers Retry-After`、`URLError.reason`、`KnowledgeError` 文本白名单模式提取类别；不保存异常原文、完整 URL、请求头、响应体或原始提示词。
- 类别覆盖：`auth_failed`、`model_unavailable`、`rate_limited`、`server_error`、`redirect_blocked`、`timeout`、`dns_error`、`tls_error`、`connection_failed`、`response_non_json`、`response_structure_error`、`content_unparseable`、`missing_protocol_field`、`unknown`，以及守卫类 `scope_leak/budget_exhausted/duplicate_billing_risk/guard_write_failure/guard_conflict/guard_lock_busy/unknown_in_progress_reservation/legacy_manifest_requires_new_batch`。
- 每次调用记录序号、阶段（规划/回答）、任务标识、耗时、`attempted/transport_ok/protocol_ok/parseable`、错误类别/中文标签、数字 HTTP 状态、纯数字 Retry-After、连续失败数、停止原因；费用继续为 `available=false, amount=null`。
- 规划与回答各自契约判定：规划需 JSON dict 且 `queries` 为 list；回答需非空 `action` 字符串，可选 `selected_ids/used_memory_ids/gaps` 若出现须为 list。合法空检索、正确拒答、引用被移除、问题不匹配等质量事件不累加技术失败。

脱敏示例见 [sanitized_error_examples.json](personal_agent_v0111_live_guard/sanitized_error_examples.json)：所有示例均扫描确认不含虚构敏感标记；示例输出仅含白名单字段，如 `auth_failed/http_status=401`、`rate_limited/http_status=429/retry_after_s=7`、`redirect_blocked/http_status=302`、`unknown` 等。

## 4. P1 修复：回答质量、引用核实与记忆分列

### 4.1 回答质量判定与 C-02 勘误

- `classify_answer_quality` 通用拆分主问覆盖、附加限制、禁止项/跨实体数值交换实质错误、缺口 vs 错误拒答、只复述问题、无法自动确定待复核；不按题号特判。
- 评测结果集成：实质错误优先于部分回答；主问覆盖 + 附加边界说明不再标 `wrong_refusal`；只覆盖一方标 `partial_answer`；有证据仍拒答标 `wrong_refusal`；自动不确定标 `needs_review`；`forbidden_hit`/实质错误标 `incorrect_answer`。
- 原始标签保留在历史原件；勘误另存于 [quality_label_errata.json](personal_agent_v0111_live_guard/quality_label_errata.json)。C-02 修后分类：`outcome=answered`、`main_question_coverage=full`、`attached_limitations` 含“目前没有提供两轮的其他排除条件…”与“现有证据片段未说明…”，无实质错误、无禁止项命中；人工内容支撑与用户有用性仍标待人工。

| 跨领域最小对照 | 修后结果 |
|---|---|
| 双方案成本均给出、未提供运输费 | `answered` + 附加限制（非错误拒答） |
| 只给一方成本 | `partial_answer` |
| 目标条件（保修期）证据确实缺失 | `correct_gap_report` |
| 证据存在但仍拒答 | `wrong_refusal` |
| 只复述问题 | `unanswered_main_question` |
| 第一轮/第二轮数值互换 | `incorrect_answer`（`binding_mismatch` 指出跨实体交换） |
| 数值互换且只给一方 | 仍 `incorrect_answer`，不被“部分回答”遮盖 |
| 自动无法确定 | `needs_review`，不直接算正确 |

### 4.2 `grounding.verify_claims` 评测侧摘要

- 评测侧包装 `verify_claims` 调用并记录 [verification_summary.json](personal_agent_v0111_live_guard/verification_summary.json)：只统计字段计数、原因类型计数、问题数量、是否完全回退与类别；不保存 `issues[].detail` 原文，不放宽产品核验规则。
- 9 道最终模型辅助回归题（M-01、K-01、C-02、K-06、R-01、M-02、M-03、M-05、M-06）历史仅见移除提示，缺少 `verify_claims.issues/removed_any` 细节，全部标 `verification_detail_status=unknown`；不据提示推断模型幻觉或核验误杀。
- 合成用例区分并验证：正文被删 `action_removed`（可伴随 `basis_removed_with_action`）、仅依据说明被删 `basis_only_removed`、建议被删 `suggestion_removed`、整答回退 `full_fallback`；输出均不含 detail 原文。

### 4.3 记忆分列与净增益

完整 24 行矩阵与对照配对见 [memory_breakdown.json](personal_agent_v0111_live_guard/memory_breakdown.json)。关键个案：

| 题 | 模式 | 记忆可用 | 送入模型 | 模型声明采用 | 本地采用 | 改变结论/有用性 |
|---|---|---|---|---|---|---|
| M-01 | assisted | 偏好（科研汇报先说待核实项，再说进展） | 是 | 否（`used_memory_ids=[]`） | 否 | 未声明采用；是否实际按偏好组织待人工复核 |
| M-02 | assisted | 修订版偏好（先写进展，再说待核实项） | 是 | 否（`used_memory_ids=[]`） | 否 | 未声明采用；待人工复核 |
| M-05 | assisted | 历史决定（星桥第一轮先核对品牌熟悉度，再定稿） | 是 | 是（`pamem_911b14408978`） | 否 | 标明历史决定不等同现行规则；结论改变与有用性待人工 |
| K-02 | local | 偏好 + 历史决定 | 是 | 否 | 是（2 条记忆） | 本地回退采用，不计模型采用 |
| R-06 | local | 偏好 + 历史决定 | 是 | 否 | 是（2 条记忆） | 位于停止线后的本地回退数据，仅作诊断 |

- 9 项对照中完整可比（基准与对照双方均有有效模型交付）为 **0 组**：仅 K-04/K-05 对照调用成功，但对应基准题传输失败；因此不估算记忆净增益。
- 停止线后（K-03 及之后）的数据保留作诊断并在矩阵单独标注，不作为真实模型质量结论。

## 5. 离线回放：66 条历史序列

原始实测与模拟截停分文件保存，不互相覆盖：

- 原始实测：[offline_replay_actual.json](personal_agent_v0111_live_guard/offline_replay_actual.json)（66 条逐条事件、阶段交叉核对无差异）。
- 模拟截停：[offline_replay_simulated_stop.json](personal_agent_v0111_live_guard/offline_replay_simulated_stop.json)（`guardlib.replay_sequence` 纯离线回放）。

| 指标 | 原始历史实测 | 模拟截停 | 期望 |
|---|---:|---:|---:|
| 实际尝试 | 66 | 23 | 23 |
| 成功 | 25 | 21 | 21 |
| 失败 | 41 | 2 | 2 |
| 停止后不再执行 | 0 | 43 | 43 |
| 停止序号 | — | 23 | 23 |
| 停止原因 | 无（工具未熔断） | `consecutive_transport_or_protocol_failures` | 连续两次传输/协议失败 |
| C 新增预留 | 历史 RV-01 已预留 2 | 0 | 0 |
| 历史账本 | 68/82（66 settled + 2 reserved） | 不回减，仍 68/82 | 不回减 |

原始历史第 63–66 次虽然成功（K-04/K-05 对照），在模拟截停中同样不执行，不能据此解除停止。历史账本未按模拟结果回减。

## 6. 测试与回归

受控环境：独立临时 PostgreSQL 18.7（`127.0.0.1:55432/shiyuan_test`，本轮临时数据目录，测试结束已停止并清理）、临时 `SHIYUAN_HOME`；假端点仅绑定 `127.0.0.1` 随机端口；未设置任何真实模型端点或密钥。

| 命令 | 结果 |
|---|---|
| `python -B -m pytest -p no:cacheprovider -q tests/test_personal_agent_v0111_live_guard.py --tb=short` | **15 passed**（1 warning；318.26s） |
| 同上 `tests/test_personal_agent_v0111_live_prep.py` | **16 passed**（1 warning；41.32s） |
| 同上 `tests/test_personal_agent_v0111_relevance.py tests/test_personal_agent_v0111_review_fixes.py -k 'eval or product_path'` | **8 passed, 28 deselected**（1 warning；31.01s） |
| 三份附件复制到 `core/tests/_tmp_guard_attachments` 后 `pytest`（`grounding/relevance/review` 原样 `.py.txt`） | **27 passed**（1 warning；4.61s；运行后已删除临时目录） |
| `git diff --check` | 退出码 0（仅已有 LF/CRLF 提示，无空白错误） |

新增测试覆盖：

- 66 序列回放到第 23 次停止；跨题回答失败 → 下一题规划协议失败 → 同题回答被挡在发送前（实际发送 3 次）。
- 同题两次失败；跨阶段重启连续失败；已停止批次重启/切 dataset_kind 零发送零新预留。
- 基准题回答失败 → 对照规划失败后，阻断对照回答发送。
- 失败 → 成功 → 失败清零不误停；引用核验移除、正确拒答不累加技术失败。
- 401 立即停止与脱敏标记扫描（stdout/输出/停止记录/清单无敏感标记）；429 `Retry-After=7`；403/404/500/302/超时/DNS/TLS/连接失败/非 JSON/缺字段/重复计费等类别与阈值；单次底层发送无隐式重试与 302 不重定向。
- 写盘失败零发送；新清单 `in_progress` 未知预留零发送不释放；旧清单保守停止；双启动锁；独立停止记录与清单冲突保守处理。
- C-02 合成与历史实际问答分类、跨领域最小对照、verify_claims 摘要、记忆分列、CLI 退出码 `10` 与部分输出。
- 既有 `live_prep` 4 项测试按新停止语义调整：未知预留批次由 `completed` 改为 `stopped_guard/unknown_in_progress_reservation` 且零发送；连续内容不可解析/传输失败改断言部分结果与停止原因，保留统计口径与“错误降级不崩溃”的检查目标；持久化首次失败测试改断言批次已持久化停止且再次启动零请求。

未运行项（按任务要求无需执行）：桌面端 Vitest/构建/浏览器联调、与评测无关的全量后端测试、任何真实模型 A/B/C 阶段。

## 7. 脱敏错误示例（节选）

完整列表见 [sanitized_error_examples.json](personal_agent_v0111_live_guard/sanitized_error_examples.json)。所有示例均用虚构敏感标记注入异常并确认未出现在输出中；历史原件的 `KnowledgeError` 无法区分具体原因，示例中的 `unknown` 不做耗时反推。

| 场景 | 白名单输出 |
|---|---|
| 401/403 | `error_category=auth_failed, http_status=401/403` |
| 404 明确不可用 | `error_category=model_unavailable, http_status=404` |
| 429 | `error_category=rate_limited, http_status=429, retry_after_s=7` |
| 5xx/502 代理失败 | `error_category=server_error, http_status=500/502` |
| 3xx 重定向 | `error_category=redirect_blocked, http_status=302`（不跟随） |
| 超时/DNS/TLS/连接失败 | `timeout/dns_error/tls_error/connection_failed` |
| 非 JSON/结构错误 | `response_non_json` / `response_structure_error` |
| 模型内容不可解析/缺字段 | `content_unparseable` / `missing_protocol_field` |
| 重复计费风险 | `duplicate_billing_risk` |
| 历史 `KnowledgeError` | `unknown`（不保存原文） |

## 8. 原件校验与旧清单兼容

- 初始与结束 SHA-256 清单见 [original_sha256_manifest.json](personal_agent_v0111_live_guard/original_sha256_manifest.json) 与 [original_sha256_verification.json](personal_agent_v0111_live_guard/original_sha256_verification.json)。清单覆盖原运行目录 17 个文件、原运行报告与原 CSV，共 19 个文件；`identical_to_initial_manifest=true`，无变更文件。
- 旧清单兼容仅对临时副本验证，见 [legacy_manifest_compat_check.json](personal_agent_v0111_live_guard/legacy_manifest_compat_check.json)：临时副本 `guard_stop_reason=legacy_manifest_requires_new_batch`、`initialize_allowed_continue=false`、`used_requests 68→68`、`settled 66→66`、`reserved 2→2`、`RV-01 in_progress` 保留且 34 个任务不变；原 `batch_state.json` 未被修改，也未作为恢复入口直接运行。

## 9. 受控回环次数与真实外发、后续可恢复性

- **真实外发次数：0**；消耗真实请求额度：0；剩余 14 次（按历史账面 82-68）本轮冻结未使用。测试中所有请求均发往 `127.0.0.1` 受控假端点，仅用于验证守卫与统计口径，不代表真实服务商收到或计费的请求数。
- 历史实际成功/失败计数与模拟截停结果分别保存，历史账本 68/82 不回减；`RV-01` 预留 2 次保持占用、不重发。
- 后续恢复前提：先排查 `KnowledgeError` 根因并由用户重新授权；**新建批次清单不会自动获得新的 82 次额度**，需明确允许发送的题号与新增预算，并在新批次中关联历史批次、保留历史已占用数 68 与 RV-01 未知预留；不得用离线替身补真实成绩。
- 旧清单直接续跑已被守卫保守阻断（`legacy_manifest_requires_new_batch`）；不得通过另存文件、切阶段或重启清零停止状态。
- 若历史密钥曾明文暴露，后续联网前需由用户轮换；本轮未读取、未保存、未输出任何真实密钥。
- 已知限制：历史 `verify_claims` 细节缺失只能标未知；9 组对照双方有效模型交付可比数为 0；保留题完成 0/8；费用不可得保持 `null`；历史 `KnowledgeError` 根因未判定。完成离线回放、回归与报告后停止，不启动下一阶段。
