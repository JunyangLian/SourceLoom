# 拾源 Personal Agent 外部大模型调用链路审查

- 日期：2026-12-17
- 工作区：本地 Schema `v19` 工作区（含 5.3 修复、5.4A 主动跟进及其评审修复；未提交、未发布）
- 范围：多轮对话、任务续接、记忆提取、记忆维护、主动跟进、候选筛选与语义判断；后台知识抽取、智能检索、翻译/传真的模型使用只作对照说明
- 性质：**只审查与验证，未改造模型架构**
- 真实联网联调：**未验证**。本机环境变量没有可用的外部模型凭据；个人应用目录（`data/pg0-uri` 指向的个人库）未读取也未使用（用户已拒绝访问个人数据），因此不存在"已获授权的独立模型配置"。下文所有调用次数、账本条数均来自离线测试替身（`knowledge._request` stub），不代表真实联网表现。

---

## 1. 统一入口：一个配置、三道门禁、一本账

所有模块都不直接发 HTTP，而是汇聚到同一条链路：

```
业务模块
  └─ model_settings.load_settings(conn)        设置页的 provider / base_url / model / api_key(DPAPI) / allow_cloud / reasoning_effort / max_tokens
       └─ privacy_gate.authorize_model(...)    intelligence.resolve(task) 能力矩阵 + 项目/来源/资产 local_only + 本地 Ollama 回退
            └─ usage_ledger.check_budget()      SHIYUAN_DAILY_LLM_CALLS（默认 0 = 不限）
                 └─ knowledge._request(settings, messages, timeout, json_mode, max_tokens, extra_payload)   OpenAI 兼容 / Ollama 协议
                      └─ usage_ledger.record(...)   按估算 token 记账（PA 经 resume_model._safe_commit_usage，其他模块各自调用）
```

| 环节 | 位置 | 说明 |
|---|---|---|
| 配置读写 | [model_settings.py](../../core/shiyuan/model_settings.py#L58-L140) | `provider` 默认 `extractive`（不调用任何模型）；`api_key` 用 Windows DPAPI 加密存 `app_settings`；外部模型需 `allow_cloud=True` 且有 key、地址非本机 |
| 任务能力矩阵 | [intelligence.py](../../core/shiyuan/intelligence.py#L20-L130) | 8 类任务；`none` 全不支持，`local` 除冲突分析外均支持，`external` 全支持 |
| 隐私与回退 | [privacy_gate.py](../../core/shiyuan/privacy_gate.py#L105-L159) | `project_is_local_only` / `source_has_local_only_project` / `local_only_asset_ids` 任一命中则阻断云端；配置了 Ollama 时回退本地模型，否则 `none` |
| 每日额度 | [usage_ledger.py](../../core/shiyuan/usage_ledger.py#L21-L28) | `SHIYUAN_DAILY_LLM_CALLS`，默认不限；`check_budget` 按当日 `cognition_usage_ledger` 计数 |
| 传输层 | [knowledge.py](../../core/shiyuan/knowledge.py#L158-L203) | `temperature=0`；OpenAI 兼容时 `json_mode` → `response_format=json_object`；`max_tokens` 取调用参数 > 设置 > 2000 |

结论：**各模块复用的是同一个设置页配置**，没有模块级独立模型配置，也没有模块偷偷读别的配置表。

---

## 2. 逐模块：本地做什么、模型做什么、何时触发

### 2.1 多轮对话（`conversations.stream_prepared_turn`）

| | 内容 |
|---|---|
| 本地 | 显式"记住/忘掉"指令解析与落库（[memories.py](../../core/shiyuan/personal_agent/memories.py) `parse_explicit_memory_command`，**不经模型**）；跨会话记忆召回与 `[M#]` 注入；本地查询抽取 `_extract_conversation_queries`；检索 `_retrieve_cross_library`（本地排序、上限 8 条、复核引用）；主题锚点、范围判定、歧义澄清、任务匹配、引用与失效块、本地整理回答、消息持久化、维护事件入队 |
| 外部模型 Step 1 | `resume_model.plan_queries`：基于问题、任务目标/下一步、硬约束、已绑定文件名，提出最多 2 条补充检索词（≤40 字） |
| 外部模型 Step 2 | `_synthesize_conversation_model` → `_invoke_json_model`：只在给定 `E#` 证据池内选择引用并撰写动作/推断/依据/缺口 |

触发条件（[conversations.py](../../core/shiyuan/personal_agent/conversations.py#L1886-L1906)、[L2013-L2038](../../core/shiyuan/personal_agent/conversations.py#L2013-L2038)）：
1. `ResumeBudget.can_call_model()`：`model_calls < 2` 且剩余工作时间 > 0.5s；
2. 本轮未取消；记忆召回不含 `local_only` 内容（`memory_has_local_only` 为假）；
3. `authorize_resume_model(source_id=turn_source_id, asset_ids=...)` 允许（隐私门禁 + 额度）；
4. Step 2 另要求证据池非空或已有失效项。

本地预筛（会决定模型看到什么）：本地查询总是排在模型查询之前；证据池最多 `MAX_CONVERSATION_CITATIONS = 8` 条（[conversation_models.py](../../core/shiyuan/personal_agent/conversation_models.py#L11)）；送入前后各实时核验一次，每条摘录截断 280 字符（[conversations.py](../../core/shiyuan/personal_agent/conversations.py#L1960)）。

### 2.2 任务续接（`resume.resume_task`）

| | 内容 |
|---|---|
| 本地 | 任务/检查点装载、本地查询抽取、检索与排序、锚点评分、证据池编号与复核、本地降级建议、降级原因记录 |
| 外部模型 Step 1 | `plan_queries`，同样受 `text_matches_anchors` 过滤（[resume_model.py](../../core/shiyuan/personal_agent/resume_model.py#L510-L512)） |
| 外部模型 Step 2 | `synthesize_suggestion`：在 `E#` 内给出 `action / basis / selected_ids / gaps / insufficient_evidence`，action 长度 6–220 且排除空泛表达（[resume_model.py](../../core/shiyuan/personal_agent/resume_model.py#L590-L593)） |

触发条件与对话一致（[resume.py](../../core/shiyuan/personal_agent/resume.py#L787-L813)、`L1078` 附近）；总预算 24s、工作截止 20s、单次 ≤8s、最多 2 次模型调用与 2 次检索（[resume_models.py](../../core/shiyuan/personal_agent/resume_models.py#L11-L18)）。

### 2.3 记忆提取

**完全不使用模型。** 两条路径都是确定性规则：
- 用户显式"记住：…/忘掉：…"→ `memories.parse_explicit_memory_command` + `create_from_explicit_instruction`（[conversations.py](../../core/shiyuan/personal_agent/conversations.py#L1568-L1616)）；
- 自动偏好：轮次结束后由 `maintenance._extract_stable_preference` 正则识别稳定偏好线索（`以后/每次/默认/统一…`）+ 主题词表（[maintenance.py](../../core/shiyuan/personal_agent/maintenance.py#L30-L36)、`L134`）；
- 资料摘记 `source_note`：检索命中后按本地规则取摘录并绑定引用。

后果：换个说法的偏好（"往后都先列结论"不含"以后/每次/默认"）不会被自动记住；结构化摘录也依赖本地规则。

### 2.4 记忆维护（`maintenance.py`）

**完全不使用模型。** 全部为规则引擎：事件队列 `turn_completed / source_changed`；偏好去重与抑制摘要；资料规则抽取与对齐 `rule_matcher.py`（项目、轮次/分组、指标修饰、动作与否定、适用对象、方向、单位、量纲）；改版后自动演化/冲突/待复核；撤销与冲突仲裁；v17/v18 存量修复。模型**不参与**"新版是否推翻旧结论"的判定，反转与范围变化完全依靠本地纯函数。

### 2.5 主动跟进（`followups.py`，本轮 5.4A）

| | 内容 |
|---|---|
| 本地 | 可用版本判定（`selected=1`+`AVAILABLE`+`source active`+`parse_artifacts ok`+`version confirmed/current`）；复合游标签约；主体预筛 SQL；切句与 span 锚定；`judge_clause` 判定（主体、标题/正文项目实体、限定词全覆盖、未定表述、轮次一致、有效期内）；`_build_chunk_ref` + `verify_references` 现行核验；静默候选与失效投影；游标/停止条件/失效 |
| 外部模型（可选复核） | `_model_judgement`：在本地判定的最多 `MAX_DIRECT_REFS = 3` 条候选内选择 `C#`、给出一句原因与最多 3 条未决条件；编号非法 → 整条判 `invalid_model_json`，选空或与本地相左 → `candidate / model_rule_disagreement` 不出卡 |

触发条件（[followups.py](../../core/shiyuan/personal_agent/followups.py) `_check_version`）：
1. 跟进为 `active` 且范围未失效；
2. 该版本存在通过 `judge_clause` 的直接候选；
3. 所有候选引用 `verify_references` 为 `current`；
4. 复核身份 `review_key = hash(跟进, 直接候选片段集合)` 已被原子占用（`reviewing`）——**同一输入只调用并记账一次**，重启/副本/并发第二路直接跳过；
5. `use_model=True`、`ResumeBudget.can_call_model()` 通过、`authorize_resume_model` 允许（含额度）。

### 2.6 候选筛选、对比、决定（`evidence` / `compare*` / `decisions` / `rule_matcher`）

**全部本地、不调用模型。** 引用锚定、单位换算、阈值与方向判定、候选排序、约束校验、决定评估均确定性实现；这也是 SQL Spy 隔离断言一直通过的原因。

### 2.7 相关但非 PA 的模型调用（对照）

| 模块 | 调用点 | 门禁/记账 | 用途 |
|---|---|---|---|
| 智能检索 `smart_model.py` | `knowledge._request(... max_tokens=640, extra_payload={"thinking":{"type":"disabled"}})` | `authorize_model("query_expansion")` + `check_budget` + `usage_ledger.record` | 仅当本地解析 `should_call_model` 判定需要时做查询词改写 |
| 知识抽取 `intelligence.extract_candidates` | `knowledge._request(...)` | `resolve("knowledge_extraction")`，**自身未调用 `check_budget` / `usage_ledger.record`** | 从资产前 3 个分片（每片截 1200 字）提候选知识，只进候选池 |
| 旧 Agent `agent.py` | `knowledge._request(...)` | `authorize_model` + `usage_ledger.record` | `/api/agent/query` 兼容回答 |
| 翻译/传真 `translation.py` / `facsimile.py` | `knowledge._request(...)` | 各自设置 | 翻译、传真正文 |

---

## 3. 外部模型的实际触发条件（汇总）

任一条不满足都不会发出外部请求：

1. **设置页配置**：`provider` 为 `openai`（非本机地址）或 `ollama` 指向远程；`model` 非空；外部还需 `allow_cloud=true` 且有 `api_key`、`base_url` 非本机地址（[intelligence.py](../../core/shiyuan/intelligence.py#L56-L70)）。
2. **能力矩阵**：`intelligence.resolve(task)` 对应任务为 `supports_* = true`（`none` 全不支持）。
3. **隐私门禁**：所选范围/资产不属于 `local_only` 项目；否则回退本地 Ollama 或拒绝（reason `privacy_blocked` / `project_local_only`）。
4. **每日额度**：环境变量 `SHIYUAN_DAILY_LLM_CALLS` 未耗尽；默认 0 表示不限制。
5. **单次预算**：对话/续接 `ResumeBudget`：最多 2 次模型调用、单次 ≤8s、工作截止 20s、总预算 24s；跟进：总预算 20s、截止 18s、`max_model_calls = max_followups`（默认 20）。
6. **调用方前置**：字面/规则预筛命中、未取消、非 `local_only` 记忆、证据引用现行有效。

---

## 4. 哪些本地预筛可能导致模型看不到有效候选

按"模型只能从本地挑出的候选里选"的顺序：

| 位置 | 预筛规则 | 漏发给模型的风险 |
|---|---|---|
| [followups.py](../../core/shiyuan/personal_agent/followups.py) `_subject_in_version` | SQL `LIKE '%主体%'` 命中版本才加载 | 用户写"星桥"，原文写"星桥问卷/该项目"即可漏；反之若主体词过宽（如只写"研究"）会大量加载。**同义词、代称、缩写完全无法覆盖**，且这种情况不留下任何候选记录 |
| `extract_clauses` | 按 `[。；;！!？?\n]` 切句、句长 ≥6、完全相同句子去重、含注入特征的整片跳过、只认 Markdown `#` 标题 | 无标题的 docx/pdf 解析文本没有轮次/分组路径；表格行、无标点长句、编号条款列表容易被切坏或整句缺失 |
| `judge_clause` | 主体子串命中；项目实体由 `_extract_project`（`…研究/项目/实验/合同/采购…` 后缀）抽取，标题或正文抽到别的项目即拒；`_must` 限定词逐个字面子串命中；`_UNSETTLED_RE` 正则判定"未定"；轮次集合必须等于候选集合 | 同义改写（"受试者"vs"样本"、"提前解约"vs"提前终止"）、否定/委婉表述（"原则上不纳入"、"建议保留"）、跨句条件（限定词在上一句）都会被挡。`_UNSETTLED_RE` 是词表启发式，"待……再议"与"待导师确认后执行"同样拦截，可能误拦已可用的条文 |
| `_check_version` 候选上限 | 直接候选按启发式打分排序只取 `MAX_DIRECT_REFS = 3` 条送模型 | 一篇文档有 4 条以上合规条款时，第 4 条起简化到本地决定，模型无法再选 |
| 占用幂等 | `review_key` 只含"跟进 + 直接候选片段集合" | 如果候选集合因本地预筛变化（例如只改了标题），会得到新 `review_key` 再调一次模型；反之若本地判定从"直接"变成"不直接"，模型不会被通知 |
| 对话/续接 `plan_queries` | 模型查询必须通过 `text_matches_anchors`（与问题/目标/约束有字词重叠）；模型查询最多 2 条、≤40 字；本地查询固定在队首 | 模型提出的真正同义改写（零字面重叠）被当作无关查询丢弃 |
| 对话证据池 | 本地检索与排序、最多 8 条、摘录截 280 字、跨库范围受 `turn_source_id` 限制 | 排序靠后的有效材料模型看不到；长条款被截断后模型只看到前半句 |
| `smart_model.should_call_model` | 本地词典/规则判定无需模型则直接返回 | 极端口语化查询不触发改写 |
| `intelligence.extract_candidates` | 只取前 3 个分片、每片 1200 字 | 长文档后半部分不会进入知识候选抽取 |

---

## 5. 哪些语义判断适合交给外部模型

按"本地规则天然做不好、且错了代价可控"排序：

| 优先级 | 语义判断 | 现状 | 建议职责 |
|---|---|---|---|
| 高 | 缺口与依据的语义匹配（同义、代称、跨句限定） | 跟进仅字面匹配，模型只能在 3 条字面候选里选 | 本地先做**宽召回**（向量/BM25 + 轻量规则，候选可到 10–20 条并带编号），模型做"是否直接回答该缺口 + 还缺什么"判定；模型只能返回编号，服务端复核引用 |
| 高 | 改版语义对齐的"同一条规则"判断（换说法、"原则上不排除"、适用对象改写） | `rule_matcher` 靠词法/正则；模型完全没参与维护 | 本地规则给出候选与差异点，模型只输出"同一规则/不同规则/不确定 + 理由"，冲突或不确定仍进待复核；不得自动写记忆 |
| 中 | 记忆提取中偏好表达的识别（"往后都…""以后别再…"的变体） | 仅正则 + 主题词表 | 用户显式"记住"仍走本地；自动偏好可让模型判断"是否长期偏好及作用范围"，结果先为候选、用户确认后再持久化 |
| 中 | 对话/续接的回答组织与依据归纳（已实现） | 已交给 Step 2，且有编号引用校验 | 保留；改进点是把本地排序证据池扩大到 12–16 条并允许模型指出"应补查哪些片段"（有界二次检索） |
| 中 | 轮次/分组/适用对象的语义归一（"第二轮问卷"≈"第二轮"、"对照组"≈"对照"） | 本地集合精确相等 | 模型或小型本地归一器做等价类判断，减少 `cohort_mismatch` 误杀 |
| 低 | "尚未确定/仅提问/拟讨论"的细分 | `_UNSETTLED_RE` 词表 | 先补测试反例，再考虑模型二分类；错误代价低但样例少 |
| 低 | 持续跟进建议（同一痛点反复出现时的例程提议） | 5.4C 未做 | 交给模型做归纳，但建立前必须用户确认 |

---

## 6. 调用次数、预算、超时、降级与缓存

| 维度 | 对话 / 续接 | 主动跟进 | 智能检索 | 知识抽取 |
|---|---|---|---|---|
| 单次最多模型调用 | 2（`MAX_MODEL_CALLS=2`） | 4（`MODEL_MAX_CALLS_PER_RUN`，独立于跟进数量） | 1 | 每资产 1 |
| 单次超时 | 每调用 ≤8s（`PER_MODEL_CALL_MAX_S`） | 取预算剩余工作时间 | 8s | `knowledge.timeout()` |
| 总预算 / 截止 | 总 24s，工作截止 20s | 总 20s，截止 18s | 无显式总预算 | 无 |
| max_tokens | 800（`_invoke_json_model` 写死） | 800 | 640 | 设置默认 |
| 预算/额度 | `authorize_resume_model` → 隐私门禁 + `check_budget` | 同左，按版本调用 | `authorize_model + check_budget` | 仅 `resolve()`，**无预算与记账** |
| 记账 | 每次 `_invoke_json_model` 后 `usage_ledger.record`（估算 token） | 同一函数，随复核占用一次 | 调用后 `record` | **无记录** |
| 降级路径 | 超时/错误/非法 JSON/伪造编号/空泛建议/隐私拦截 → 本地整理结果，`model_note` 说明原因；若生成期间证据变化或取消 → 丢弃模型输出 | 超时/编号异常/不可用 → 仅交付本地原文；模型选空或相左 → 待复核候选；复核期间失效 → 标记失效并清除派生正文 | 任一失败 → 本地解析 | 失败 → `status=failed`，不影响主流程 |
| 缓存/幂等 | 同一 `request_id` 重放走 `pa_turn_requests` 结果，不重复调模型 | `review_key` 唯一索引 + 原子 `reviewing` 占用；已记录结果不再调用（重启/副本/并发均已测） | 无 | 无（按资产/版本入队） |

**实测（离线替身，本轮隔离 PostgreSQL）**：
- 跟进模型复核单次计费：同一资料连续 4 轮 `run`，`knowledge._request` 调用 1 次，`cognitive_usage_ledger` 1 条（原实现 3 轮 3 次 3 条，已修）。
- 并发两连接同时 `run_once`：调用 1 次、账本 1 条、ready 发现 1 条。
- 对话/续接：现有 `test_a5`、`test_r08` 等断言"同 `request_id` 重放 0 次额外模型调用""超时/预算/隐私/伪造编号降级"全部通过。

**记账注意点**：`_safe_commit_usage` 在事务外单独写账；若调用方处于显式事务中会并入该事务（[resume_model.py](../../core/shiyuan/personal_agent/resume_model.py#L314-L351)）。跟进复核已先提交占用再调用，账本不会因最终写入被放弃而丢失，符合"账本按实际请求记录"的要求。

---

## 7. 设置页配置是否被各模块正确复用

| 设置项 | 期望 | 实际 |
|---|---|---|
| `provider / base_url / model / api_key / allow_cloud` | 所有模块共用同一份设置 | ✅ 全部经 `model_settings.load_settings(conn)`；PA 与智能检索/知识抽取均走 `knowledge._request(settings, ...)`；`api_key` DPAPI 解密后只在请求头使用，不回传前端 |
| `reasoning_effort` | 用户选 low/high/max 应影响推理开销 | ❌ **设置页（`SettingsView.tsx` 与 `AnswerSettingsPayload`）未提供该字段的编辑入口**，仅 `model_settings` 内默认 `low`；且 `knowledge._request` 的请求体不含该字段、只有 `smart_model`/`facsimile` 通过 `extra_payload` 传递厂商参数，因此 PA 各调用无效果 |
| `max_tokens` | 设置页上限应被尊重 | ⚠️ **设置页同样未提供编辑入口**；请求构造用显式参数覆盖配置（配置 300 时，PA 传 800、智能检索传 640、未传时回退到 300）。先明确"配置是默认值还是硬上限"，再决定是否补 UI 与厂商适配 |
| 外部/本地切换与隐私 | `local_only` 项目/来源/资产不得外发 | ✅ `authorize_resume_model` 三道检查 + 多轮对话额外检查 `memory_has_local_only`；命中时可回退本地 Ollama 或 `none` |
| 每日额度 | 所有模型调用计入并受限 | ⚠️ PA、智能检索、旧 Agent 通过 `check_budget` 且记账；`intelligence.extract_candidates`（知识抽取）只查能力矩阵，**未查额度也未记账**，属于设置页额度覆盖不到的旁路 |
| 云脱敏 | 外部模型发送前脱敏 | ✅ `resume_model._invoke_json_model` 与 `smart_model` 在 `provider=external` 且开启云脱敏策略时调用 `privacy_gate.redact_batch_for_cloud` 并在返回后还原；但 `intelligence.extract_candidates` 未脱敏（只截断，原样发送分片文本） |

---

## 8. 存在的问题与改造优先级

| # | 问题 | 位置 | 影响 | 优先级 |
|---|---|---|---|---|
| M1 | 配置项 `reasoning_effort` / `max_tokens` 未在设置页与 `AnswerSettingsPayload` 暴露编辑入口；请求构造又以显式参数覆盖配置（配置 300 时实测分别传入 800、640、300） | `knowledge._request` / `model_settings` / `SettingsView.tsx` | 配置项语义未定义（默认值还是硬上限），PA 无法通过配置调节推理开销 | 高（先明确配置语义，再补 UI 与厂商字段映射） |
| M2 | 跟进候选召回面过窄：主体 `LIKE` + 限定词全子串 + 最多 3 条送模型 | `followups.py` | 同义表述的"材料到位"会漏检，模型无机会纠偏 | 高（本轮已加有界近似候选召回 + 模型复核，见第 11 节） |
| M3 | 知识抽取 `intelligence.extract_candidates` 不经预算/记账、不外发脱敏（静态检索确认目前仅测试直接调用，未接生产主流程） | `intelligence.py` | 一旦接入生产会绕过设置页日额度与云脱敏 | 高（接入前必须补齐预算、记账、脱敏；当前优先验证跟进召回路径） |
| M4 | `_UNSETTLED_RE` 与 `_extract_project` 为词表启发式，存在误拦与漏放 | `followups.py`、`rule_matcher.py` | 已确定条文可能被当"未定"拦掉；项目名非常规后缀时无法识别 | 中（补正反例库，再考虑模型二分类） |
| M5 | 跟进单轮 `max_model_calls = max_followups`（默认 20），与对话"每轮最多 2 次"的口径不一致 | `followups.py` `run_once` | 一次后台轮次可能发起较多模型调用；虽有 18s 截止但调用预算偏宽 | 已修复：固定为 `MODEL_MAX_CALLS_PER_RUN = 4`，不随跟进数放大 |
| M6 | 续接 `plan_queries` 的锚点过滤会丢弃零字面重叠的同义查询 | `resume_model.py` | 模型改写能力被本地字词校验抵消 | 中 |
| M7 | 无模型响应缓存（除跟进 `review_key` 与轮次请求幂等） | 全链路 | 相同问题重复提问会重复计费；可考虑按"模型+提示词哈希"短时缓存结构化结果（需谨慎处理隐私与时效） | 低-中 |
| M8 | `_invoke_json_model` 的 `max_tokens=800` 写死，长表格/多条款归纳易被截断 | `resume_model.py` | 复杂材料归纳不完整 | 低（按任务给 800–1600） |
| M9 | 对话证据摘录截 280 字、池 8 条 | `conversations.py` | 长条款只看半句 | 低-中 |

## 9. 建议的职责划分（本轮不实施）

- **本地负责**：范围/权限/隐私门禁、可用版本与引用核验、时间/幂等/游标、规则结构解析（数值/单位/方向/动作）、证据锚定与原文定位、预算记账、所有持久化与失效投影。
- **外部模型负责**（只输出受约束结构，不写库、不发明引用）：候选相关性判断（缺口 ↔ 片段）、同一规则/不同规则的语义对齐建议、偏好提取的候选识别、回答组织与下一步建议。
- **两者之间的契约**：模型任何结论都必须映射回本地候选编号或引用身份，并经 `verify_references` 与短事务复核后才允许落成 ready；模型失败或与本地冲突时退回本地结果或待复核。

### 后续改造顺序（建议）

1. M1（透传 `reasoning_effort`）与 M3（知识抽取接入预算/记账/脱敏）——小改动、直接修复设置页承诺。
2. M2 + M6：把"字面召回 + 模型判定"作为统一模式，先用于主动跟进，再复用到续接查询改写。
3. M4：为 `judge_clause` 建立一个 30–50 条的合成正反例集（已确定条文 vs 未定表述 vs 同义改写），作为调参与回归基线。
4. M5/M8/M9：预算与截断参数集中到一处配置，便于按轮次/按任务调整。
5. M7：在评估过隐私与时效后再引入结构化结果缓存。

---

## 10. 验证记录

| 项 | 结果 |
|---|---|
| 审查对象 | `followups.py`、`conversations.py`、`resume.py`、`resume_model.py`、`resume_models.py`、`maintenance.py`、`rule_matcher.py`、`memories.py`、`evidence.py`、`compare*.py`、`decisions.py`、`tasks.py`、`knowledge.py`、`intelligence.py`、`privacy_gate.py`、`usage_ledger.py`、`model_settings.py`、`smart_model.py`、`agent.py` |
| 离线替身实测 | 跟进复核幂等（1 次调用 / 1 条账本，含重启、同内容副本、并发两连接）；模型相左/编号异常/超时/本地限制降级；对话与续接原有幂等、预算、隐私、伪造编号用例全部通过 |
| 真实联网联调 | **未验证**：本机环境变量无外部模型凭据；个人应用目录中可能存在用户自己的模型配置，但未读取（用户拒绝访问个人数据），按"无获授权配置"处理 |
| 未验证项 | 真实厂商对 `reasoning_effort`/`response_format`/`max_tokens` 的实际响应；真实网络超时分布；每日额度在真实调用下的触发边界 |

---

## 11. 本轮语义召回与预算更新（5.4A 复评）

- **候选分层**（[followups.py](../../core/shiyuan/personal_agent/followups.py) `_evaluate_clause`）：
  - `direct`：主体、项目、已定表述、轮次全部通过且限定词全部命中（原有高精度路径）；
  - `near`：主体与硬性条件都通过，仅限定词存在措辞差异 → 有界召回（每个版本最多 `MAX_NEAR_REFS = 3` 条，与严格候选一起编号送给已授权模型）；
  - `blocked`：主体不符、项目冲突、轮次冲突、未定表述 → 永远硬拦截，不进模型。
- **模型复核**：模型只在编号候选（严格 + 近似）内选择；选中近似候选 → 作为 ready 交付并附"同义表述，已由模型复核确认"未决提示；模型拒绝/选空、超时、不可用或未配置 → 近似材料只保留为候选（不误报、不结束跟进）；严格候选沿用本地降级交付。预算/记账/脱敏/编号校验全部沿用 `resume_model._invoke_json_model`；复核身份包含标题语境，`review_key` 去重仍生效。
- **预算**：每轮模型调用上限固定为 `MODEL_MAX_CALLS_PER_RUN = 4`（独立于 `max_followups`），实测 5 条跟进一轮只发生 4 次模型调用，其余严格候选本地交付。
- **评测集与结果**（[followup_eval_cases.py](../../core/tests/followup_eval_cases.py) 40 条，含 11 条未参与开发的新专题；[test_personal_agent_beta54a_semantic_eval.py](../../core/tests/test_personal_agent_beta54a_semantic_eval.py) 用 oracle 替身对比两流程）：

| 指标 | 旧流程（无近似召回） | 新流程（近似候选 + 模型复核） | 新流程·未开发新专题（11 条） |
|---|---:|---:|---:|
| 正例到达模型复核 | 13/23（56.5%） | 23/23（100%） | 6/6（100%） |
| 正确发现交付（complete） | 6/16 | 16/16 | 4/4 |
| 带条件发现保持跟进（provisional） | 7/7 | 7/7 | 2/2 |
| 负例误提醒 | 0/17 | 0/17 | 0/5 |
| 提前结束 | 0 | 0 | 0 |
| 本轮模型调用总量 | 14 | 31 | 8 |
| 每条有效发现的模型调用 | 1.08 | 1.35 | 1.33 |

说明：替身按标注选择正确候选或拒绝全部，只验证"召回—复核—交付—结束"链路与预算/去重；真实大模型的同义判断准确率未验证（无授权配置）。评测中负例包含严格直通但应拒绝的句子，旧流程在模型不可用时会产生误提醒，新流程同样依赖模型拒绝。评测集的 40 条样例覆盖同义改写、条件反转、错误对象、缺失限定、过期材料、明确未定与轮次冲突，新专题仅用于最终复测、未参与任何规则调整。

