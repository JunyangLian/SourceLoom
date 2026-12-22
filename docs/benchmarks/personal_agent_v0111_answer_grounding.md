# Personal Agent v0.11.1 · 配对实测后的回答修复验收报告

2026 年 12 月 21 日 · 依据 [ANSWER_GROUNDING](../PERSONAL_AGENT_V0111_ANSWER_GROUNDING.md) 第 2–5 节执行

## 1. 范围、约束与结论

| 项目 | 本轮记录 |
|---|---|
| 执行范围 | 仅修改 PA 回答核验、相关交付与测试：`core/shiyuan/personal_agent/grounding.py`、`conversations.py`、`understanding.py`、新增 `core/tests/test_personal_agent_v0111_answer_grounding.py` 与本报告 |
| 冻结项 | 普通检索、智能检索、评测口径、题库、Schema、版本号、前端、产品提示词均未改；未修改历史真实结果原件 |
| 真实模型外发 | 初轮离线 **0 次**；用户后续授权 `deepseek-v4-1-flash-261214` 验证并明确指示“放开 82 的限制”后，新增真实调用 **8 次**（M-05 4 次、K-01 4 次；单批上限 8、每组上限 4 与熔断/预算保护均保留），累计占用 **84**（原上限 82，按用户明确授权超出 2 次）；此前首次启动因隔离数据库缺失产生 **0 次传输**诊断，不计额度 |
| 修前复现 | 原附件 15 项独立实跑：**8 失败 / 7 通过**，无环境错误 |
| 修后结果 | 原附件 15 项原样通过；新增正式产品路径/核验回归 17 项通过（含 7 项 P0/P1 审计补测）；v0.11.1 核验/理解/相关性/复审合计 76 项通过；PA 基础回归 39 项通过；既有三份附件 27 项通过；live 评测回归 43 项通过；前端既有单测 9 项与 M-05/K-01 展示验证 2 项通过；真实模型验证 M-05 4/4 传输成功、K-01 4/4 传输成功（1 次回答内容不可解析，未重试） |
| 历史原件 | 19 个历史原件、配对试验 `batch.json`、`result_M-05.json`、`result_K-01.json`、原题库、评测入口与守卫 SHA-256 均未变化 |
| 停止状态 | 完成回归与报告后停止；未打包、未发布、未推送；临时 PostgreSQL、临时 Home 与临时脚本已清理 |

## 2. 修前复现（原附件 15 项）

```powershell
python -B docs/fixtures/test_personal_agent_v0111_decision_grounding.py.txt -v
```

修前：`Ran 15 tests ... FAILED (failures=8)`。失败项：`valid_inline_marker`、`valid_purchase_marker`、`reversed_order`、`reversed_purchase_order`、`swapped_object`、`current_rule_smuggled_into_history`、`unrelated_confirmation`、`collection_not_control`。修后同一命令：`Ran 15 tests ... OK`。

根因：
- `_strip_meta` 只移除 E 编号，M1 中的 `1` 被 `fact_checks.numbers` 当作事实数字，导致正确带 M 编号的决定被 `uncited`。
- `_memory_supports` 把所有记忆正文合并并允许任一记忆提供确认状态，未逐条核对项目、轮次、对象、肯否与先后顺序，也未禁止把记忆升级为现行规则或导师确认。
- `_requires_support` 未把“已控制/未控制/拟控制/协变量”等科研事实断言纳入核验，`_clause_supported` 也没有区分“问卷采集”与“已经控制”。

## 3. P0 修复：每个结论对应自己的来源

### 3.1 M 编号与事实数字分开

- 新增 M 编号解析与提取；`_strip_meta` 同时清理已识别 M/E 标签与空括号，避免 M1 的数字参与事实数值比对，真实数字/单位/序号/型号仍保留。
- 显式 M 编号先校验是否存在；未知编号返回 `invalid_reference`，错误编号或该条记忆不支持本句时不能靠删除标记或借用全局 E 放行；合法编号绑定对应记忆记录。
- 正文中提及 M 编号被追加到采用列表的路径已加过滤：若提及该编号的句子被核验移除，该文本追加编号不再留在最终 `used_memory_ids`，记忆卡也不会误标已采用。

### 3.2 逐项核对历史决定

- `_memory_supports` 改为逐条记忆独立支持，禁止跨记忆拼接或借用另一条记忆的确认状态；历史决定必须由同一条 `task_decision` 且 `user_confirmed=true` 的有效记录支持。
- 核对顺序（`先…再…/然后/后`）、对象（CJK bigram 覆盖，拒绝替换对象）、肯否、轮次与真实数字；有内联编号时只绑定对应记录；无内联编号时使用已声明且唯一支持的记录。
- 记忆只能支持历史偏好/决定，不能推成现行规则、现行条款或导师已同意/批准；含“现行规则要求”“导师已确认”等外部事实断言时拒绝走记忆支持。
- 覆盖 `action`、`inference`、`basis`、`gaps` 与复合句，并增加 `只给原文/别扩展` 等负例。

### 3.3 科研事实边界

- 新增通用控制类信号识别：区分“已完成控制/未控制/拟控制/建议可考虑控制”与“问卷采集/测量”，核对同一变量集合、极性、主体与证据中的控制声明；原文仅写采集时拒绝“已控制”，原文明确写已控制时保留。
- 正反例覆盖：采集 vs 已控制、证据已控制保留、不同变量/缺少变量、未控制、拟控制、另一组已控制、建议“可考虑控制”不误拦。

## 4. P1 修复：按问题交付，保留局部有效内容

### 4.1 M-05 历史决定与现行规则分列交付

- `conversations.py` 新增历史决定/现行规则问题识别与本地短答组装：
  - 用户明确问“之前怎么决定”且最终复核后仍有有效决定记录时，即使模型回答失效，也从该记录直接组装短答，标明记忆来源（如“你上次决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。”），标记该记忆被本地采用，保持 `mode=local`，不提高模型有效样本数。
  - 现行规则另查 E 原文：有原文依据时分别标注“现行规则可参考原文依据…；历史决定不等同于现行规则，请分别核对”；无原文时只说明“本次没有找到现行规则原文，暂时无法确认这项决定是否已写入规则”。
  - 无记忆且无文档时分别说明“没有查到你之前确认的决定”与“没有找到现行规则原文”，不再叠加泛化的“第一轮无依据”。
  - 只问现行规定时不附加历史决定；有 E 无 M、有 M 有 E 时来源分开；正文复用 M 内容仍受交付前记忆复核约束，删除/彻底删除后重放显示“相关记忆已删除/已变化”，旧决定正文被移除；下一轮上下文不再出现旧决定内容。
- 删句后清理悬空衔接词（“也可/此外/另外/同时”等），避免核验移除前句后留下无前文衔接。

### 4.2 K-01 设计限制补充

- `understanding.py` 新增 `supplement_method_limit_block`：当模型已有 inference 但只谈另一项问题、用户允许扩展、方案与笔记均在可见引用、变量一致且现有正文未覆盖“中间水平/峰值/只能比较两个点/额外观测”等限制时，复用原有 `_method_limit_block` 补充一次可核验的设计限制，引用两份原文，不重复卡片。
- 负例覆盖：仅看甲库、只给原文、别扩展、不同变量、缺方法笔记、已有正文覆盖时不补充；同题无方法笔记时不出现“中间水平/峰值”或方法笔记引用。
- 未修改前端与块 Schema；新块继续使用现有 `suggestion`/`notice`/`inference` 类型与标签。

## 5. 修前与修后同题正文对照

### 5.1 M-05（问题：“星桥第一轮的现行规则是什么？我之前怎么决定的？”）

| 阶段 | 场景 | 用户可见正文与来源 | 模型/卡片/本地与移除原因 |
|---|---|---|---|
| 修前真实配对实测 | 有决定记忆 | M1 卡片展示“星桥第一轮先核对品牌熟悉度，再定稿”；正文仅“当前全部可用知识库中暂未查到直接匹配的现行原文片段…”“现有材料未提供与‘第一轮’直接相关的依据”，未在正文交付具体决定 | 模型显式声明 M1，但引用核验 6 处 `uncited` 整答回退（`full_fallback`）；最终 `used_memory_ids=[]`，`mode=local` |
| 修前真实配对实测 | 移除决定 | 无 M1 卡片；仅泛化“未查到现行原文”“第一轮无依据”，未分别说明历史决定与现行规则两问 | 4 处 `uncited` 整答回退，未编造决定；两边模型效果不可比 |
| 修后离线产品路径（替身） | 有决定 + 模型错序被拦 | 正文块：“你上次决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。现行规则可参考原文依据：《星桥第一轮方案.md》（E1）、《星桥第二轮记录.md》（E2）；历史决定不等同于现行规则，请分别核对。” 来源：M1 记忆卡片 + E1/E2 原文依据 | 模型错序回答被 P0 核验拦截（`fallback_reason=模型结论与引用原文不一致…`），本地从有效决定组装短答并标 `mode=local`；`used_memory_ids=[pamem_…]`，记忆卡 `used=true`，模型有效样本不计 |
| 修后离线产品路径（替身） | 无记忆且无文档 | 两个说明块：“未查到现行原文”；“没有查到你之前确认的决定。本次没有找到现行规则原文，暂时无法确认这项决定是否已写入规则。” 无泛化“第一轮无依据” | 不编造决定，不附加历史；`mode=local`，`used_memory_ids=[]` |
| 修后离线产品路径（替身） | 有效显式 M1 | 正文块：“你此前决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。” 来源：M1；引用核验通过 | `mode=assisted`；记忆卡 `used=true`；SSE、落库、重放一致 |

### 5.2 K-01（问题：“要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？”）

| 阶段 | 场景 | 用户可见正文与来源 | 模型/卡片/本地与移除原因 |
|---|---|---|---|
| 修前真实配对实测 | 有方法笔记 | 原文卡含《方法笔记.md》“两个透明度水平只能比较两个点…中间水平峰值需要额外观测”；正文主要谈品牌熟悉度与资料缺口，未把设计与方法限制说清 | 引用《方法笔记.md》《星桥第一轮方案.md》《组会记录.md》；核验移除 4 处（`action_removed`、`basis_removed_with_action`），非整答回退 |
| 修前真实配对实测 | 移除方法笔记 | 引用《星桥第一轮方案.md》《组会记录.md》，不含方法笔记；正文分析品牌熟悉度混杂与资料缺口，最终可见内容未出现中间水平/峰值局限，也未冒用已移除笔记 | 核验移除 2 处（`number_or_unit` 1、`unsupported_claim` 1），非整答回退；双方模型有效交付可比较 |
| 修后离线产品路径（替身） | 有方法笔记，模型 inference 只谈品牌熟悉度 | 原文卡含方法笔记与方案；模型推断说明谈品牌熟悉度；本地补充“设计限制提示”：“现有设计只能比较已设组别之间的差异，不能据此判断中间水平是否存在峰值；建议补充相应水平的观测，或把结论限定在现有组别的比较上”，引用 [2,1]（方案与方法笔记） | 模型 `mode=assisted` 且已交付；补充块为本地可核验关联（复用 `_method_limit_block`），仅补一次；未把“不能判断峰值”说成“存在峰值” |
| 修后离线产品路径（替身） | 无方法笔记（同题/仅甲库/只给原文/别扩展） | 模型正常交付方案与组会记录分析；不出现“设计限制提示”、不出现方法笔记引用或中间水平/峰值断言 | 负例均不补充；范围与扩展控制保持 |

## 6. 实跑命令与结果

| 范围 | 命令 | 结果 |
|---|---|---|
| 原附件 15 项 | `python -B docs/fixtures/test_personal_agent_v0111_decision_grounding.py.txt -v` | **15 passed**（原样附件） |
| 新增正式回归 | `pytest -q tests/test_personal_agent_v0111_answer_grounding.py` | **17 passed**（P0 控制边界/顺序/确认/悬空衔接/复合句/编号采用；M-05 有效 M1、错序本地短答、正文提及编号移除、只问现行、无记忆无文档、撤销/复核异常/范围收紧后重放与下一轮、冲突来源分列；K-01 有笔记补充/无笔记/已有覆盖不重复/负例） |
| v0.11.1 核心回归 | `pytest -q tests/test_personal_agent_v0111_understanding.py tests/test_personal_agent_v0111_relevance.py tests/test_personal_agent_v0111_review_fixes.py`（与新增回归合并实跑） | **76 passed**（含新增 17 项 + 原有 59 项；3 分 37 秒） |
| 既有三份附件 | 复制 `grounding/relevance/review` 原样 `.py.txt` 到临时目录后 `pytest` | **27 passed**（3.18 秒） |
| PA 基础回归 | `pytest -q tests/test_personal_agent.py tests/test_personal_agent_conversations.py tests/test_personal_agent_memories.py tests/test_personal_agent_decisions.py tests/test_personal_agent_resume_review.py tests/test_personal_agent_resume_x7.py` | **39 passed**（2 分 13 秒） |
| 评测 live 回归 | `pytest -q tests/test_personal_agent_v0111_live_gate.py`；`live_guard.py + live_prep.py` | **12 passed**；**31 passed**（1 分 38 秒） |
| 前端实际展示 | 既有 `ConversationPanel.test.tsx` 5 项、`MemoryPanel.test.tsx` 4 项；临时 Vitest 用例渲染 `Workspace`/`ConversationPanel`：M-05 历史决定短答+记忆卡、K-01 设计限制提示+引用；临时测试已删除 | **9 passed + 2 passed**（未改前端源码） |
| 扩展 PA 批次（补充） | `beta32/beta41/beta53_fixes/beta54a_followups/beta54a_semantics/beta54a_semantic_eval` 等 12 文件批次 | 批次一 **80 passed** 后被手动中止；批次二 **67 passed** 后被手动中止；中止前无失败，未完成项不宣称通过 |
| 格式检查 | `git diff --check` + 新增/修改文件尾随空白检查 | 退出码 0；无尾随空白；仅既有 LF/CRLF 提示 |

说明：扩展 PA 批次中的长时/并发用例在 10 分钟工具时限内未全部结束，故按“未完成”单列；本轮直接受影响的 v0.11.1 核验、理解、相关性、复审、PA 基础与 live 回归均已完整跑完。

## 7. 修后真实模型验证（dsflash）

用户后续明确授权使用 `deepseek-v4-1-flash-261214` 验证，并指示“放开 82 的限制”。新建独立批次 [docs/benchmarks/personal_agent_v0111_answer_grounding_live/](personal_agent_v0111_answer_grounding_live/)：`batch.json`、`lineage.json`、两份预演 `plan_M-05.json` / `plan_K-01.json`、两份结果 `result_M-05.json` / `result_K-01.json` 及 `initial_connection_error/` 诊断。原历史与配对试验文件只读未改；评测入口、守卫、题库、产品代码未改。预演均为 `cases=1`、`controls.total=1`、`rounds=2`、`request_cap=4`、`zero_transport=true`、`transport_attempts=0`。

- **额度与保护**：本批 `total_request_budget=8`、`used_requests=8`、`settled_requests=8`、`reserved_requests=0`、`guard_stopped=false`、无 `.stop.json`；累计 76 + 8 = **84**（原 82 上限按用户明确指示放开；未再追加调用）。首次正式启动因隔离库 `shiyuan_live` 尚未创建发生 2 个 `case_error`，`call_attempts=0`、`transport_attempts=0`，已保留到 `initial_connection_error/`，不计额度；补库后重跑同一批上限 8。
- **M-05（4 次尝试，4 传输/协议成功，4 可解析）**：基线模型回答被核验判为整答回退（`issue_count=4`，`action` 2、`basis` 2；`uncited` 3、`unsupported_claim` 1；`categories=["full_fallback","basis_removed_with_action"]`），但本地短答已把决定交付到正文：可见内容为 M1 卡片 + “你上次决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。本次没有找到现行规则原文，暂时无法确认这项决定是否已写入规则。”，`mode=local`、`outcome=historical_decision_reported`，`used_memory_ids` 含该记忆；模型 `valid_model_samples=0`（`local_or_fallback_delivery`），不计模型成绩。无记忆对照模型有效交付但未编造决定，可见“没有查到你之前确认的决定。\n本次没有找到现行规则原文。”；`control_outcome=failed`、`control_model_valid=true`。双方 `model_comparable=false`（基线非有效模型交付），模型效果不可判定。模型实际声明 M1 与本地产出短答已分别记录，未把本地短答归功于模型正文。
- **K-01（4 次尝试，4 传输成功，3 可解析）**：有笔记基线回答阶段出现 `content_unparseable`（1 次连续失败后对照规划成功，未触发熔断；无重试），降级本地后在正文给出原文卡 E1 方法笔记 / E2 方案 / E3 组会记录，以及“设计限制提示”：“现有设计只能比较已设组别之间的差异，不能据此判断中间水平是否存在峰值；如果研究问题涉及中间水平，建议补充相应水平的观测，或把结论限定在现有组别的比较上。以上是依据两份原文的条件性提示，不代表实际存在峰值。”引用 [2,1]（方案、方法笔记）均 `current` 可定位；`mode=local`、`baseline_model_valid=false`。无笔记对照模型有效交付（`partial_answer`），引用仅《星桥第一轮方案.md》《组会记录.md》，无方法笔记、无中间水平/峰值断言、无冒用已移除来源。双方 `model_comparable=false`（基线非有效模型交付）。由于基线回答不可解析，本次真实模型未直接验证“模型有 inference 且只谈另一项问题时触发补充”的分支；该分支仅由离线替身产品路径验证（见第 6 节）。
- **技术/安全**：两组均无 `scope_leak_cases`、无停止标记、无导出失败、无未结预留；费用不可得保持 `null`。K-01 基线 `content_unparseable` 按原协议不自动重试、不换模型、不重跑；未保存密钥、原始请求或原始模型响应。
- **与原报告关系**：第 5、6 节为修前/修后离线结果；本节为真实模型修后结果，二者分列，不合并准确率，不据此宣称用户真的遗忘/知道某事；用户有用性仍待人工评价。

## 8. 原件校验、遗留限制与停止

- 历史 19 个原件、配对试验 `batch.json`/`result_M-05.json`/`result_K-01.json`、原题库、评测入口与守卫 SHA-256 本次复核全部一致；本轮新真实验证结果单独保存在 `personal_agent_v0111_answer_grounding_live/`，未覆盖历史真实结果。
- 真实模型验证已执行 8 次并停止；累计占用 84，系用户明确指示“放开 82 的限制”。此后未再发起任何真实模型请求。
- 遗留限制：原始线上模型回复未保存，修前只能引用最终可见结果与核验摘要，不能逐句还原被删内容；K-01 真实基线回答不可解析，模型 inference 有效时的补充分支未获真实模型直接验证；两组 `model_comparable=false`，不发布准确率；扩展 PA 批次部分长时/并发用例未完成（见第 6 节）；未修改前端源码，仅验证既有渲染对现有块类型的展示。
- 临时 PostgreSQL、临时 `SHIYUAN_HOME`、临时数据集副本、启动脚本与临时前端测试均已清理；未打包、未发布、未推送，完成验证与报告后停止。
