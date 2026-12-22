# Personal Agent v0.11.1 实测准备 · 回退统计修正与真实产品路径入口

2026 年 12 月 20 日 · 仅执行 [LIVE_PREP 第 2 节](../PERSONAL_AGENT_V0111_LIVE_PREP_20261218.md) · 业务规则冻结，未改 `grounding.py`、`understanding.py`、`conversations.py`、`memories.py`、前端或任何产品行为；未调用真实大模型，未访问个人知识库或个人模型配置；未打包、未发布、未进入 v0.12.0。

本轮只改评测入口 `core/benchmarks/personal_agent_v0111_eval.py`、新增回归测试与说明/演练记录。保留原有 `--execute-product-path`（离线替身）与 `--execute-real-model`（独立直答诊断）的含义与全部保护意图，保留历史 JSON 不修改。

## 1. 回退计数修正与只读勘误

### 1.1 问题与修正

原 `_VERIFY_DOWNGRADE_RE` 依赖提示文案且漏掉“并回退本地查证结果”，历史产品路径结果 `verification_downgrades` 记为 0，但实际有 5 题收到模型回答后转为 local。

- 评测脚本改为按结构化信号记录执行路径：`execution_path` 区分 `pure_local`、`planning_only_then_local`、`auth_or_model_blocked`、`answer_requested_then_delivered`、`answer_requested_then_local_fallback`、`case_error`；
- 单列 `answer_stage_requested_then_local` / `verification_downgrades`，并按可用结构化信号细分 `fallback_breakdown`：`source_verification`、`question_mismatch`、`comparison_incomplete`、`memory_changed`、`transport_or_model_failure`、`unknown`；纯本地、鉴权/未配置阻止与仅规划调用不混入回答回退；
- 结果维度（正确缺口、部分回答等）与执行路径维度独立：正确报告缺口与回答回退可以同时成立；
- 逐行补充 `call_records`（每次调用的阶段、耗时毫秒、传输是否成功、错误、费用可得性）、`cost_availability`（不可得时 `available=false/amount=null`，不填 0）、`manual_judgment`（回答正确、完整、引用支撑、额外发现是否有用均“待人工判定”，`decidable=null`，不默认通过，不以字符串未命中表示语义正确）；
- 保留实际候选 `candidate_evidence`、按块引用 `blocks`、有效定位、最终回答、缺口、记忆采用记录；`candidate_evidence_coverage/miss` 只表示候选覆盖，不等于回答正确。

### 1.2 历史 JSON 只读复算勘误

来源（未修改，SHA-256 前后一致）：[personal_agent_v0111_relevance_eval_product_path.json](personal_agent_v0111_relevance_eval_product_path.json)
勘误文件：[personal_agent_v0111_relevance_eval_product_path_errata.json](personal_agent_v0111_relevance_eval_product_path_errata.json)（`read_only_source=true`）

| 项目 | 原记录 | 只读复算 |
|---|---|---|
| verification_downgrades | 0 | **5**（回答阶段发起请求且最终为 local） |
| 主问题不匹配 question_mismatch | — | **4**（M-04、K-06、R-03、R-04） |
| 比较不完整 comparison_incomplete | — | **1**（C-02） |
| 原文核验 / 记忆变化 / 传输或模型故障 / 未知 | — | 0 / 0 / 0 / 0 |
| 执行路径（24 轮） | — | 回答后交付 19，回答后回退本地 5 |

逐题：K-06、R-04 既保留正确缺口结果（correct_gap_report），也计入回答回退（主问题不匹配）；C-02 既保留部分回答结果，也计入回答回退（比较不完整）；M-04 保留偏好隔离结果，同时计入主问题不匹配回退；R-03 保留正确缺口报告，同时计入主问题不匹配回退。

## 2. 真实产品路径入口（默认关闭）

新增独立互斥开关 `--execute-live-product-path`，默认不开启；与 `--execute-product-path`、`--execute-real-model` 任意同时传入均明确报错且零传输。原有开关含义保持不变。

- **复用生产链路**：逐题使用隔离临时 schema、两库合成文档真实扫描/索引、独立记忆、真实对话 API、检索、模型授权与记账、引用与相关性核验、SSE 和落库；仅修改传输层记录耗时/调用结果，不替换项目已有传输，不向模型发送评判字段、正确答案或预先拼好的全库内容。
- **显式授权与独立配置**：需要 `--authorized-model` 与独立环境变量（`SHIYUAN_LIVE_BASE_URL` / `SHIYUAN_LIVE_MODEL` / `SHIYUAN_LIVE_API_KEY`，兼容 `SHIYUAN_EVAL_*`）；授权名称与配置模型不一致、未授权、缺配置、缺隔离 `SHIYUAN_DATABASE_URL`、端点 URL 含凭据或额度不足时均阻止调用并返回非零，零传输；不自动换供应商、不读取个人配置、不在输出中打印凭据。
- **额度**：默认请求上限 = 计划轮数 × 每轮最多 2 次（24 题 + 9 项对照 = 33 轮，上限 66）；可用 `--request-budget` 或 `SHIYUAN_LIVE_REQUEST_BUDGET` 设置，低于计划上限或 ≤0 时阻止整次调用避免静默截断；运行中也禁止超过上限。
- **隔离与隐私**：每次运行使用临时 `SHIYUAN_HOME` 与逐题独立 schema，不复用个人库表；复用现有授权、隐私限制、脱敏和调用预算；禁止对个人库运行。
- **只列计划的 dry run**：`--execute-live-product-path --dry-run` 列出题目数、对照数、轮数、请求上限、端点主机名与模型名，零传输，不连接数据库。保留新题（8 道）不纳入本轮计划与调参。
- **结果保存**：输出逐题核对表（实际候选、按块引用、有效定位、最终回答、缺口、记忆采用、call_records、费用可得性、人工判定栏）；首次结果保存原路径，重跑自动另存 `_run2` 等，不覆盖首次结果。历史留出题按回归题报告。

## 3. 零外发演练记录（仅本机假端点）

### 3.1 Dry run 零外发

命令与输出文件：[personal_agent_v0111_live_prep_dry_run.json](personal_agent_v0111_live_prep_dry_run.json)

```json
{
  "mode": "live_product_path_dry_run",
  "status": "dry_run_zero_transport",
  "cases": 24,
  "controls": {"with_memory_vs_without_memory": 4, "without_related_material": 5, "total": 9},
  "rounds": 33,
  "max_model_calls_per_round": 2,
  "request_cap": 66,
  "request_budget": 66,
  "authorized_model": "local-live-mock",
  "model": "local-live-mock",
  "endpoint_host": "127.0.0.1",
  "authorized_model_matched": true,
  "transport_attempts": 0,
  "real_calls_executed": 0,
  "zero_transport": true,
  "reserve_cases_included": false
}
```

演练时使用占位环境变量（本地 127.0.0.1:8740 假端点、虚拟 key），输出不含 `api_key` 与凭据；`requests.post` 未被调用。

### 3.2 本地假 HTTP 端点 / 拦截演练（全部合成数据）

新增 [test_personal_agent_v0111_live_prep.py](../../core/tests/test_personal_agent_v0111_live_prep.py) 共 **8 项**，结果为 **8 passed（27.11s）**：

- 历史 JSON 只读复算：SHA-256 前后一致，修正 5 次回退，4 主问题不匹配 + 1 比较不完整，未知 0；
- 结构化分类与执行路径单元：部分回答、主问题不匹配、原文核验、记忆变化、超时/传输故障、未知、纯本地、仅规划、交付路径分别归属正确；
- 新产品路径字段：逐题 `call_records` 含耗时/费用可得性（false/null 不填 0），`manual_judgment` 全为待人工判定且 `decidable=null`，`fallback_breakdown` 与 `execution_paths` 正确；
- 授权后经生产链路：本机 `127.0.0.1` 随机端口假 OpenAI 端点收到生产对话封装请求（非预拼全库）；请求体不含 `expected_evidence`、`forbidden_conclusions`、`judge_condition`、`held_out`、内部评测提示；无关全库文档未出现在请求中；输出与文件不含虚拟 API key；首次结果保存，重跑写入 `_run2` 不覆盖；`call_records` 有 planning/answer 阶段与耗时，`cost_availability` 为不可得；
- 无效配置零发送：授权/配置模型不一致、未授权、缺隔离库、额度不足、端点含凭据均返回 blocked 且传输次数 0；
- 双开关与 `--dry-run` 误用：与旧开关同时使用或单独 `--dry-run` 均报错退出，零传输；帮助列出新开关；
- CLI 生效：本地假端点下 `--execute-live-product-path` 返回 0 并写出独立结果；
- 错误降级：假端点返回 HTTP 500 时不崩溃，生产链路降级为 local，记录传输失败与 `transport_or_model_failure` 回退分类。

### 3.3 受影响回归与附件

- 三份原有附件原样复跑：**27 passed（3.11s）**；
- 受影响的评测与生产路径测试（relevance + review_fixes 中 eval/product_path 相关）：**8 passed（33.74s）**；
- 本轮未改业务规则，未访问个人知识库或个人设置，未打开保留新题调参；未调用真实模型。

## 4. 后续真实评测命令（本轮未执行）

前提：用户明确授权具体模型与独立测试配置；准备独立隔离 PostgreSQL 测试库与合成数据环境，不要把密钥写入聊天、仓库或报告。

```powershell
# 仅列计划，零传输（建议先运行）
$env:SHIYUAN_DATABASE_URL = 'postgresql://<isolated-user>:<password>@127.0.0.1:55432/<isolated_test_db>'
$env:SHIYUAN_LIVE_BASE_URL = 'https://<authorized-endpoint>/v1'
$env:SHIYUAN_LIVE_MODEL    = '<authorized-model-name>'
$env:SHIYUAN_LIVE_API_KEY  = '<independent-test-key>'
python -B core/benchmarks/personal_agent_v0111_eval.py `
  --execute-live-product-path --dry-run `
  --authorized-model '<authorized-model-name>' `
  --output docs/benchmarks/personal_agent_v0111_live_dry_run.json

# 授权后真实运行（24 题 + 9 项对照；默认额度上限 66，可按需显式设置且不得低于计划上限）
python -B core/benchmarks/personal_agent_v0111_eval.py `
  --execute-live-product-path `
  --authorized-model '<authorized-model-name>' `
  --output docs/benchmarks/personal_agent_v0111_live_eval_run1.json
# 重跑同一路径会自动写为 ..._run2.json，不覆盖首次结果
```

待真实结果产出后：逐题核对人工判定栏（回答正确/完整/引用支撑/额外发现是否有用），分别报告 24 题中的回归题与 8 道保留新题，不以候选文件名命中或字符串未命中代替语义与内容核对；真实资料试用另行安排。

## 5. 状态与边界

- **真实模型**：本轮未验证、未调用；仅使用本机回环假 HTTP 端点和请求拦截验证生产链路，真实模型表现未知。
- **费用**：项目现有传输层未返回可核验计费字段，逐次调用与逐题费用均标为不可得（null），不填 0；真实端点若返回 usage 可在后续接入，本轮未改传输。
- **假端点覆盖边界**：本地假端点只证明授权校验、生产封装、SSE/落库/引用核验、错误降级与结果保存链路，不代表真实模型遵循 JSON 指令、回答质量或时延。
- **回退**：本轮无 Schema 迁移与产品改动；回退只需恢复评测脚本并移除新增测试、勘误/演练/报告文件。
- **清理**：临时 PostgreSQL、临时目录与临时文件已删除，相关端口已释放；保留工作区原有改动、历史报告与历史 JSON。
