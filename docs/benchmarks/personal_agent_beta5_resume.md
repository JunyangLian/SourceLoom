# Personal Agent Beta 5.0（「接着上次做」）验收报告

- **日期**：2026 年 12 月 16 日
- **验收基线**：`cc22a68` 工作区之上完成 Beta 5.0 开发并回归；Schema 维持 v13 不变
- **目标范围**：仅实现 [Personal Agent Beta 5.0 开发任务书](../PERSONAL_AGENT_BETA5_HANDOFF_20261216.md) 定义的「接着上次做」闭环，保留旧手动工作区、对照与决策能力；不进入 Beta 5.1，不重打包安装程序。

---

## 1. 一分钟总结：用户少做了哪几步、哪些错误仍可能发生、下一次试用该看什么

1. **用户少做了哪几步**：
   - 在 **开发者对照样例** 中继续一个已有任务时，用户不再需要先打开“我的任务”翻找旧记录、进入表单后再逐条抄写/提炼“核对关键词”、点击“查找依据”、等待并逐个勾选候选后再核对旧出处变化；只需在顶部输入框写一句话（如“信任研究做到哪了？把下一步需要看的材料找出来”），一次提交即可看到**已保存进度 vs 当时计划**、**已有依据的实时状态**、以及**同一范围自动补查到的未绑定原文材料**并直接点击打开预览。
2. **哪些错误仍可能发生**：
   - **长句/抽象“下一步”检索召回失败**：无外部模型或禁用外发时，本地依赖“下一步”、硬约束和问句去套话后抽取短查询（最多 2 次 `collect_candidates` 检索）。若原“下一步”写得过于口语化或与目标文档措辞完全不重合，本地检索仍会双空并在缺口中诚实退回。
   - **同名或高度近似任务仍需用户点击确认一次**：当库内存在多个强匹配任务，或用户输入无主题的“上次做到哪了”时，系统不会替用户猜最近一条，而是返回 `choose_task` 列表（每页最多 5 项）等待确认。
   - **当前仅完成本地规则路径与受控模型替身验证**，尚未在有已授权真实云端/本地大模型 API 密钥的隔离环境中验证真实模型生成延迟、JSON 遵从度与语义补充质量（见第 4 节“未验证”标注）。
3. **下一次试用该看什么**：
   - 在真实工作目录和真实历史任务上连续试用 3–5 个跨天任务（包含研究型与日常事务型），重点记录：**①** 仅靠已有“下一步”能否一步找到想看的下一份原文（本地 vs 开启外部模型）；**②** 多个相近任务同时存在时歧义列表是否好挑、翻页/筛选是否顺手；**③** 有“已保存决定”与“文件修改/取消入库”穿插发生时，旧摘录隔离和点击预览二次复核是否干扰最少且零误导。

---

## 2. 改动文件清单与边界确认

| 模块 | 文件路径 | 职责与边界说明 |
|---|---|---|
| 后端数据契约 | [resume_models.py](../../core/shiyuan/personal_agent/resume_models.py) | 定义 `ResumeRequest`（`extra="forbid"`，禁止额外字段；带版本必带 `task_id`）、严格 9 字段 `strict_ref_dict` 投影及状态映射 |
| 后端受控模型协助 | [resume_model.py](../../core/shiyuan/personal_agent/resume_model.py) | 实现 `ResumeBudget`（24s 总上限 / 20s 截止 / 单次 <=8s / 上限 2 次调用）、`authorize_resume_model`（复用 `agentic_rag` 隐私策略、资产级 `local_only` 检查与日额度控制）、云端脱敏、提示注入隔离、Step1 短查询校验与 Step2 编号表校验 |
| 后端编排服务 | [resume.py](../../core/shiyuan/personal_agent/resume.py) | 实现 `resume_task`：显式/隐式任务匹配（支持同名歧义、分页跨页扫描、无主题“上次”不武断挑选）、只读加载记忆与条件决定投影、短查询补查（上限 2 次）、`review_selection` 最终实时复核与严格白名单投影 |
| 后端路由 | [router.py](../../core/shiyuan/personal_agent/router.py) | 新增 `POST /api/personal-agent/resume` |
| 前端契约与 API | [types.ts](../../desktop/src/personal-agent/types.ts)、[api.ts](../../desktop/src/personal-agent/api.ts) | 新增 `ResumeInput`、`ResumeResponse` 及 `paApi.resume` |
| 前端新入口与集成 | [ResumePanel.tsx](../../desktop/src/personal-agent/ResumePanel.tsx)、[Workspace.tsx](../../desktop/src/personal-agent/Workspace.tsx)、[workspace.css](../../desktop/src/personal-agent/workspace.css) | 新增“接着上次做”主面板（单框输入、处理范围选择、可取消锁定标签、歧义选卡、无任务入口、三段式结果、点击原文前 `paApi.review` 实时复核、取消/切换竞态丢弃），保留并薄包裹原有手动工作区与草稿保护 |
| 自动化测试 | [test_personal_agent_resume.py](../../core/tests/test_personal_agent_resume.py)、[ResumePanel.test.tsx](../../desktop/src/personal-agent/ResumePanel.test.tsx) | 覆盖后端 R01–R12 验收矩阵与前端交互/竞态/预览拦截 |

**边界核对**：
- 业务表只读：`pa_tasks`、`pa_checkpoints`、`pa_decisions`、`smart_search_sessions`、`task_contexts`、`task_decisions` 在 `/resume` 中均无写入；仅在模型真实被调用后通过 `usage_ledger.record` 记账到 `cognitive_usage_ledger`。
- 数据库 Schema 保持 v13；全局检索、智能检索、知识库、默认模型策略、MCP、小精灵及既有安装包（`dist/`）未修改。

---

## 3. R01–R12 实测结果（隔离 PostgreSQL 18.7）

测试语料按任务书 §5 构建（甲库含《研究草稿.md》《组会意见.md》《租房记录草稿.md》《租房材料清单.md》《设备参数.md》，乙库含相似标题且带独有标记 `CANARY_LIB_B_987654` 的对照组文件，以及同名任务“项目复核”、唯一任务“信任研究”、跨百条第二页任务“北极星长期观测记录”、非科研任务“城西租房进度”）：

| 编号 | 验证场景 | 验证方式 | 结果 | 核心观察 |
|---|---|---|---|---|
| R01 | 一句话恢复唯一任务（信任研究） | 后端 pytest + 浏览器真实联调 | **通过** | 免关键词表单直接展示“已修订假设”与“查找样本排除标准”；本地查到未绑定的《组会意见.md》并点击打开预览弹窗；受控模型替身完成 2 次调用并写入 2 条 `cognitive_usage_ledger`，业务表 0 新增写入 |
| R02 | 同名任务、无主题“上次”、任务位于第 2 页 | 后端 pytest + 浏览器真实联调 | **通过** | 108 个任务下位于 `offset > 100` 的任务可直接命中；无主题“上次做到哪了？”返回 `choose_task`（每页 <= 5 项且支持翻页），不武断选最近项；同名“项目复核”只问一次并保留原问题，选定后无乙库进度串入 |
| R03 | 空库、无任务知识库、下一步为空 | 后端 pytest | **通过** | 独立空 schema 返回 `no_task`；限定到空任务丙库不跨库拉取；进度与下一步为空时不编造计划或截止期限，`insufficient_evidence=true` |
| R04 | 已暂缓决定、缺失理由与任务后续推进 | 后端 pytest | **通过** | `defer` 明确标为“暂缓决定（尚未选定方案）”且 `rationale_missing=true`；决策记录于 v1 而任务已推至 v2 时，`stale_task_revision=true` 与 `needs_review=true` 与今日进度严格分开 |
| R05 | 来源限定为甲，乙库有强匹配与独有标记 | 后端 pytest + 受控模型替身 + 浏览器 | **通过** | 输出 JSON、发往模型的消息载荷与预览内容均不含 `CANARY_LIB_B_987654`；传入冲突 `source_id` + `task_id` 返回 409 `scope_conflict`，拒绝回退全库 |
| R06 | 引用待确认 / 换版 / 取消入库 / 库停用 | 后端 pytest + 前端单测 | **通过** | 旧正文（含探针密文）不进入 `evidence` 也不进入模型载荷；无 `saved_snippet`、`current_preview`、`path` 字段泄露；停用库时 0 次模型调用并降级提醒 |
| R07 | 首次未命中后换查与双空可解释缺口 | 后端 pytest | **通过** | 首次 `next_step` 未命中后换用硬约束命中即停（`retrieval_calls=2`）；双空时在上限 2 次后停止并在 `gaps` 中写明范围名“甲库”与未命中查询词 |
| R08 | 模型关闭 / 隐私阻断 / 额度上限 / 超时 / 假编号 / 20s-24s 预算截断 | 后端 pytest（受控模型替身与注入时钟） | **通过** | 关闭模型、`local_only` 项目拦截、日额度超限均保证 **0 次模型请求**；超时停在上限 2 次并降级；模型输出 `E99` 假编号整条拒收退回本地；超过 20s/24s 预算返回安全 `partial` 且不展示未复核摘录 |
| R09 | 文档含提示注入与伪造指令文字 | 后端 pytest（受控模型替身） | **通过** | 恶意模型输出中的 `delete_task` 与磁盘路径被控制器安全校验拦截并退回本地；业务表与原件内容完全不变 |
| R10 | 运行中换版/删除/取消/预览前撤出/草稿保护 | 后端 pytest + Vitest 单测 | **通过** | 模型执行期间任务更新至 v2 触发最终复核 409 `revision_conflict` 并丢弃旧模型输出；删除返回 404；非法参数返回 422；前端取消丢弃迟到响应；点击“查看原文”前实时调用 `/review` 成功拦截已撤出材料；“继续原任务”触发未保存草稿确认 |
| R11 | 非科研个人事务（续查租房材料） | 后端 pytest | **通过** | 输入“续查租房材料”自动识别“城西租房进度”并查出未绑定的《租房材料清单.md》（含“近三个月收入证明与身份证复印件”） |
| R12 | 旧工作区、普通检索与智能检索回归 | 后端 pytest + Vitest + 浏览器 | **通过** | 续接操作前后业务库记录数为 0 增量；`/api/personal-agent/tasks`、`/api/search`、`smart_search` 与手动工作区完整可用 |

---

## 4. 全量回归与真实模型说明

### 4.1 自动化回归结果

所有测试均在独立隔离的 PostgreSQL 18.7 实例（`127.0.0.1:56892`）与独立 `SHIYUAN_HOME` 下执行：

| 检查项 | 命令与范围 | 实际结果 |
|---|---|---|
| 后端新增用例（Beta 5.0） | `python -m pytest -q tests/test_personal_agent_resume.py --tb=short` | **12 passed**（35.02s） |
| 后端全量回归（§6） | `test_personal_agent*.py`（8 个文件）+ `test_agent.py` + `test_task_context.py` + `test_smart_search.py` + `test_knowledge.py` + `test_api_auth.py` | **122 passed**（263.83s，含原有 110 项基线 + 新增 12 项） |
| 前端单测与新增用例 | `npm.cmd run test -- --silent --reporter=dot` | **9 files, 82 passed**（15.28s，含原有 77 项 + 新增 `ResumePanel.test.tsx` 5 项） |
| 前端类型与生产构建 | `npm.cmd run build`（`tsc --noEmit && vite build`） | **通过**（1.53s） |
| 格式检查 | `git -c core.safecrlf=false diff --check` | **通过**（0 处空白/行尾问题） |

### 4.2 受控模型替身 vs 真实外部模型状态

- **受控模型替身**：通过 monkeypatch `shiyuan.knowledge._request` 完成 R01 正常两步模型协助、R05 外发载荷隔离、R06 旧正文脱敏不进模型、R08 超时与假编号拒收、R09 提示注入拦截、R10 并发换版丢弃的完整覆盖。
- **真实外部模型调用（联网 API）**：**未验证**（本次隔离环境中未配置可用于实时联调的已授权外部 API 密钥；生产或用户填入已授权地址/密钥并开启云端允许后可按相同两条受控接口直接接入）。

---

## 5. 真实前后端联调截图

真实通过隔离 Uvicorn（`127.0.0.1:8737`）与 Vite（`127.0.0.1:1420`）前后端联调，浏览器实际访问并核验了两条完整路径：

### 路径一：一句话直接恢复 + 打开新找到材料的原文预览

![直接恢复信任研究任务](file:///d%3A/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/assets/personal-agent-beta5/01_direct_resume.png)

![组会意见原文预览弹窗](file:///d%3A/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/assets/personal-agent-beta5/02_direct_preview_modal.png)

### 路径二：同名任务歧义选择（保留原问题）+ 选定甲库打开原文

![歧义任务选择卡片](file:///d%3A/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/assets/personal-agent-beta5/03_disambiguation_choose_task.png)

![歧义选定后结果页](file:///d%3A/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/assets/personal-agent-beta5/04_disambiguation_resolved.png)

![设备参数原文预览弹窗](file:///d%3A/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/assets/personal-agent-beta5/05_disambiguation_preview_modal.png)

---

## 6. Beta 4.1 与 Beta 5.0 流程对比（严格区分开发者样例与真实用户试用）

> 注：下表实测数据全部来自 **开发者受控样例**（本轮 `beta5_e2e` 语料与联调实测，测试库共 4 个任务、7 份文档）；**真实用户试用尚未开展（未验证）**。

| 对比维度 | Beta 4.1 手动工作区（开发者样例） | Beta 5.0「接着上次做」（开发者样例） | 真实用户试用对比 |
|---|---|---|---|
| **触发恢复步骤** | 打开“我的任务” -> 找到并打开任务 -> 若需找下一步新材料，须手改/填“核对关键词” -> 点击“查找依据” | 在“接着上次做”输入 1 句话 -> 点击“开始整理”（有歧义时多点 1 次目标候选） | **未验证**（待产品试用收集） |
| **点击与手动表单次数** | 通常 3–5 次点击 + 需在“核对关键词”重复填写或改写检索词 | 唯一匹配 **1 次点击 + 0 次关键词填写**；歧义时 **2 次点击**即可直接出结果并查看原文 | **未验证** |
| **重复输入内容** | 需回忆或从“下一步”手动提炼“核对关键词”写入输入框 | **零重复输入**；歧义重选时服务端与前端原样保留 `original_message` | **未验证** |
| **服务端实际耗时（本地路径）** | 不适用单接口（分 `get_task` + `candidates` 两步操作） | 本机联调界面实测：`信任研究`（含新材料补查）**607 ms**；`项目复核` 选定后 **90 ms** | **未验证** |
| **纠错与异常恢复** | 依赖手动点击“重新核对”、换关键词重试、以及“复制前核验”阻断弹窗 | 失败/缺口不隐瞒：支持最多 1 次自动换查询补查、点击原文前再次调用 `/review` 拦截失效引用、点击“继续原任务”沿用未保存草稿保护弹窗 | **未验证** |

---

## 7. 已知局限与后续可复跑命令

1. **局限说明**：
   - 本地模式短查询拆词仍依赖任务“下一步”与硬约束的可检索度；当“下一步”为纯粹动作指令而不包含资料实词（例如“再想一想方向”），本地路径只能诚实提示缺口，无法像人类一样跨文件语义猜想。
   - 若单库下任务数超过 1000 个（`_list_all_tasks` 默认最大扫描 10 页 = 1000 条），系统会因 `scan_complete=False` 主动放弃直接猜唯一任务并转为候选确认，以防止漏匹配误判。
   - 真实外部模型联网调用链路未在本轮隔离环境内实测。
2. **可复跑命令**（需先启动 PostgreSQL 并指定隔离 `SHIYUAN_DATABASE_URL`）：

```powershell
$env:SHIYUAN_DATABASE_URL = 'postgresql://postgres@127.0.0.1:56892/postgres'
Push-Location core
try {
    $paTests = Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { $_.FullName }
    python -m pytest -q @paTests tests/test_agent.py tests/test_task_context.py tests/test_smart_search.py tests/test_knowledge.py tests/test_api_auth.py --tb=short
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    npm.cmd run build
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
```
