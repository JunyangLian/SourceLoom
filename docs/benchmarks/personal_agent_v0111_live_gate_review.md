# Personal Agent v0.11.1 · 真实评测恢复前复审报告

2026 年 12 月 21 日 · 依据 [LIVE_GATE_REVIEW](../PERSONAL_AGENT_V0111_LIVE_GATE_REVIEW.md) 第 2–4 节执行

## 1. 范围与结论

| 项目 | 本轮记录 |
|---|---|
| 执行范围 | 仅修改评测入口、评测辅助模块、相关评测测试与本报告；产品代码、前端、版本号、Schema、提示词、题库均冻结未改；保留前序全部未提交改动与既有熔断机制 |
| 真实模型外发 | **0 次**；未运行旧恢复单、未输入或读取真实密钥、未访问个人库、未启动 A/B/C，未消耗剩余额度 |
| 受控环境 | 补测与回归只用合成数据、进程内替身、独立临时 PostgreSQL 与 `127.0.0.1` 回环假端点；测试结束已停止并清理临时环境 |
| 修前复现 | 原附件 7 项按原样运行全部断言失败（无环境错误），逐项见第 2 节 |
| 修后结果 | 原附件 7 项通过；新增正式回归 12 项通过；既有 live_guard 15 项、live_prep 16 项、受影响的评测/产品路径测试 8 项、三份既有附件 27 项全部通过 |
| 历史复核 | 19 个历史原件 SHA-256 全部一致；66 条历史序列再次回放第 23 次停止（成功 21、失败 2、后续跳过 43）；历史占用仍为 68/82（含 RV-01 预留 2 次），不回减 |
| 停止状态 | 完成后停止；未提交、未推送、未安装、未打包、未发布 |

## 2. 修前复现与修后对照

修前执行原附件（未复制、未修改）：

```powershell
python -B docs/fixtures/test_personal_agent_v0111_live_gate.py.txt -v
```

修前实测：`Ran 7 tests ... FAILED (failures=7)`。修后同一命令：`Ran 7 tests ... OK`。

| 用例 | 修前观察 | 修后行为 | 回归覆盖 |
|---|---|---|---|
| 01 正式端点无批次清单 | 执行层替身被调用 1 次 | 进入 `run_product_path` 前阻断，零调用；回环假端点仍可无清单测试 | 原附件 01、正式回归 01 |
| 02 重启未传总额度 | 既有 2 次上限被改写为 82 | 恢复时未传总额度沿用既有 2；显式冲突拒绝且不改写；新建正式批次无显式上限则拒绝且不写盘 | 原附件 02、正式回归 02 |
| 03–05 预留后清单消失/`[]`/`{}` | `before_network_send()` 仍返回 True | 三种均校验失败并阻断；损坏/缺失清单不被修成空白可运行状态；写独立停止记录并保留最后占用证据 | 原附件 03–05、正式回归 03–08 |
| 06 有卡片未发送 | `memory_injected=true` | `memory_injected=false`，卡片可见性单独保留；区分召回、写入待发、实际尝试发送、模型声明、产品最终采用 | 原附件 06、正式回归 11 |
| 07 本地回退计模型成绩 | 模型合格 0 题但查证已答 1/1 | `model_metrics` 有效样本 0，已答分子/分母均为 0；产品交付视角仍单独保留 | 原附件 07、正式回归 09–10 |

## 3. P0 修复：批次、预算、清单完整性与导出

### 3.1 正式端点强制批次清单与单写者

- [personal_agent_v0111_eval.py](../../core/benchmarks/personal_agent_v0111_eval.py) 的 `run_live_product_path`：
  - 对正式端点（非回环）无 `batch_file` 时，在进入 `run_product_path` 前返回 `blocked`；CLI 与直接函数调用均生效。`--dry-run` 与 `127.0.0.1` 回环假端点测试能力保留。
  - 批次路径继续使用 `BatchRunLock` 单写者互斥，冲突返回 `guard_lock_busy` 并零发送。
  - 区分首次创建与既有批次：新建正式批次必须显式指定 `batch_total_budget > 0`，不再默认补发 82 次；新建状态先校验再原子写盘。
  - 恢复既有批次时未传总额度沿用磁盘原值；显式传入不同总额度直接拒绝，不覆盖磁盘上限。
  - 批次身份（`batch_file`、授权模型、模型、端点主机）、核心字段、整数/非负、`used = settled + reserved`、`used <= total`、任务预留数与 `reserved_requests` 一致性均在加载时校验；不自动补齐损坏清单。
  - 清单缺失但独立停止记录仍存在时，拒绝重建空白清单并零发送。

### 3.2 发送前磁盘快照校验与损坏保守停止

- `BatchGuard` 增加初始身份快照与 `integrity_failed` 状态；`refresh` / `before_network_send` / `before_send` 每次读取磁盘并校验：
  - 文件消失、无法解析、非 JSON 对象、关键字段缺失、批次身份不一致、计数不自洽、当前任务预留丢失，均立即停止。
  - 只有磁盘快照校验通过后才替换内存状态；校验失败不覆盖损坏清单，不把 `[]`/`{}`/缺失文件修复成可运行状态。
  - 尽量写入独立停止记录 `<batch_file>.stop.json`，记录 `stop_reason=guard_conflict`、`integrity_conflict`、`active_task_key` 与 `last_known_occupancy`（最后已知总额度、已结算、已预留、已占用与任务数）；即使停止记录写入失败也保持停止。
  - `run_product_path` 在完整性失败或写盘失败后跳过 `_batch_finish` 回写，避免覆盖损坏证据。
  - 正式回归验证：检查失败后 CLI 非零退出、损坏清单保持原样、重启零重发、缺失清单且存在停止记录时零重发且不重建；既有正常清单测试仍完成规划与回答。

### 3.3 结果导出失败语义

- `run_live_product_path` 不再静默忽略结果文件写入失败：
  - 结果文件使用原子写；成功时 `export.ok=true`。
  - 写入失败时设置 `export.ok=false`、`export.error=result_export_failed`、`export_failed=true`，未停止的批次状态改为 `export_failed`（不再误报 `completed`），CLI 非零退出。
  - 区分批次已记账与导出失败：记录 `batch_booked`、`offline_recoverable` 与 `recovery_hint`（仅从持久化清单离线导出，不重发请求）；导出失败时不把不存在的输出文件追加到 `run_files`。

## 4. P1 修复：模型成绩与产品交付分开、记忆使用证据

### 4.1 `model_metrics` 与 `product_metrics` / `metrics`

- 保留既有产品交付视角：`metrics`（同时提供 `product_metrics` 别名）继续统计产品最终交付结果，技术失败、回退与守卫拦截在全量统计与 `fallback_breakdown` 中披露。
- 新增独立 `model_metrics`：模型有效样本须同时满足 **回答阶段协议成功、最终模型交付、未被守卫阻断**；只成功规划、回答回退、被拦截、未知或未执行均不贡献模型成功数。同一口径覆盖总计、开发/留出分组与对照。
- 无有效样本时明确展示 `status=不可判定（无有效模型样本）`，子组分母为 0 时标 `不可判定（分母为 0）`；`excluded_reasons` 列出排除原因计数（如 `guard_blocked`、`planning_only_or_no_answer_attempt`、`local_or_fallback_delivery`、`answer_fallback`、`answer_protocol_not_success`）。
- 对照比较要求基准与对照双方均为有效模型交付：对照项记录 `baseline_model_valid`、`control_model_valid`、`model_comparable`、`model_comparison_exclusion_reasons`；`control_summary` 记录 `model_metrics`、`model_score_eligible_rounds`、`model_comparable_pairs` 与不可判定状态。

模型/产品分母示例（正式回归 `test_model_metrics_and_product_metrics_have_separate_denominators`，4 行合成样本）：

| 样本 | 交付形态 | 产品 `metrics` | `model_metrics` |
|---|---|---|---|
| S-01 | assisted，回答协议成功、最终交付 | 计入 `evidence_lookup` | 计入有效样本 |
| S-02 | 回答回退本地（question_mismatch） | 计入 `evidence_lookup` | 排除（local_or_fallback_delivery） |
| S-03 | 仅规划成功后本地 | 计入 `gap_or_refusal` | 排除（planning_only_or_no_answer_attempt） |
| S-04 | 守卫拦截的本地答案 | 从产品评分分母排除（保留披露） | 排除（guard_blocked） |
| 结果 | `evidence_lookup` 产品已答 2/2；模型已答 1/1 | `valid_model_samples=1`、`excluded_model_samples=3` | 可评估 |

对照可比示例（正式回归 `test_control_model_comparability_requires_both_valid_model_deliveries`）：基准有效、对照本地回退时 `model_comparable=false`、`model_comparable_pairs=0`、`model_comparison_status=不可判定（无可比对照）`、排除原因含 `control_not_valid_model_delivery`。历史 9 组对照仍为 **0 组可比**，不虚构记忆或关联净增益。

### 4.2 记忆使用分列与模型显式声明证据

- [personal_agent_v0111_guard.py](../../core/benchmarks/personal_agent_v0111_guard.py) 的 `summarize_memory_usage` 不再由卡片存在推断已发送：
  - 分列 `memory_recalled` / `memory_cards_present`、`memory_written_to_pending`、`memory_send_attempted`、`memory_injected` / `memory_delivered_to_model`、`model_declared_used`、`product_final_adopted`、`local_adopted`、`conclusion_change`、`usefulness`。
  - 卡片存在但 `memory_sent_to_model=false` 时 `memory_injected=false`，卡片可见性单独保留；被拦截请求与空正文匹配不能证明送达；无来源证据的旧数据标 `memory_source_status=unknown`。
  - 新增 `extract_legal_memory_codes`：只从模型回复 JSON 的 `used_memory_ids` 字段提取合法 `M\d{1,3}` 编号，不扫描正文提及、不保存原始请求或模型回复。
- 评测侧在 live 请求与离线替身中只保留合法编号及阶段标记：`model_declared_memory_codes`、`model_declared_memory_ids`、`model_declared_memory_stage="answer"`、`model_declared_memory_source="model_reply_used_memory_ids"`；同时记录 `memory_send_attempted`、`memory_written_to_pending` 与产品最终 `product_adopted_memory_ids`。
- 覆盖路径：
  - 模型显式声明为空但产品本地补入关联：模型声明计 `[]`，产品最终采用计入 `product_final_adopted` 与 `local_adopted`，不计模型声明采用。
  - 模型明确声明且被核验保留：`model_declared_used` 保留该编号，`local_adopted=[]`。
  - 既有 M-05 用例的离线替身输入已显式声明 `used_memory_ids=["M1"]`；本次在其回归中断言 `model_declared_memory_codes == ["M1"]`、`model_declared_used` 非空且 `local_adopted == []`，保留历史决定与现行规则区分的原保护意图。

## 5. 实跑命令与结果

所有测试仅用合成数据/回环环境；临时 PostgreSQL 数据目录为本轮新建，结束后已停止并删除。

| 命令 | 结果 |
|---|---|
| `python -B docs/fixtures/test_personal_agent_v0111_live_gate.py.txt -v` | **7 passed**（0.208s；原附件原样） |
| `python -B -m pytest -p no:cacheprovider -q tests/test_personal_agent_v0111_live_gate.py --tb=short` | **12 passed**（1.96s；新增正式回归） |
| `python -B -m pytest -p no:cacheprovider -q tests/test_personal_agent_v0111_live_guard.py --tb=short` | **15 passed**（1 warning；91.17s） |
| `python -B -m pytest -p no:cacheprovider -q tests/test_personal_agent_v0111_live_prep.py --tb=short` | **16 passed**（1 warning；58.60s） |
| `python -B -m pytest -p no:cacheprovider -q tests/test_personal_agent_v0111_relevance.py tests/test_personal_agent_v0111_review_fixes.py -k 'eval or product_path' --tb=short` | **8 passed, 28 deselected**（1 warning；46.75s） |
| 三份既有附件原样复制到临时目录后 `pytest`（grounding/relevance/review） | **27 passed**（1 warning；6.62s；临时目录已删除） |
| `git diff --check` | 退出码 0（仅既有 LF/CRLF 提示，无空白错误） |

未运行项及原因：未重跑桌面端 Vitest/构建/浏览器联调（任务说明无需桌面构建）；未运行与评测无关的全量后端测试；未执行任何真实模型 A/B/C 或外部端点请求。

## 6. 历史回放、原件校验与清理

- 只读历史记录再次抽取 66 条成功/失败序列并调用 `guard.replay_sequence`：`attempted=23`、`successes=21`、`failures=2`、`skipped_not_executed=43`、`stop_seq=23`、`stop_reason=consecutive_transport_or_protocol_failures`。
- 历史账本保持 `used_requests=68`、`settled_requests=66`、`reserved_requests=2`、`total_request_budget=82`，`reserve:case:RV-01` 仍为 `in_progress`；未按模拟回减或释放。
- 原运行目录 17 个文件 + 原运行报告 + 原 CSV 共 19 个文件重新计算 SHA-256，与 [original_sha256_manifest.json](personal_agent_v0111_live_guard/original_sha256_manifest.json) 逐项一致（`changed=[]`）。
- 正式端点零请求：本轮测试全部以进程内替身、补丁套接字或 `127.0.0.1` 假端点运行，未配置或调用任何真实端点；无密钥写入、无真实外发。
- 临时 PostgreSQL（`127.0.0.1:55432` 本轮临时目录）、临时 `SHIYUAN_HOME`、临时附件目录均已停止/清理；未提交、未推送、未安装、未打包、未发布。

## 7. 剩余限制与后续建议

- 历史 41 次失败仍只有 `KnowledgeError`，无法区分 429、欠费、网络或超时；历史 `verify_claims.issues/removed_any` 细节缺失，仍只能标未知。
- 历史数据缺少本轮新增的记忆发送/模型声明来源证据，旧记录的记忆来源状态只能标未知；不能据旧提示反推模型显式声明或本地补入。
- 历史 9 组对照仍为 0 组可比；保留题完成 0/8；费用保持 `null`，不填 0。
- 后续若用户授权联网，优先小批验证一个真实问题和其匹配对照，按同一模型与题目配置记录双方技术状态、记忆来源、原文支撑与结论差异；该建议不构成本轮联网或重发授权。
- 新建批次不会自动获得新的 82 次额度；需用户明确允许题号与新增预算，并关联历史批次保留已占用 68 与 RV-01 未知预留；旧清单或损坏清单不得自动修复后继续发送。
