# Personal Agent Post-v0.12.0 · 独立审查修复验收报告（Audit Fixes）

> 日期：2026-12-23  
> 施工单：`docs/PERSONAL_AGENT_POST_V012_AUDIT_FIXES.md`  
> 顺序：P0-1 → P0-2 → P1-1 → P1-2 → P1-3 → P2 全部完成  
> 全程 0 次真实模型调用、0 新增依赖、Schema 版本保持 **v25**（未改 `SCHEMA_VERSION` 与迁移文件）、未修改冻结基准与附件、未提交/未打包/未发布

---

## 1. 修复总览

| 编号 | 级别 | 状态 | 核心修复 | 新增/补充单测 |
| --- | --- | --- | --- | --- |
| P0-1 | P0 | ✅ 已修复 | `agent_loop._tool_search_kb` / `_tool_recall_memory` 在 `EXTERNAL` 模式下按 `local_only` 资产/来源硬过滤并记录 `excluded_sources` | `test_search_kb_and_recall_memory_filter_local_only_for_external_provider` |
| P0-2 | P0 | ✅ 已修复 | 新增 `model_settings.is_local_ollama`，公网 Ollama 不再被误判为本地模型；`intelligence` 与 `privacy_gate` 全部统一复用 | `test_remote_public_ollama_is_not_local_under_local_only` |
| P1-1 | P1 | ✅ 已修复 | `fast` 槽位仅在 `fast_base_url` 为空且与主模型同 provider 时继承主 `base_url/api_key`，不再误继承或丢网关 | `test_fast_slot_base_url_inheritance_and_key_non_leak` |
| P1-2 | P1 | ✅ 已修复 | 移除 `agent_loop.run()` 空证据池早退；`loop_context` 增加 `initial_evidence_empty` 与提示；无证据且未声明 `insufficient_evidence` 时严格 fail-closed | `test_initial_empty_pool_can_search_then_final_and_fails_closed_without_evidence` |
| P1-3 | P1 | ✅ 已修复 | `/api/settings/privacy` 透出/接收 `cloud_redaction_preset`；未传 `preset` 时保留已存预设，非法预设返回 400 | `test_privacy_settings_api_exposes_and_preserves_redaction_preset` |
| P2 | P2 | ✅ 已修复 | `table_mode` 支持证据池含表格扩展名触发；`_scrub_secrets` 递归脱敏字典 key；MCP 路由服务端复核 `local_only` 并加安全注释 | 扩展 MCP 测试断言 + `test_table_mode_enabled_when_evidence_contains_csv` |

---

## 2. 逐项修前 / 修后证据

### P0-1：多跳 `search_kb` / `recall_memory` 的 `local_only` 云端泄漏缺口

**改动文件**：`core/shiyuan/personal_agent/agent_loop.py`

- `LoopState` 新增 `_add_excluded(name, reason, status="blocked")`，按名称+原因去重，且只记录脱敏名称，不含路径/正文。
- `_tool_search_kb`：
  - `EXTERNAL` 模式下，若 `effective_source` 满足 `privacy_gate.source_has_local_only_project`，直接返回 `{"error": "local_only_blocked"}` 并记录 `excluded_sources`。
  - 检索结果先按 `privacy_gate.local_only_asset_ids(conn, asset_ids)` 过滤；命中 `local_only` 资产的条目彻底剔除，不进入 `evidence_pool`、`allowed_chunks` 或 `payload["items"]`，并记录 `{"name": ..., "reason": "local_only_blocked", "state": "blocked"}`。
- `_tool_recall_memory`：`EXTERNAL` 模式下新增 `_memory_touches_local_only`，综合 `mem["local_only"]`、`mem["sources"]` 与 `pa_memory_sources` 的 `asset_id/source_id/ref_json/local_only` 调用 `local_only_asset_ids` 与 `source_has_local_only_project`；命中即跳过并记入 `excluded_sources`。
- 顺带核对：`read_chunk_window` 只允许 `allowed_chunks` 且必须在 `evidence_pool`；`compare_versions`、`inspect_table`、`aggregate_table` 均只允许 `evidence_pool` 内资产/片段，越界返回拒绝。

**修前行为**：`EXTERNAL` 全局会话中，模型第 2 轮调用 `search_kb` 搜到隶属活跃 `local_only` 项目的文档时，工具未做资产过滤，涉密 `snippet[:280]` 进入 `transcript` 并在下一轮发给云端模型；`recall_memory` 同样可把绑定涉密资产的记忆正文回传云端。

**修后行为（测试实证）**：构造常规项目 + `local_only` 项目各 1 份不同关键词文档，授权 `EXTERNAL`，Mock 模型第 1 轮 `search_kb` 搜涉密关键词、第 2 轮搜公开关键词、第 3 轮合法 `final`：
- `res["ok"] is True`；
- `res["excluded_sources"]` 含 `{"reason": "local_only_blocked", "state": "blocked"}`；
- `res["evidence_pool"]` 不含涉密文档名称与 `secret_asset_id`；
- 后续发给模型的 `messages[-1]["content"]` 不含 `内部代号紫藤计划` 与 `secret_asset_id`；
- 第 1 次 `search_kb` 步骤 `hits == 0`；
- 对绑定 `local_only` 资产的记忆调用 `_tool_recall_memory`：`hits == 0`、`payload["items"] == []`、`state.recalled_memories == []` 且 `excluded_sources` 含 `local_only_blocked`。

---

### P0-2：公网 URL 的 Ollama 绕过 `local_only` 检查

**改动文件**：`core/shiyuan/model_settings.py`、`core/shiyuan/intelligence.py`、`core/shiyuan/privacy_gate.py`

- `model_settings.py` 新增统一判定：
  ```python
  def is_local_ollama(settings: dict) -> bool:
      if settings.get("provider") != "ollama" or not str(settings.get("model") or "").strip():
          return False
      base_url = str(settings.get("base_url") or "").strip()
      if not base_url:
          return True
      return is_local_url(base_url, allow_lan=bool(settings.get("allow_lan_local")))
  ```
- `intelligence._ollama_available` 与 `_local_available` 全部改用 `model_settings.is_local_ollama(...)`（`_local_available` 仍保留合规 `local_fallback` 槽位判断）。
- `privacy_gate.authorize_model` 两处兜底判定（主配置本地兜底与 `local_only_context` 分支）均由 `provider == "ollama" and model` 改为 `model_settings.is_local_ollama(main_settings)`。

**修前行为**：`provider="ollama"` 指向 `https://remote-ollama.example.com` 时，`_configured_kind` 正确判为 `EXTERNAL`，但 `local_only` 下 `_local_available()` 仅看 provider/model 误返回 `True`，导致公网 Ollama 被放行为 `LOCAL`；`privacy_gate` 两处同样漏检。

**修后行为（测试实证）**：配置远程公网 Ollama + `allow_cloud=True` + `allow_lan_local=False` + `local_fallback_enabled=False`，在 `local_only` 项目下：
- `model_settings.is_local_ollama(...) is False`；
- `intelligence.resolve(conn, "agentic_rag", project_id=...)` → `allowed=False, provider="none", reason="project_local_only"`；
- `intelligence.mode(conn, project_id) == "none"`；
- `privacy_gate.authorize_model(conn, "agentic_rag", project_id=...)` → `allowed=False, provider="none", reason="project_local_only"`。
- 额外配置合规 `local_fallback`（`http://127.0.0.1:11434`、`qwen-local`）后：`authorize_model` → `allowed=True, provider="local", reason="project_local_only_fallback_slot", settings.model="qwen-local"`，`intelligence.resolve(...)` 返回 `provider="local"`。

---

### P1-1：`fast` 槽位留空 `fast_base_url` 时丢掉主网关地址

**改动文件**：`core/shiyuan/model_settings.py`（`load_slot_settings`）

```python
fast_provider = settings.get("fast_provider") or "openai"
fast_base_url = settings.get("fast_base_url") or ""
same_provider = fast_provider == settings.get("provider")
inherit_main_endpoint = (not fast_base_url) and same_provider
fast.update({
    "provider": fast_provider,
    "base_url": (settings.get("base_url") or "") if inherit_main_endpoint else fast_base_url,
    "model": settings.get("fast_model") or "",
    "api_key": settings.get("fast_api_key") or (main_key if inherit_main_endpoint else ""),
    "tier": "fast",
    "fast_fallback_to_main": False,
})
```

**修前行为**：`fast_base_url` 为空时 `api_key` 继承了主密钥，但 `base_url` 变成 `""`，实际请求丢失主网关地址；不同 provider 时也可能错误继承主密钥。

**修后行为（测试实证）**：
1. 主 `openai https://api.deepseek.com/v1 / sk-main`，fast 同 provider 且 `fast_base_url=""`、无独立 key → `base_url == "https://api.deepseek.com/v1"` 且 `api_key == "sk-main"`；
2. fast 显式 `fast_base_url="https://api.moonshot.cn/v1"`、无独立 key → `base_url == "https://api.moonshot.cn/v1"` 且 `api_key == ""`（不泄漏主密钥）；
3. 主 `openai`、fast `ollama` 且 `fast_base_url=""` → `provider == "ollama"`、`base_url == ""`、`api_key == ""`（不继承主网关与主密钥）。

---

### P1-2：首轮 0 命中时 `agent_loop` 直接退出

**改动文件**：`core/shiyuan/personal_agent/agent_loop.py`

- 移除 `run()` 中 `if not state.evidence_pool: return {"ok": False, "reason": "no_evidence_pool", ...}` 早退。
- 在循环前记录 `initial_evidence_empty = len(state.evidence_pool) == 0`；每轮 `loop_context` 增加 `"initial_evidence_empty"` 与 `"hint"`（提示先调用 `search_kb` 换词或 `recall_memory`；仍无依据须如实声明 `insufficient_evidence=true`）。
- `_validate_final` 收紧 fail-closed：当 `selected_ids` 与 `used_memory_ids` 均为空且 `insufficient_evidence` 不为真时，一律返回 `unsupported_final`（不再因空证据池放行）。
- 核对 `conversations.py` 调用处：外层未对空 `evidence_pool` 做早退拦截，`agent_loop.run` 可直接进入多跳补搜。

**修前行为**：初始 `evidence_pool=[]` 时 `run()` 立即返回 `no_evidence_pool`，模型没有机会调用 `search_kb` 换词补搜。

**修后行为（测试实证）**：
1. 初始 `evidence_pool=[]`，Mock 第 1 轮调用 `search_kb` 命中真实库内文档，第 2 轮返回带合法 `claims` 的 `final` → `res["ok"] is True`、`res["final"]["selected_ids"] == ["E1"]`、`res["evidence_pool"]` 非空、`verification.passed >= 1`；首个模型 prompt 含 `"initial_evidence_empty": true`。
2. 初始 `evidence_pool=[]`，Mock 直接返回无 `E#` 且 `insufficient_evidence=False` 的断言 → `failed["ok"] is False`（fail-closed）。

---

### P1-3：`/api/settings/privacy` 透出并保留脱敏预设 `preset`

**改动文件**：`core/shiyuan/privacy_gate.py`、`core/shiyuan/api.py`

- `privacy_gate.update_cloud_redaction_policy`：当 `preset is None` 时先 `load_cloud_redaction_policy(conn)` 保留已有 `preset`（默认 `strict_pii`），非法预设仍抛 `ValueError`。
- `api.py`：`PrivacySettingsPayload` 新增可选 `cloud_redaction_preset: str | None = None`（旧请求体向后兼容）；`GET /api/settings/privacy` 返回 `cloud_redaction_enabled` 与 `cloud_redaction_preset`；`PUT` 传入 `preset=payload.cloud_redaction_preset`，捕获 `ValueError` 返回 HTTP 400，并同时返回两个键。

**修前行为**：`PUT {"cloud_redaction_enabled": false}` 会把之前保存的 `full_entity` 重置回 `strict_pii`；GET/PUT 均不透出 `cloud_redaction_preset`。

**修后行为（TestClient 实证）**：
- 默认 `GET /api/settings/privacy` → `{"cloud_redaction_enabled": false, "cloud_redaction_preset": "strict_pii"}`；
- `PUT {"cloud_redaction_enabled": true, "cloud_redaction_preset": "full_entity"}` → 返回 `full_entity`；
- 再 `PUT {"cloud_redaction_enabled": false}` → `cloud_redaction_enabled=false` 且 `cloud_redaction_preset` 仍为 `"full_entity"`（GET 同样为 `full_entity`）；
- `PUT {"cloud_redaction_enabled": true, "cloud_redaction_preset": "invalid"}` → HTTP 400。

---

### P2：细节清理

1. **`table_mode` 证据池表格触发**（`agent_loop.py`）：新增 `_TABLE_EXTS = {"csv","tsv","xlsx","xlsm"}`，`table_mode` 为关键词命中 **或** `evidence_pool` 中存在表格扩展名资产。  
   - 测试 `test_table_mode_enabled_when_evidence_contains_csv`：证据池项 `ext="csv"`、问题为普通文案“请帮我查看这个文件内容”（不含表格关键词）；模型调用 `inspect_table` 时首个步骤 `tool == "inspect_table"` 且摘要不再出现“工具不在白名单”（说明表格工具已按需注入）。
2. **`mcp_client._scrub_secrets` 死代码修复**（`mcp_client.py`）：字典分支改为 `{_walk(str(k)): _walk(v) for k, v in item.items()}`，key 与 value 均递归脱敏；工具返回 `{secret: "value"}` 或嵌套 key 含 secret 时，回显 JSON 中 `raw_secret not in str(result)` 且出现 `[redacted]`。
3. **MCP 路由服务端 `local_only` 复核**（`router.py`）：`POST /mcp/tools/{tool_name}/invoke` 现在对请求体 `project_id` / `source_id` 调用 `privacy_gate.project_is_local_only` / `source_has_local_only_project`，取 `local_only = bool(body.get("local_only")) or server_local_only`；并加注释明确“当前为离线 Mock 阶段；未来接入真实外部 MCP Server 时必须改为服务端签发/校验 approval_id，不可信任客户端传入的 approved”。测试通过路由传 `local_only=False` + `source_id`/`project_id` 均返回 `status="blocked", reason="local_only_cloud_tool_blocked"`。

---

## 3. 新增 / 补充测试清单

- `core/tests/test_personal_agent_loop.py` 新增 4 个 `pg` 测试：
  1. `test_search_kb_and_recall_memory_filter_local_only_for_external_provider`（P0-1，含 `search_kb` 与 `recall_memory` 双路径）
  2. `test_remote_public_ollama_is_not_local_under_local_only`（P0-2，含合规 `local_fallback` 场景）
  3. `test_fast_slot_base_url_inheritance_and_key_non_leak`（P1-1，3 组继承/非继承断言）
  4. `test_initial_empty_pool_can_search_then_final_and_fails_closed_without_evidence`（P1-2，多跳成功 + fail-closed）
  5. `test_table_mode_enabled_when_evidence_contains_csv`（P2，表格证据扩展触发）
- `core/tests/test_personal_agent_mcp_hitl_redaction.py` 新增 1 个 `pg` 测试并扩展原测试：
  - `test_privacy_settings_api_exposes_and_preserves_redaction_preset`（P1-3 全链路）
  - 原 `test_mcp_registry_defaults_approval_gate_timeout_local_only_and_secret_isolation` 扩展字典 key 脱敏与路由服务端 `local_only` 复核断言（P2）。
- 定向运行结果：`test_personal_agent_loop.py` **11 passed**、`test_personal_agent_mcp_hitl_redaction.py` **3 passed**，均 `CLEANUP_OK: True`。

---

## 4. 回归门禁与清理结果

| 门禁 | 命令 / 方式 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 全量测试金字塔（UNIT + RANKING + PG_CORE） | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 28 passed（1019 deselected）；RANKING 110 passed；PG_CORE 129 passed；失败 0；`CLEANUP_OK: True` |
| 5 份冻结附件（含 15 项 grounding / 9 项 scope） | 复制 `docs/fixtures/*.py.txt` 到临时目录，`pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`，`SHIYUAN_WATCH=0`、`SHIYUAN_API_AUTH=0`、`PA_SCOPE_ISOLATED=1` | 0 | **51 passed（51/51）**；`CLEANUP_OK: True` |
| 代码卫生 | `git diff --check` | 0 | 仅 LF→CRLF 提示，无空白错误 |
| 冻结文件与包体边界 | `git status --short -- docs/fixtures docs/benchmarks/personal_agent_v0111_live_run docs/benchmarks/personal_agent_v0111_paired_pilot docs/benchmarks/personal_agent_v0111_answer_grounding_live docs/benchmarks/personal_agent_v0111_eval_cases.json core/benchmarks/personal_agent_v0111_eval.py core/benchmarks/personal_agent_v0111_guard.py core/shiyuan-core.spec desktop/package.json` | 0 | 输出为空：冻结基准/附件、打包 spec、前端依赖均未改动 |
| Schema 版本 | `core/shiyuan/db.py` / `migrations/__init__.py` | — | `SCHEMA_VERSION` 保持 **25**，迁移列表未新增/修改 |
| 临时 PG / 目录清理 | 运行器 `finally` + `%TEMP%` 复核 | — | 无 `shiyuan_*` 残留目录；`postgres` 测试进程数 0 |

---

## 5. 说明与后续

- 本次仅修改审查修复单涉及的后端文件与测试文件，未改前端类型/设置页，因此未重跑前端 Vitest/`tsc`（前一轮 M5 门禁 15 文件 / 113 passed、`tsc` rc=0 仍有效）。
- 未触发止损条件；全部 6 项均一次修复并通过定向与全量回归。
- 按施工单要求已完成并停止：不提交、不打包、不发布，等待人工复核。
