# Phase 4B：可选智能增强与知识编排

> 日期：2026-11-30  
> 范围：Task 33（Provider 抽象）、Task 34（项目策略与隐私）、Task 35（模型增强的最小闭环）、Task 36（模板知识页）  
> 约束：核心能力不依赖模型；模型输出只进候选池；未配置模型时明确标记 untested。

## 一、实现内容

### 1.1 Intelligence Provider（Task 33）

`core/shiyuan/intelligence.py`：

- 三模式：`none`（Standalone）、`local`（Ollama/OpenAI-compatible 本地）、`external`（云端）；
- 模式由现有 `answer` 设置推导，不另建一套模型配置；
- 任务级能力矩阵：摘要、分类、知识抽取、关系发现、冲突分析、知识编排、查询扩展；
- `resolve(task, project_id)` 返回是否允许、Provider 与原因：
  `not_enabled` / `unsupported_without_model` / `project_local_only` / `unknown_task`；
- `health_check` 只检查本地配置，不发网络请求，不返回密钥明文；
- 新增 `GET /api/intelligence` 供设置页读取三模式与任务能力。

### 1.2 项目隐私（Task 34）

- 修复审计发现的越权：旧 `/api/ask` 选云端模型时，如果绑定项目 `privacy_policy=local_only`，
  直接拒绝；未指定项目时，只要本次证据涉及 local_only 项目资产，也拒绝。
  Ollama/本地模型不受影响。Chat 已在 v0.6 退出，但知识增强沿用同一隐私策略。
- `intelligence.resolve` 同样按项目策略降级：外部模型在 local_only 项目下不可用；
  若同时配置了本地模型，则降级为 `local`，否则为 `none`。

### 1.3 模型增强的最小闭环（Task 35）

`intelligence.extract_candidates(conn, asset_id, project_id=None)`：

1. 按任务与项目策略选择 Provider；不允许时返回 `not_enabled`，不发起调用；
2. 取该资产当前版本的少量 chunk（默认 3，最多 10）；
3. 复用 `knowledge._request` 的统一请求层，要求只输出 JSON 事实，
   `statement/quote` 必须逐字来自给定 chunk；
4. 每条事实通过 `knowledge_atoms.submit` 进入候选池，来源标为
   `local_model`/`external_model`，**不自动晋升**，最多到 `pending_review`；
5. 非法 JSON、超时、无配置等异常返回 `failed`，Core Engine 不受影响；
6. 未知 `chunk_id` 或引文不在原文的条目被拒绝。

未做真实模型调用实验：本机没有可用于知识抽取的本地/外部模型凭据，
因此 Task 35 的“模型收益”保持 **untested**，只用 mock 请求验证了
“降级、隐私、候选池、拒绝无效证据”的行为。

### 1.4 模板知识页（Task 36）

`knowledge_pack.compile_page(conn, project_id=None)` + `GET /api/knowledge/page`：

- 章节：项目背景、资料来源、已知事实、关键参数、概念与定义、显式关系、
  相关主题、待核验候选；
- 每个条目带 `atom_id`、验证等级与证据资产；知识页是派生视图，不写入独立事实表；
- 没有内容的章节返回空列表，不生成占位结论；
- 不调用模型；模型编排留到有可用模型后再评测。

## 二、验证

| 项目 | 结果 |
| --- | --- |
| `test_intelligence.py` | 8 项：默认 standalone、外部配置、local_only 降级、本地模型放行、未知任务、模型候选不晋升、隐私阻断、非法输出降级 |
| `test_answer_privacy.py` | 3 项：项目内阻断、全局查询不泄露 local_only 资产、extractive 仍可用 |
| `test_knowledge_atoms.py` | 新增知识页测试 1 项 |
| 全量 | 400 项，397 passed / 3 个 LibreOffice 环境用例未运行（与本阶段无关） |

## 三、限制与下一步

- 模型增强只有接口与治理闭环，没有真实模型质量数据；不能声称 Local/External 优于 Standalone。
- 尚未实现模型调用审计表（Task 34 的调用审计、Token/费用记录），
  也未实现脱敏与撤销授权后的任务取消。
- 知识页只做模板编排；模型增强编排与引用校验需要在有模型后单独评测。
- 下一阶段：Task 37 MCP 知识包/候选提交 → Task 38–40 三模式、飞轮与真实 Agent 对照 →
  Task 41 三模式界面与 Chat 退出 → Task 42 交付。
