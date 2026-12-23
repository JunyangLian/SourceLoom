# Personal Agent Post-v0.12.0 · M4 验收报告（只读 Routines + 零重依赖表格计算 + Studio 导出）

> 日期：2026-12-23  
> 范围：`docs/PERSONAL_AGENT_POST_V012_ANTIGRAVITY.md` 第 6 节 M4.1 / M4.2 / M4.3  
> 离线验证：0 次真实模型调用（Fake Provider + 隔离临时 PostgreSQL 18.7）  
> 迁移版本：**v25**（`SCHEMA_VERSION = 25`，`pa_followups` 增量列）

---

## 1. 本里程碑目标与已完成项

| 编号 | 目标 | 完成情况 |
| --- | --- | --- |
| M4.1 | Migration v25 与只读 Routines | ✅ `pa_followups` 增量添加 `routine_kind/schedule_cron/last_digest_at` 与 `idx_pa_followups_routine`；新增 `routines.py`：3 类只读模板（新文件冲突巡检 / 期限到期巡检 / 每周变更简报）、候选提醒卡（`read_only=True`）、真实 `E#` 引用 |
| M4.1 | 依赖撤出自动撤回 + fast 槽位约束 | ✅ `verify_routine_cards` 复用实时核验，来源撤出/换版后卡片状态转 `invalidated` 并提示“来源已变化，已撤回提醒”；`enhance_with_fast_model` 先过 `usage_ledger.check_budget` 与 `privacy_gate`，`local_only` 且无本地槽位时硬拦截、0 次云端调用，自动退回纯规则 |
| M4.1 | 路由 | ✅ 新增 `GET /api/personal-agent/followups/routines`、`POST /api/personal-agent/followups/routines/run` |
| M4.2 | `table_calc.py` 零重依赖 | ✅ 新增纯 Python 表格计算模块：`inspect_table` / `aggregate_table`；仅标准库 + 内置 `openpyxl`；支持 `sum/avg/min/max/count/median/diff/ratio`、`group_by`、`filters`；金额/均值/差值全程 `Decimal`；10 秒超时、最大行数/文件体积护栏；返回 `{asset_id, doc_name, sheet, row_range, expression, expression_hash, value, sample_rows}` |
| M4.2 | 接入 `agent_loop`（按需注入） | ✅ 仅在问题命中 CSV/XLSX/表格/汇总/均值/同比等上下文时注入 `inspect_table`/`aggregate_table` 工具说明与白名单；工具只能读取本轮证据池内 `asset_id`，越权返回 `asset_not_authorized` |
| M4.3 | `artifacts.py` 成品导出 | ✅ 新增 `POST /api/personal-agent/conversations/{id}/messages/{message_id}/export-artifact`，支持 `comparison_xlsx`（冻结首行、列宽、状态配色、生成摘要 Sheet）、`comparison_md`、`timeline_md`、`brief_html`（完全自包含、零外链/零脚本、全文本 HTML 转义、折叠引用与页码索引） |
| M4.3 | 前端 `ArtifactDrawer.tsx` | ✅ 新增抽屉组件：4 种格式切换、生成预览、Excel 工作簿说明、保存文件；`ConversationPanel` 每条有效回答操作栏新增“导出成品”；新增 `ArtifactDrawer.test.tsx` |

---

## 2. 改动 / 新增文件清单与数据库迁移版本

**后端**
- `core/shiyuan/db.py`：`SCHEMA_VERSION = 25`。
- `core/shiyuan/migrations/__init__.py`：新增 `_MIGRATION_0025_SQL` 与 `Migration(version=25, name="0025_pa_routines_extension")`。
- `core/shiyuan/personal_agent/routines.py`（新增）：只读巡检模板、冲突巡检、到期巡检、周报、失效撤回、fast 槽位增强护栏。
- `core/shiyuan/personal_agent/table_calc.py`（新增）：零重依赖表格检查与聚合（Decimal + 护栏）。
- `core/shiyuan/personal_agent/artifacts.py`（新增）：4 种成品导出构建器。
- `core/shiyuan/personal_agent/agent_loop.py`：表格工具按需注入与证据池资产校验。
- `core/shiyuan/personal_agent/skills.py`：工具白名单兼容可选表格只读工具。
- `core/shiyuan/personal_agent/router.py`：Routines 与 `export-artifact` 路由。
- `core/tests/test_personal_agent_table_calc_and_artifacts.py`（新增）：1 个 `unit` + 3 个 `pg` 用例。
- `core/scripts/run_test_pyramid.py`：`PG_CORE_FILES` 纳入新测试文件。

**前端**
- `desktop/src/personal-agent/ArtifactDrawer.tsx`（新增）、`ArtifactDrawer.test.tsx`（新增）。
- `desktop/src/personal-agent/ConversationPanel.tsx`：回答操作栏“导出成品”入口与抽屉挂载。
- `desktop/src/personal-agent/types.ts`、`api.ts`：成品导出与 Routines 类型/接口。
- `desktop/src/personal-agent/workspace.css`：抽屉、格式切换与预览样式。

**数据库迁移版本：v25（`0025_pa_routines_extension`，仅增量列/索引，无破坏性改动）**。

---

## 3. 依赖与包体增量声明

- 未新增任何第三方 pip / npm 依赖；未改动 `core/shiyuan-core.spec`。
- `table_calc.py` 仅使用标准库（`csv/decimal/statistics/hashlib/json/io/time/pathlib`）与安装包已内置的 `openpyxl`；静态检查确认无 `pandas/duckdb/scipy/subprocess/socket/urllib/requests` 导入、无 `eval(`/`exec(`。
- `artifacts.py` 复用内置 `openpyxl` 与标准库 `html/base64/io`；无新增依赖；177 MB 零重依赖红线保持。

---

## 4. 测试矩阵

| 门禁 | 命令 | 退出码 | 通过 / 失败 / 跳过 | 备注 |
| --- | --- | --- | --- | --- |
| 测试金字塔 · 全量 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | UNIT 27 passed（1012 deselected）；RANKING 110 passed；PG_CORE 121 passed；失败 0 | `CLEANUP_OK: True` |
| 冻结附件（5 份） | 临时目录复制 `docs/fixtures/*.py.txt` 后 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider`（`PA_SCOPE_ISOLATED=1`） | 0 | 51 passed | `CLEANUP_OK: True` |
| 前端 Vitest | `npm test -- --run`（`desktop/`） | 0 | 14 个测试文件 / 111 passed | 含 `ArtifactDrawer.test.tsx` |
| 前端类型检查 | `npx tsc --noEmit`（`desktop/`） | 0 | — | 无类型错误 |
| 代码卫生 | `git diff --check` | 0 | — | 仅 LF→CRLF 提示，无空白错误 |
| 临时 PG / 目录清理 | 运行器 `finally` + 临时目录复核 | — | — | `CLEANUP_OK: True`，无 `shiyuan_*` 残留 |

---

## 5. 修前 vs 修后真实返回对比案例

### 案例 1：CSV 表格精确汇总（`Decimal`）与护栏

**修前（M3 结束时）**
- 无 `table_calc.py`，无法对 CSV/XLSX 做受控聚合；模型只能凭原文摘录口算，存在金额精度与篡改风险。

**修后（M4）真实返回**
```json
{
  "inspect": {
    "headers": ["部门", "金额", "季度"],
    "columns": [
      {"name": "部门", "inferred_type": "text"},
      {"name": "金额", "inferred_type": "number"},
      {"name": "季度", "inferred_type": "text"}
    ],
    "total_rows": 3
  },
  "aggregate_grouped": {
    "expression": "sum(金额) GROUP BY 部门",
    "expression_hash": "fb74d4f40a36ebc54914f4d398815356",
    "value": null,
    "groups": [
      {"key": "乙", "count": 1, "value": "5.55"},
      {"key": "甲", "count": 2, "value": "30.3"}
    ],
    "row_range": "2-4"
  }
}
```
- `10.10 + 20.20 = 30.3` 精确无浮点误差；非法 `op`/不存在列返回 400；`timeout_s=0` 返回 `table_timeout`；`MAX_ROWS` 保护触发 `table_too_large`。

### 案例 2：Studio 成品导出（XLSX 样式 + 自包含 HTML 安全）

**修前（M3 结束时）**
- 只能返回对话文本与引用卡片，无法一键导出可汇报的表格或核查简报。

**修后（M4）真实返回**
```json
{
  "xlsx": {
    "sheets": ["对比矩阵", "生成摘要"],
    "freeze": "A2",
    "row2": [1, "正式通知.md", "现行有效", "第 1 页", "验收前不得支付任何预付款项", "E1"]
  },
  "html_chars": 1779,
  "html_has_script_tag": false,
  "html_has_external_link": false
}
```
- `comparison_xlsx` 经 `openpyxl.load_workbook` 读回校验工作表、冻结窗格与单元格内容；`brief_html` 对 `<script>alert(1)</script>` 做 HTML 转义（测试断言原样脚本标签不存在、转义实体存在），且全文无 `http://`/`https://` 外链。
- Routines 真实返回：新文件冲突巡检生成 `read_only=True` 候选卡（含 `E1` 引用）；来源撤出后再次核验转 `invalidated` 并提示“来源已变化，已撤回提醒”；`local_only` 下 fast 模型增强返回 `model_enhanced=False` 且模型传输层 0 次调用。

---

## 6. 未完成项、已知限制与下阶段建议

- **已知限制**
  1. 表格计算按当前 `asset_locations` 指向的源文件读取（CSV/XLSX），暂不支持旧版 `.xls` 或加密工作簿。
  2. `table_calc` 结果以工具结果进入回路上下文，数值篡改仍由 `verification.py` 的原文数值核验兜底；未把计算结果伪造成原文证据窗口。
  3. Routines 目前以只读扫描 + 候选提醒卡 API 为主，`FollowupsPanel` 尚未新增独立巡检卡片列表（沿用既有角标/跟进面板）。
  4. `timeline_md` 时间线以消息创建时间与引用为主，未追溯跨会话完整版本历史。
- **下阶段建议**
  - 按施工单进入 **M5**：受控 MCP Client 注册表 + 统一 `ApprovalCard` HITL 门禁 + `strict_pii/full_entity` 脱敏分级（纯离线 Mock 验证），完成后输出 `m5.md` 与 `summary.md`。
