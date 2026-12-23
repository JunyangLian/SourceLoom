# Personal Agent Post-v0.12.0 · M5 验收报告（受控 MCP Client + HITL ApprovalCard + 脱敏分级）

> 日期：2026-12-23  
> 范围：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md` 第 7 节 M5.1 / M5.2 / M5.3  
> 离线验证：0 次真实模型调用、0 次外部服务连接（全部 Mock 工具 + 隔离临时 PostgreSQL 18.7）  
> 迁移版本：无新增迁移（`SCHEMA_VERSION` 保持 25）

---

## 1. 本里程碑目标与已完成项

| 编号 | 目标 | 完成情况 |
| --- | --- | --- |
| M5.1 | 受控 MCP Client 注册表 | ✅ 新增 `core/shiyuan/personal_agent/mcp_client.py`：`McpToolSpec` 显式声明 `read_only / allow_cloud / requires_approval / timeout_s`；默认未标记 `read_only=True` 强制 `requires_approval=True`；非只读工具无法通过显式 `False` 绕过审批；新增 `GET /api/personal-agent/mcp/tools` 与 `POST /api/personal-agent/mcp/tools/{tool_name}/invoke`（纯离线 Mock handler，不连接任何外部服务、不安装第三方 MCP Server） |
| M5.2 | 统一写操作 HITL 门禁 | ✅ `invoke_tool` 未批准时返回 `status="pending_approval"` 与统一 `approval` 卡片载荷（`approval_id/tool/risk/args_summary/message`），handler 0 次执行；批准后才放行；`local_only=True` 时 `allow_cloud=False` 工具硬拦截（`local_only_cloud_tool_blocked`）；超时保护返回 `status="timeout"` |
| M5.2 | 凭证隔离 | ✅ 凭证仅在工具执行边界以参数注入，工具回显结果递归脱敏（命中凭证值替换为 `[redacted]`），审批载荷剔除 `api_key/token/password/secret/authorization` 字段；凭证不进入 Prompt、审批卡或回显文本 |
| M5.2 | 前端 `ApprovalCard.tsx` | ✅ 新增统一审批卡片：展示工具名/只读或副作用徽标/参数摘要/超时说明，未批准前不触发执行回调；批准/拒绝后按钮禁用且只调用一次；新增 `ApprovalCard.test.tsx`（2 项） |
| M5.3 | 隐私脱敏精准分级 | ✅ `redaction.py` 新增 `api_key`（含 `sk-/ghp-/xox*` 与 `password=/token=` 赋值）与 `path`（Windows/Unix 绝对路径）检测器、`strict_pii` / `full_entity` 两档预设与 `apply_preset`；`strict_pii` 脱敏证件/银行卡/手机/邮箱/统一社会信用代码/护照/API Key/绝对路径且保留公司名、人名、项目名与业务术语；`full_entity` 额外启用姓名识别与用户自定义词库；`privacy_gate.DEFAULT_CLOUD_REDACTION` 保持 `{"enabled": False}`，启用时默认预设 `strict_pii`，`redact_batch_for_cloud` 按预设执行 |

---

## 2. 改动 / 新增文件清单与数据库迁移版本

**后端**
- `core/shiyuan/personal_agent/mcp_client.py`（新增）：工具注册表、声明规范化、审批门禁、local_only 拦截、线程超时、凭证注入与回显脱敏。
- `core/shiyuan/personal_agent/router.py`：新增 `/mcp/tools` 与 `/mcp/tools/{tool_name}/invoke`。
- `core/shiyuan/redaction.py`：新增 `api_key`/`path` 检测器、`STRICT_PII_DETECTORS`/`FULL_ENTITY_DETECTORS`、`REDACTION_PRESETS`、`preset_settings`、`apply_preset`。
- `core/shiyuan/privacy_gate.py`：云端脱敏策略支持 `preset`（默认 `strict_pii`），`update_cloud_redaction_policy(..., preset=...)` 向后兼容，`redact_batch_for_cloud` 按预设执行。
- `core/tests/test_personal_agent_mcp_hitl_redaction.py`（新增）：1 个 `unit`（分级脱敏）+ 1 个 `pg`（MCP 注册/审批/超时/local_only/凭证隔离/API）。
- `core/scripts/run_test_pyramid.py`：`PG_CORE_FILES` 纳入新测试文件。

**前端**
- `desktop/src/personal-agent/ApprovalCard.tsx`（新增）、`ApprovalCard.test.tsx`（新增）。
- `desktop/src/personal-agent/types.ts`、`api.ts`：`McpToolInfo/McpInvokeResult` 与 `listMcpTools/invokeMcpTool`。
- `desktop/src/personal-agent/workspace.css`：审批卡片与参数摘要样式。

**数据库迁移版本：无**（M5 不涉及 Schema 变更，`SCHEMA_VERSION` 保持 25）。

---

## 3. 依赖与包体增量声明

- 未新增任何第三方 pip / npm 依赖；未改动 `core/shiyuan-core.spec`。
- `mcp_client.py` 仅使用 Python 标准库（`concurrent.futures/dataclasses/copy/uuid`）；不包含任何外部网络客户端、不连接真实 MCP Server。
- `redaction.py` / `privacy_gate.py` 改动均为标准库正则与现有逻辑；未引入重型依赖；177 MB 零重依赖红线保持。

---

## 4. 测试矩阵

| 门禁 | 命令 | 退出码 | 通过 / 失败 / 跳过 | 备注 |
| --- | --- | --- | --- | --- |
| 测试金字塔 · 全量 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 28 passed（1013 deselected）；RANKING 110 passed；PG_CORE 123 passed；失败 0 | `CLEANUP_OK: True` |
| 冻结附件（5 份） | 临时目录复制 `docs/fixtures/*.py.txt` 后 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`PA_SCOPE_ISOLATED=1`） | 0 | 51 passed | `CLEANUP_OK: True` |
| 前端 Vitest | `npm test -- --run`（`desktop/`） | 0 | 15 个测试文件 / 113 passed | 含 `ApprovalCard.test.tsx` 2 项 |
| 前端类型检查 | `npx tsc --noEmit`（`desktop/`） | 0 | — | 无类型错误 |
| 代码卫生 | `git diff --check` | 0 | — | 仅 LF→CRLF 提示，无空白错误 |
| 临时 PG / 目录清理 | 运行器 `finally` + 临时目录复核 | — | — | `CLEANUP_OK: True`，无 `shiyuan_*` 残留 |

---

## 5. 修前 vs 修后真实返回对比案例

### 案例 1：写操作 HITL 门禁与凭证隔离（Mock MCP 工具）

**修前（M4 结束时）**
- 无 MCP Client 注册表与统一审批门禁；任何工具调用无法声明 `read_only/allow_cloud/requires_approval/timeout_s`，也无凭证回显脱敏。

**修后（M5）真实返回**
```json
{
  "pending": {
    "executed": false,
    "status": "pending_approval",
    "tool": "write_calendar",
    "approval": {
      "approval_id": "paapproval_f8bae3b629d5",
      "tool": "write_calendar",
      "server": "local-mock",
      "read_only": false,
      "allow_cloud": true,
      "requires_approval": true,
      "timeout_s": 30,
      "risk": "side_effect",
      "args_summary": {"title": "项目评审"},
      "message": "即将执行工具「write_calendar」，请确认是否批准。"
    }
  },
  "approved": {
    "executed": true,
    "status": "ok",
    "tool": "write_calendar",
    "result": {"saved": true, "echo": "[redacted]"}
  },
  "handler_calls": 1
}
```
- 未批准前 handler 0 次执行；批准后仅执行 1 次；注入的 `sk-mcp-secret-999999` 不出现在返回 JSON 任何位置，工具回显被替换为 `[redacted]`。
- 额外断言：`allow_cloud=False` 工具在 `local_only=True` 下返回 `status="blocked", reason="local_only_cloud_tool_blocked"` 且 handler 0 次调用；`slow_tool` 超过 1 秒返回 `status="timeout"`。

### 案例 2：`strict_pii` 零语义损 vs `full_entity` 高敏分享档

原文：`远帆科技有限公司 联系人：张三 星桥研究；身份证 11010519491231002X，手机 13800138000，API Key: sk-test-abcdef123456，路径 C:\Users\alice\secret.docx`

**修前（M4 结束时）**
- 默认 `detectors.name=True`，开启云端脱敏会把公司名/人名/项目名与业务术语一起替换，破坏共指与语义；`DEFAULT_CLOUD_REDACTION={"enabled": False}`。

**修后（M5）真实返回**
```json
{
  "default_cloud_redaction_enabled": false,
  "strict_pii": "远帆科技有限公司 联系人：张三 星桥研究；身份证 【身份证1】，手机 【手机号1】，API Key: 【密钥1】，路径 【路径1】",
  "full_entity": "【公司1】 联系人：【姓名1】 【项目1】；身份证 【身份证1】，手机 【手机号1】，API Key: 【密钥1】，路径 【路径1】"
}
```
- `strict_pii` 准确脱敏身份证/手机/API Key/绝对路径，同时完整保留 `远帆科技有限公司`、`张三`、`星桥研究`；`full_entity` 额外按自定义词库与姓名识别脱敏公司/项目/联系人；默认云端脱敏仍关闭。
- 单测还覆盖银行卡（Luhn）、邮箱、统一社会信用代码（校验位）、护照与 Unix 绝对路径的 strict_pii 脱敏与语义保留。

---

## 6. 未完成项、已知限制与下阶段建议

- **已知限制**
  1. MCP 注册表为进程内注册 + Mock handler 验证；尚未实现真实外部 MCP Server 的传输层连接（按施工单要求严格保持离线，不安装第三方 MCP Server）。
  2. `full_entity` 的人名识别沿用既有标签/称谓/jieba 词性策略，脱离上下文单独出现的姓名仍可能漏检，可用自定义词库补充。
  3. `ApprovalCard` 目前为可复用组件与后端审批载荷契约，尚未在所有未来外部写工具页面逐一挂载（当前无真实外部写工具）。
  4. 云端脱敏预设切换目前通过 `update_cloud_redaction_policy(..., preset=...)` 与 `load_cloud_redaction_policy()["preset"]` 提供，前端设置页未新增预设选择控件。
- **下阶段建议**
  - 等待人工审查 M1–M5 全部报告与汇总报告；在真实授权评测前保持 `DEFAULT_CLOUD_REDACTION={"enabled": False}` 与 `SHIYUAN_PA_AGENT_LOOP=auto` 默认值。
