# Personal Agent Beta 5.0 复核问题修复验收报告（X1–X6）

- 关联任务书：[PERSONAL_AGENT_BETA5_REVIEW_20261217.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/PERSONAL_AGENT_BETA5_REVIEW_20261217.md)
- 原始评测基线（保持只读未改）：[personal_agent_beta5_resume.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/benchmarks/personal_agent_beta5_resume.md)
- 日期：2026-12-17
- 范围：严格限定于 **Personal Agent Beta 5.0（v0.9.0）** 可靠性修复，不开启 Beta 5.1，不重打安装包，不对外发布。

---

## 1. 修复概览与修改文件

本轮先在隔离 PostgreSQL 18.7（`127.0.0.1:56893`，`SHIYUAN_WATCH=0`）及 Vitest 前端环境中完整复现了 Codex 提出的全部 6 个可复现问题（X1–X6），随后以通用规则（不针对测例硬编码、不关闭模型能力、不修改 Schema）逐一修复并补充正反例测试与真实前后端浏览器联调。

实际修改/新增文件（均隔离于 `personal_agent` 相关模块与文档）：

1. [resume.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/shiyuan/personal_agent/resume.py)
   - 修复 `_match_tasks` 中的短词宽泛命中与主题前缀过松问题（X1）以及 `candidate_offset > 0` 跳过主题过滤导致候选池与总数失真问题（X2）。
   - 修复阶段 3/4/5 中已撤出资料名称或旧摘录泄漏到模型调用及阶段 4 窗口截断边界（X4）：`saved_doc_names` / `saved_asset_ids` 仅从 `state == "current"` 条目收集；在 Step 2 模型调用前增加短时只读快照二次核验（重检来源有效性并过滤已撤销/变更条目，不跳过非本地路径或绕过权限）；捕获阶段 3 运行期知识库停用抛出的 `PaError("scope_unavailable")` 并同步清空待入池材料与旧摘要上下文。
   - 修复 `_extract_local_queries` / Step 1 模型检索词的锚点过滤与 Step 3 候选相关性校验 `text_matches_anchors`（X5）：偏题模型检索词不覆盖任务下一步核心检索词，且新找同库材料须命中任务核心锚点后才纳入 `found_new`。
2. [resume_model.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/shiyuan/personal_agent/resume_model.py)
   - 新增中性词素与停用词工具（`extract_anchor_profile`、`text_matches_anchors`，复用 [query.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/shiyuan/query.py) 的 `SYNONYMS`）：既服务 Step 1 模型偏题检索词校验（X5），也保证真实模型路径保留有效扩展能力。
   - 修复 Step 2 `synthesize_suggestion` 引用与幻觉编号校验（X3）：新增 `_STANDALONE_E_ID_RE`、`_CONTEXT_E_ID_RE` 与 `_find_disallowed_evidence_mentions`，同时扫描 `action`、原始 `basis` 与 `gaps`；在允许原文已真实出现的型号/非引用词素（例如 `SL-500` 或正文原样包含的非上下文 `E500`）的前提下，拦截所有越界引用与伪编号 `E99`/`E500`；并从通过校验的 `selected_ids` 与已核验文件名确定性拼装 `controlled_basis`。
3. [test_personal_agent_resume_review.py](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/core/tests/test_personal_agent_resume_review.py)
   - 按任务书原样引入 Codex 复现用例 `test_x1`–`test_x5`，并补充 X2/X3/X4/X5 正反例测试。
4. [ResumePanel.tsx](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/desktop/src/personal-agent/ResumePanel.tsx)
   - 修复 `handleVerifiedPreview`（X6）：先基于当前状态快照同步识别需撤销的建议依赖，点击已撤出/失效资料的 `查看原文` 时拦截正文弹窗、将条目迁入复核清单并立即撤销旧建议，切换 `接下来做什么` 为“已暂停旧建议”及提示与 `重新整理` 按钮；同时修复跨页保持 `appliedCandidateQ` 筛选词及 `stale_revision` 时暂停建议并保留用户输入与手动草稿。
5. [ResumePanel.test.tsx](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/desktop/src/personal-agent/ResumePanel.test.tsx)
   - 保留 Beta 5.0 原有 4 项前端单测，补充 X6 撤销断言、未失效条目可继续打开预览、以及 `stale_revision` 暂停旧建议且保留用户输入/草稿测试。

---

## 2. X1–X6 修复前复现与修复后对照

| 问题 | 修复前复现事实 | 根因定位 | 修复后表现与验证 |
| --- | --- | --- | --- |
| **X1** 错误任务自动锁定与强行匹配 | `城西医院挂号上次做到哪了？` 直接返回 `ready` 并打开 `城西租房进度` | `_match_tasks` 允许仅有 2 字共享前缀（`城西`）或低覆盖度子串即自动进入 `ready` | 去除末尾泛词后的双字覆写需满足 `top_q_cov >= 65` 且 `top_g_cov >= 45`（或英文锚点命中），>=4 字主题仅 1 个共享 bigram 不允许直接锁定；现退回 `choose_task` 并保留原问题 |
| **X2** 候选任务分页切换第二页越权与总数跳变 | 第 1 页命中 `6` 项，切第 2 页后变为 `11` 项且混入 `城西租房进度`、`项目复核` | `candidate_offset > 0` 分支绕过主题筛选直接按最近更新取全部任务分页 | 统一走相同的匹配、过滤、排序管线再切片 `[candidate_offset : candidate_offset + CANDIDATE_PAGE_SIZE]`，并让前端分页保留 `appliedCandidateQ` |
| **X3** 模型在建议正文、理由或缺失项中虚构引用 `E99` | Step 2 模型返回 `action: "请按 E99 提出的标准重新核对样本。"`, `basis: "参见 E99 的要求"`, `evidence_ids: ["E1"]`，仅靠校验 `evidence_ids` 未拦截而以 `"model"` 放行 | 仅校验模型返回的 `evidence_ids` 数组，未扫描 `action`、`basis`、`gaps` 中的越界/虚构 `E\d+` | `_find_disallowed_evidence_mentions` 联合扫描 `action`、`raw_basis`、`gaps`；发现任何不存在或未授权的引用编号立即回退本地受控建议；原文中真实出现的普通型号/Token 不被误杀 |
| **X4** 并发撤出资料或停用知识库后旧摘要仍流入二次模型调用 | 在首轮模型调用期间撤出 `loc_old` 后，`seen[1]` 第二轮模型提示词仍包含 `"初版设想"` 与已撤出资料名 | `saved_doc_names` 无条件收集条目，且 Stage 4 进入 Step 2 前未做临门只读核验、Stage 3 未拦截运行期停用错误 | Step 2 授权与调用前增加短时只读重检快照并重建 `numbered_pool`；Stage 3 捕获 `PaError("scope_unavailable")` 并清空 `saved_valid`/`found_new`；Stage 4 超时降级分支同步截断未核验摘要 |
| **X5** 偏题检索词或同库无关文档推荐进“接下来做什么” | 查询 `信任研究` 时，Step 1 模型偏题词 `租房` 触发 `租房材料清单.md`、`租房记录草稿.md` 被写入建议正文 | Step 1 模型检索词未作任务锚点校验，候选召回未检查与任务核心锚点的相关性 | 校验模型检索词与任务 `goal`/`next_step`/`hard_constraints` 锚点覆盖度；`found_new` 准入前需通过 `text_matches_anchors`；真实相关材料 `组会意见.md` 仍正常召回与推荐 |
| **X6** 前端点击已失效来源仅拦截弹窗但页面仍显示旧建议 | Vitest 复现失败：`<p class="pa-resume-action-text">...《组会意见.md》。</p>` 在弹窗被拒后继续残留 | `handleVerifiedPreview` 只拦截 modal 与将来源移入复核区，未同步评估并撤销依赖该来源编号的旧建议 | 基于当前结果快照同步判断 `dependsOnRevoked = citedRefs.includes(item.evidence_id)`，命中即清掉旧 `suggestion` 并展示“已暂停旧建议”与 `重新整理` CTA；未失效条目 `E1 研究草稿.md` 仍可正常预览 |

---

## 3. 自动化测试与回归验证结果

所有测试均在本轮代码最终定稿后实际执行并观察通过，未使用跳过、放宽断言或禁用模型策略。

### 3.1 后端回归（真实隔离 PostgreSQL 18.7，`127.0.0.1:56893`，`SHIYUAN_WATCH=0`）

1. **Beta 5.0 专项复现与增强测试**
   - 命令：`python -B -m pytest -q tests/test_personal_agent_resume_review.py tests/test_personal_agent_resume.py --tb=short`
   - 结果：**`20 passed, 1 warning in 54.38s`**
   - 说明：完整覆盖 `test_personal_agent_resume_review.py`（含原样 `test_x1`–`test_x5` 及新增正反例）与原 Beta 5.0 全部用例 `test_personal_agent_resume.py`（未修改原文件断言）。
2. **全量 Personal Agent 及核心基座回归（任务书 §6 要求范围）**
   - *更正说明*：此前此处误写了 `test_personal_agent_beta2/beta21/beta3/beta31/beta4.py` 五个历史命名；仓库 `core/tests/` 实际存在的对应 9 个 `test_personal_agent*.py` 文件为：`test_personal_agent.py`、`test_personal_agent_beta32.py`、`test_personal_agent_beta41.py`、`test_personal_agent_compare.py`、`test_personal_agent_compare_audit.py`、`test_personal_agent_decisions.py`、`test_personal_agent_evidence.py`、`test_personal_agent_resume.py`、`test_personal_agent_resume_review.py`（并在后续 X7 轮新增 `test_personal_agent_resume_x7.py`）。
   - 实际枚举与运行命令：
     ```powershell
     $pa = Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | Sort-Object Name | ForEach-Object { $_.FullName }
     python -B -m pytest --collect-only -q @pa tests/test_agent.py tests/test_task_context.py tests/test_smart_search.py tests/test_knowledge.py tests/test_api_auth.py
     python -B -m pytest -q @pa tests/test_agent.py tests/test_task_context.py tests/test_smart_search.py tests/test_knowledge.py tests/test_api_auth.py --tb=short
     ```
   - 当轮（X1–X6）结果：**收集 130 项，实测 `130 passed, 1 warning in 298.25s`**（0 failed、0 skipped）。
   - 补充说明：后续 X7 引用依赖一致性收尾修复、前后对照及最新 **136 项** 后端收集/通过与 **84 项** 前端回归结果，请见单独一页收尾报告 [personal_agent_beta5_x7_fix.md](file:///D:/1_yanjiusheng/%E5%AE%9E%E4%B9%A0%E9%A1%B9%E7%9B%AE/%E6%8B%BE%E6%BA%90/docs/benchmarks/personal_agent_beta5_x7_fix.md)。

### 3.2 前端单测、构建与代码格式检查

1. **Vitest 全套单元测试**（`desktop` 目录）
   - 命令：`npm.cmd run test -- --silent --reporter=dot`
   - 结果：**`Test Files 9 passed (9)`，`Tests 83 passed (83)`，`Duration 14.83s`**
2. **TypeScript 与 Vite 构建**（`desktop` 目录）
   - 命令：`npm.cmd run build`（`tsc --noEmit && vite build`）
   - 结果：**通过**（`87 modules transformed.`，`built in 2.14s`）
3. **Git Diff 空白与格式检查**（仓库根目录，报告与截图落盘后最终确认）
   - 命令：`git -c core.safecrlf=false diff --check`
   - 结果：**退出码 0（无行尾错误或尾随空白）**

---

## 4. 真实前后端浏览器端联调验收

在独立后台环境启动 FastAPI/Uvicorn（`127.0.0.1:8737`，`SHIYUAN_DATABASE_SCHEMA=beta5_rev_e2e`、`SHIYUAN_API_AUTH=1`）与 Vite 开发服务器（`http://127.0.0.1:1420`），通过内置浏览器真实点击联调：

1. **X1 无误锁定验证**：输入 `城西医院挂号上次做到哪了？`，页面进入候选选择列表（“找到 1 个可能相关的任务，请选择一个”），保留原问题且未自动打开 `城西租房进度`。
   ![X1 不再错误锁定城西租房进度](../assets/personal-agent-beta5-fixes/01_x1_no_false_match.png)
2. **X2 分页一致与无越权混入**：输入 `读书会上次做到哪了？`，第 1 页显示 `共 6 项`（`读书会第6期`–`第2期`）；点击 `查看更多候选` 翻至第 2 页，总数仍稳定为 `共 6 项`，仅展示 `读书会第1期` 与 `上一页`，无任何非读书会任务混入。
   ![X2 第1页候选总数6项](../assets/personal-agent-beta5-fixes/02_x2_page1_total6.png)
   ![X2 第2页候选仍为6项且仅显示第1期](../assets/personal-agent-beta5-fixes/03_x2_page2_total6.png)
3. **X6 来源失效拦截、旧建议自动撤销与正常条目保留可预览**：
   - 先查询 `信任研究做到哪了？把下一步需要看的材料找出来`，确认命中任务 `信任研究`、材料 `E1 研究草稿.md` 与 `E2 组会意见.md`，建议指向 `E2`。
   - 随后在 PostgreSQL schema `beta5_rev_e2e` 中将 `loc_992dde33a5e7`（`组会意见.md`）标记为 `selected = 0` 撤出知识库；回到界面直接点击 `E2` 的 `查看原文`：正文弹窗被成功拦截，界面提示 `《组会意见.md》状态已变更或已取消入库，已拦截打开旧正文，请前往手动工作区复核或重新整理。`，`接下来做什么` 同步撤销旧建议为 `已暂停旧建议` 并给出 `重新整理` 按钮，`组会意见.md` 移入 `需复核的已有引用（已隐藏旧摘录，不进入模型）`。
   - 紧接着点击未失效的 `E1 研究草稿.md` `查看原文`，原文预览弹窗正常开启。
   ![X6 撤出前正常生成指向 E2 的建议](../assets/personal-agent-beta5-fixes/04_x6_before_revocation.png)
   ![X6 点击已撤出 E2 后拦截预览并撤销旧建议](../assets/personal-agent-beta5-fixes/05_x6_after_revocation_blocked.png)
   ![X6 未失效条目 E1 仍可正常预览原文](../assets/personal-agent-beta5-fixes/06_x6_valid_item_previewable.png)

联调结束后已关闭临时 FastAPI、Vite 与 PostgreSQL 18.7 进程并清理全部临时目录。

---

## 5. 真实外部大模型在线实测（隔离合成语料）

在隔离 PostgreSQL 18.7（`127.0.0.1:56894`、`SHIYUAN_WATCH=0`）与合成测试语料（不触碰任何个人库或个人资料）下，直接使用 `deepseek-v4-1-flash-261214` 接入方舟 OpenAI 兼容接口（`https://ark.cn-beijing.volces.com/api/v3`，API Key 已脱敏记为 `ark-***`，未写入任何代码、配置文件或截图）完成 **L1–L7** 在线实测；未修改任何既有产品代码即一次通过全部检查。

### 5.1 后端真实 API 全链路验证（L1–L6）

| 用例 | 场景与输入 | 状态 / 模式 | 调用统计 | 核心实测结果 |
| --- | --- | --- | --- | --- |
| **L1** | 科研任务辅助续接（`信任研究做到哪了？把下一步需要看的材料找出来`） | `ready` / `assisted` (`model`) | `retrieval=1`, `model=2`, `9962 ms` | 检索词 `["受试者剔除标准"]` 召回 `E2 组会意见.md` 与已绑定 `E1 研究草稿.md`；生成可点击具体建议并正确引用 `["E2", "E1"]`；无跨库/租房泄漏；`cognitive_usage_ledger` 入账 2 条；零业务表写入 |
| **L2** | 非科研任务辅助续接（`城西租房进度做到哪了？签约还缺什么材料`） | `ready` / `assisted` (`model`) | `retrieval=1`, `model=2`, `9105 ms` | 检索词 `["收入证明与身份证复印件"]` 召回 `E2 租房材料清单.md` 与 `E1 租房记录草稿.md`；仅引用有效 `["E1", "E2"]`，零研究文档泄漏 |
| **L3** | 带历史决定任务（`设备采购方案上次决定怎么选的？接下来怎么推进`） | `ready` / `assisted` (`model`) | `retrieval=2`, `model=2`, `12607 ms` | 完整保留既有决定 `已选方案 A：甲方案`；按 `设备参数.md`（`E1`）区分“到货后 10 日完成安装”与缺失的“验收时限”条件，无虚构编号/日期 |
| **L4** | 缺材料边界（`红外热像仪校准复核做到哪了？把校准证书找出来`） | `ready` / `assisted` (`model`) | `retrieval=2`, `model=2`, `8921 ms` | 同库未命中校准证书，`insufficient_evidence=true`，`evidence_ids=[]`，未虚构任何 `E\d+` 编号或不存在证书号码 |
| **L5a** | `local_only` 隐私拦截（绑定涉密项目到 `甲库` 后询问 `信任研究`） | `ready` / `local` | `model_calls=0`, `ledger_delta=0` | 在隐私门禁层拦截云端外发，退回本地整理（提示 `当前范围包含仅本地使用的资料，已按隐私策略拦截云端模型，以下为本地整理结果。`），零外部调用账本增量 |
| **L5b** | 云端外发脱敏（开启 `cloud_redaction_policy` 后核对含手机号/邮箱测试文件 `联系方式核对.md`） | `ready` / `assisted` (`model`) | `retrieval=2`, `model=2`, `9863 ms` | 脱敏后完成模型调用并在 `cognitive_usage_ledger` 记录 `redacted=true`（最近三条记录 `redacted` 为 `[true, false, false]`，对应 L5b 第 2 步脱敏入参），建议仍有效引用 `["E1"]` |
| **L6** | 撤出资料隔离与真实外发检查（`selected=0` 撤出 `研究草稿.md` 后实测 `信任研究`） | `ready` / `assisted` (`model`) | `retrieval=1`, `model=2`, `10646 ms` | 截获发往方舟的 2 次真实 HTTP 请求负载（`outgoing_calls=2`）：均不含已撤出正文 `初版设想` 与 `乙库` 金丝雀标记；`evidence_changes` 标记 `研究草稿.md` 为 `unavailable (unselected)`，仅以 `E1 组会意见.md` 生成合法建议 |

### 5.2 真实大模型 + 浏览器前后端联调（L7）

在隔离 Uvicorn（`127.0.0.1:8737`，`beta5_live_e2e`，`SHIYUAN_API_AUTH=1`）+ Vite（`http://127.0.0.1:1420`）下完成端到端真实交互验证（未打开设置页，API Key 未暴露至页面或截图）：

- 输入 `信任研究做到哪了？把下一步需要看的材料找出来` 后，界面展示任务标题 `信任研究` 与 `模型辅助`、`甲库` 标签，`接下来做什么` 展示 `模型建议（未写入任务）` 徽标及具体操作建议，依据栏展示 `依据：E1《研究草稿.md》、E2《组会意见.md》；对照已保存下一步：查找样本排除标准`，统计栏实测为 `已检索 1 次 · 模型调用 2 次 · 10149 ms`。
- 点击 `E2 组会意见.md` 的 `查看原文`，成功弹出原文预览窗并定位至 `命中原文`（`# 组会讨论纪要 关于信任研究：样本排除标准明确为剔除作答时间过短（小于30秒）、失访以及前后自相矛盾的重复填答样本。`）。
  ![真实外部大模型在线协助续接桌面端界面](../assets/personal-agent-beta5-fixes/07_live_llm_assisted_resume.png)

---

## 6. 模型链路说明与当前边界

- **验证范围分工**：
  - X1–X6 异常边界与回归保护（如虚构 `E99`、Step 1 并发撤出等可控故障注入）通过本地可重复受控模型 Stub 完成 130 项后端回归与 83 项前端单测验证；
  - 真实外部大模型（`deepseek-v4-1-flash-261214` / `https://ark.cn-beijing.volces.com/api/v3`）已通过隔离合成语料完成 **L1–L7** 端到端联网实测；
  - **个人真实资料库实测仍按任务书要求暂缓**，留待后续真机试用阶段在用户授权范围内开展。
- **未越界部分**：本轮严格停留在 Beta 5.0 可靠性修复范围内，未变动数据库表结构（仍维持既有迁移），未新增 Beta 5.1 能力，也未生成新安装包或推送任何 Git 更改。
