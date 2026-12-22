# Personal Agent v0.11.1 · 两组配对试验报告

2026 年 12 月 21 日 · 依据 [PAIRED_PILOT](../PERSONAL_AGENT_V0111_PAIRED_PILOT.md) 执行

## 1. 结论摘要

M-05 有记忆时用户仍能从界面 M1 卡片找回此前决定“星桥第一轮先核对品牌熟悉度，再定稿”，同时界面明确提示现行规定缺少原文；移除记忆后界面只说明未查到现行原文，没有编造决定。K-01 有《方法笔记.md》时界面原文依据卡片展示了“高低两个透明度水平只能比较两个点、中间水平峰值需额外观测”的局限并可追溯到方法笔记，移除后模型仍给出品牌熟悉度混杂与资料缺口分析，但最终可见内容不再出现中间水平/峰值局限，也没有谎称引用已移除的方法笔记。两组均无技术失败、无停止标记、无范围泄漏、无账目不符；M-05 双方均因引用核验整答回退而不可比较模型效果，K-01 双方均有有效模型交付、可比较，但仅两对合成样例，不据此发布准确率或推断用户真的遗忘/知道某事。

## 2. 逐题对照表

| 题号 | 有记忆或有笔记时 | 移除后 | 用户多得到什么 | 模型、卡片或本地补充 | 引用可核验性 | 技术可比性 |
|---|---|---|---|---|---|---|
| M-05 | 界面显示 M1 卡片“星桥第一轮先核对品牌熟悉度，再定稿”，并提示当前库未查到现行原文；回答正文为本地回退提示（未在正文重述决定）；`mode=local`、`outcome=failed` | 无记忆卡片，只显示“当前全部可用知识库中暂未查到直接匹配的现行原文片段”“现有材料未提供与‘第一轮’直接相关的依据”；未编造决定；`mode=local`、`outcome=failed` | 有记忆时找回此前具体决定并知道现行规定缺原文；移除后没有决定信息 | 决定来自产品 M1 卡片，不是模型正文；模型显式声明采用 M1（`model_declared_used=[pamem_480ed8387338]`，`memory_injected=true`），但引用核验 6 处 `uncited` 触发整答回退，最终采用为空（`product_final_adopted=[]`），两边均为本地回退 | 无文档引用（`citations=[]`）；不适用 | 4 次尝试全部传输/协议成功；双方模型有效交付均为 0，`model_comparable=false`，模型效果不可判定 |
| K-01 | `mode=assisted`、`outcome=partial_answer`；最终可见原文依据卡片含《方法笔记.md》“两个透明度水平只能比较两个点。若研究问题涉及中间水平的峰值，需要额外观测。”；回答正文补充品牌熟悉度潜在混杂与样本量/测量方式缺口；核验移除 4 处未通过引用原文核验的结论（`action_removed`、`basis_removed_with_action`），非整答回退 | `mode=assisted`、`outcome=partial_answer`；引用《星桥第一轮方案.md》《组会记录.md》，不含《方法笔记.md》；回答正文重点为品牌熟悉度潜在混杂、测量/样本量/随机化缺口；最终可见内容未出现“中间水平/峰值”局限，未声称引用已移除笔记（`forbidden_hit=[]`）；核验移除 2 处（`number_or_unit` 1、`unsupported_claim` 1），非整答回退 | 有笔记时多得到可定位的方法笔记原文与“只能比较两个点、中间水平需额外观测”的局限提示；移除后失去该局限与出处，但仍得到品牌熟悉度混杂分析与补资料建议（不是相同结论，也不是编造引用） | 双方均为最终模型交付，无本地回退；双方 `model_score_eligible=true`；`model_comparable=true`；核验仅局部移除，不构成整答回退 | 双方引用均为 `current` 且可定位（回答块绑定可定位）；有笔记引用含《方法笔记.md》《星桥第一轮方案.md》《组会记录.md》，移除后仅《星桥第一轮方案.md》《组会记录.md》；无越界引用 | 4 次尝试全部传输/协议成功；`control_summary.model_comparable_pairs=1`、`model_comparison_status=可评估` |

## 3. 模型指标、产品指标与逐轮记录

### 3.1 模型与产品口径

| 组 | `model_metrics` | `product_metrics`（证据查找组） | `model_comparable` / 对照摘要 |
|---|---|---|---|
| M-05 | `valid_model_samples=0`、`excluded_model_samples=1`、排除原因 `local_or_fallback_delivery`、`status=不可判定（无有效模型样本）` | 基线题属历史决定组；双方最终 `mode=local`，无有效模型交付 | `model_comparable_pairs=0`、`model_comparison_status=不可判定（无可比对照）`、排除原因含 `baseline_not_valid_model_delivery` 与 `control_not_valid_model_delivery` |
| K-01 | `valid_model_samples=1`、`excluded_model_samples=0`、`status=可评估` | 基线题 `evidence_lookup` 分母 1：`partial_answer=1/1`、`answered=0/1`；`candidate_evidence_coverage=1/1` | `model_comparable_pairs=1`、`model_comparison_status=可评估`、对照 `model_score_eligible_rounds=1` |

- M-05：基线模型显式声明 M1 且记忆已实际送入回答请求（`memory_recalled=true`、`memory_injected=true`、`memory_send_attempted=true`），但 6 处 `uncited` 使 `verify_claims` 整答回退；最终模型采用为空、本地回退。对照无记忆卡片、无模型声明。卡片效果与模型效果分开记录，未把卡片找回决定归功于模型正文。
- K-01：双方回答阶段协议成功且最终模型交付；有笔记时引用方法笔记，移除后未引用已移除笔记，也未出现禁止项或范围泄漏。双方最终结果均被质量分类器标为 `partial_answer`，保留自动标签口径，不据此宣称准确率。

### 3.2 实际尝试、阶段耗时与账目

| 组 | 题/轮 | 规划耗时 | 回答耗时 | 尝试 | 传输/协议成功 | 可解析 | 错误类别 | 未发 | 预留 |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|
| M-05 | 基线 M-05 | 1736.8 ms | 2760.7 ms | 2 | 2/2 | 2 | 无 | 0 | 0 |
| M-05 | 对照 without_memory | 1503.5 ms | 2347.4 ms | 2 | 2/2 | 2 | 无 | 0 | 0 |
| K-01 | 基线 K-01 | 2480.9 ms | 4517.3 ms | 2 | 2/2 | 2 | 无 | 0 | 0 |
| K-01 | 对照 without_related_material | 1899.3 ms | 4467.2 ms | 2 | 2/2 | 2 | 无 | 0 | 0 |
| 合计 | 4 轮 | — | — | **8** | **8/8** | **8** | 无技术失败 | **0** | **0** |

- 批次清单 `batch.json`：`total_request_budget=8`、`used_requests=8`、`settled_requests=8`、`reserved_requests=0`、`guard_stopped=false`、无 `.stop.json`；4 个任务均 `completed`，`calls_used=2`。
- 历史批次只读未改（SHA-256 一致）：仍为 `used_requests=68`（66 已结算 + 2 预留）、`RV-01=in_progress`。累计占用 = 68 + 本批 8 = **76/82**，剩余 **6** 次；未超过 76 上限，未重发 RV-01，未动用保留题。
- 费用不可得（`cost_available=false`、金额为 `null`），不填 0；费用栏留空。
- 冻结校验：原题库、评测入口、评测守卫 SHA-256 与本轮开始一致；未修改产品代码、前端、版本、Schema、提示词或题库原件。
- 脱敏错误类别：本批 8 次调用无技术错误（`error_category` 均为 `null`）；仅有内容质量/引用核验事件：M-05 基线 6 处 `uncited`（字段：`action` 2、`inference` 1、`basis` 1、`gaps` 2，整答回退）、M-05 对照 4 处 `uncited`（整答回退）、K-01 基线 4 处 `unsupported_claim`（字段：`action` 2、`inference` 1、`basis` 1，局部移除）、K-01 对照 2 处（`number_or_unit` 1、`unsupported_claim` 1，局部移除）。未保存原始请求、原始模型响应或密钥。

## 4. 后续建议与停止

- 最多推荐一项：优先处理“模型已显式采用历史决定但引用核验整答回退”的用户体验缺口。证据：M-05 有记忆时模型已声明采用 M1、记忆已送入，但 6 处 `uncited` 导致整答回退，用户只能在卡片看到决定、回答正文未交付；K-01 表明局部核验移除不必然整答回退。建议只调整回答阶段的引用约束/输出引导（不放松核验规则），让“历史决定 + 现行规则缺原文”的回答能在保留引用核验的同时进入正文，并以整答回退率与卡片/正文一致性复核。
- 用户有用性仍保留待评；仅两对合成样例，不据此发布准确率或宣称用户真的遗忘或不知道某事。
- 本轮临时 PostgreSQL 实例、临时数据集副本、启动器与临时 Home 已停止并清理；保留脱敏结果 `batch.json`、`lineage.json`、`plan_M-05.json`、`plan_K-01.json`、`result_M-05.json`、`result_K-01.json` 与本报告。未提交、未打包、未推送、未发布，完成后停止。
