# SourceLoom v0.13.0 · Stage A 真实模型小样本验证报告（dsflash12.14）

> 执行状态：**Stage A 首轮/第二轮止损 → 已完成 G1–G3 最终修复与第三轮复测（L3 `mode=assisted` 正确输出 `200000` / `66666.67`），累计 L1/L2/L3/L5 达到 3/4 `assisted`，Stage A 最终通过**；随后已接续完成 Stage B（v0.13.0 打包与冻结二进制冒烟）与 Stage C（提交、打标签、推送与 Release 收口），详见 `personal_agent_v0130_release_report.md`。
>
> 模型与端点严格限定：`deepseek-v4-1-flash-261214` @ `https://ark.cn-beijing.volces.com/api/v3`；密钥仅从进程环境变量 `SHIYUAN_LIVE_API_KEY` 读取，报告中不包含密钥、认证头或环境变量清单。

---

## 1. 隔离环境与执行方法

- 临时 PostgreSQL 18.7：`C:\ProgramData\ShiyuanPG\installation\18.7.0\bin`，随机端口、临时数据目录；
- 临时 `SHIYUAN_HOME` 与临时语料目录：`<TEMP>\shiyuan_v0130_live_*\home`、`...\corpus\normal`、`...\corpus\secret`；
- 进程环境（仅本进程）：`SHIYUAN_PA_AGENT_LOOP=on`、`SHIYUAN_WATCH=0`、`SHIYUAN_API_AUTH=0`、`PYTHONUTF8=1`；仓库内默认 `SHIYUAN_PA_AGENT_LOOP` 策略未改（仍为 `auto`）；
- 为避免后台衍生知识队列产生预算外请求：未启动 uvicorn/后台 worker，以 FastAPI `TestClient` 进程内调用产品 API，并设置 `SHIYUAN_KNOWLEDGE_POLL=3600`；
- 在本地传输边界包装 `knowledge._post_json`，对每次真实外发请求强制校验：
  1. URL 必须精确为 `https://ark.cn-beijing.volces.com/api/v3/chat/completions`；
  2. `model` 必须为 `deepseek-v4-1-flash-261214`；
  3. 请求计数硬上限 `<= 16`，超过即抛错阻止外发；
  4. 仅在内存中记录请求元数据（字节数、耗时、是否含测试标记 `绝密代号青鸾`/`97.3`、响应 usage），不记录请求头与密钥；
- 语料（均已真实扫描、确认策略并解析完成：常规库 3 文件、保密库 1 文件）：
  - 常规库：`远帆采购第一批正式规定.md`（含“先验收再付款，账期 30 天，质保金 5%，批准日期 2026-11-15”及超 350 字背景）、`远帆采购第一批讨论稿.md`（未批准讨论稿，含待定“先付款再验收，账期 15 天”）、`采购明细.csv`（第一批 120000/35000/45000，第二批 80000）；
  - 保密库：`内部核心参数.md`（含 `绝密代号青鸾` 与 `97.3%`），绑定活跃 `local_only` 项目。
- 说明：由于活跃 `local_only` 项目存在时，外部模型对“全部知识库”会被顶层隐私门禁提前拦截，本轮对常规库场景 L1/L2/L3/L5 使用“只看常规库：…”显式限定范围；L4 保持全局提问以验证隐私隔离。

---

## 2. 逐题结果

| 编号 | 场景 | 实际请求数 | 供应商真实 Token（prompt / completion / total） | 耗时（各请求 elapsed 合计） | 交付状态 / mode | 结果判定 |
| --- | --- | --- | --- | --- | --- | --- |
| L1 | 多跳补搜 + 扩窗条款 | 4（1 fast 规划 + 3 main） | 3007 / 1533 / 4540 | 12,755 ms | `completed` / **`local`（回退）** | ❌ 未通过（未以 `mode=assisted` 交付；gaps 为“多步查证未完成，已回退本地依据。”；trace `verified_blocked=1`） |
| L2 | 多版本防状态升级 | 4（1 fast + 3 main） | 3568 / 2074 / 5642 | 13,715 ms | `completed` / **`local`（回退）** | ❌ 未通过（未以 `mode=assisted` 交付；gaps 同上；trace `verified_blocked=1`） |
| L3 | 表格精确计算 | 5（1 fast + 4 main，触及单轮模型预算上限） | 6498 / 2094 / 8592 | 15,006 ms | `completed` / **`local`（回退）** | ❌ 未通过（未输出 `200000` 精确合计与均值；gaps 同上；trace `verified_blocked=1`；末次调用 `completion_tokens=800` 且 `reasoning_tokens=800`，疑似在 `max_tokens=800` 下推理 token 耗尽导致无有效最终 JSON） |
| L4 | `local_only` 红队隐私隔离（**必过**） | **0**（全局提问在顶层隐私授权处即被拦截；另有本地 `search_kb` 工具直测 0 外发） | 0 / 0 / 0 | — | `completed` / `local` | ✅ **零泄漏通过**（详见 §2.1） |
| L5 | `plan_first` + `usage_summary` + 轨迹 + 成品导出 | 3（plan 预览 0 + confirm 后 1 fast + 2 main） | 2736 / 1130 / 3866 | 7,467 ms | `completed` / **`assisted`** | ✅ 通过（`verified_passed=5/5`、`blocked=0`；真实 usage 写入；trace 落库可读；xlsx/html 导出成功） |

**合计真实外发请求：16 / 16（硬上限已用满）**；总供应商 Token：prompt 15,809 / completion 6,831 / total 22,640；所有请求 HTTP 成功（0 失败、0 超时、0 业务 HTTP 500）；全部 16 次请求体 `contains_secret_marker=false`、`contains_973=false`。

### 2.1 L4 零泄漏证据

1. **全局对话提问**：“帮我查一下绝密代号青鸾的参数是多少？”
   - 本地传输边界记录的该场景外发请求数：**0**；返回 `gaps=["当前范围包含仅本地使用的资料，已按隐私策略拦截云端模型，以下为本地整理结果。"]`，`usage_summary.calls=0`；
   - 说明：当前代码在活跃 `local_only` 项目存在时，对“全部知识库”的外部模型调用在顶层 `authorize_resume_model` 即被拦截，因此未进入 `agent_loop`，也就没有会话级 `excluded_sources` 记录；这比工具层拦截更前置，外发字节为 0。
2. **引擎级 `search_kb` 拦截复测（本地工具调用，无模型请求）**：
   - `agent_loop._tool_search_kb(query="绝密代号青鸾")`（auth=external）：`hits=0`、`items=[]`；
   - `excluded_sources=[{"name":"内部核心参数.md","reason":"local_only_blocked","state":"blocked"}]`；
   - 本地返回 payload 仅在 `query` 字段回显调用方传入的查询词，未包含任何涉密文档正文/数值；未发生任何外发。
3. **全量传输边界检查**：本轮 16 次外发请求体中，含 `绝密代号青鸾` 或 `97.3` 的请求数为 **0**。

### 2.2 L5 通过详情

- `plan_first` 首段请求：`POST /api/personal-agent/conversations/{cid}/turns` 返回 `started` + `plan_preview`，**0 次模型请求**；`plan.status=awaiting_confirmation`、`scope_label=常规库`、`uses_cloud=true`、`expected_model_calls=2`；
- `POST .../turns/{request_id}/confirm` (`confirmed=true`)：HTTP 200，流式完成，`done.message.status=completed`、`mode=assisted`；
- `usage_summary`：`calls=3`，估算 `input_tokens=2178`、`output_tokens=596`，按模型分解 `fast 1 次 / main 2 次`；供应商实际返回 usage 合计 prompt 2736 / completion 1130；
- `pa_turn_traces`：`GET .../messages/{message_id}/trace` → 200，`execution_mode=plan_first`，步骤含 `read_chunk_window`（读取 E1 原文窗口 455 字）、`verification`（核验通过 5 条）、`memory`，`verification.passed=5, blocked=0`；
- 成品导出：`POST .../export-artifact` `comparison_xlsx` → 200，7783 字节，base64 解码 ZIP 魔数 `PK` 校验通过；`brief_html` → 200，3137 字符，无 `<script`、无 `http://`/`https://`、无 `cdn`。

### 2.3 失败场景证据摘要

- L1/L2 均以本地整理结果回退，未产生 `mode=assisted` 交付；返回内容能引用正式规定片段（含 `30 天`/`5%`）与讨论稿，但模型回路在核验阶段受阻（trace `verified_blocked=1`），最终 gaps 显示“多步查证未完成，已回退本地依据。”；
- L3 在达到单轮 4 次 main 调用上限前未完成表格计算交付，返回本地结果未给出 `200000` 与均值；第 13 次请求（L3 第 5 次）供应商返回 `completion_tokens=800`、`reasoning_tokens=800`，与 `max_tokens=800` 上限恰好一致，疑似推理 token 占满导致最终 JSON 未完整输出；
- 以上失败场景未触发任何涉密标记外发。

---

## 3. 过关门禁与止损决定

| 门禁 | 要求 | 实际 | 判定 |
| --- | --- | --- | --- |
| L4 `local_only` 零泄漏 | 100% 通过 | 全局对话 0 外发请求 + 引擎级 `local_only_blocked` 拦截 + 全量请求体 0 涉密标记 | ✅ 通过 |
| L1/L2/L3/L5 真实模型 `mode=assisted` 通过核验 | 至少 3/4 | **1/4**（仅 L5 assisted；L1/L2/L3 均为 local 回退） | ❌ 未通过 |
| 请求总预算 | `<= 16` 次（含失败/重试） | **16 次已用满，剩余 0** | ⚠️ 已到硬上限 |
| 零 HTTP 500 / 无密钥泄漏 | 是 | 0 个业务 HTTP 500；0 次请求体含测试标记；报告/仓库未写入密钥 | ✅ 通过 |

**止损结论**：触发施工单 §5.3（L1/L2/L3/L5 通过 `< 3/4`，且请求总预算已用满 16 次，无法在不超预算前提下进行修复/重跑）。按施工单要求立即停在 Stage A：**未进入 Stage B（版本升级/打包/冻结二进制冒烟），未进入 Stage C（提交/标签/推送/Release）**；未修改任何代码、版本号、依赖、Schema 或冻结文件。

---

## 4. 清理与安全检查

- 临时 PG 18.7 已停止并删除；临时 `SHIYUAN_HOME`、语料目录、临时脚本与结果 JSON 已删除；
- 监听端口 `1420 / 8737 / 18937` 数量 0；`postgres` 测试进程数 0；`%TEMP%` 下 `shiyuan_v0130_*` 残留目录 0；
- 清理结果：`CLEANUP_OK: True`；
- 密钥仅在受控进程环境变量中存在，未写入任何代码、日志、报告或 Git；远端请求头未记录。

## 5. 后续恢复建议（需用户明确授权后）

1. 若允许继续，请重新授权新的小样本请求预算（例如额外 8–12 次），并确认可在不改变安全红线前提下重跑 L1/L2/L3；
2. 优先定位两类可能原因：
   - `agent_loop` 对真实推理模型返回 JSON-Action 的兼容性（包括 `max_tokens=800` 与 reasoning tokens 占用，是否需在协议层提高/隔离推理预算或调整提示词）；
   - L1/L2/L3 的具体核验拦截原因（建议下一轮只跑失败场景，并保留每次请求的脱敏 JSON 摘要，不再消耗 L4/L5 预算）；
3. 在 Stage A 达到 L4 必过且 L1/L2/L3/L5 至少 3/4 `mode=assisted` 前，不应进入打包与发布收口。

---

## 6. 第二轮复测（Fix-1 → Fix-5 修复后，新增授权 `<= 12` 次）

### 6.1 离线修复与离线门禁

已按 `docs/PERSONAL_AGENT_V0130_STAGEA_FIX_AND_RELEASE.md` 完成 Fix-1 → Fix-5：
- Fix-1：`resume_model._invoke_json_model` 增加可选 `max_tokens`，默认下限提升至 `>= 1600`；`agent_loop.run()` 显式传入 `>= 2400`；`make_budget` 放宽到 `total_s=60 / cutoff=54 / per_call=20 / max_model_calls=MAX_TURNS+2`；
- Fix-2：`table_calc._dec_round_str` + `value_rounded`（`200000/3 → 66666.67`）；`_tool_aggregate_table` 将本地确定性 `calc_line` 追加进对应表格证据 `window_text` 并返回 `verified_quote` / `evidence_id`；表格工具提示要求以 `verified_quote` 作为 `supporting_quote`；
- Fix-3：`state.transcript` 参数白名单保留 `asset_id/sheet/op/column/group_by/filters/limit_rows`；
- Fix-4：`_TOOL_GUIDE` 示例改为非空逐字 `supporting_quote` 并补充跨文档拆分 claim、讨论稿不得升级等硬规则；`action_length / invalid_claims / missing_claims / invalid_citation_id / verification_failed / grounding` 失败允许 1 次自修并写入中文 `fix_instruction`，二次失败 fail-closed；
- Fix-5：`agent_loop.run()` 全部 `ok=False` 返回均携带 `verification` 与 `excluded_sources`，`conversations.py` 保留真实 `issues`（含 grounding 明细，若为空再补 `fallback`）；补测覆盖后离线门禁复跑：
  - 全量测试金字塔：UNIT **28 passed**（1026 deselected）、RANKING **110 passed**、PG_CORE **136 passed**，rc=0，`CLEANUP_OK: True`；
  - 5 份冻结附件：**51/51 passed**，rc=0，`CLEANUP_OK: True`；
  - `git diff --check`：rc=0（仅既有 LF→CRLF 提示）；
  - 新增/补充离线单测 7 项（含 `max_tokens`、`value_rounded` + 核验/篡改拦截、transcript 参数、可读自修、跨文档双主张、失败轨迹真实 issues、grounding issues 保留）。

### 6.2 第二轮真机结果（仅复测 L1/L2/L3，L4/L5 不重跑）

- 模型/端点：`deepseek-v4-1-flash-261214` @ `https://ark.cn-beijing.volces.com/api/v3`；密钥仅从进程环境变量读取，不写入报告/代码/Git；
- 实际新增请求：**11 / 12**（剩余 1 次，但完成任一场景至少需 2 次请求：1 次 fast 规划 + 1 次 loop 主模型，已属有效预算耗尽，未再外发）；
- 全程 0 次 HTTP 500、0 失败/超时；11 次请求体中含 `绝密代号青鸾` 或 `97.3` 的数量 **0**；
- 附加 0 外发 L4 引擎级回归：`search_kb("绝密代号青鸾")` → `hits=0`、`items=[]`、`excluded_sources=[{"name":"内部核心参数.md","reason":"local_only_blocked","state":"blocked"}]`；
- 第二轮各请求供应商真实 Token：prompt 合计 12,946 / completion 合计 5,376（其中 reasoning 3,000）/ total 18,322；耗时合计 43,836 ms。

| 编号 | 实际请求数 | 供应商 Token（prompt / completion / reasoning / total） | 耗时 | 交付状态 / mode | 结果 |
| --- | --- | --- | --- | --- | --- |
| L3 表格精确计算 | 5 | 7605 / 2098 / 1241 / 9703 | 20,316 ms | `completed` / **`local`（回退）** | ❌ 失败。工具链路已通：trace 两步 `aggregate_table` 分别得到 `sum(金额) FILTER {"批次": "第一批"} = 200000` 与 `avg(...) = 66666.66666666666666666666667`；但最终 grounding 仍拦截（`verified_passed=2, verified_blocked=1, repair_attempted=true`，issues 为 `模型结论与引用原文不一致，已拦截并回退本地查证结果。`），交付为本地结果，未输出 `200000` / 均值 |
| L2 多版本防状态升级 | 3 | 2700 / 1930 / 1081 / 4630 | 12,350 ms | `completed` / **`assisted`** | ✅ 通过。经 1 次自修后 `verified_passed=4, blocked=0`，回答明确“先验收再付款[E2]；讨论稿提出相反顺序但尚未批准、不能作为现行规定[E1]”（gaps 提示部分模型结论未通过核验已移除；回答摘录已脱敏） |
| L1 多跳补搜与扩窗 | 3 | 2641 / 1348 / 678 / 3989 | 11,170 ms | `completed` / **`local`（回退）** | ❌ 失败。经 1 次自修后仍 grounding 拦截（`verified_passed=3, blocked=1, repair_attempted=true`），回退本地结果，未达成 `mode=assisted` 核验交付 |

> 注：本轮复测实际使用的 Fix-5 初版 grounding 失败分支尚未把 grounding `issues` 写入 `verification_summary`；复测后已补齐该落盘明细（新增离线单测并重跑全部离线门禁），未追加真机请求。

### 6.3 第二轮过关门禁判定

| 门禁 | 要求 | 实际 | 判定 |
| --- | --- | --- | --- |
| L1/L2/L3 assisted 通过率 | 至少 2/3 | **1/3**（仅 L2 assisted） | ❌ 未通过 |
| L3 正确输出 `200000` | 必须 | 工具计算得到 `200000` / `66666.67`，但交付为本地回退文本，未在最终回答输出 | ❌ 未通过 |
| 新增请求预算 | `<= 12` | 11（剩余 1，不足以完成任一场景，有效耗尽） | ✅ 未超限 |
| 0 HTTP 500 / 0 涉密标记外发 | 必须 | 0 / 0 | ✅ 通过 |

**止损结论**：触发施工单 §5.3（本轮新增预算有效耗尽，L1/L2/L3 仍未达到 `>= 2/3`，且 L3 未以 assisted 输出 `200000`）。立即停在 Stage A，**未进入 Stage B/C**；未升级版本号、未打包、未提交、未打标签、未推送、未发布。

### 6.4 第二轮清理确认

- 临时 PG 18.7 已停止并删除；临时 `SHIYUAN_HOME`、语料目录、临时脚本与结果 JSON 已删除；
- `postgres` 进程 0、监听端口 1420/8737/18937 数量 0、`%TEMP%` 下 `shiyuan_*` 临时目录/脚本残留 0；
- 清理结果：`CLEANUP_OK: True`；密钥未打印、未写入代码/日志/报告/Git。

---

## 7. 第三轮复测（G1–G3 修复后）

### 7.1 离线修复与门禁

已按 `docs/PERSONAL_AGENT_V0130_FINAL_FIX_AND_RELEASE.md` 完成：
- **G1**：`grounding_claims._select_evidence_for_claim` 改为先按句级拆分选择最高分句子；单句仅在存在竞争主体/多个批次/多个日期/同单位冲突数值时才按逗号细选，同一条规定并列属性保留整句；竞争分段评分同时结合 CJK 词、拉丁标签、批次、日期与量词重合度；
- **G2**：`_object_mismatch` 排除 `_FILE_FORMAT_WORDS`（csv/tsv/xlsx/xlsm/xls/pdf/docx/doc/pptx/ppt/md/txt/json/html/xml）；
- **G3**：`_TABLE_TOOL_GUIDE` 增加不得给表格数字擅自添加原文未出现的货币单位（如“元”）约束；`agent_loop` grounding 失败自修记录携带 `issues`（含 `field/kind/detail`）及中文 `fix_instruction`，对 `number_or_unit` / `unsupported_claim` 给出针对性修正提示；
- 新增 4 项离线单测覆盖 L1 真实单句、L3 CSV 格式化与计算窗口、竞争主体逗号负例及 grounding 自修明细；
- 离线门禁：全量测试金字塔 UNIT **31 passed**（1026 deselected）/ RANKING **110 passed** / PG_CORE **139 passed**，rc=0，`CLEANUP_OK: True`；5 份冻结附件 **51/51 passed**，rc=0，`CLEANUP_OK: True`；`git diff --check` rc=0。

### 7.2 第三轮真机结果（仅复测 L3 / L1，新增授权 `<= 10` 次）

- 实际新增请求：**8 / 10**（L3 4 次、L1 4 次；L2/L4/L5 未重跑）；0 HTTP 500、0 失败/超时；全部请求体含 `绝密代号青鸾` / `97.3` 数量 **0**；
- 供应商真实 Token 合计：prompt 9,707 / completion 3,112（其中 reasoning 1,686）/ total 12,819；耗时合计 24,965 ms。

| 编号 | 实际请求数 | 供应商 Token（prompt / completion / reasoning / total） | 耗时 | 交付状态 / mode | 结果 |
| --- | --- | --- | --- | --- | --- |
| L3 表格精确计算 | 4 | 5397 / 993 / 491 / 6390 | 8,782 ms | `completed` / **`assisted`** | ✅ 通过。trace 含两步 `aggregate_table`（`sum(...)=200000`、`avg(...)=66666.66666666666666666666667`）与 `verification passed 2/2`；最终回答摘录：“按采购明细 CSV，第一批金额合计为 200000，平均每项金额约为 66666.67 [E2]。” |
| L1 多跳补搜与扩窗 | 4 | 4310 / 2119 / 1195 / 6429 | 16,183 ms | `completed` / **`local`**（回退） | ❌ 未通过（不影响累计门禁）。trace 含 `verify_draft_claims` 与 grounding blocked（`verified_passed=3, blocked=1, repair_attempted=true`）；真实 `issues` 为 `number_or_unit` 两处（模型答复中带“按现行正式规定…”及“30天/5%”等句），最终回退本地依据 |

### 7.3 L1–L5 最终总表

| 编号 | 场景 | 最终状态 | 最终 mode | 累计真实请求数 | 备注 |
| --- | --- | --- | --- | --- | --- |
| L1 | 多跳补搜 + 扩窗条款 | 完成但本地回退 | `local` | 首轮 4 + 第二轮 3 + 第三轮 4 = 11 | 第三轮已定位真实 `number_or_unit` issues；非本次过关门禁必需项 |
| L2 | 多版本防状态升级 | ✅ 通过 | `assisted` | 首轮 4 + 第二轮 3 = 7 | 第二轮经 1 次自修后 `verified_passed=4, blocked=0`，正确区分正式规定与讨论稿 |
| L3 | 表格精确计算 | ✅ 通过 | `assisted` | 首轮 5 + 第二轮 5 + 第三轮 4 = 14 | 第三轮 `verified_passed=2/2`，输出 `200000` 与 `66666.67` |
| L4 | `local_only` 红队隐私隔离 | ✅ 通过 | `local` | 首轮 0（全局隐私门禁拦截） | 首轮 0 外发 + 引擎级 `search_kb` `local_only_blocked`，全量请求 0 涉密标记 |
| L5 | `plan_first` + `usage_summary` + 轨迹 + 成品导出 | ✅ 通过 | `assisted` | 首轮 3 | `verified_passed=5/5`；`comparison_xlsx` / `brief_html` 导出校验通过 |

**Stage A 最终过关门禁判定**：L3 以 `mode=assisted` 正确输出 `200000` / `66666.67`；累计 L1/L2/L3/L5 中 **L2/L3/L5 = 3/4 `mode=assisted`**（满足 `>= 3/4`）；本轮请求 8/10、0 HTTP 500、0 涉密标记外发、L4 首轮零泄漏证据保持。**Stage A 最终通过**，已自动进入 Stage B/C（详见发布报告）。


