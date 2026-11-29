# Task 22：Agent A0–A5 对照与真实模型复测（v0.5）

> 日期：2026-11-29  
> 数据库：`data/shiyuan.db`（4.4 GB，697,140 chunk，13,069 可用文件）  
> 脚本：`core/benchmarks/agent_eval.py`（确定性工具策略）、
> `core/benchmarks/real_agent_eval.py`（真实 Ollama 工具调用）  
> 模型：`qwen2.5-coder:1.5b-local`（Q4_K_M，temperature 0）

## 一、对照定义

| 代号 | 工具/策略 | 说明 |
| --- | --- | --- |
| A0 | 原生文件搜索 | ripgrep 关键词并集，按文件名/命中次数排序，不读正文 |
| A1 | A0 + 读取前 3 个文件开头 | 模拟普通文件读取 MCP |
| A2 | QMD 2.9.0 | 外部 CLI；仅验证可运行性 |
| A3 | zvec-grep 0.3.1 | 外部 CLI；仅验证可运行性 |
| A4 | SourceLoom `search_knowledge` | 只调用检索，不读原文 |
| A5 | SourceLoom 混合检索 + 证据读取 | `search_knowledge` + `collect_evidence` + `get_document_text` |

## 二、确定性工具策略（24 题分层子集）

同一快照、同一问句集；A0/A1 每题 8 s 原生搜索预算。指标不含模型生成，
衡量“工具能否把 gold 证据带回上下文”。

| 对照 | 任务成功 | hit@1 | hit@10 | MRR | 无答案准确 | 平均调用 | 平均输出字符 | P50 | P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A0 原生文件搜索 | 0.1250 | 0.0870 | 0.1304 | 0.0942 | 0.0 | 1.00 | 31,340.7 | 1,981 ms | 2,250 ms |
| A1 A0 + 读前 3 个文件 | 0.1250 | 0.0870 | 0.1304 | 0.0942 | 0.0 | 3.83 | 36,140.1 | 1,926 ms | 2,140 ms |
| A4 只检索 | 0.6667 | 0.3478 | 0.6522 | 0.4497 | 1.0 | 1.00 | 1,080.7 | 182 ms | 624 ms |
| A5 混合 + 读证据 | **0.9167** | **0.6957** | **0.9130** | **0.7685** | 1.0 | 3.00 | 3,385.3 | 517 ms | 742 ms |

结论：

- A5 用约 3 倍上下文换取任务成功 +25 pt（0.667 → 0.917），是本轮唯一接近可用的策略；
- A4 用约 A0 的 1/29 输出字符、约 1/10 延迟，达到 A0 的 5.3 倍任务成功；
- A0/A1 在原生搜索下既找不到答案，也无法对无答案问题拒答（无答案准确率 0）。

## 三、真实模型复测（6 题）

统一 harness：`num_ctx=8192`、`num_predict=256`、`max_steps=4`、
`max_tool_calls=4`、单题预算 75 s、单次请求超时 120 s。
记录真实 `prompt_eval_count` / `eval_count`、实际工具调用与最终答案。

| 对照 | 任务成功 | 答案正确 | 证据命中 | 错误 | 平均调用 | 平均输入 Token | 平均输出 Token | P50 | P95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A0 | 0.0000 | 0.0000 | 0.0000 | 0 | 0.83 | 613.5 | 23.5 | 26.7 s | 167.0 s |
| A1 | 0.0000 | 0.0000 | 0.0000 | 0 | 1.17 | 781.5 | 43.3 | 32.7 s | 122.4 s |
| A4 | **0.3333** | **0.3333** | 0.1667 | 1 | 0.67 | 2,131.0 | 30.8 | 58.3 s | 120.0 s |
| A5 | 0.1667 | 0.1667 | **0.3333** | 1 | 0.83 | 2,812.2 | 33.3 | 59.5 s | 120.0 s |

逐题观察：

- A0/A1 六题全部回答“未找到”（A0 一题把 `chr01` 长度答成 249,250,621，属于错误来源）；
- A4 两题正确（`毕业院校=985`、`Total loci=339,157`），其余为“未找到”或错误数值；
- A5 只有 `毕业院校=985` 一题正确，`Total loci` 答成 76（错误）；
- A4/A5 各有 1 题触发 120 s 超时（auto-077），与模型在长上下文下的生成速度有关。

**负结果**：在 1.5B 本地模型上，A5 的额外证据工具没有提升最终答案正确率
（0.167 vs 0.333），只提升了证据命中（0.333 vs 0.167）。样本只有 6 题，
差异不足以证明 A5 更差；但也不能声称 A5 对最终答案更好。当前瓶颈是本地模型
的工具使用与数值抽取能力，而不是检索接口本身。默认建议仍以 A4 的
`search_knowledge` 作为小模型的最小可用接口；A5 作为需要原文引用的可选链路。

## 四、A2 / A3 可运行性

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| QMD | `npx --registry=https://registry.npmjs.org -y @tobilu/qmd --version` | `qmd 2.9.0 (aa247d0)` |
| QMD | `qmd init` → `qmd collection add .` → `qmd search "N50"` | 2 个 md 建索引成功，检索命中 `beta.md` |
| zvec-grep | `npx --registry=https://registry.npmjs.org -y @zvec/zvec-grep --version` | `0.3.1` |
| zvec-grep | `zg --index <dir> --device cpu` → `zg "N50"` | 下载 `local/bekko-256-int8`（54 MiB），2 文件建索引 24 s，检索命中 `data.md` |

端到端细节：

- QMD 在临时目录初始化索引，2 个 Markdown 文件成功入库，`qmd search "N50"` 返回
  `beta.md`；`qmd query` 的向量/重排模型未下载，因此只验证了 BM25 端到端。
- zvec-grep 用本地 `bekko-256-int8` 嵌入模型建立 `.zvec-grep/index`，
  `zg "N50"` 返回两条结果（`data.md`、`auth.md`），Coverage 100%，FTS 分词为 jieba；
  索引与查询均在本机完成，不依赖云端。
- 两者都没有接入 SourceLoom 的 SQLite 快照，不能与 A4/A5 直接同题对比；
  A2/A3 在汇总表中仍标记为 `CLI + 小语料端到端可运行`，不计入 A0–A5 排名。
- 淘宝 npm 镜像证书过期（`CERT_HAS_EXPIRED`），以上命令必须显式指定官方 registry。

## 五、可复现命令

```powershell
cd core

# 确定性工具策略（24 题）
python -m benchmarks.agent_eval `
  --dataset D:/ShiyuanData/evals/retrieval_seed.jsonl `
  --dataset D:/ShiyuanData/evals/retrieval_auto.jsonl `
  --modes a0,a1,a4,a5 --limit 24 --top 10 `
  --json D:/tmp/v05/agent_eval_24.json

# 真实模型（6 题）
python -m benchmarks.real_agent_eval `
  --modes a0,a1,a4,a5 --limit 6 `
  --json D:/tmp/v05/real_agent_all.json
```

## 六、限制

1. 真实模型只跑 6 题，且 1.5B 模型能力弱、单题波动大；不能外推为总体结论。
2. A0/A1 的原生搜索在 13k 文件的多根目录上受 `rg` 时间预算影响，结果与机器状态有关。
3. A2/A3 只验证 CLI 可运行，未做同题对照；不声称其检索质量。
4. 真实模型 Token 是 Ollama 返回的 `prompt_eval_count` / `eval_count`，不含客户端模板开销。
