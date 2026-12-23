# 拾源（SourceLoom）v0.13.0 · Stage A 根因修复、复测与打包发布施工单（Antigravity → Trae）

> 给 Trae。基于首轮 Stage A 实测报告（[personal_agent_v0130_live_dsflash.md](benchmarks/personal_agent_v0130_live_dsflash.md)）的源码审计，已精确定位 **5 处真实推理模型兼容性与核验接线 Bug**。
>
> **用户已正式授权本单全程执行**：  
> ① **先纯离线修复 5 处 Bug 并补齐单测全绿**（0 次真实调用）→  
> ② **使用新增授权的 `<= 12` 次 `deepseek-v4-1-flash-261214` 预算重点复测 L1 / L2 / L3**（L4 与 L5 首轮已通过，无需重跑浪费额度）→  
> ③ **达标后自动接续 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 的 Stage B（`v0.13.0` 打包与冻结二进制冒烟）与 Stage C（干净提交、打标签 `v0.13.0`、推送与 Release 收口）**。

---

## 1. 五项精确代码修复（先纯离线完成，绝不放宽核验红线）

### Fix-1：解除推理模型 `max_tokens=800` 硬编码饿死
- **文件**：
  - `core/shiyuan/personal_agent/resume_model.py`（`_invoke_json_model`，L427–L480）
  - `core/shiyuan/personal_agent/agent_loop.py`（`make_budget`，L86–L93；`run()`，L763–L773）
- **根因**：`resume_model.py:479` 硬编码 `max_tokens=800`，忽略了用户设置与推理模型的 `reasoning_tokens` 占用；首轮 L3 末次调用 `reasoning_tokens=800 == completion_tokens=800`，思考把额度吃光导致未输出有效 JSON。
- **精确修改**：
  1. `_invoke_json_model` 新增可选参数 `max_tokens: int | None = None`；实际传给 `knowledge._request(...)` 的值为：
     ```python
     effective_max_tokens = (
         max(200, min(int(max_tokens), 4000))
         if max_tokens is not None
         else max(1600, min(int(settings.get("max_tokens") or 2400), 4000))
     )
     ```
  2. `agent_loop.run()` 调用 `_invoke_json_model(...)` 时显式传入：
     ```python
     max_tokens=max(2400, min(int(auth.get("settings", {}).get("max_tokens") or 2400), 4000))
     ```
  3. `agent_loop.make_budget()` 适当放宽推理耗时与调用护栏（避免 1 次 fast + 4 轮 main + 1 次自修触顶）：
     ```python
     return resume_model.ResumeBudget(
         total_s=60.0,
         cutoff_s=54.0,
         per_call_max_s=20.0,
         max_model_calls=MAX_TURNS + 2,
         max_retrieval_calls=8,
     )
     ```

### Fix-2：将本地确定性表格计算结果注册为可核验计算窗口（解决 L3）
- **文件**：
  - `core/shiyuan/personal_agent/table_calc.py`（`_dec_str` / `aggregate_table`）
  - `core/shiyuan/personal_agent/agent_loop.py`（`_tool_aggregate_table`，L556–L570；`_TABLE_TOOL_GUIDE`，L35–L41）
- **根因**：`aggregate_table` 算出的 `200000` 与均值 `66666.67` 不存在于原始 CSV 文本中，未挂进该资产的核验窗口，导致模型引用计算结果被 `verification.py` 误判为 `numeric_mismatch`；且长小数未提供两位小数舍入值。
- **精确修改**：
  1. `table_calc.py` 新增两位小数舍入函数 `_dec_round_str(value: Decimal, places: int = 2) -> str`（`ROUND_HALF_UP`，去尾零；整数时与 `value` 相同）；在 `aggregate_table` 返回对象及 `groups` 每项中新增 `"value_rounded"` 字段（保留原 `"value"` 精确字符串不变）。
  2. `agent_loop.py:_tool_aggregate_table` 计算成功后：
     - 构造确定性计算声明行 `calc_line`：
       - 无分组时：`[已核验表格计算] {res['expression']} = {res['value']}`（若 `value_rounded != value` 追加 `（约 {res['value_rounded']}）`）+ `（行 {res['row_range']}，hash={res['expression_hash']}）`；
       - 有分组时：逐组列出 `key: value`（若不同附 `约 value_rounded`），统一附行范围与 hash；
     - 找到 `state.evidence_pool` 中对应 `asset_id` 的证据项，将 `calc_line` 追加至其 `window_text`（保留原 `snippet` / 原文窗口不丢失，避免重复追加）；
     - 在返回 `res` 中附加 `"verified_quote": calc_line`（以及 `"evidence_id": item["id"]`）。
     - **安全性**：仅由拾源本地确定性 `table_calc` 算出的数值可写入 `window_text`；模型若自行编造或篡改为其他数字（如 `250000`）仍会被 `verification.py` 严格 fail-closed 拦截。
  3. 更新 `_TABLE_TOOL_GUIDE`，明确说明：引用表格计算结果时，绑定对应表格证据的 `E#` 并将返回的 `verified_quote` 作为 `supporting_quote`。

### Fix-3：保留表格工具参数在 `state.transcript` 中
- **文件**：`core/shiyuan/personal_agent/agent_loop.py`（L813–L815）
- **根因**：写入 `state.transcript` 时白名单把 `asset_id`、`sheet`、`op`、`column`、`group_by`、`filters`、`limit_rows` 过滤掉了，模型下一轮看不到自己刚算过什么，容易重复调用直到预算耗尽。
- **精确修改**：将 `args` 保留白名单扩展为：
  ```python
  {"query", "chunk_id", "asset_ids", "focus", "layer", "limit", "source_id", "ext",
   "asset_id", "sheet", "op", "column", "group_by", "filters", "limit_rows"}
  ```

### Fix-4：修正 `_TOOL_GUIDE` 示例并扩展 1 次可读自修（解决 L1/L2 误拦）
- **文件**：`core/shiyuan/personal_agent/agent_loop.py`（`_TOOL_GUIDE` L45–L62、`_validate_final` L583–L683、`run()` L820–L890）
- **根因**：
  1. `_TOOL_GUIDE` 示例写了 `"supporting_quote":""`（空串），直接诱导模型漏填原文子串而被 `verification.py` 拦截；
  2. 未提醒模型把跨文档数字拆成多条独立 `claim`；
  3. `_validate_final` 仅在 `reason == "verification_failed"` 时允许 1 次自修，遇到 `action_length` / `invalid_claims` / `missing_claims` / `invalid_citation_id` 直接失败；且 `grounding.verify_claims` 失败时未附带可执行修正指令。
- **精确修改**：
  1. `_TOOL_GUIDE` 中将 `"supporting_quote":""` 改为 `"supporting_quote":"从对应 E# 原文逐字复制的连续片段（至少4字）"`，并补充简洁硬规则：
     - `action` 简洁直接（`<= 360` 字）并带行内引用如 `[E1]`；
     - 每条 `fact` 主张必须绑定 `source_ids` 且 `supporting_quote` 逐字来自所引 `E#` 原文；
     - 涉及两份不同文档（如正式规定与讨论稿）的数值或规则时，**拆成两条独立 `claim` 分别绑定各自 `E#`**（勿把 E2 的数字写进只绑 E1 的主张）；
     - 讨论稿/未批准文件只能表述为“尚未批准/讨论稿/不能作为现行规定”，绝不表述为现行规定。
  2. 在 `agent_loop.run()` 中，当 `_validate_final` 返回：
     ```python
     reason in {"verification_failed", "action_length", "invalid_claims", "missing_claims", "invalid_citation_id"}
     ```
     或 `grounding.verify_claims` 返回 `fallback_reason` 时，只要 `not state.repair_attempted and turn + 1 < max_turns`，允许触发 **1 次自修**，并在 `state.transcript` 追加具体可读中文 `fix_instruction`（含失败原因、具体失败项、要求逐字复制原文/拆开不同文档主张/精简到 360 字以内）；二次仍失败则严格 fail-closed 回退本地。

### Fix-5：失败回退保留真实核验明细到 `pa_turn_traces`
- **文件**：
  - `core/shiyuan/personal_agent/agent_loop.py`（所有 `ok=False` 返回处）
  - `core/shiyuan/personal_agent/conversations.py`（L1068–L1074）
- **精确修改**：
  1. `agent_loop.run()` 所有 `ok=False` 返回字典中统一携带 `"verification": state.verification_summary` 与 `"excluded_sources": state.excluded_sources`（同时保留原有 `ok`/`reason`/`steps`）；
  2. `conversations.py` 在 `loop_meta is not None and not loop_meta.get("ok")` 时保留 `loop_meta["verification"]` 中真实的 `issues`（若 `issues` 为空再补一条 `{"kind": "fallback", "detail": str(loop_meta.get("reason") or "verification_failed")}`），确保不透出绝对路径、SQL 或密钥。

---

## 2. 离线验证门禁（外发前必先全绿）

1. 在 `core/tests/test_personal_agent_loop.py` 与 `core/tests/test_personal_agent_table_calc_and_artifacts.py` 新增/补充 5 项离线单测：
   - `_invoke_json_model` 默认 `max_tokens >= 1600`，`agent_loop.run()` 显式传 `>= 2400`；
   - `table_calc` 对 `200000 / 3` 返回 `value_rounded == "66666.67"`；`_tool_aggregate_table` 将 `verified_quote` 追加进证据窗口后，引用 `200000` 和 `66666.67` 通过 `verification.py`，而篡改为 `250000` 仍被 fail-closed 拦截；
   - `state.transcript` 保留 `asset_id/sheet/op/column/group_by/filters/limit_rows` 参数；
   - `action_length` / `missing_claims` / `grounding` 失败触发 1 次可读 `fix_instruction` 并自修通过；二次失败仍 fail-closed 且 `verification["issues"]` 完整写入 `pa_turn_traces`；
   - 跨文档双主张模拟（正式规定 `30天` 绑 `E1` + 讨论稿 `15天` 绑 `E2` 且标明未批准）一次通过核验。
2. 跑通全量离线门禁：
   ```powershell
   python -B core/scripts/run_test_pyramid.py --tier all
   git diff --check
   ```
   并补跑 5 份冻结附件（临时目录、`PA_SCOPE_ISOLATED=1`），确认 **51/51 全绿**。

---

## 3. Stage A 复测（新增授权预算：硬上限 `<= 12` 次 `dsflash12.14` 请求）

- 严格沿用 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 第 1–2 节的全部安全与隔离红线：
  - 模型：`deepseek-v4-1-flash-261214` @ `https://ark.cn-beijing.volces.com/api/v3`；
  - 密钥仅从 `$env:SHIYUAN_LIVE_API_KEY` 读取（只检查存在，严禁打印/写入）；
  - 仓库默认 `SHIYUAN_PA_AGENT_LOOP` 保持 `auto`，仅在验证进程设 `on`。
- **只复测 L1、L2、L3**（L4 零泄漏与 L5 `plan_first` + 成品导出首轮已通过，不浪费预算；可附带一次 0 外发的 L4 引擎级 `search_kb` 拦截回归断言）。
- 若 L3 仍因模型未触发表格工具或 `reasoning` 消耗过大需要微调，最多在 **12 次总上限内** 调整。
- **更新报告**：在 `docs/benchmarks/personal_agent_v0130_live_dsflash.md` 中保留首轮结果，新增“第二轮复测（5 项修复后）”章节，记录每题实际请求数、真实供应商 Token（含 `reasoning_tokens`）、耗时、`mode`、脱敏回答摘录与 `trace.verification.issues`。
- **过关门禁**：
  - 本轮 **L1 / L2 / L3 至少 2/3** 以真实模型 `mode=assisted` 通过核验交付（加上首轮已过的 L5，累计 **>= 3/4**）；
  - **L3 必须正确输出 `200000`**（精确合计）且均值合理正确（`66666.67` 或等价精确值）；
  - 全程 0 次 HTTP 500、0 字节涉密标记外发、本轮实际新增请求 **`<= 12` 次**。

---

## 4. 自动接续 Stage B 与 Stage C（v0.13.0 打包与发布）

**仅当第 2 节离线门禁 + 第 3 节 Stage A 复测全部达标后**，直接按 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 第 3 节（Stage B）与第 4 节（Stage C）执行到底：

1. 统一更新 7 处版本号 `0.12.0` → `0.13.0`；
2. 复跑前端 `npm test -- --run`、`npm run build`、全量测试金字塔、5 份冻结附件 51/51；
3. 按 `dist/v0.12.0/BUILD_INFO.txt` 规范执行 PyInstaller + robocopy + Tauri NSIS 构建，归档至 `dist/v0.13.0/`（含 `SHA256SUMS.txt` 与 `BUILD_INFO.txt`），校验安装包体积 **`<= 195 MB`**；
4. 在隔离临时 PG 18.7 下独立冒烟 `shiyuan-core.exe`（**禁止在宿主机安装 NSIS 包**），清理所有临时资源（`CLEANUP_OK: True`）；
5. 更新最终发布报告 `docs/benchmarks/personal_agent_v0130_release_report.md`；
6. 精准暂存提交（严禁提交 `promo-video/`、`dist/`、`.exe`、密钥）、打 `v0.13.0` 标签、推送分支与标签；若本机 `gh` 可用且已登录则创建 GitHub Release，否则输出可直接粘贴的中英文 Release Notes 与产物绝对路径后停止。

---

## 5. 止损条件（Re-plan if）

出现以下任一情况立即停止，不打包、不提交、不发布：
1. 缺少 `SHIYUAN_LIVE_API_KEY` 环境变量；
2. 发生任何 `local_only` 涉密内容外发；
3. 本轮用完 12 次新预算后，L1/L2/L3 仍未达到 `>= 2/3`（含 L3 正确输出 `200000`）；
4. 安装包体积 `> 195 MB` 或 `shiyuan-core.exe` 冒烟失败；
5. `git push` 或 `gh release` 因网络/认证失败（保留本地提交、标签与 `dist/v0.13.0/` 产物，汇报一键补推命令）。
