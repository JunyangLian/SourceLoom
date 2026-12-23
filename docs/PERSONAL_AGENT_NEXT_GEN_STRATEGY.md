# 拾源（SourceLoom）Personal Agent 下一代演进战略

> 参考对象：**Meta Muse / Muse Spark**、**xAI Grok / Grok Bot**、**Anthropic Claude Agent SDK**、**OpenAI Agents SDK** 公开开发文档与工程架构模式（2026）。  
> 目标：保留拾源在**本地隐私、确定性证据绑定、失效重核**上的核心护城河，补齐与主流个人代理在**自主工具循环、分层记忆、执行环境与主动例行任务**上的代际差距。

---

## 1. 主流个人代理架构共性拆解（开发者视角）

### 1.1 Meta Muse / Muse Spark
- **独立执行沙箱（Secure VM + Hatch Daemon）**：每个用户拥有隔离的 Linux 运行时容器（内置无头浏览器与工作区），将“模型推理”和“命令/浏览器执行”物理隔离。
- **四层记忆体系**：会话态（Session）→ 情景记忆（Episodic，动作/工具历史）→ 语义长期记忆（Semantic，可编辑 Vault / Markdown 索引）→ 程序记忆（Procedural，规则与连接器 Schema）。
- **凭证隔离与人类在环（HITL）**：代理容器内只持代理令牌（Surrogate Tokens），真实 API Key/支付凭证在网络边界代理层（Sentinel）校验策略后再注入；邮件发送、文件变更、支付等破坏性操作强制触发 pause-and-confirm。

### 1.2 xAI Grok / Grok Bot
- **“Tools in a Loop” 自治循环**：从固定步骤转向“给目标、不给死步骤”——模型通过 `/v1/responses` + `max_turns` 反复规划、调用工具、观察输出、调整计划，直到完成或交回控制权。
- **内置 + 自定义双轨工具面**：服务端内置 Web Search / X Search / Code Interpreter / Collections Hybrid Search；客户端通过 Function Calling 与 MCP 接入私有业务工具。
- **Collections 与 Routines**：文档集合持久化混合索引（词面 + 向量 + Rerank/RRF）；Grok Bot 支持定时/事件触发的例行任务（Routines）以及按职责自动委派子代理。

### 1.3 Anthropic Claude Agent SDK & OpenAI Agents SDK
- **上下文工程与渐进披露（Progressive Disclosure）**：不再把历史记忆全量塞进 Prompt，而是只注入轻量索引（如 `MEMORY.md` / `memory_summary.md`），让代理通过工具按需读取深层细节。
- **受控沙箱记忆工具 + 上下文压缩（Compaction）**：模型以文件操作（`view`/`create`/`str_replace`）读写受限于 `/memories` 前缀的持久化笔记，并在长循环触发 Token 上限时将关键结论落盘压缩。
- **子代理读写权限分离**：主协调器默认读写记忆；校验/审查子代理（Verifier）设为只读记忆（`read-only`）；后台审计子代理设为只写日志（`write-only`），防止中间噪声污染长期记忆。

---

## 2. 拾源 Personal Agent 诚实差距矩阵（7 维度）

| 维度 | Meta Muse / Grok Bot / Agent SDKs | 拾源当前（v0.13） | 差距判断 |
| --- | --- | --- | --- |
| **1. 执行循环** | 有界 `tools-in-a-loop`（`max_turns` + 动态重规划 + 工具反馈自纠） | 固定两步流水线（Step 1 改写查询 → 最多 2 次检索 → Step 2 合成） | **大差距**（复杂多跳问题受限） |
| **2. 记忆架构** | 四层分层记忆 + 渐进披露索引（`MEMORY.md`）+ 情景运行日志 | 扁平单层 `pa_memories`（最多召回 5 条拼入 Prompt） | **大差距**（长周期跨项目易过载或漏召回） |
| **3. 工具与连接器** | Code Interpreter / 无头浏览器 / MCP Client / 自定义工具 | 仅内部只读知识库检索（无受控表格计算、无外部 MCP Client） | **大差距**（算账/统计/跨应用任务做不了） |
| **4. 行动与凭证边界** | HITL 审批门禁 + Sentinel 代理令牌隔离 | 纯只读问答与记忆/跟进记录（无写操作审批管线） | **中差距**（定位偏研究查证，可按需补齐） |
| **5. 主动性（Routines）** | 时间/事件/Webhook 驱动的周期任务（晨报、监控、跟进） | 仅文档变更驱动的 `FollowupService`（无定时摘要与多源监测） | **中差距**（已有良好游标与队列底座） |
| **6. 证据可靠性与隐私** | 普遍依赖云端大模型与软性引用提示，弱失效重核 | **fail-closed `E#`/`M#` 结构化 `claims` 绑定 + 草案/废止拦截 + 撤出/换版实时失效 + `local_only` 隐私防火墙** | **拾源领先（核心护城河）** |
| **7. 多代理协作** | Orchestrator + Memory Curator + Verifier 权限分层 | 单协调器串联本地规则与单次模型调用 | **中差距**（长期记忆维护容易耦合） |

---

## 3. 差异化定位：不要照搬云端 VM

主流消费级个人代理（Muse / Grok Bot）强调“云端全能代办”，但**天然弱于本地隐私隔离、版本化证据审计与零幻觉承诺**。拾源的正确演进路线不是复制一个云端浏览器，而是打造：

> **「本地优先、可审计、零越权的个人研究与知识代理」**  
> — 保留 **本地隐私 + fail-closed 证据绑定 + 实时失效重核** 护城河，精准吸收主流生态中最具杠杆率的 4 个原语：**有界工具循环、渐进披露四层记忆、本地零重依赖计算工具 + MCP Client、主动例行任务（Routines）**。

### 3.1 打包体积与零重依赖红线（守住 v0.12.0 177 MB 瘦身成果）
基于 `v0.12.0`（commit `3a60ce7`）已落地的精简基线（移除 `ctranslate2`/`sentencepiece`/`winsdk`/`cv2` videoio 等重依赖，`shiyuan-core.spec` 通过 `collect_submodules('shiyuan.personal_agent')` 自动收录纯 Python 子模块）：
- **本轮 v0.13 全部改动零新增 pip 依赖、零二进制膨胀（安装包增量 ≈ 0 MB）**：新增模块均为纯 Python，`pgvector 0.8.7` 已内置于现有 `pg0-embedded` PostgreSQL 18.7 中。
- **后续 v0.14–v0.16 严守边界**：不把无头浏览器、DuckDB/pandas/scipy 等重计算包或重型本地 ML 引擎塞进 177 MB 基础安装包；所有重型扩展均沿用 `ctranslate2` 的可选插件思路，以**外部可选 MCP Server** 按需挂载。

---

## 4. 三阶段演进路线（v0.14 → v0.16）

### v0.14：受控工具循环 + 渐进披露四层记忆（最高性价比）
1. **升级执行循环为有界 `tools-in-a-loop`（`max_turns=4`）**：
   - 将现有能力封装为 5 个严格只读、带作用域守卫的内部工具：
     - `search_kb(query, source_id?, ext?, top_k?)`（复用 `search` + `pgvector 0.8.7`）
     - `read_window(chunk_id, before?, after?)`（精确按需扩窗读上下文，而非固定 280 字截断）
     - `inspect_table(asset_id, sheet?, filter?)`（结构化表格精确查行）
     - `recall_memory(topic, layer?)`（按层按需读取，不一次性灌满 Prompt）
     - `verify_claims(claims)`（直接调用 `personal_agent/verification.py` 作为回路内自检工具，让模型发现引用/单位/状态升级错误时可当轮修正一次）
   - 保留 `ResumeBudget` 总耗时、总调用数与 `local_only` 硬拦截。
2. **四层记忆渐进披露**：
   - **Session**：当前会话近几轮摘要 + 活动目标状态（配合长对话自动 compaction）。
   - **Episodic**：只读任务执行轨迹表（`pa_episode_logs`：查了什么、哪个判断被撤回、哪份文件缺证据），避免重复踩坑。
   - **Semantic**：现有 `pa_memories`（绑定 `version_id` / `quote_hash` 的长期事实与决定），向 Prompt 只注入轻量 **Topic Index（类似 `MEMORY.md`）**，细节由 `recall_memory` 按需拉取，并支持双向导出可读 Markdown Vault。
   - **Procedural**：用户显式固化的输出模板、学科规则与审批偏好。
3. **Track B 转正并裁撤冗余正则**：在授权真实模型评测集上验证 `claims` 绑定一次通过率（目标 `>= 90%`）后，将 `claims` 升为主契约，逐步删减 `grounding_claims.py` 中用于猜测自由文本的启发式中文正则。

### v0.15：零重依赖本地表格计算 + MCP Client + HITL 审批门禁
1. **零新增重依赖的受控表格/统计计算工具（替代云端 Code Interpreter，0 MB 包体增量）**：
   - 针对科研/财务用户高频的 CSV/XLSX 汇总、基础统计与差值对比，复用现有 **PostgreSQL 18 只读临时表** + Python 标准库（`csv` / `decimal` / `statistics`）+ 安装包已内置的 `openpyxl` / `numpy`（严格限制内存与 10s 超时，无网络访问），结果数字强制携带计算脚本哈希与源表行号引用。
   - **明确不引入 DuckDB / scipy / pandas / 无头浏览器**到基础安装包，守住 `v0.12.0` 的 177 MB 瘦身红线。
2. **MCP Client 连接器生态**：
   - 拾源目前是 MCP **Server**；v0.15 增加受控 MCP **Client** 注册表（如日历、邮件只读、GitHub/Notion/Zotero），每个外部工具配置独立 `read_only` / `allow_cloud` 权限边界；重型能力（如浏览器自动化、外部 SaaS 同步）统一作为可选外部 MCP 插件按需接入。
3. **HITL 审批门禁与凭证隔离**：
   - 任何写操作（导出报告、写入任务、同步外部日历/笔记、调用付费外部工具）均通过统一的 `ApprovalCard` 暂停等待用户确认；凭据永不进入模型上下文或工具输出，沿用 `secrets_store` 在执行边界代理注入（对齐 Muse Sentinel 模式）。

### v0.16：主动例行任务（Routines）+ 专用子代理分工
1. **升级 `FollowupService` 为本地 Routines 引擎**：
   - 在现有游标扫描 + 退避重试 + 去重队列之上增加时间触发（cron/每日/每周）与外部事件触发（MCP 新论文/新合同到达）。
   - 内置 3 类高价值零噪声 Routine 模板：合同/期限到期巡检、课题新版本差异简报、本周研究进展摘要（均输出严格带 `E#`/`M#` 引用的卡片，依赖源失效即自动撤回）。
2. **职责分离的轻量多代理协作（借鉴 OpenAI Agents SDK）**：
   - **Orchestrator**：主对话与工具循环（只读长期记忆 + 写入当前会话）
   - **Verifier**：独立核验子代理（只读记忆 + `verification.py`，专注发现数值/状态/跨批次冲突，零写权限）
   - **Memory Curator**：后台异步记忆策展子代理（仅在轮次完整交付后提炼候选记忆/更新索引，写入状态为 `pending_confirm`，绝不擅自覆盖用户已确认决定）

---

## 5. 阶段量化验收指标

| 阶段 | 关键指标 | 目标阈值 |
| --- | --- | --- |
| **v0.14** | 多跳/跨文档复杂问答完成率 | 较固定两步基线 +20% |
| **v0.14** | Track B `claims` 一次绑定通过率 | >= 90%（剩余 fail-closed 回退） |
| **v0.14** | `local_only` 外发零泄漏 | 0 次（红队必过） |
| **v0.14** | 单轮交互 Prompt 记忆 Token 占比 | 下降 >= 50%（渐进披露） |
| **v0.15** | 表格/统计计算题数值准确率 | >= 98%（带可复现脚本哈希） |
| **v0.15** | 写操作未审批执行次数 | 0 次（HITL 强门禁） |
| **v0.16** | Routine 失效依赖误展示率 | 0%（实时重核撤回） |
| **v0.16** | Routine 无关打扰率（用户 dismiss） | < 10% |
