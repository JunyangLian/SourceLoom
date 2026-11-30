# SourceLoom v0.6 Phase 4 总结

> 版本：`0.6.0`  
> 日期：2026-11-30  
> 范围：Phase 4A–4D（Task 25–42）  
> 基线：v0.5.5（commit `5103081`）

## 一、这一版做了什么

v0.6 把 SourceLoom 从“检索 + 对话”推进为“**确定性知识引擎 + 可选智能增强**”：

- 知识不再只存在于检索片段里，而是有可回溯的 `KnowledgeAtom`：类型、主体、谓词、值、
  单位、限定条件、来源、生命周期、校验等级与内容哈希；
- 每条知识必须有逐字引文与 chunk 证据；数值和单位必须真的出现在引文里；
- 确定性规则可以从正文抽取的知识自动进入 `active`；模型与 Agent 提交只进入
  `pending_review`，不会自动晋升；
- Knowledge Pack 把“知识（facts）”与“原文（evidence）”分开返回，缺失字段返回空数组，
  不编造结论；
- 没有配置模型时，检索、知识引擎、知识包、知识页全部可用；本地/外部模型只做可选增强；
- Chat 正式退出：前端不再有对话页，后端 `/api/ask`、`/api/chat/*` 与生成链路删除，
  历史会话表保留但不提供读写入口；
- 主导航变为 `检索 / 知识库 / 数据 / 项目 / 更新`。

## 二、Task 25–42 交付状态

| 阶段 | Task | 状态 | 主要证据 |
| --- | --- | --- | --- |
| 4A | 25 审计 | 完成 | `docs/audit/PHASE4_AUDIT.md` |
| 4A | 26 源码研究 | 完成 | `docs/research/knowledge_engine_v0_6.md`、`open_source_phase4_v0_6.md` |
| 4A | 27–30 知识模型/抽取/候选治理/生命周期 | 完成 | `core/shiyuan/knowledge_atoms.py`、`core/tests/test_knowledge_atoms.py` |
| 4A | 31 Knowledge Pack | 完成 | `core/shiyuan/knowledge_pack.py`、`core/tests/test_knowledge_pack.py` |
| 4A | 32 时序/按资产增量/Standalone | 完成 | `knowledge_atoms.extract_asset/purge_asset`、`test_standalone.py` |
| 4B | 33–34 Provider/项目策略/隐私 | 完成 | `core/shiyuan/intelligence.py`、`core/tests/test_intelligence.py` |
| 4B | 35 可选知识增强 | 完成（真实模型收益 untested） | 模型结果只进候选池，确定性链路不依赖模型 |
| 4B | 36 Knowledge Compiler | 完成 | `knowledge_pack.compile_page`、`/api/knowledge/page` |
| 4C | 37 MCP 精简工具/知识包/候选回流 | 完成 | `core/shiyuan/mcp_server.py`、`docs/research/mcp_knowledge_v0_6.md` |
| 4C | 38 K0–K5 | 部分完成（K2–K5 untested） | `docs/benchmarks/three_modes_v0_6.md` |
| 4C | 39 F0–F5 | 部分完成（F3–F5 untested） | `docs/benchmarks/knowledge_flywheel_v0_6.md` |
| 4C | 40 A0–A7 | 部分完成（真实 Agent/模型档 untested） | `docs/research/agent_benchmark_v0_6.md` |
| 4D | 41 三模式界面/Chat 退出 | 完成 | `docs/research/ui_chat_exit_v0_6.md` |
| 4D | 42 安装升级/迁移/回滚/最终 Benchmark/总结 | 完成 | `docs/research/release_v0_6.md`、本文 |

## 三、关键代码

| 能力 | 位置 |
| --- | --- |
| 知识原子与抽取 | `core/shiyuan/knowledge_atoms.py` |
| 知识包与知识页 | `core/shiyuan/knowledge_pack.py` |
| Provider 与三模式 | `core/shiyuan/intelligence.py` |
| 模型设置（Chat 退出后保留） | `core/shiyuan/model_settings.py` |
| MCP 工具档位与候选提交 | `core/shiyuan/mcp_server.py` |
| API | `core/shiyuan/api.py` |
| 知识库界面 | `desktop/src/views/KnowledgeView.tsx` |
| 三模式评测 | `core/benchmarks/knowledge_mode_eval.py` |
| 飞轮评测 | `core/benchmarks/knowledge_flywheel_eval.py` |
| Agent 对照 | `core/benchmarks/agent_eval.py` |

## 四、验证

| 项目 | 结果 |
| --- | --- |
| 后端测试 | **333 passed / 3 deselected**（共 336；3 项为 LibreOffice 无头转换环境用例） |
| 前端测试 | **17 passed** |
| `tsc --noEmit` + `vite build` | 通过；主 bundle 226.10 kB（gzip 71.47 kB） |
| Sidecar 构建 | PyInstaller onedir 成功 |
| 安装包 | `SourceLoom_0.6.0_x64-setup.exe`，138.55 MiB |
| 原地升级 | v0.5.5 → v0.6.0 同目录安装退出码 0，核心替换为 0.6.0 |
| 安装后 `/api/health` | `0.6.0` |
| 安装后 MCP | `serverInfo.version=0.6.0`；默认 23 工具，开启写权限 24，essential 5 |
| v3→v4 迁移 | 自动化测试通过；4.4 GB 真实库副本迁移成功，原数据保留并生成 4.4 GB 备份 |

## 五、评测结果

### 5.1 K0 / K1（同快照 / 120 题）

| 指标 | K0 检索 | K1 检索 + Knowledge Pack |
| --- | ---: | ---: |
| hit@1 | 0.43 | 0.43 |
| hit@10 | 0.74 | 0.74 |
| MRR | 0.5421 | 0.5421 |
| Fact Coverage（检索片段） | 0.365 | 0.365 |
| Pack Fact Coverage | — | **0.4333** |
| Pack Gold Asset Coverage | — | 0.48 |
| 无答案准确率 | 1.0 | 1.0 |
| P50 / P95 | 859 / 1,844 ms | 875 / 4,609 ms |

- Knowledge Pack 的事实覆盖比检索片段高 **+6.8 个百分点**，说明它补到了片段之外的可核对事实；
- 但 K1 的 P95 仍未达到 1.5 s 目标（4.609 s），且本次运行同机有本地模型评测占用 CPU/GPU，
  绝对延迟不能与空闲基线比较；
- K2–K5（本地/外部模型、知识编译、Agent 回流）未配置模型，标记 **untested**。

### 5.2 F0–F2（知识飞轮）

- 6 个连续任务 + 文件变化实验：文件修改后旧值 70 被移除、新值 80 可见；删除来源后证据清零；
- F0 / F1 / F2 的成功率与事实覆盖均为 1.0，**未观察到飞轮收益**；受控小语料过于简单，
  不能外推到真实项目；
- F3–F5 标记 **untested**。

### 5.3 A0–A7（Agent 对照）

同一 v4 快照、24 题分层子集：

| 对照 | 任务成功 | hit@1 | hit@10 | 无答案准确 | 平均输出字符 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A4 只检索 | 0.5833 | 0.30 | 0.50 | 1.0 | 1,048 |
| A5 检索 + 读证据 | **0.8333** | **0.55** | **0.80** | 1.0 | 3,494 |
| A6 Knowledge Pack | 0.5000 | 0.35 | 0.55 | 0.25 | 1,675 |
| A7 Pack + 读证据 | 0.5000 | 0.35 | 0.55 | 0.25 | 3,079 |

- A5 仍是本轮最好的工具策略；A6/A7 没有超过 A4/A5；
- Knowledge Pack 在 K1 的事实覆盖提升，没有转化为这 24 题上的 Agent 任务成功；
- A6/A7 的无答案准确率只有 0.25，说明知识原子/知识包会把词面相关但无答案的问题也带出事实，
  需要在排序与拒答层解决；
- A0/A1/A2/A3 与真实模型档的说明见 `docs/research/agent_benchmark_v0_6.md`；
  真实 Agent/模型档未配置，标记 **untested**。

## 六、负结果与回退

| 问题 | 处理 |
| --- | --- |
| K1 P95 4.609 s，未达 1.5 s | 保留负结果；Knowledge Pack 复用同一次检索，但慢查询候选窗口仍需优化，待空闲环境复测 |
| 小语料飞轮无收益 | 保留 F0/F1/F2 机制验证，不声称收益；F3–F5 不做无依据推断 |
| 本地 1.5B 模型最终答案未提升 | v0.5 结论保留：A5 证据命中更高但最终答案未更好，瓶颈在模型工具使用与数值抽取 |
| LibreOffice 无头转换环境失败 | 3 项测试默认排除，不修改 `extractors.py` 绕过 |
| Chat 退出后历史会话无法访问 | 按约束保留数据，不删除；需要时另行导出 |

## 七、升级与回滚

- 安装包与 SHA256、静默安装验证、v3→v4 迁移与两条回滚路径见
  [`docs/research/release_v0_6.md`](research/release_v0_6.md)；
- 迁移前自动生成 `<库名>.bak-<时间戳>.db`；回滚优先恢复该备份；
- v4 只新增表，旧版本通常可以直接启动，但仍建议先备份。

## 八、已知限制

- 确定性知识只覆盖可抽取句式（数值、定义、DOI、表头字段），其余结论仍需读原文；
- 知识质量（Precision/Recall、限定条件保留率）没有 gold 原子标注，本轮不测；
- 本地/外部模型的收益、冲突分析与知识编译质量仍缺真实评测；
- Embedding 设置暂无界面入口（后端接口仍在）；
- 三模式设置尚未接入项目级策略编辑（只能显示当前 policy）；
- A2/A3 只完成 CLI 可运行性验证，未做同题 Agent 对照。

## 九、结论

v0.6 的确定性部分已经可用并可验证：知识原子、候选治理、Knowledge Pack、知识页、
MCP 精简工具与三模式界面都已落地；安装、迁移、回滚与最终 Benchmark 有实际产物和测试。
需要生成式模型的部分保持“可选增强”定位：没有模型时功能不缺失，有模型时收益尚未被
本机环境证明。所有未测项目已明确标记 untested，负结果保留在报告里，没有用推测替代结果。
