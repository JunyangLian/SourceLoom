# Personal Agent（Beta 3.1）可比性、上下文绑定与审计验收报告

- **日期**：2026-12-16
- **目标范围**：修复 [`docs/fixtures/personal_agent_beta31_audit.py`](../fixtures/personal_agent_beta31_audit.py) 暴露的指标错配、负号与温标处理、否定/假设版演误判、跨句年份错绑及未定义单位缺失问题；完善多候选重选时的前端表格、状态与交接稿联动；完成 D01–D24 回归、真实 PG API 端到端测试、独立盲测评测、双流程 Chromium 实测及全量 §5.2 回归
- **模型调用与存储**：全程 **0 次模型调用**，保持 PostgreSQL Schema **12** 不变，不新增持久化表

---

## 1. 测试环境与架构变更

- **测试环境**：
  - 操作系统：Windows
  - 数据库：独立隔离的 PostgreSQL 18.7 实例（`127.0.0.1:56888`，库名 `shiyuan_test`，Schema 12；联调演示库 `pa_beta31_demo`，回归由 pytest 隔离 Schema 执行）
  - 后端服务：Python / FastAPI (`core/shiyuan/personal_agent/`)
  - 前端与构建：Node / Vitest 2.1.9 / Vite 5.4.21 + 隔离 Chromium live 页面（`http://127.0.0.1:1420/?view=personal-agent`）
- **后端重构模块**：
  - [`core/shiyuan/personal_agent/compare_extract.py`](../../core/shiyuan/personal_agent/compare_extract.py)：先识别结构编号保护（如合同编号），再提取时间与验收阶段（含初验、终验、二期验收阶段）、带符号十进制数（`-` / `−` / `－` / `+`）及区间（如 `-5 至 -2`）、大小写敏感单位表及不支持科学单位拦截、否定与豁免短语（对比转折自动截断），并以入选数值为中心在局部子句/句子内绑定适用对象、指标概念、时期阶段与口径修饰，阻断跨句误借年份。
  - [`core/shiyuan/personal_agent/compare_rules.py`](../../core/shiyuan/personal_agent/compare_rules.py)：严格核对肯定性版本替代陈述（排除「替代方案」「替代材料」「不取代旧版」「拟废止」「如新规替代」「旧版仍有效」「取代其他设备规范」及单侧生效日期），先判定指标语义与范围可比性，再按精确十进制区间求交产出结论、`reason_code` 与 `next_action`。
  - [`core/shiyuan/personal_agent/compare.py`](../../core/shiyuan/personal_agent/compare.py)：串联上下文提取、可比性规则判定与全字段语义指纹 `fingerprint`（覆盖两侧有效字段、选区与核对事项，排除单纯刷新的 `checked_at`）。
- **前端联动改造**：
  - [`desktop/src/personal-agent/types.ts`](../../desktop/src/personal-agent/types.ts)、[`desktop/src/personal-agent/brief.ts`](../../desktop/src/personal-agent/brief.ts)、[`desktop/src/personal-agent/Comparison.tsx`](../../desktop/src/personal-agent/Comparison.tsx)、[`desktop/src/personal-agent/Workspace.tsx`](../../desktop/src/personal-agent/Workspace.tsx) 与 [`desktop/src/personal-agent/Comparison.test.tsx`](../../desktop/src/personal-agent/Comparison.test.tsx)：`needs_selection` 状态下禁用「加入交接预览」与「复制带出处的对照」并展示引导提示；点选或切换候选数字（`left_span` / `right_span`）后同步更新适用对象、指标、口径、适用期、系统初步判断、`next_action` 与下方交接稿预览；同步修复 `editEpochRef` / `activeCtxRef` 更新窗口并沿用 Beta 2.1 最终复核拦截闸门。

---

## 2. 判定优先级与支持边界

### 2.1 六级判定顺序（`evaluate_comparison`）

1. **多候选消歧优先（`needs_selection`）**：任一侧包含多个候选数值且尚未选定 `left_span` / `right_span` 时，拒绝默认猜测，等待用户点选后重绑局部上下文。
2. **主题错配、缺值与否定豁免过滤（`insufficient_data`）**：校验核对事项与提取指标领域相关性；若一侧缺失数值或处于否定/豁免短语作用域内（如「并未规定」「不必」「无需」），直接判资料不足，不衍生有效门槛。
3. **适用对象、指标语义、样本期、时期/阶段与口径可比性（`scope_different`）**：适用对象不同、已识别指标属于不同语义概念（如连续运行 vs 响应时间、准确率 vs 合格率、精确率 vs 误报率）、样本范围不同（全样本 vs 子样本）、明确时间/验收阶段冲突（无明确版本演进时，如初验 vs 终验）、日期/比率/计税/统计/阶段口径冲突，直接提示范围不可比，绝不继续求交或报冲突。
4. **严格肯定性版本替代（`version_evolution`）**：仅当实体与指标未冲突，且正文存在严格肯定性版本演进陈述（「正式取代旧版」「旧版已废止」「以本版为准」「本规范已更新为」等，且无否定、假设或「旧版仍有效」反证）时提示版本演进，同时保留所依引文，不自动裁定文件失效。
5. **未支持单位、不可比单位族与单侧关键条件缺失（`insufficient_data`）**：未内置科学单位、字节与比特混用（`GB` vs `Gb`）、十进制与二进制存储混用（`TB` vs `TiB`）、以及单侧限定阶段/计税/统计量口径（如一侧标注「平均」或「P95」而另一侧未写明）均退回资料不足。
6. **十进制区间标准化与求交（`numeric_consistent` / `numeric_different` / `possible_conflict`）**：同区间且 `confirmed_same` 指标判 `numeric_consistent`；区间不等但存在公共可行点判 `numeric_different`；仅在 **确认同一指标 + 双方均明确适用对象 + 双方时间/验收阶段匹配 + 双方均为规范性约束** 时，区间无交集才提示 `possible_conflict`，否则保持客观差异（`numeric_different`）并列出缺失前提。

### 2.2 支持与不支持的单位和表达

| 类别 | 已支持（精确换算 / 同族比较） | 不支持 / 严禁混同（按 `insufficient_data` 或 `scope_different` 拦截） |
| --- | --- | --- |
| 时长 | `ms / 毫秒`、`s / sec / 秒`、`min / 分钟`、`hr / h / 小时`（十进制精确秒换算） | 「工作日」「自然日 / 日历日」「交易日」严禁等价换算（报 `scope_different`）；「个月 / 月」「天 / 日」仅限同类比较 |
| 货币 | `元 / 万元 / 亿元`（CNY）；`USD / 美元`（同币种） | 跨币种自动汇率换算；「含税」与「不含税 / 未税」跨口径对比 |
| 质量与长度 | `mg / g / kg / t`（`毫克 / 克 / 千克 / 公斤 / 吨`）；`mm / cm / m / km`（`毫米 / 厘米 / 米 / 千米 / 公里`） | 体积、压强、功率等非内置物理量纲 |
| 温度与符号表达 | ASCII `-`、Unicode `−`/`－`、显式 `+`、千分位小数、闭区间（如 `-5 至 -2 ℃`）；同温标内对比（`℃ / °C / 摄氏度`、`℉ / °F / 华氏度`、`K / 开尔文`） | `℃`、`℉`、`K` 之间跨温标自动换算（禁止强行等效） |
| 存储与速率 | 十进制字节（`B / KB / MB / GB / TB / PB`）、二进制字节（`KiB / MiB / GiB / TiB / PiB`）、比特速率与容量（`bps / Kbps / Mbps / Gbps / kb / Mb / Gb`），严格区分大小写 | `TB` 与 `TiB` 混算、`GB` 与 `Gb` 混算 |
| 比率与科学单位 | 百分比（`% / ％`）同类对比；百分点（`百分点 / 个百分点 / pp`）同类对比 | `%` 与 `百分点` 混比（报 `scope_different`）；科学及未内置单位 `kWh / 千瓦时 / 度电 / MJ / 千焦 / 兆焦 / 焦耳 / Hz / 赫兹 / MPa / 兆帕 / 千帕 / 帕斯卡 / dB / 分贝 / 升 / 毫升 / 微升 / 公升 / 牛顿 / 千牛 / 流明 / 勒克斯 / 转/分 / 次/秒` 等均拒绝按无量纲数值判等 |

---

## 3. D01–D24 修复前后对照全表

`docs/fixtures/personal_agent_beta31_audit.py` 基线运行 **11/24 通过、13 项失败**（退出码 `1`）；重构后运行同一固定审计脚本达到 **24/24 全部通过**（退出码 `0`）。

| 编号 | 场景与测试名称 | 修复前结果（基线 `11/24`） | Beta 3.1 结果（`24/24`） | 修复机制 |
| --- | --- | --- | --- | --- |
| D01 | 指标错配（连续运行 96h vs 响应时间 <=2h） | FAIL (`possible_conflict`) | PASS (`scope_different`) | 受控同义指标词典识别不同指标概念，先判不可比 |
| D02 | 同值异指标（准确率 95% vs 合格率 95%） | FAIL (`numeric_consistent`) | PASS (`scope_different`) | 准确率与合格率分属不同概念，禁止同值判一致 |
| D03 | 无关主题（核对「交付周期」，摘录均为「连续运行」） | FAIL (`possible_conflict`) | PASS (`insufficient_data`) | 核对事项领域校验拦截主题不相关摘录 |
| D04 | 负数等值（增长率 -5% vs +5%） | FAIL (`numeric_consistent`) | PASS (`numeric_different`) | 保留 `-` / `+` 符号语义，拒绝去符号判等 |
| D05 | 负温度（-10℃ vs 10℃） | FAIL (`numeric_consistent`) | PASS (`numeric_different`) | 带符号温度解析，正确区分 -10℃ 与 +10℃ |
| D06 | 非版本替代（「本案采用替代方案...」出现替代二字） | FAIL (`version_evolution`) | PASS (`numeric_different`) | 收紧版本关系动作及宾语核对，排除普通名词短语 |
| D07 | 否定替代（「本说明不取代旧版」） | FAIL (`version_evolution`) | PASS (`numeric_different`) | 分句级否定前缀检查阻断否定句触发版本演进 |
| D08 | 单侧生效（仅一侧含生效日期「自2025年6月起生效」） | FAIL (`version_evolution`) | PASS (`scope_different`) | 单侧生效日期不作为版本替代证据，进入时期差异判定 |
| D09 | 合同编号 | PASS (`numeric_different`) | PASS (`numeric_different`) | 保持结构编号屏蔽，不误抽编号为阈值 |
| D10 | 小数 | PASS (`numeric_consistent`) | PASS (`numeric_consistent`) | 保持 `Decimal` 精度与单位换算一致 |
| D11 | 多期数值 | PASS (`needs_selection`) | PASS (`needs_selection`) | 多期数值保持消歧拦截 |
| D12 | 同年不同验收（2025 年初验 vs 2025 年终验） | FAIL (`possible_conflict`) | PASS (`scope_different`) | 从全文提取验收阶段标识并比对，区分初验与终验 |
| D13 | 区间上界 | PASS (`numeric_different`) | PASS (`numeric_different`) | 保持上界区间求交逻辑 |
| D14 | 已被否定（否定数字被误当有效要求） | FAIL (`possible_conflict`) | PASS (`insufficient_data`) | 否定与豁免作用域精准绑定至所属数字 |
| D15 | 统计口径（平均值 vs 单值） | FAIL (`possible_conflict`) | PASS (`insufficient_data`) | 识别单侧统计量口径差异，退回资料不足 |
| D16 | 未知单位（`kWh` vs `MJ` 被剥单位后均按 1 判等） | FAIL (`numeric_consistent`) | PASS (`numeric_different` / `insufficient_data`) | 未支持单位护栏拦截跨未知单位等价判定 |
| D17 | 可兼容 | PASS (`numeric_different`) | PASS (`numeric_different`) | 保持兼容边界不报冲突 |
| D18 | 真冲突 | PASS (`possible_conflict`) | PASS (`possible_conflict`) | 同对象同指标同阶段无交集保持冲突告警 |
| D19 | 多期手选（选中 `72 小时` 时错绑前段 `2024年`） | FAIL (`scope_different`) | PASS (`numeric_consistent`) | 局部上下文窗口以候选分句为中心绑定 `2025年` |
| D20 | 正式替代 | PASS (`version_evolution`) | PASS (`version_evolution`) | 保持严格肯定性版本替代识别 |
| D21 | 对象不同 | PASS (`scope_different`) | PASS (`scope_different`) | 保持跨对象隔离 |
| D22 | 明示免除 | PASS (`insufficient_data`) | PASS (`insufficient_data`) | 保持豁免条款不形成门槛 |
| D23 | 等值边界 | PASS (`numeric_different`) | PASS (`numeric_different`) | 闭区间单点交集不报冲突 |
| D24 | 严格边界 | PASS (`possible_conflict`) | PASS (`possible_conflict`) | 开/闭边界无交集保持冲突告警 |

---

## 4. API 端到端、对称性及独立样本评测

### 4.1 真实 PG API 端到端与不变性测试（[`core/tests/test_personal_agent_compare_audit.py`](../../core/tests/test_personal_agent_compare_audit.py)）

- **真实入库 + 保存任务 + `/api/personal-agent/compare` 端到端（D01、D04、D07、D19）**：`test_real_pg_api_e2e_for_d01_d04_d07_and_d19` 在隔离 PostgreSQL Schema 中执行真实文档入库、扫描、分块、任务检查点保存与 `/compare` 接口调用，全部核验逐字 UTF-16/Unicode 切片一致，且 `pa_tasks` 的 `updated_at` 与 `revision` 均保持为 `1`（只读零写入）。
- **不变性与反例验证**：`test_swap_symmetry_signed_units_and_version_anti_examples` 覆盖 6 组左右交换对称性；负温区间 `-5 至 -2 ℃` vs `-5 至 2 ℃`；带 Emoji 前缀 `-0.5%` vs `0%`；千分位换算 `1,200.50 元` vs `0.12005 万元`；存储容量 `1.5 TB == 1500 GB`、`1 TB vs 1 TiB -> insufficient_data`、`100 GB vs 100 Gb -> insufficient_data`；`1 kWh vs 1 MJ -> insufficient_data`；前序句插入 `2020 年` 不干扰 `2025 年` 绑定；以及 5 组版本演进反例（「替代材料」「旧版仍有效」「计划拟废止旧版」「如新规替代旧版」「仅取代其他设备规范」）均稳健判为 `numeric_different`。

### 4.2 独立评估集结果（真实语料与合成样本分列）

- **真实授权脱敏语料**：`0` 对（当前工作区无外部授权脱敏业务语料，未予混充）。
- **人工构造独立合成自然表达样本**：共 **18 对**，分为首轮冻结集 **B01–B14（14 对）** 与修复后独立二次盲测复核集 **F01–F04（4 对）**。
  - 首轮冻结集 **B01–B14 首次运行通过 12/14**，出现 **2 处漏报真实冲突**：
    1. `B07`（`2025 年冷储区环境温度上限为 -15 ℃` vs `下限为 -10 ℃`）：连续汉字实体前置/后置边界条件阻止了未加空格的「冷储区」识别，缺失实体导致冲突未升级；
    2. `B09`（`2025 年现场验收，机组 Y2 最大载荷不得低于 2.5 吨` vs `载荷上限为 2,000 千克`）：复合指标「最大载荷」中的「最大」误命中统计量口径词典，触发单侧统计口径保护。
  - 对上述两项通用缺陷修复后（未对单个题号硬编码），`B01–B14` 作为回归集复测 **14/14**，同时在未参与规则调整的 **4 对新构造盲测复核样本 `F01–F04` 上首次运行 4/4 全部通过**，且正判例（`possible_conflict`、`numeric_consistent`、`numeric_different`）未发生向「资料不足」的整体退化。

| 编号 | 类别 / 来源 | 核对主题 | 期望状态 | 首轮首次结果 | 修复后结果（回归 / 新盲测） |
| --- | --- | --- | --- | --- | --- |
| B01 | 合成 · 办公采购 | 交付周期（15 工作日 vs 15 自然日） | `scope_different` | PASS (`scope_different`) | PASS（回归） |
| B02 | 合成 · 办公采购 | 采购预算（25 万元未税 vs 250,000 元含税） | `scope_different` | PASS (`scope_different`) | PASS（回归） |
| B03 | 合成 · 办公采购 | 质保期（不少于 36 个月 vs 至少 24 个月） | `numeric_different` | PASS (`numeric_different`) | PASS（回归） |
| B04 | 合成 · 办公采购 | 故障恢复时间（恢复时间 <=30 分钟 vs 连续运行 >=72 小时） | `scope_different` | PASS (`scope_different`) | PASS（回归） |
| B05 | 合成 · 科研实验 | 召回率（全样本 88.5% vs 西部子样本 79.0%） | `scope_different` | PASS (`scope_different`) | PASS（回归） |
| B06 | 合成 · 科研实验 | 准确率（精确率 92% vs 误报率 <5%） | `scope_different` | PASS (`scope_different`) | PASS（回归） |
| B07 | 合成 · 科研实验 | 环境温度（冷储区上限 -15℃ vs 下限 -10℃） | `possible_conflict` | **FAIL**（漏报冲突，实体未切分） | PASS（通用实体正则修复后回归） |
| B08 | 合成 · 科研实验 | 功率（1.2 千瓦时 vs 1200 焦耳） | `insufficient_data` | PASS (`insufficient_data`) | PASS（回归） |
| B09 | 合成 · 工程技术 | 载荷（最大载荷 >=2.5 吨 vs 载荷上限 2,000 千克） | `possible_conflict` | **FAIL**（漏报冲突，误标统计口径） | PASS（统计量正则排除容量类复合词后回归） |
| B10 | 合成 · 工程技术 | 内存容量（节点 A 1024 GiB vs 1 TiB） | `numeric_consistent` | PASS (`numeric_consistent`) | PASS（回归） |
| B11 | 合成 · 工程技术 | 验收时长（主题与摘录均为项目预算） | `insufficient_data` | PASS (`insufficient_data`) | PASS（回归） |
| B12 | 合成 · 工程技术 | 连续运行（无需 48 小时 vs 必须 >=72 小时） | `insufficient_data` | PASS (`insufficient_data`) | PASS（回归） |
| B13 | 合成 · 工程技术 | 延迟时间（P95 <=200ms vs 未标统计量 <=150ms） | `insufficient_data` | PASS (`insufficient_data`) | PASS（回归） |
| B14 | 合成 · 科研实验 | 实施方向（纯文字无数值） | `insufficient_data` | PASS (`insufficient_data`) | PASS（回归） |
| F01 | 合成 · 二次盲测 | 环境温度（试验区 <=-10℃ vs >=-5℃，无空格） | `possible_conflict` | — | **PASS（新盲测首次）** |
| F02 | 合成 · 二次盲测 | 响应时间（P99 40ms vs 未标分位 40ms） | `insufficient_data` | — | **PASS（新盲测首次）** |
| F03 | 合成 · 二次盲测 | 增长率（2 个百分点 vs 2%） | `scope_different` | — | **PASS（新盲测首次）** |
| F04 | 合成 · 二次盲测 | 噪声（65 分贝 vs 60 分贝） | `insufficient_data` | — | **PASS（新盲测首次）** |

#### 七类错误分类统计表（按题号与分母单列）

| 错误类别 | 首轮冻结集首次运行（分母 `14`） | 修复后回归集 `B01–B14`（分母 `14`） | 新构造独立复核集 `F01–F04`（分母 `4`） |
| --- | --- | --- | --- |
| 错误冲突（False Conflict） | `0/14`（无） | `0/14`（无） | `0/4`（无） |
| 错误一致（False Consistent） | `0/14`（无） | `0/14`（无） | `0/4`（无） |
| 错误版本替代（False Version） | `0/14`（无） | `0/14`（无） | `0/4`（无） |
| 漏掉真实冲突（Missed Conflict） | `2/14`（`B07`, `B09`） | `0/14`（无） | `0/4`（无） |
| 要求选择（Wrong `needs_selection`） | `0/14`（无） | `0/14`（无） | `0/4`（无） |
| 资料不足误退回（Unexpected `insufficient_data`） | `0/14`（无） | `0/14`（无） | `0/4`（无） |
| 出处错位（Span Drift） | `0/14`（无） | `0/14`（无） | `0/4`（无） |

---

## 5. 浏览器双流程 E2E 实测画面

在 `http://127.0.0.1:1420/?view=personal-agent` 连接隔离后端与隔离库执行两条实时交互流程（控制台报错为 `0`）：

1. **流程 1 · D19 多期候选手选与上下文重绑（[`d19-rebind.png`](../assets/personal-agent-beta31/d19-rebind.png)）**
   - 初始同时选中 `合同多期.md`（含 `2024 年 48 小时` 与 `2025 年 72 小时`）和 `方案2025.md`（`2025 年 72 小时`）时，界面准确停在 `needs_selection` 并禁用「加入交接预览」与「复制带出处的对照」；
   - 点击候选按钮 `72 小时` 后，对照表格立即将左侧 `适用期` 从 `2024 年` 重绑为 `2025 年`，指标与对象均显示 `设备 A / 连续运行 / 72 小时`，结论同步刷新为 `数值一致`，点击「加入交接预览」后下方 `# D19 多期手选与换版验证` 预览稿同步带入 `2025 年`、`72 小时` 与 `数值一致`。
   ![D19 多期手选与上下文重绑](../assets/personal-agent-beta31/d19-rebind.png)

2. **流程 2 · 预览后磁盘换版并触发无绕过复制拦截（[`version-invalidate.png`](../assets/personal-agent-beta31/version-invalidate.png)）**
   - 在不刷新浏览器的情况下，将磁盘 `方案2025.md` 从 `72 小时` 修改为 `96 小时` 并完成扫描重索引；
   - 点击「复制 Markdown」后立即触发最终复核拦截：顶部出现 `需要复核（1）`（`方案2025.md · 版本已变`，旧版本 `ver_81c1fea82ea6` → 当前版本 `ver_fc80f8a1cb71`），对照面板立即清除旧 `72 小时` 表格并提示「所对照的依据版本或范围已变化，原有对照结果已失效」，交接面板弹出暂停提示「引用状态在预览期间发生变化，已刷新下方交接稿并暂停复制」，提供 **「确认复制当前交接稿」** 与 **「仅复制个人笔记」**，同时交接预览正文已清出旧对照章节并改列 `## 待复核`。
   ![换版后旧对照失效与暂停复制](../assets/personal-agent-beta31/version-invalidate.png)

---

## 6. 全量 §5.2 回归验证结果

| 检查命令 / 范围 | 测试数量 | 耗时 | 退出码 |
| --- | --- | --- | --- |
| `docs/fixtures/personal_agent_beta31_audit.py`（D01–D24 离线审计） | `24/24 passed` | — | `0` |
| 后端 Personal Agent 全部 4 个套件（`test_personal_agent*.py`） | `30 passed` | `72.00s` | `0` |
| 既有后端 9 组回归（`test_task_context.py` 等 9 个文件） | `101 passed` | `268.22s` | `0` |
| 前端全量 Vitest（7 个文件，含 Comparison D19 联动及 PA17–27） | `73 passed` | `16.59s` | `0` |
| 前端类型检查与构建（`tsc --noEmit && vite build`） | 83 模块（`Workspace-DlX47Fjl.js` 56.31 kB / gzip 18.88 kB） | `1.63s` | `0` |
| `git -c core.safecrlf=false diff --check` | 格式与冲突标记检查通过 | — | `0` |

---

## 7. 未测范围与环境清理确认

- **未测试范围**：
  - 未重新打包并安装正式 Windows x64 安装程序（`SourceLoom_0.9.0_x64-setup.exe`），上述 UI 与核心联调仅在开发隔离环境中完成；
  - 尚未获取来自真实用户脱敏生产语料（当前独立盲测样本均为人工构造自然表达样本）；
  - 未在万级以上真实个人生产文档库下测量大库检索与并发延迟；
  - 未启动 Beta 4（决策取舍建议与约束核验）、Beta 5 或 Beta 6。
- **临时环境清理**：已终止隔离 Vite、Uvicorn 与端口 `56888` PostgreSQL 18.7 实例，并确认临时目录 `D:\Temp\pa-beta31-pg`、`D:\Temp\pa-beta31-home`、`D:\Temp\pa-beta31-docs` 均已删除。
