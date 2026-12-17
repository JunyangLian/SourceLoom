# Personal Agent（Beta 3.2）细粒度指标语义与可比性验收报告

- **日期**：2026-12-16
- **目标范围**：修复 [`docs/fixtures/personal_agent_decision_readiness.py`](../fixtures/personal_agent_decision_readiness.py) 暴露的「同类业务指标被粗粒度归并为同一指标」问题，在不破坏原 D01–D24、BC01–BC14 及 PA17–27 能力的前提下，为 Beta 4 决策矩阵提供干净可信的语义与单位口径基础
- **模型调用与存储**：全程 **0 次模型调用**，未修改 `pa_tasks` / `pa_checkpoints` 既有对照只读边界（Beta 3.2 纯对照不新增写库动作）

---

## 1. 测试环境与核心重构

- **测试环境**：Windows + Python / FastAPI（`core/shiyuan/personal_agent/`）+ 独立隔离 PostgreSQL 18.7 实例（`127.0.0.1:56889`，库名 `shiyuan_test`）。
- **核心改动**：
  - [`core/shiyuan/personal_agent/compare_extract.py`](../../core/shiyuan/personal_agent/compare_extract.py)：将粗粒度 `_METRIC_CONCEPTS` 升级为结构化 `MetricSpec`（区分仅用于候选范围定位的 `domain`、家族关系 `parent_group` 与仅代表真正等义别名的唯一 `metric_id`）；新增 `_match_maximal_metric_specs` 按最长有依据词组优先匹配（如禁止「增长率」吞掉「同比增长率」、禁止「存储容量」吞掉「剩余存储容量」）；细分误报率/漏报率/故障率、准确率/精确率/正确率、同比/环比、净利润/毛利润/营业利润、内存/磁盘/剩余容量/总容量、工作温度/存储温度/环境温度、交货周期/联调周期/工期、预算限制/方案总价/单价报价；补充 `pre_post_tax`（税前 vs 税后）、时间聚合统计口径（`月均` / `月末` / `年均` / `年末` / `日均`）及 `目标...` vs `实际/实测`。
  - [`core/shiyuan/personal_agent/compare_rules.py`](../../core/shiyuan/personal_agent/compare_rules.py) 与 [`core/shiyuan/personal_agent/compare.py`](../../core/shiyuan/personal_agent/compare.py)：`_assess_metric_comparability` 仅在 `metric_id` 相同时返回 `confirmed_same`；一侧带具体限定而另一侧为泛化词（如「剩余存储容量」对比「存储容量」）时返回 `insufficient_data`（`missing_metric_qualifier`）并明确说明缺什么；预算限制对比方案报价返回 `scope_different`（`budget_vs_quote_mismatch`）并引导至「比较方案」按硬约束关系核验；将 `metric_id` 与 `metric_qualifier` 纳入语义指纹，保持时间刷新不使语义失效；同步更新前端 [`types.ts`](../../desktop/src/personal-agent/types.ts)、[`Comparison.tsx`](../../desktop/src/personal-agent/Comparison.tsx) 与 [`brief.ts`](../../desktop/src/personal-agent/brief.ts)。

---

## 2. Q01–Q20 与 D01–D24 逐题修复前后结果

- **基线运行**：`D01–D24` 为 **24/24**（退出码 `0`）；`Q01–Q20` 为 **11/20 通过、9 项失败**（退出码 `1`，含 `Q01 / Q07 / Q09` 3 个错误冲突与 `Q02–Q06 / Q08` 6 个错误一致；需说明 Q 集为定向边界诊断集，不作为真实用户整体失效率）。
- **修复后运行**：`D01–D24` 保持 **24/24**（退出码 `0`），`Q01–Q20` 正反两向顺序全部通过 **20/20**（退出码 `0`，逐字出处零偏移）。

| 编号 | 场景与左右关键差异 | 修复前状态（基线 `11/20`） | Beta 3.2 状态（正反均同，`20/20`） | `reason_code` 与说明 |
| --- | --- | --- | --- | --- |
| Q01 | 误报率 `<=2%` vs 漏报率 `>=5%` | FAIL (`possible_conflict`) | PASS (`scope_different`) | `metric_mismatch`：两类错误关注面与分母不同，可同时成立 |
| Q02 | 准确率 `95%` vs 精确率 `95%` | FAIL (`numeric_consistent`) | PASS (`scope_different`) | `metric_mismatch`：准确率与查准率/精确率定义不同 |
| Q03 | 同比增长率 `8%` vs 环比增长率 `8%` | FAIL (`numeric_consistent`) | PASS (`scope_different`) | `metric_mismatch`：最长词组保留同比/环比，对比基期不同 |
| Q04 | 净利润 `300 万元` vs 毛利润 `300 万元` | FAIL (`numeric_consistent`) | PASS (`scope_different`) | `metric_mismatch`：不同利润核算口径 |
| Q05 | 剩余存储容量 `1 TB` vs 存储容量 `1 TB` | FAIL (`numeric_consistent`) | PASS (`insufficient_data`) | `missing_metric_qualifier`：明示右侧未写明剩余或总容量 |
| Q06 | 内存容量 `128 GB` vs 磁盘容量 `128 GB` | FAIL (`numeric_consistent`) | PASS (`scope_different`) | `metric_mismatch`：内存与磁盘存储介质不同 |
| Q07 | 工作温度 `>=25℃` vs 存储温度 `<=10℃` | FAIL (`possible_conflict`) | PASS (`scope_different`) | `metric_mismatch`：工作与存储适用工况不同 |
| Q08 | 采购预算 `80 万元` vs 报价 `80 万元` | FAIL (`numeric_consistent`) | PASS (`scope_different`) | `budget_vs_quote_mismatch`：约束限制与方案数值不能混同为同一事实 |
| Q09 | 交货周期 `<=7 工作日` vs 联调周期 `>=10 工作日` | FAIL (`possible_conflict`) | PASS (`scope_different`) | `metric_mismatch`：交付环节与起止事件不同 |
| Q10 | 出厂验收 `>=96h` vs 现场验收 `<=72h` | PASS (`scope_different`) | PASS (`scope_different`) | `phase_mismatch`：保留阶段隔离 |
| Q11 | 同口径误报率 `<=2%` vs `>=5%` | PASS (`possible_conflict`) | PASS (`possible_conflict`) | `empty_intersection_conflict`：真冲突不退化 |
| Q12 | 同口径精确率 `95%` vs `95%` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value`：同义保留一致 |
| Q13 | 同口径同比 `8%` vs `8%` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value` |
| Q14 | 同口径净利润 `300 万元` vs `3000000 元` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value`：跨人民币单位精确换算 |
| Q15 | 同口径内存 `1024 MiB` vs `1 GiB` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value`：二进制存储精确换算 |
| Q16 | 同口径工作温度 `>=25℃` vs `<=10℃` | PASS (`possible_conflict`) | PASS (`possible_conflict`) | `empty_intersection_conflict` |
| Q17 | 同口径采购预算 `80 万元` vs `800000 元` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value` |
| Q18 | 同口径交货周期 `<=7 工作日` vs `>=10 工作日` | PASS (`possible_conflict`) | PASS (`possible_conflict`) | `empty_intersection_conflict` |
| Q19 | 同口径连续运行 `>=72h` vs `>=96h` | PASS (`numeric_different`) | PASS (`numeric_different`) | `compatible_bounds` |
| Q20 | 连续运行 `72h` vs 连续运行时间 `4320 分钟` | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | `equivalent_value`：真同义词保留一致 |

---

## 3. 真实库 API 端到端与独立自然表达样本（明确区分合成材料）

评测均收录于 [`core/tests/test_personal_agent_beta32.py`](../../core/tests/test_personal_agent_beta32.py)：

1. **真实 PostgreSQL API 端到端（`Q01 / Q03 / Q07 / Q08`）**：`test_real_pg_api_e2e_for_q01_q03_q07_and_q08` 完成真实 Markdown 入库、候选检索、保存任务、`POST /api/personal-agent/review` 复核、以及正反两序调用 `POST /api/personal-agent/compare`。均核验只读零写入（`pa_tasks.revision` 与 `updated_at` 保持不变）、引文 Unicode 切片精确匹配且正反顺序状态与 `reason_code` 完全一致。
2. **三组未出现在 Q 集的自然表达样本（先定预期后首次运行；标明为人工构造合成样本，真实外部业务脱敏样本为 `0` 对）**：

| 组别（合成样本） | 样本对比 | 预期状态 | 首次正反测试结果 |
| --- | --- | --- | --- |
| 目标值 vs 实测值（不可比） | `目标交付周期 10 工作日` vs `实测交付周期 10 工作日` | `scope_different` | PASS (`scope_different`) |
| 目标值 vs 实测值（真同义） | `实测连续运行时间 72 小时` vs `实际连续运行时长 4320 分钟` | `numeric_consistent` | PASS (`numeric_consistent`) |
| 税前 vs 税后（不可比） | `税前净利润 200 万元` vs `税后净利润 200 万元` | `scope_different` | PASS (`scope_different`) |
| 税前 vs 税后（真同义） | `税前净利润 200 万元` vs `税前净利 2000000 元` | `numeric_consistent` | PASS (`numeric_consistent`) |
| 月均 vs 月末（不可比） | `月均内存容量占用 64 GiB` vs `月末内存容量占用 64 GiB` | `scope_different` | PASS (`scope_different`) |
| 月均 vs 月末（真同义） | `月均内存容量 1024 GiB` vs `每月平均运行内存 1 TiB` | `numeric_consistent` | PASS (`numeric_consistent`) |

---

## 4. 全量回归结果与未测范围

- **最终代码态全量 §C 验证通过**（与 Beta 4 共用完整回归，均退出码 `0`）：
  - `personal_agent_beta31_audit.py`：**24/24 通过**（退出码 `0`）
  - `personal_agent_decision_readiness.py`：**20/20 通过**（退出码 `0`）
  - `test_personal_agent*.py`（6 个后端测试文件）：**37 passed in 79.14s**（退出码 `0`）
  - 既有后端 9 组回归：**101 passed in 257.37s**（退出码 `0`）
  - 前端全量 Vitest（8 个文件）：**76 passed in 16.81s**（退出码 `0`）
  - 前端构建（`tsc --noEmit && vite build`）：`86` 模块，`2.05s`（退出码 `0`）
  - `git -c core.safecrlf=false diff --check`：退出码 **`0`**
- **失败案例与未测范围**：最终版本下全部自动化回归均为 `0` 失败；尚未获取真实生产脱敏文档语料、未测试万级文档库并发及新 Windows 安装包。
