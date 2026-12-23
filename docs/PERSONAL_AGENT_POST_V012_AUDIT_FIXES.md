# 拾源（SourceLoom）Post-v0.12.0 独立代码审查修复单（Antigravity → Trae）

> 给 Trae。本单是针对 M1–M5 过夜交付（`docs/benchmarks/personal_agent_post_v012_summary.md`）的**独立代码审查修复单**。共定位出 **6 项真实问题**（2 项 P0 隐私/安全漏洞、3 项 P1 功能 Bug、1 项 P2 细节清理）。
>
> **执行边界**：全程纯离线（**0 次真实模型调用**）、**0 新增依赖**、**不变更数据库 Schema 版本（保持 v25）**、不修改冻结基准与附件、不提交、不打包、不发布。修复并跑通全量离线回归、落盘验收报告后停止等待复核。

---

## 1. 修复总览

| 编号 | 级别 | 文件与位置 | 一句话问题 |
| --- | --- | --- | --- |
| P0-1 | P0 | `core/shiyuan/personal_agent/agent_loop.py`（L231–L287, L386–L428） | 多跳 `search_kb` / `recall_memory` 未做 `local_only` 资产过滤，可能把涉密片段发给云端模型 |
| P0-2 | P0 | `core/shiyuan/intelligence.py`（L139–L143）、`core/shiyuan/privacy_gate.py`（L159, L199） | 公网 URL 的 `provider="ollama"` 在 `local_only` 下被误判为可用本地模型 |
| P1-1 | P1 | `core/shiyuan/model_settings.py`（L142–L162） | `fast` 槽位留空 `fast_base_url` 时丢掉了主模型网关地址 |
| P1-2 | P1 | `core/shiyuan/personal_agent/agent_loop.py`（L633–L634）及 `conversations.py` 调用处 | 首轮 0 命中时 `agent_loop` 直接退出，无法触发多跳补搜 |
| P1-3 | P1 | `core/shiyuan/api.py`（L1990–L2005）、`core/shiyuan/privacy_gate.py`（L43–L58） | `/api/settings/privacy` 未透出 `cloud_redaction_preset`，且未传 `preset` 时会重置回 `strict_pii` |
| P2 | P2 | `core/shiyuan/personal_agent/agent_loop.py`（L650）、`mcp_client.py`（L120）、`router.py`（L376–L390） | 表格工具按命中资产触发；修复 `_scrub_secrets` 死代码；MCP 路由补充服务端 `local_only` 复核 |

---

## 2. 逐项精确修复要求

### P0-1：多跳 `search_kb` 存在 `local_only` 云端泄漏缺口

- **文件**：`core/shiyuan/personal_agent/agent_loop.py`
  - 重点位置：`_tool_search_kb`（L231–L287）、`_tool_recall_memory`（L386–L428）
  - 顺带核对：`_tool_read_chunk_window`、`_tool_compare_versions`、`_tool_inspect_table`、`_tool_aggregate_table`（确保只能操作已通过过滤的 `state.evidence_pool` / `state.allowed_chunks`）
- **根因**：  
  用户全局提问（`turn_source_id=None`）且首轮检索未命中涉密文件时，`state.auth["provider"] == intelligence.EXTERNAL`；进入循环后，第 2 轮模型调用 `search_kb` 搜到隶属活跃 `local_only` 项目的文档时，`_tool_search_kb` 未调用 `privacy_gate.local_only_asset_ids(...)` 过滤，导致涉密片段 `snippet[:280]` 直接进入 `state.transcript` 并在下一轮发给云端模型。
- **精确修复**：
  1. 在 `_tool_search_kb` 中，当 `state.auth.get("provider") == intelligence.EXTERNAL` 时：
     - 若模型传入了 `source_id`，先校验 `privacy_gate.source_has_local_only_project(state.conn, effective_source)`；若为 `True`，直接拒绝返回 `{"error": "local_only_blocked"}` 并记入 `state.excluded_sources`；
     - 拿到检索 `items` 后，提取 `[it.get("ref", {}).get("asset_id") for it in items]` 调用 `privacy_gate.local_only_asset_ids(state.conn, ...)`；
     - 将所有命中的 `local_only` 资产从 `items` 中**彻底剔除**，绝不加入 `state.evidence_pool`、`state.allowed_chunks` 或返回给模型的 `payload["items"]`，并往 `state.excluded_sources` 追加脱敏记录：
       ```python
       {"name": str(it.get("name") or "受限资料"), "reason": "local_only_blocked", "state": "blocked"}
       ```
       （按名称+原因去重，不要包含磁盘路径或正文摘录）。
  2. 在 `_tool_recall_memory` 中，当 `state.auth.get("provider") == intelligence.EXTERNAL` 时：
     - 若记忆的来源绑定（`pa_memory_sources` 或返回对象携带的 `sources` / `refs`）关联到活跃 `local_only` 项目或资产，跳过该记忆并记入 `state.excluded_sources`，绝不把正文塞回云端 `transcript`。
- **必补测试**（`core/tests/test_personal_agent_loop.py`）：
  - 构造全局库含 1 个常规项目 + 1 个 `local_only` 项目（各 1 份不同关键词文档），会话授权 `EXTERNAL`；
  - Mock 模型第 1 轮调用 `search_kb` 搜 `local_only` 文档关键词；
  - 断言：工具返回的 `payload["items"]` 与下一轮发给模型的 `untrusted_blocks` 中**完全不包含**该 `local_only` 资产的文本与 `asset_id`，`state.evidence_pool` 不含该资产，`state.excluded_sources` 存在 `reason == "local_only_blocked"` 的记录。
  - 若记忆来源绑定 `local_only` 资产，断言 `EXTERNAL` 模式下 `_tool_recall_memory` 同样拦截。

---

### P0-2：远端公网 Ollama 绕过 `local_only` 检查

- **文件**：
  - `core/shiyuan/model_settings.py`
  - `core/shiyuan/intelligence.py`（`_local_available` L139–L143、`_ollama_available` L91–L94）
  - `core/shiyuan/privacy_gate.py`（`authorize_model` L159 与 L199）
- **根因**：  
  `_local_available()` 只检查了 `settings.get("provider") == "ollama" and settings.get("model")`，没有检查 `base_url` 是否为本机回环地址或已显式开启 `allow_lan_local` 的私网地址。当用户把 `provider="ollama"` 指向公网 URL（如 `https://remote-ollama.example.com`）时，`_configured_kind()` 会正确判为 `EXTERNAL`，但在 `local_only` 项目下 `resolve()` 调 `_local_available()` 却误返回 `True`，导致云端公网 Ollama 被误放行为 `LOCAL`！`privacy_gate.py` L159 和 L199 也存在同样的漏检。
- **精确修复**：
  1. 在 `core/shiyuan/model_settings.py` 新增统一判定函数：
     ```python
     def is_local_ollama(settings: dict) -> bool:
         """只有未填 base_url 或满足本机/私网白名单约束的 Ollama 才可视为本地模型。"""
         if settings.get("provider") != "ollama" or not str(settings.get("model") or "").strip():
             return False
         base_url = str(settings.get("base_url") or "").strip()
         if not base_url:
             return True
         return is_local_url(base_url, allow_lan=bool(settings.get("allow_lan_local")))
     ```
  2. 在 `intelligence._local_available`、`intelligence._ollama_available`、`privacy_gate.authorize_model`（L159、L199）统一改用 `model_settings.is_local_ollama(...)`。
- **必补测试**（`core/tests/test_personal_agent_loop.py`）：
  - 主配置 `provider="ollama"`, `base_url="https://remote-ollama.example.com"`, `model="qwen"`, `allow_cloud=True`, `allow_lan_local=False`, `local_fallback_enabled=False`；
  - 在 `local_only` 项目下断言 `intelligence.resolve(...)`、`intelligence.mode(...)`、`privacy_gate.authorize_model(...)` 均返回 `allowed=False, provider="none", reason="project_local_only"`；
  - 若额外配置了合规的 `local_fallback` 槽位（`http://127.0.0.1:11434`），则允许回退到 `local_fallback` 槽位。

---

### P1-1：`fast` 槽位留空 `fast_base_url` 时丢掉主网关地址

- **文件**：`core/shiyuan/model_settings.py`（`load_slot_settings`，L142–L162）
- **根因**：  
  L158 在 `fast_base_url` 留空时继承了 `main_key`，但 L156 写成了 `"base_url": settings.get("fast_base_url") or ""`，把主模型的 `base_url`（如 DeepSeek/Kimi 兼容网关）清空了，导致实际请求打错端点。
- **精确修复**：
  ```python
  fast_provider = settings.get("fast_provider") or "openai"
  fast_base_url = settings.get("fast_base_url") or ""
  same_provider = fast_provider == settings.get("provider")
  inherit_main_endpoint = (not fast_base_url) and same_provider
  fast = dict(settings)
  fast.update({
      "provider": fast_provider,
      "base_url": settings.get("base_url") or "" if inherit_main_endpoint else fast_base_url,
      "model": settings.get("fast_model") or "",
      "api_key": settings.get("fast_api_key") or (main_key if inherit_main_endpoint else ""),
      "tier": "fast",
      "fast_fallback_to_main": False,
  })
  ```
  （当 `fast_base_url` 显式填写，或 `fast_provider != main_provider` 时，绝不错误继承主网关地址或主 `api_key`。）
- **必补测试**（`core/tests/test_personal_agent_loop.py`）：
  1. 主配置 `provider="openai"`, `base_url="https://api.deepseek.com/v1"`, `api_key="sk-main"`, `fast_enabled=True`, `fast_provider="openai"`, `fast_model="deepseek-chat"`, `fast_base_url=""`, `fast_api_key=""` → 断言 `load_slot_settings(conn, "fast")` 返回 `base_url == "https://api.deepseek.com/v1"` 且 `api_key == "sk-main"`；
  2. 当 `fast_base_url="https://api.moonshot.cn/v1"` 且 `fast_api_key=""` 时 → 断言 `base_url == "https://api.moonshot.cn/v1"` 且 `api_key == ""`（不泄漏 `sk-main`）；
  3. 当 `fast_provider="ollama"` 且 `fast_base_url=""`（主槽位是 `openai`）时 → 断言不继承 `openai` 的 `base_url` 和 `api_key`。

---

### P1-2：首轮 0 命中时 `agent_loop` 直接退出，浪费多跳补搜能力

- **文件**：
  - `core/shiyuan/personal_agent/agent_loop.py`（`run`，L633–L634 及 `loop_context`）
  - `core/shiyuan/personal_agent/conversations.py`（检查 L822 调用处是否在外层挡掉了空 `evidence_pool`）
- **根因**：  
  `if not state.evidence_pool: return {"ok": False, "reason": "no_evidence_pool"}` 直接阻断了模型调用 `search_kb` 换词补搜的机会，让 `tools-in-a-loop` 在用户口语化提问时失去核心价值。
- **精确修复**：
  1. 移除 `agent_loop.run()` 中的 `if not state.evidence_pool:` 早退；
  2. 在 `loop_context` 中增加提示字段（如 `"initial_evidence_empty": len(state.evidence_pool) == 0`），当初始为空时提示模型可先调用 `search_kb`（换关键词）或 `recall_memory` 查证；
  3. **严守原有 fail-closed 终审防线**：若多轮结束仍无任何有效证据且模型未声明 `insufficient_evidence=True`，或主张核验未通过，仍返回 `ok=False` 安全回退本地确定性交付。
- **必补测试**（`core/tests/test_personal_agent_loop.py`）：
  - 初始 `evidence_pool=[]`，Mock 模型第 1 轮调用 `search_kb` 命中真实库内文档 `E1`，第 2 轮返回带合法 `claims` 的 `final` → 断言 `ok=True` 且正确引用 `E1`；
  - 初始 `evidence_pool=[]`，Mock 模型直接返回声称无依据之外的断言（无 `E#` 且 `insufficient_evidence=False`）→ 断言 fail-closed 返回 `ok=False`。

---

### P1-3：`/api/settings/privacy` 接口透出并保留脱敏预设 `preset`

- **文件**：
  - `core/shiyuan/privacy_gate.py`（`update_cloud_redaction_policy`，L43–L58）
  - `core/shiyuan/api.py`（`PrivacySettingsPayload` 与 `GET/PUT /api/settings/privacy`，L1990–L2005）
- **根因**：
  1. `privacy_gate.update_cloud_redaction_policy(conn, enabled, preset=None)` 在 `preset is None` 时强制写 `"strict_pii"`，会把用户已存的 `"full_entity"` 意外重置；
  2. `api.py` 的 `GET/PUT /api/settings/privacy` 只透出 `cloud_redaction_enabled`，未透出/接收 `cloud_redaction_preset`。
- **精确修复**：
  1. `privacy_gate.update_cloud_redaction_policy`：当 `preset is None` 时先调用 `load_cloud_redaction_policy(conn)` 保留已有 `preset`（默认 `"strict_pii"`）；
  2. `api.py`：
     - `PrivacySettingsPayload` 向后兼容新增 `cloud_redaction_preset: str | None = None`；
     - `GET /api/settings/privacy` 返回 `{"cloud_redaction_enabled": policy["enabled"], "cloud_redaction_preset": policy["preset"]}`；
     - `PUT /api/settings/privacy` 传入 `preset=payload.cloud_redaction_preset`，捕获 `ValueError` 返回 `HTTPException(status_code=400, detail=str(exc))`，返回值同时包含 `cloud_redaction_enabled` 和 `cloud_redaction_preset`（保留旧键向后兼容）。
- **必补测试**（`core/tests/test_personal_agent_mcp_hitl_redaction.py`）：
  - FastAPI `TestClient` 验证默认 `GET /api/settings/privacy` → `enabled=False, preset="strict_pii"`；
  - `PUT` 切换为 `enabled=True, preset="full_entity"` 后，再 `PUT` 只传 `{"cloud_redaction_enabled": false}` → 断言 `preset` 仍保持 `"full_entity"`；
  - `PUT` 传非法 `cloud_redaction_preset: "invalid"` → 断言返回 HTTP 400。

---

### P2：两处细节清理

1. **`table_mode` 触发补充**（`core/shiyuan/personal_agent/agent_loop.py`，L650）  
   将：
   ```python
   table_mode = bool(_TABLE_CONTEXT_RE.search(str(message or "")))
   ```
   扩展为命中关键词 **或** 证据池中已包含表格文件：
   ```python
   _TABLE_EXTS = {"csv", "tsv", "xlsx", "xlsm"}
   table_mode = bool(_TABLE_CONTEXT_RE.search(str(message or ""))) or any(
       str(it.get("ext") or "").lower().lstrip(".") in _TABLE_EXTS
       for it in state.evidence_pool
   )
   ```
2. **`mcp_client._scrub_secrets` 死代码修复与路由服务端复核**  
   - `core/shiyuan/personal_agent/mcp_client.py`（L118–L122）：修复无效判断 `any(str(v) == str(k) for v in [])`，改为：
     ```python
     if isinstance(item, dict):
         return {_walk(str(k)): _walk(v) for k, v in item.items()}
     ```
     确保字典 **key** 中如果意外带入 secret 同样会被替换为 `"[redacted]"`，并在 `test_personal_agent_mcp_hitl_redaction.py` 补断言。
   - `core/shiyuan/personal_agent/router.py`（L376–L390）：在 `invoke_mcp_tool_route` 中补上服务端 `local_only` 复核（若请求体含 `project_id` 或 `source_id`，调用 `privacy_gate.project_is_local_only` / `source_has_local_only_project`，取 `local_only = bool(body.get("local_only")) or server_local_only`），并在注释中明确标注“当前为离线 Mock 阶段；未来接入真实外部 MCP Server 时必须改为服务端签发/校验 `approval_id`，不可信任客户端传入的 `approved`”。

---

## 3. 回归门禁与验收报告要求

按 Windows PowerShell 5.1 规范执行（无 `&&`/`||`，`SHIYUAN_DATABASE_URL`，`pg_ctl` 必用 `DEVNULL`）：

```powershell
# 1. 全量测试金字塔（含新增单测与 PG 集成测试）
python -B core/scripts/run_test_pyramid.py --tier all

# 2. 若改动了前端类型或设置页，补跑前端测试与 tsc
# Push-Location desktop; npm test -- --run; npx tsc --noEmit; Pop-Location

# 3. 卫生检查
git diff --check
git status --short -- docs/fixtures docs/benchmarks/personal_agent_v0111_live_run docs/benchmarks/personal_agent_v0111_paired_pilot docs/benchmarks/personal_agent_v0111_answer_grounding_live docs/benchmarks/personal_agent_v0111_eval_cases.json core/benchmarks/personal_agent_v0111_eval.py core/benchmarks/personal_agent_v0111_guard.py core/shiyuan-core.spec desktop/package.json
```

- 必跑 **5 份冻结附件**（复制到临时目录、`PA_SCOPE_ISOLATED=1`、`pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`），确认 **51/51 全绿**。
- 确认临时 PG 实例与 `%TEMP%` 下的 `shiyuan_*` 目录全部清理（`CLEANUP_OK: True`）。
- 输出验收报告：`docs/benchmarks/personal_agent_post_v012_audit_fixes.md`（含 6 项逐条修前/修后证据、新增测试清单、完整测试退出码与通过数）。
- 完成后**停止**，不提交、不打包、不发布。若同一问题修复 2 轮仍未过关，立即止损并如实汇报现场。
