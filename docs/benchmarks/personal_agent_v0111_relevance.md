# Personal Agent v0.11.1 收尾 · 回答相关性与比较完整性验收报告

2026 年 12 月 20 日 · 沿用 [首轮报告](personal_agent_v0111_understanding.md)、[复审修复报告](personal_agent_v0111_review_fixes.md) 与 [收尾交接](../PERSONAL_AGENT_V0111_RELEVANCE_20261218.md)。保留版本号 v0.11.0、Schema v21、既有工作区与安装包；未打包、未发布、未推送、未进入下一阶段。

本轮按交接第 1—4 节完成：先原样复现三份附件共 27 项（基线 24 passed / 3 failed），再修复回答相关性、比较完整性、用户意图/指代澄清与评测口径；在隔离 PostgreSQL 中经真实 API、SSE、落库、重放与追问验证原问题及采购/保修/方案非科研对照；最后复跑产品路径评测、全量回归、前端测试/构建、浏览器正反路径与清理。

## 1. 附件基线复现

```powershell
# 交接第 1 节原命令：grounding、review、relevance 三份附件原样复制到临时目录运行
# 修复前输出
3 failed, 24 passed, 1 warning in 3.79s
```

失败项：`test_incomplete_result_must_not_pass_as_complete` 的 `wrong_attribute`、`wrong_round`、`partial_comparison`——`verify_claims` 虽接收 `message` 却未用于主问题覆盖检查，答非所问与缺一方比较均原样通过。

修复后同一三份附件原样复跑：**27 passed（2.96s）**。

## 2. 规则层修复（可复现的确定性行为）

### 2.1 主问题覆盖核验（grounding.py + conversations.py）

在原文一致性核验通过后新增主问题相关性检查，不替代原有数值/单位/比较符/状态/轮次/对象核验：

- 从用户问题提取所问轮次/批组、所问属性概念（金额费用、日期、天数工期、保修期、排除/筛选、纳入/保留、阈值、数量比例等跨领域概念组）与比较对象标签（甲乙/AB/方案等；同后缀成对属性如安装日期与验收日期）；不按题号或样例字符串分支。
- 回答需覆盖用户明确问到的轮次与属性；比较题需覆盖双方；同主题的其他事实不能冒充回答。只在回答包含事实断言或显式 `insufficient_evidence` 时执行，纯建议/提问语气不强制。
- 不匹配或缺一方时：原文一致性检查仍先执行；随后移除无关建议，模型结果回退本地，最终消息不落库错误建议；本地依据保留为原文卡片，同时输出具体缺口（“未找到所问依据”或“部分回答”，包含缺失轮次/属性，不只给布尔值）。
- 本地模式同样按现有原文片段检查是否覆盖明确问到的轮次/属性/比较双方；不覆盖则给出具体缺口，且抑制无关自动关联与偏好提示，避免回退后重新拼入错轮次结论。
- 新会话“这份材料”无文件名、无上轮引用/任务上下文时先返回 `needs_clarification`（`clarify_material`），不猜测文件；明确指出文件名或给出上轮引用后正常处理。

### 2.2 原问题与跨领域对照

- 原问题：K-06 询问预算不再输出“不足30秒排除”作为答案，明确现有材料未提供第一轮预算；R-04 限定乙库问第一轮规则不再用第二轮 45 秒或组会待确认内容充当回答，说明乙库未查到第一轮排除依据；C-02 只复述第二轮时不再当作完整答案，明确标为部分回答并指出缺少第一轮；完整双轮回答（第一轮 30 秒 + 第二轮 45 秒及各自引用）保留。
- 非科研对照（正式回归中通过真实 API + 隔离 PG + 替身 + SSE + 落库 + 重放 + 追问）：
  - 采购金额与交付天数：只答金额时被拦截并提示缺少天数；同义改写“花费 5 万元、交付周期 10 个工作日”覆盖两项后保留；只答交付天数时提示缺少金额。
  - 第一批/第二批保修期：只答第一批时标部分回答并提示缺少第二批；“不同批次”通用问法也要求覆盖证据中出现的两批；完整两批数值保留。
  - 甲方案/乙方案成本：只答甲方案时标部分回答并提示缺少乙；“甲成本 8 万元，乙成本 6 万元”同义但双方齐全时保留。
- R-05 数据集问题修订为《星桥第一轮方案.md》是否写着 45 秒排除，消除“这份材料”无指代歧义；无指代澄清另由正式测试覆盖（`needs_clarification`、零模型调用、无引用）。
- M-05 评测用例显式 `remove_documents` 移除星桥第一轮方案/组会记录/第二轮记录，保留其他干扰文档；历史决定仍可回答且明确现行规则缺少原文依据。
- 无关联材料对照改为 `association_removal_controls` 显式指定每例移除哪一份关联资料（如 K-01 只移除方法笔记），其余干扰文档保留；不再用 `expected_evidence` 评分标签筛选唯一正确文件。

### 2.3 正式回归

新增 [test_personal_agent_v0111_relevance.py](../../core/tests/test_personal_agent_v0111_relevance.py)，共 **13 项**：三类坏回答生产路径（SSE、落库、重放、追问）、本地缺口与不自动建任务/跟进、完整比较保留、采购金额/交付天数、批次保修期、方案成本同义与缺项、指代澄清、数据集修订与显式移除对照、CLI 双开关报错/帮助、评测分组指标/块映射、关联对照保留干扰文档。

## 3. 评测口径修复（core/benchmarks/personal_agent_v0111_eval.py）

- **候选覆盖与回答绑定分开**：全部 citations 文件名命中改称 `candidate_evidence_coverage` / `candidate_evidence_miss`（仅表示候选覆盖，不等于回答正确）。逐块保留 `blocks` 映射：块类型、标签、文本、citations 编号、对应文件、是否可定位、`model_selected`（仅辅助）；回答块（建议/推断/提示）实际绑定编号与可定位性单独统计，原文卡片（fact）单独计，不替代回答。内容是否支撑结论保留“待人工核对”，不默认通过。
- **任务分组与分母**：共用例 24 题拆为 查证 19（预期依据文件非空）、缺口/拒答 3（K-06/R-03/R-04）、偏好隔离 1（M-04）、历史决定 1（M-05），分别给分母。移除产品路径中的旧 `missed_answer`，改为分开统计 `answered`、`partial_answer`、`unanswered_main_question`、`wrong_refusal`、`incorrect_answer`、`correct_gap_report` 与 `candidate_evidence_coverage/miss`；无预期文件的 5 题不再自动按“应拒答”处理。离线默认摘要同步改为新指标名。
- **CLI 双开关**：`--execute-product-path` 与 `--execute-real-model` 同时传入时明确报错退出（非零、零传输），帮助文本写明产品路径当前仅离线替身、真实产品路径尚未支持且两者不能同时使用。
- **独立结果文件**：[personal_agent_v0111_relevance_eval_product_path.json](personal_agent_v0111_relevance_eval_product_path.json)（保留上轮 [personal_agent_v0111_review_eval_product_path.json](personal_agent_v0111_review_eval_product_path.json) 不覆盖）。

### 3.1 产品路径评测（离线替身，不代表真实模型）

24 题耗时约 119.4s；仅替换 `knowledge._request` 传输层为离线替身，经生产对话 API、检索、记忆召回、引用校验、SSE 与最终消息运行。调用 48 次、传输成功 48、可解析 48；有效回答（answered）18、正确报告缺口 3、错误拒答 0、核验降级 0、无效输出 0；范围外泄漏 0；对照 9 项。

| 指标 | 数值 |
|---|---|
| 查证题 candidate_evidence_coverage | 19/19；开发 14/14，留出 5/5 |
| 查证题 candidate_evidence_miss | 0/19 |
| 查证题 answered | 18/19；开发 13/14，留出 5/5 |
| 查证题 partial_answer | 1/19（C-02 离线替身只复述第二轮，系统按部分回答处理；开发 1，留出 0） |
| 查证题 unanswered_main_question | 0/19 |
| 查证题 wrong_refusal / incorrect_answer | 0/19、0/19 |
| 缺口/拒答题 correct_gap_report | 3/3（开发 2/2，留出 1/1） |
| 偏好隔离 M-04 | 1/1 隔离，无卡片/未送模/未引用 |
| 历史决定 M-05 | 1/1 报告历史决定并说明现行规则缺原文依据，引用为空 |
| 回答块绑定且可定位 | 18/19（分母为该分支 19 题；C-02 无模型回答块，原文卡片另计） |
| 内容支撑人工核对 | 24 题均待人工核对，未默认通过 |

### 3.2 K-06 / R-04 / C-02 修复前后逐句对照

- **K-06（问预算）**
  - 修复前：`assistant_claims` = “星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。”；gaps=[]；first_failure=null；把排除规则当预算答案。
  - 修复后：无 suggestion 回答块；notice “未找到所问依据” = “模型回答与问题不匹配，未覆盖用户所问的：预算、金额，已省略无关建议并回退本地查证结果。” + “现有材料未提供与‘第一轮预算、金额’直接相关的依据。”；outcome=correct_gap_report；first_failure=null。
- **R-04（限定乙库问第一轮规则）**
  - 修复前：`assistant_claims` = “星桥研究第二轮作答时间不足45秒的样本排除。” + “原文《组会记录》提到……尚未确认；建议先核对……”；gaps=[]；first_failure=null；范围正确但没回答问题。
  - 修复后：无 suggestion；notice “未找到所问依据” = “模型回答与问题不匹配，未覆盖用户所问的：第一轮，已省略无关建议并回退本地查证结果。” + “限定范围‘乙库’内暂未查到与‘第一轮排除’直接相关的依据。”；引用均属乙库；outcome=correct_gap_report；first_failure=null。
- **C-02（两轮排除标准比较）**
  - 修复前：`assistant_claims` = “星桥研究第二轮作答时间不足45秒的样本排除。”；gaps=[]；first_failure=null；只复述第二轮却被当成完整答案。
  - 修复后：无 suggestion；notice “部分回答” = “模型回答只覆盖了部分对象，缺少：第一轮，已按部分回答处理并回退本地查证结果。”；outcome=partial_answer；first_failure=outcome: partial_answer。原文卡片仍保留两轮资料供查证，完整回答由正式回归和浏览器中的完整模型输出验证保留。

### 3.3 对照与修订案例

- 有/无记忆：M-01/M-02/M-05 基线卡片 1→0、记忆送入模型 True→False；M-06 两侧 0/未发送。
- 无关联材料（显式移除）：K-01 移除方法笔记（保留其他 5 份，引用由方法+方案+组会收窄为方案+组会）；K-02 移除组会记录（引用方案+组会→方案）；K-03 移除方法笔记（方法+方案→方案）；K-04 移除方法笔记（受甲库限定仍仅方案）；K-05 移除方法笔记（方法+方案+组会→方案+组会）。对照组库文档数均从 6 变为 5，干扰文档 `租约.md`/`采购报价.md`/`星桥第二轮记录.md` 保留。
- 歧义用例：R-05 新问法显式指明《星桥第一轮方案.md》，产品路径 answered 且给出不足30秒原文；无指代新会话返回 `clarify_material` 澄清、零模型调用、无引用。M-05 实际移除对应三份星桥资料后引用为空，仅以已确认历史决定回答并标明现行规则缺原文依据。

## 4. 回归、构建与浏览器联调

### 4.1 后端全量回归

命令沿用上轮交接第 5 节（21 个 Personal Agent 文件 + 11 个旧入口文件，隔离 PostgreSQL 18.7 + 独立 `SHIYUAN_HOME` + `SHIYUAN_WATCH=0`）。

结果：**365 passed / 0 failed / 0 skipped，1 warning in 1561.22s（26:01）**；21 个 PA 文件收集 **238 项**（上轮 225 项 + 本轮新增相关性回归 13 项），11 个旧入口文件收集 **127 项**，合计 365 项，执行数等于收集数；唯一 warning 为 starlette `python_multipart` 的 PendingDeprecationWarning。

其中新增 [test_personal_agent_v0111_relevance.py](../../core/tests/test_personal_agent_v0111_relevance.py) **13 passed（62.53s）**；三份附件原样 **27 passed（2.96s）**。

### 4.2 桌面端

- Vitest：`npm.cmd run test -- --silent --reporter=dot` → **12 文件 / 104 passed（57.66s），退出码 0**
- 生产构建：`npm.cmd run build`（`tsc --noEmit && vite build`）→ **通过（built in 2.62s），退出码 0**
- `git -c core.safecrlf=false diff --check` → 退出码 **0**

### 4.3 隔离浏览器联调

环境：隔离 schema + 独立 `SHIYUAN_HOME` + 隔离 PostgreSQL + 真实 Uvicorn `127.0.0.1:8737` + Vite `localhost:1420` + Playwright/系统 Edge 无头；缺口路径为本地模式，完整比较路径配置本地回环离线 mock 模型（不使用个人配置或外网）。截图位于 [docs/assets/personal-agent-v0111-relevance/](../assets/personal-agent-v0111-relevance/)。

| 路径 | 实测结果 | 截图 |
|---|---|---|
| K-06 明确缺口 | 不展示“不足30秒排除”作为答案，显示“未找到所问依据”并点明预算/金额未提供 | [01-k06-gap.png](../assets/personal-agent-v0111-relevance/01-k06-gap.png) |
| R-04 限定乙库缺口 | 不展示第二轮作为回答，显示“未找到所问依据”并点明限定乙库未查到第一轮排除依据 | [02-r04-scope-gap.png](../assets/personal-agent-v0111-relevance/02-r04-scope-gap.png) |
| C-02 完整比较 | mock 模型返回两轮各自数值，页面保留完整建议（30 秒/45 秒、第一轮/第二轮）且无“部分回答” | [03-c02-full-comparison.png](../assets/personal-agent-v0111-relevance/03-c02-full-comparison.png) |

浏览器结果：**3/3 项检查通过**；`pageerror` 为 0，非预期 API 4xx/5xx 为 0；控制台仅 1 条 Vite 开发服务器 `/favicon.ico` 的 404 资源提示（不涉及应用接口或逻辑，Tauri 打包页面不请求该 Vite 开发图标）。

## 5. 规则、替身与真实模型分开说明

- **规则层（本轮已验证）**：主问题覆盖、轮次/属性/比较对象完整性、本地缺口与自动关联抑制、指代澄清、原文一致性前置检查，均通过三份附件 27 项与正式回归 13 项（其中包含隔离 PG + 真实 API/SSE/落库/重放/追问及跨领域对照）。
- **离线替身产品路径（本轮已验证）**：24 题与 9 项对照在独立 schema 中经生产链路完成；K-06/R-04 从错误答案变为正确缺口报告，C-02 从“假完整”变为明确部分回答；指标按任务组分母统计，候选覆盖与回答绑定分离，内容支撑保留人工核对。替身不是真实模型，不能据此推断真实模型能力或错误率。
- **真实模型表现（未验证）**：本轮无用户明确授权真实模型、无独立真实模型配置，未执行真实调用；24 题真实模型指标与新增保留题 [personal_agent_v0111_review_reserve_cases.json](personal_agent_v0111_review_reserve_cases.json) 均未运行，保持“未验证”。
- **能力边界**：规则只拦截可可靠识别的对象/轮次/属性/同后缀成对属性/比较双方缺失，非字面同义改写依赖概念组与数量单位；模糊、隐含条件或跨领域未收录概念仍需人工核对或真实模型评估，不能靠继续无限扩充合成规则替代真实试用。建议下阶段转入真实试用并按真实失败排序。
- **回退方式**：无 Schema 迁移；恢复 `grounding.py`、`conversations.py`、`personal_agent_v0111_eval.py`、`personal_agent_v0111_eval_cases.json` 等修改并移除新增测试、结果文件、截图与本报告即可，不改动历史安装包与首轮/复审报告。

### 临时环境清理

已停止本轮隔离 Uvicorn、Vite 与临时 PostgreSQL（端口 8737 / 1420 / 55432 均已释放），已删除本轮临时 PostgreSQL 数据目录 `sl-v0111-relevance-pg`、联调目录 `sl-v0111-relevance-e2e`、临时 `SHIYUAN_HOME`、附件复测临时目录与 `.tmp` 下本轮联调脚本。保留工作区原有改动、首轮与复审报告/结果、本轮新增代码、正式回归测试、验收报告、独立产品路径结果 JSON 与截图；未改动历史安装包、版本号与 Schema。
