# 拾源（SourceLoom）Post-v0.12.0 浏览器端到端真机联调报告

> 执行范围：完全隔离的临时 PostgreSQL 18.7 + 临时 `SHIYUAN_HOME` + 临时语料目录，拉起本地后端 `127.0.0.1:8737` 与 Vite 前端 `127.0.0.1:1420`，按 E2E-1 → E2E-7 完成真实浏览器联调。
>
> 边界声明：**0 次真实外部大模型调用**（E2E-7 仅使用本机回环 Mock Stub）、**0 新增依赖**、**Schema 保持 v25**、未修改冻结基准与附件、未提交/未打包/未发布。

---

## 1. 联调环境摘要

| 项目 | 值 |
| --- | --- |
| 临时 PG 18.7 | `C:\ProgramData\ShiyuanPG\installation\18.7.0\bin`，临时数据目录 + 随机端口，已随收口停止并删除 |
| 临时 `SHIYUAN_HOME` | 位于临时根目录下 `home/`，已删除 |
| 后端 | `python -B -m uvicorn shiyuan.api:app --host 127.0.0.1 --port 8737`，`SHIYUAN_PA_AGENT_LOOP=on`（E2E-7 阶段） |
| 前端 | `npm run dev -- --host 127.0.0.1`，`http://127.0.0.1:1420` |
| 临时语料 | 常规库：`远帆采购第一批正式规定.md`、`远帆采购第一批讨论稿.md`（E2E-3 后移出）、`采购明细.csv`；保密库：`内部核心参数.md`，绑定活跃 `local_only` 项目 |
| 本机 Mock Stub | 临时 Python HTTP 服务（`0.0.0.0:18937`，经本机回环别名 `127.0.0.2:18937` 访问，以保持后端 `EXTERNAL` 隐私判定路径；**0 外网请求**） |
| 浏览器 | 内置 Chromium 自动化工具，真实点击、表单输入、刷新、展开与网络/Console 采集 |

---

## 2. 七项 E2E 场景逐条结果

| 场景 | 状态 | DOM / 交互验证 | Network 结果 | Console |
| --- | --- | --- | --- | --- |
| E2E-1 设置页双模型、私有兜底与云端脱敏预设 | ✅ 通过 | 展开“高级：快速子模型与私有兜底槽位”，勾选 `fast_enabled` 并填写 `fast_base_url=https://api.deepseek.com/v1`、`fast_model=kimi-k3.2-flash`、测试 `fast_api_key`；勾选 `local_fallback_enabled` 并填写 `http://127.0.0.1:11434`、`qwen-local`、`allow_lan_local`；开启云端脱敏并切换预设为 `full_entity`（附 `strict_pii` / `full_entity` 说明）；保存后刷新页面：全部开关与文本值回显，`API Key` / `快速模型 API Key` 输入框为空且 placeholder 为“已保存（留空不修改）”，脱敏预设回显 `full_entity` | `PUT /api/settings/answer` → 200；`PUT /api/settings/privacy` → 200；保存后 `GET /api/intelligence` → 200 | 0 报错 |
| E2E-2 对话查证与过程核验工作单（`TurnTraceCard`） | ✅ 通过 | 新建对话提问“远帆采购第一批的现行付款规定是什么？讨论稿能作为正式依据吗？”；回答正常渲染；顶部 `TurnTraceCard` **默认折叠**摘要：`检索 2 份文档 · 排除 0 份 · 采纳 0 条记忆 · 核验 0/0 通过 ▾`；展开后 4 区块完整渲染（检索与工具步骤 2 条：`search_kb` / `verification`；已排除资料与原因 0 条；记忆采纳明细 0 条；证据核验状态通过 0 / 拦截 0）；展开后 DOM 无 `C:\` / `D:\` / 临时根路径 / SQL 语句；刷新页面重新打开历史对话，摘要仍显示且可再次展开 | 展开触发 `GET /api/personal-agent/conversations/paconv_c3cb875abda9/messages/pamsg_d04aee8ea19d/trace` → 200；刷新后再次展开 → 200 | 0 报错 |
| E2E-3 `[E#]` 行内引用原文高亮直跳 | ✅ 通过 | 点击 `[E1]` 前实时核验成功并打开预览弹窗；右侧“提取正文（Markdown）”定位到 `mark.pa-preview-highlight`，高亮文本为讨论稿完整首段；弹窗头部仅显示文件名（修复前暴露绝对路径的问题已消除）；关闭弹窗后从临时语料移走 `远帆采购第一批讨论稿.md` 并触发重扫（`files_missing: 1`、`MISSING: 1`），再次点击 `[E1]`：实时核验拦截并诚实提示“来源已变化，重新查找”及“《远帆采购第一批讨论稿.md》来源已变化，已停止打开旧摘录，请重新查找。”，未打开旧摘录、不白屏、不崩溃 | `POST .../citations/1/review` → 200；`POST /api/sources/{id}/scan` → 202；重扫后 `GET /api/sources` → 200 | 0 报错 |
| E2E-4 四层透明记忆与懒加载 Skills | ✅ 通过 | 记忆面板 4 标签依次切换（用户偏好 / 项目记忆 / 技能库 / Markdown 预览）均正常无白屏；技能库显示 3 个内置只读技能（`多版本差异核查`、`跨批次适用范围审计`、`资料证据清单汇总`）；通过新增入口新建自定义技能“付款条款核查”，停用后点击刷新并整页重载仍保持“已停用”；Markdown 预览正常渲染，点击刷新时间戳更新，点击“复制 Markdown”按钮变为“已复制”；回到对话输入 `/` 后弹出启用中的技能快捷列表，点选 `/evidence-inventory` 插入输入框；对一条有效回答点击“存为 Skill”提示“已存为 Skill：流程技能：[E1]《远帆采购第一批正式规定.m”，技能库出现 `/e1-m` 新技能 | 切标签、创建/停用技能、保存 Skill 均 200；输入 `/` 触发懒加载 `GET /api/personal-agent/skills?include_disabled=false` → 200（仅返回 3 个启用技能，已停用自定义技能被排除） | 0 报错 |
| E2E-5 Studio 结构化成品导出（`ArtifactDrawer`） | ✅ 通过 | 点击“导出成品”抽屉弹出无遮挡；依次切换 `comparison_md`、`comparison_xlsx`、`timeline_md`、`brief_html` 并点击“生成预览”：3 个文本格式 `<pre>` 预览正常（对比矩阵/时间线 Markdown 完整、文件名含消息号），Excel 格式显示“已生成 Excel 工作簿（含‘对比矩阵’与‘生成摘要’工作表）……”提示；`brief_html` 预览 2149 字符，检查无 `<script`、无 `http://`/`https://`、无 `cdn`；点击“保存文件”无错误提示 | 4 次 `POST /api/personal-agent/conversations/paconv_eb658c9c5143/messages/pamsg_fa917b75ca9b/export-artifact` 均 → 200 | 0 报错 |
| E2E-6 只读主动守护 Routines 与跟进面板 | ✅ 通过 | 打开“跟进”面板，列表/空态正常；点击“暂停后台跟进”出现“后台跟进已暂停”状态条并切换按钮为“恢复后台跟进”，再点击恢复正常；点击“新建跟进”展开表单（等什么/等待对象/限定条件/持续关注/期限）并可取消收起，无报错 | `GET /api/personal-agent/followups/routines` → 200（`read_only: true`，3 个模板，`items: []`）；`POST /api/personal-agent/followups/routines/run` → 200（`read_only: true`，`cards: 1`）；跟进状态切换均 200 | 0 报错 |
| E2E-7 本机 Mock Stub 验证 `agent_loop`、`usage_summary` 与 `plan_first` | ✅ 通过 | 以只读范围“只看常规库：远帆采购第一批的现行付款规定是什么？”发送对话，回答正常渲染并标记“模型辅助”；底栏 `usage_summary` 默认显示 `4 次调用 · 3,098 tokens`，点击展开分项：`快速 · mock-loop 1 次 · 207 tokens`、`主模型 · mock-loop 3 次 · 2,891 tokens`；展开 `TurnTraceCard`：4 步轨迹完整（`skill` 激活技能、`search_kb` 检索“远帆采购第一批”命中 0 条、`read_chunk_window` 读取 E1 窗口 340 字、`verification` 核验通过 1 条），4 区块与 `GET .../trace` → 200 正常；`plan_first` 通过同环境 SSE/API 验证：`POST .../turns` 返回 `started` + `plan_preview`（`plan_id=plan_req_plan_e2e_001`、`scope_label=常规库`、`status=awaiting_confirmation`、`expected_model_calls=2`、`uses_cloud=true`）；`POST .../confirm` 后流式返回 `started/progress/evidence/trace_step/block/done`，`done.message` 为 `status=completed, mode=assisted`，`trace_summary.execution_mode=plan_first`，`verified_passed=1/1`；另以隔离库直连 `agent_loop` 验证 `local_only_blocked`：`search_kb("绝密代号青鸾")` → 命中 0、排除 `内部核心参数.md` 且 `reason=local_only_blocked`；带 Stub 的完整 `agent_loop.run`（工具查询“内部核心参数”命中涉密文档）→ 同被拦截并返回缺口型最终答复 | 对话流式返回 200；展开 trace `GET .../trace` → 200；Stub 记录共 13 次请求，**请求体全部不含 `绝密代号青鸾`、不含 `97.3`**；`plan_first` 两段均 200 | 0 报错 |

> E2E-3 补充说明：施工单示例文案“原文已变更或移出，无法精确高亮”位于 `DocumentPreviewModal` 的“定位失效”分支；在本次真实“移走文件并重扫”流程中，后端引用实时核验在打开预览前即判定状态变化，因此前端按既有产品规则展示“来源已变化，重新查找 / 已停止打开旧摘录，请重新查找。”这一更前置的诚实拦截提示；两种路径均不白屏、不崩溃。该文案本身已由单测 `DocumentPreviewModal.test.tsx` 覆盖。
>
> E2E-2 说明：本次问题直接询问讨论稿能否作为正式依据，讨论稿被作为证据展示但标注“尚未确认”并进入缺口提示，故摘要为“排除 0 份”；`已排除资料与原因` 区块正常渲染“无排除资料”。

---

## 3. 全程零错核对

- **Browser Console**：全流程未出现未捕获异常 / Unhandled Promise Rejection / React ErrorBoundary 报错；末次核对 `CONSOLE_ERR_OR_WARN_COUNT=0`（错误与警告均 0）。
- **Network**：后端 `uvicorn.log` 共 702 行请求日志，检索 `" 5\d\d "` 命中 **0**；浏览器网络记录末次核对 5xx 行数 **0**；所有业务接口均为 200/201/202。
- **页面文本安全**：对话、轨迹工作单、预览弹窗均不含完整磁盘绝对路径、SQL、异常堆栈或 API Key 明文；修复后预览弹窗头部仅显示文件名。设置页“存储位置”只读输入框中的路径为既有设置页字段值（`innerText` 不呈现，输入框值本身即用户配置的存储位置）。
- **零真实外部模型调用**：E2E-1 仅保存模型配置未发起调用；E2E-2～6 主模型为“软件本身”；E2E-7 将主模型指向本机回环 Stub 且关闭快速与私有兜底槽位，Stub 日志共 13 次请求，全部来自本机回环。

---

## 4. 联调发现并修复的问题清单

| # | 问题（修前） | 修复（修后） | 改动文件 | 补充测试 |
| --- | --- | --- | --- | --- |
| 1 | `SettingsView` 未暴露 P1-3 的 `cloud_redaction_preset`，`PrivacySettings` 类型缺少该字段 | 加载 privacy 时规范化预设为 `strict_pii`/`full_entity`；勾选云端脱敏后显示“云端脱敏预设”下拉（仅开启时显示，默认 `strict_pii`），附两档语义说明；保存时随 `PUT /api/settings/privacy` 提交并刷新回显 | `desktop/src/views/SettingsView.tsx`、`desktop/src/api.ts` | 新增 `desktop/src/views/SettingsView.test.tsx`（2 passed） |
| 2 | 点击 `[E1]` 首次预览即误报“原文已变更或移出，无法精确高亮”且无 `<mark>` 高亮：后端摘录为空白归一化文本（`ws-v1`），预览正文保留换行，精确 `includes` 失败 | 新增空白归一化定位与原文索引映射 `locateQuote`，按原始正文切片高亮 `<mark class="pa-preview-highlight">`；缺失判断改用同一规则，真缺失时仍展示原有诚实提示 | `desktop/src/views/DocumentPreviewModal.tsx` | 新增 `desktop/src/views/DocumentPreviewModal.test.tsx`（3 passed，覆盖换行差异高亮、真缺失提示、弹窗头部不泄漏绝对路径） |
| 3 | 预览弹窗头部直接渲染 `target.path`，将本机完整绝对路径（`C:\Users\...`）暴露为页面文本 | 新增 `displayPath`，绝对路径仅展示文件名，保留内部 `openFile(target.path)` 行为不变 | `desktop/src/views/DocumentPreviewModal.tsx` | 同上路径泄漏单测 |
| 4 | 记忆面板技能库缺少“新建自定义技能”入口，E2E-4 要求的新建/启停/刷新持久化无法在 UI 完成 | 技能库增加“+ 新建技能”表单（名称、描述、触发词、提示模板），提交调用 `POST /api/personal-agent/skills` 并即时加入列表，支持刷新与整页重载持久化 | `desktop/src/personal-agent/MemoryPanel.tsx` | `desktop/src/personal-agent/MemoryPanel.test.tsx` 新增 1 个用例（6 passed，覆盖新建自定义技能与停用） |
| 5 | `GET /api/personal-agent/followups/routines` 仅模板项内含 `read_only: true`，响应顶层缺少 `read_only`，与 `POST .../routines/run` 契约不一致 | `routines.list_routines` 顶层返回 `"read_only": True`，并补充 API 断言 | `core/shiyuan/personal_agent/routines.py`、`core/tests/test_personal_agent_table_calc_and_artifacts.py` | 既有 PG 用例新增顶层 `read_only is True` 断言（随 PG_CORE 129 passed 通过） |

> 说明：E2E-7 中曾观察到正式规定文本包含“任何讨论稿……不得作为正式依据”时，Stub 针对核验措辞临时调整了样例答案（避免在 Mock 夹具里触发既有讨论稿状态规则）；该现象属于测试语料/夹具措辞层面，未改动既有核验规则与冻结附件。E2E-7 的本机 Stub 与临时语料未进入仓库。

---

## 5. 回归门禁复跑结果

| 门禁 | 命令 / 方式 | 退出码 | 结果 |
| --- | --- | --- | --- |
| 前端测试 | `Push-Location desktop; npm test -- --run; Pop-Location` | 0 | **17 个测试文件 / 119 passed（119）** |
| 前端类型检查 | `Push-Location desktop; npx tsc --noEmit; Pop-Location` | 0 | 无类型错误 |
| 全量测试金字塔 | `python -B core/scripts/run_test_pyramid.py --tier all` | 0 | **UNIT 28 passed（1019 deselected）；RANKING 110 passed；PG_CORE 129 passed**；失败 0；`CLEANUP_OK: True` |
| 5 份冻结附件 | 复制 `docs/fixtures/test_personal_agent_v0111_{decision_scope,decision_grounding,grounding,relevance,review}.py.txt` 至临时目录（去 `.txt` 后缀），临时 PG 18.7 + `SHIYUAN_WATCH=0`、`SHIYUAN_API_AUTH=0`、`PA_SCOPE_ISOLATED=1`、`PYTHONPATH=core`，执行 `pytest --noconftest --disable-plugin-autoload -p no:cacheprovider -q` | 0 | **51 passed（51/51）**；`CLEANUP_OK: True` |
| 代码卫生 | `git diff --check` | 0 | 仅既有 LF→CRLF 提示，无空白错误 |
| 冻结文件与包体边界 | `git status --short -- docs/fixtures docs/benchmarks/personal_agent_v0111_live_run docs/benchmarks/personal_agent_v0111_paired_pilot docs/benchmarks/personal_agent_v0111_answer_grounding_live docs/benchmarks/personal_agent_v0111_eval_cases.json core/benchmarks/personal_agent_v0111_eval.py core/benchmarks/personal_agent_v0111_guard.py core/shiyuan-core.spec desktop/package.json` | 0 | 输出为空：冻结基准/附件、打包 spec、`desktop/package.json` 均未改动 |
| 依赖与 Schema | `core/shiyuan/db.py` / 本轮改动文件检查 | — | `SCHEMA_VERSION = 25` 未变；本轮未新增/安装依赖（`core/pyproject.toml` 仅有前序里程碑遗留的测试 marker 改动，本轮未触碰） |

---

## 6. 清理确认

- 已停止 Vite（1420）、uvicorn（8737）、本机 Mock Stub（18937）与临时 PG 18.7 进程；
- 监听检查：`1420 / 8737 / 18937` 监听数 **0**；`postgres` 测试进程数 **0**；
- 临时目录与脚本清理：`%TEMP%` 下 `shiyuan_*` 残留数 **0**；本轮临时编排/Mock/核对脚本已删除；
- 清理结果：**`CLEANUP_OK: True`**（最终 `leftovers=[]`；清理过程中因后台父进程短暂占用日志文件产生过一次 `False`，停止后台编排进程并删除残留日志目录后复核通过）。

---

## 7. 结论

7 项浏览器端到端真机联调全部完成并通过；联调中发现并就地修复 5 项真实 UI/API 契约与安全隐患（云端脱敏预设缺失、引用高亮误报、预览头部绝对路径泄漏、技能库缺少自定义技能入口、Routines 列表顶层 `read_only` 缺失），并补齐对应前端单测与后端断言。全部回归门禁通过，零外部模型调用、零新增依赖、Schema 保持 v25；按要求停止，不提交、不打包、不发布。
