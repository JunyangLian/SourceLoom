# 拾源（SourceLoom）Post-v0.12.0 浏览器端到端真机联调施工单（Antigravity → Trae）

> 给 Trae。M1–M5 与 6 项独立代码审查修复均已通过离线单测与测试金字塔。本单目标是在**完全隔离的本地环境**下拉起真实后端 FastAPI + PostgreSQL 18.7 + 前端 Vite，完成 **7 项浏览器端到端真机联调**，发现并就地修复真实的 UI/API 接线、交互、渲染或脱敏展示问题。
>
> **执行边界**：**0 次真实外部大模型 API 调用**（如需测多步回路与用量底栏，只允许启本机 `127.0.0.1` Mock HTTP Stub）、**0 新增依赖**（严禁改 `desktop/package.json` 或 `core/pyproject.toml`）、**不变更数据库 Schema（保持 v25）**、不修改冻结基准与附件、不提交、不打包、不发布。

---

## 1. 目标与通用验收红线

1. **浏览器工具**：可使用本机已有的 Chromium / Playwright / 内置浏览器工具；禁止为了联调往项目依赖里安装新包。
2. **全程零错标准**：
   - Browser Console：**0 个未捕获异常**（无 `Uncaught TypeError` / `Unhandled Promise Rejection` / React ErrorBoundary 报错）；
   - Network：**0 个意外 HTTP 500**；
   - 页面文本安全：**绝不暴露**完整磁盘绝对路径（如 `C:\`、`D:\`）、SQL、异常堆栈或 API Key 明文。
3. **隔离环境**：临时 PG 18.7 随机端口 + 临时 `SHIYUAN_HOME` + 临时测试语料目录，严禁触碰用户真实个人库与默认 `%LOCALAPPDATA%\ShiyuanData`。
4. **收口清理**：联调结束后必须停止 Vite、uvicorn、本地 Mock Stub 与临时 PG 18.7 进程，释放端口 `1420` / `8737`，删除全部临时目录并确认 `CLEANUP_OK: True`。

---

## 2. 隔离联调环境启动指引（Windows PowerShell 5.1）

注意：Windows PowerShell 5.1 **不支持 `&&`/`||`**，请用 `;` 并检查 `$LASTEXITCODE`；启动临时 `pg_ctl.exe start` 时**必须**传 `stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL` 防句柄挂死；数据库连接环境变量名必须是 **`SHIYUAN_DATABASE_URL`**。

### 2.1 端口与代理（依据 `desktop/vite.config.ts`）
- 后端 FastAPI：`http://127.0.0.1:8737`（`python -B -m uvicorn shiyuan.api:app --host 127.0.0.1 --port 8737`）
- 前端 Vite：`http://127.0.0.1:1420`（`Push-Location desktop; npm run dev; Pop-Location`，已配置将 `/api` 自动代理到 `http://127.0.0.1:8737`）

### 2.2 环境变量模板
```powershell
$env:SHIYUAN_DATABASE_URL = 'postgresql://postgres@127.0.0.1:<RANDOM_PORT>/postgres'
$env:SHIYUAN_HOME = '<TEMP_TRIAL_ROOT>\home'
$env:SHIYUAN_WATCH = '0'
$env:SHIYUAN_API_AUTH = '0'
$env:SHIYUAN_PA_AGENT_LOOP = 'auto'   # E2E-7 时切为 'on' 重启后端
$env:PYTHONPATH = (Resolve-Path 'core').Path
```

### 2.3 最小联调测试语料（写入 `<TEMP_TRIAL_ROOT>\corpus\` 并通过 API 入库索引）
1. **常规库（默认项目）**：
   - `远帆采购第一批正式规定.md`：包含明确条款、数值（如 `先验收再付款，账期 30 天，质保金 5%`）与多段内容（超过 350 字，便于验证原文高亮定位）；
   - `远帆采购第一批讨论稿.md`：开头明确写“讨论稿（尚未批准）”，内容与正式规定存在待定表述（用于验证 `TurnTraceCard` 的“已排除资料与原因”展示）；
   - `采购明细.csv`：包含 `批次,类目,金额` 列与至少 4 行数值（用于验证表格上下文与计算）；
2. **保密库（新建并绑定活跃 `local_only` 项目）**：
   - `内部核心参数.md`：含唯一标记词（如 `绝密代号青鸾`），用于验证不向 Mock 外部端点泄漏且有拦截记录。

---

## 3. 七项浏览器端到端联调清单（逐项核对 DOM、Network、Console）

### E2E-1：设置页双模型、私有兜底与云端脱敏预设
- **页面**：`SettingsView`（`desktop/src/views/SettingsView.tsx`）
- **操作与验收**：
  1. 展开“高级：快速子模型与私有兜底槽位”；
  2. 勾选 `fast_enabled`，填写 `fast_base_url`、`fast_model` 与一个测试 `fast_api_key`；勾选 `local_fallback_enabled`，填写 `local_fallback_base_url=http://127.0.0.1:11434`、`local_fallback_model=qwen-local`、`allow_lan_local`；
  3. 点击保存 → 验证 `PUT /api/settings/answer` 返回 200；**刷新页面**，验证上述开关与文本值正确回显，且 `fast_api_key` 输入框为空、`placeholder` 提示已保存（不明文回传 Key）。
  4. **顺手检查 P1-3 接线**：查看“隐私与云端脱敏”区域。如果前端尚未暴露 `cloud_redaction_preset`（`strict_pii` / `full_entity`），请**顺手补齐轻量下拉选择器并同步 `desktop/src/api.ts`**（仅在开启云端脱敏时可切换，默认 `strict_pii`，并附简短说明：`strict_pii` 仅脱敏证件/手机/邮箱/卡号/密钥/本机路径且不毁语义；`full_entity` 额外脱敏人名与自定义词库），补 Vitest 测试并在浏览器验证切换保存刷新后回显正确。

### E2E-2：对话查证与过程核验工作单（`TurnTraceCard`）
- **页面**：`ConversationPanel` + `TurnTraceCard`
- **操作与验收**：
  1. 新建对话，提问：`远帆采购第一批的现行付款规定是什么？讨论稿能作为正式依据吗？`
  2. 验证回答正常渲染，回答顶部出现**默认折叠**的 `TurnTraceCard` 摘要行（如 `检索 N 份文档 · 排除 M 份草稿 · 采纳 K 条记忆 · 核验 X/Y 通过 ▾`）；
  3. 点击展开 → 验证触发 `GET /api/personal-agent/conversations/{id}/messages/{message_id}/trace` 返回 200；
  4. 核对 4 个区块（检索与工具步骤、已排除资料与原因、记忆采纳明细、证据核验状态）显示清晰、无遮挡、无溢出，且 DOM 文本中**不存在** `C:\` / `D:\` / `<TEMP_TRIAL_ROOT>` / SQL 语句。
  5. 刷新页面再次打开该对话，验证历史回放后 `TurnTraceCard` 仍正常显示摘要并可重新展开。

### E2E-3：NotebookLM 级行内引用 `[E#]` 原文高亮直跳
- **页面**：`ConversationPanel` → `EvidenceReview` → `DocumentPreviewModal`
- **操作与验收**：
  1. 点击回答正文中的 `[E1]` 按钮（`aria-label="跳转到原文引用 [E1]"`）；
  2. 验证预览弹窗打开，定位并高亮对应原文片段，Console 无报错；
  3. 关闭弹窗，从临时目录移走或删除该文件并触发一次重新扫描/核验，再次点击 `[E1]`；
  4. 验证界面诚实提示“来源已变更或移出，无法精确高亮”，不白屏、不崩溃。

### E2E-4：四层透明记忆与懒加载 Skills
- **页面**：`MemoryPanel` + `ConversationPanel`
- **操作与验收**：
  1. 打开记忆面板，依次切换 4 个标签页：**用户偏好**、**项目记忆**、**技能库**、**Markdown 预览**，确认无白屏、无 500、布局正常；
  2. 在“技能库”确认 3 个内置只读 Skill（`多版本差异核查`、`跨批次适用范围审计`、`资料证据清单汇总`）正常显示；新建 1 个自定义 Skill 并切换启停，刷新确认持久化；
  3. 在“Markdown 预览”确认内容正常渲染，点击“刷新”和“复制 Markdown”无报错；
  4. 回到对话输入框，输入 `/` → 确认懒加载触发 `GET /api/personal-agent/skills?include_disabled=false` 并弹出启用中的 Skill 快捷列表，点选可插入；
  5. 点击一条有效回答的“存为 Skill”按钮 → 确认提示成功并出现在技能库中。

### E2E-5：Studio 结构化成品导出（`ArtifactDrawer`）
- **页面**：`ArtifactDrawer`
- **操作与验收**：
  1. 点击一条有效回答的“导出成品”入口，确认抽屉弹出无遮挡；
  2. 依次切换 4 个格式标签并点击“生成预览”：
     - `comparison_md`（对比矩阵 Markdown）
     - `comparison_xlsx`（对比矩阵 Excel）
     - `timeline_md`（决策演进时间线）
     - `brief_html`（自包含核查简报 HTML）
  3. 验证 4 次 `POST /api/personal-agent/conversations/{id}/messages/{msg_id}/export-artifact` 均返回 HTTP 200，文本格式预览正常，Excel 格式显示工作簿就绪提示；
  4. 检查 `brief_html` 预览不含未转义 `<script>` 或外链 CDN；点击“保存文件”无 Console 错误。

### E2E-6：只读主动守护 Routines 与跟进面板
- **页面**：`FollowupsPanel` + Routines API
- **操作与验收**：
  1. 调通 `GET /api/personal-agent/followups/routines` 与 `POST /api/personal-agent/followups/routines/run`，确认均返回 HTTP 200 且 `read_only: true`；
  2. 打开前端跟进面板，确认列表、状态切换与交互无报错、无 Console 异常。

### E2E-7：本机 Mock Stub 验证 `agent_loop`、`usage_summary` 与 `plan_first` 确认流
- **准备**：启动一个纯本机 `127.0.0.1:<STUB_PORT>` 轻量 Python HTTP Mock Stub，模拟 OpenAI `/v1/chat/completions` 接口（**0 外网请求**），按请求轮次返回预设 JSON-Action：
  - 第 1 轮：返回 `{"action_type":"tool","tool":"search_kb","args":{"query":"远帆采购第一批"}}`（并另测一轮搜索 `绝密代号青鸾` 验证被 `local_only_blocked` 拦截）；
  - 第 2 轮：返回合法 `{"action_type":"final", ...}`（附带正确 `claims` 与 `usage` 字段，如 `prompt_tokens: 600, completion_tokens: 120`）。
- 以 `SHIYUAN_PA_AGENT_LOOP=on` 重启后端，将设置页主模型指向该本机回环 Stub。
- **验收**：
  1. 发送对话问题 → 验证回答底栏显示 `usage_summary`（如 `2 次调用 · xxx tokens`）且点击可展开分项；
  2. 展开 `TurnTraceCard` → 验证多步 `search_kb` + `verification` 轨迹完整呈现，且发给本机 Stub 的后续请求体中**不含** `绝密代号青鸾`；
  3. 触发 `execution_mode="plan_first"`（可通过 UI 或同会话 SSE/API 验证）→ 收到 `plan_preview` 事件 → 调用 `POST .../confirm` 确认执行后正常流式完成。

---

## 4. 发现即修规范与回归门禁

- 联调过程中发现任何真实 UI/API 接线 bug、布局错位/遮挡、状态刷新丢失、Console 报错或 `SettingsView` 缺少 `cloud_redaction_preset` 选择器，**就地修复并补充对应单测**，修复后在浏览器里重新验证该 E2E 场景。
- 如有任何代码改动，必须复跑对应门禁：
  ```powershell
  # 前端测试与类型检查
  Push-Location desktop
  npm test -- --run
  npx tsc --noEmit
  Pop-Location

  # 全量测试金字塔（仅当改了后端代码时必跑）
  python -B core/scripts/run_test_pyramid.py --tier all

  # 卫生与冻结文件检查
  git diff --check
  git status --short -- docs/fixtures docs/benchmarks/personal_agent_v0111_live_run docs/benchmarks/personal_agent_v0111_paired_pilot docs/benchmarks/personal_agent_v0111_answer_grounding_live docs/benchmarks/personal_agent_v0111_eval_cases.json core/benchmarks/personal_agent_v0111_eval.py core/benchmarks/personal_agent_v0111_guard.py core/shiyuan-core.spec desktop/package.json
  ```
- 若修改了后端对话/核验逻辑，须额外复跑 5 份冻结附件（`PA_SCOPE_ISOLATED=1`），确认 **51/51 全绿**。

---

## 5. 清理、验收报告与止损条件

1. **彻底清理**：
   - 关闭 Vite（`1420`）、uvicorn（`8737`）、本机 Mock Stub 与临时 PG 18.7 进程；
   - 删除临时根目录及所有 `shiyuan_*` 残留目录，验证 `CLEANUP_OK: True`。
2. **输出验收报告**：`docs/benchmarks/personal_agent_post_v012_browser_e2e.md`，必须包含：
   - 7 项 E2E 场景逐条状态表（DOM/Network/Console 结果与关键截图或日志摘录）；
   - Console 0 报错 / Network 0 意外 500 核对结果；
   - 联调发现并修复的问题清单（修前/修后说明 + 改动文件）；
   - 复跑的回归门禁命令、退出码与通过数；
   - 端口与临时目录清理确认（`CLEANUP_OK: True`）。
3. **止损条件**：
   - 若本机完全没有可用的有头/无头浏览器自动化工具，请如实说明情况，改为执行“完整 HTTP/SSE 端到端联调脚本 + 人工浏览器点击核对清单”并写入报告，**不得伪造浏览器已点通的结论**；
   - 端口冲突无法释放、或同一问题修复 **2 轮** 仍失败时立即停下汇报现场；
   - 完成后**停止**，不提交、不打包、不发布。
