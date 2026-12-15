# SourceLoom 智能检索 `smart_search_v0_2` 评测与实验报告

- 日期：2026-12-15
- 基线版本：接续 [第二轮交接文档](../SMART_SEARCH_HANDOFF_20261215.md) 与 [v0.1 评测报告](smart_search_v0_1.md)（原 `smart_search_v0_1` 语料、标注、结果及报告均完整保留、未覆盖）
- 被测模型（`live`）：`deepseek-v4-1-flash-261017`（经临时环境变量指向评测服务，`API Key` 仅进程内注入，不落盘、不写入配置或日志）
- 核心代码改动：
  - 条件拆分与方法/身份边界：[smart_intent.py](../../core/shiyuan/smart_intent.py)
  - 校验错误码、定语方法判定、`on_demand` 路由与 `thinking` 控制上下文：[smart_model.py](../../core/shiyuan/smart_model.py)
  - `prefer` 局部否定一致性：[smart_search.py](../../core/shiyuan/smart_search.py)
  - 评估器升级：[smart_search_eval.py](../../core/benchmarks/smart_search_eval.py)
  - 单元测试：[test_smart_search.py](../../core/tests/test_smart_search.py)、[test_smart_search_eval.py](../../core/tests/test_smart_search_eval.py)

---

## 1. 评测方法升级与 `smart_search_v0_2` 数据集

### 1.1 评分与统计口径升级

1. **证据核验绑定到对应条件**：`_check_evidence_item` 不再接受任意命中碎片，而是按条件类别、模式和允许同义词将 `evidence["index"]` 绑定至预期条件，要求对应条件不在缺失条件中、不把扩展词 `hints` 视作已证实，且严格校对页码/工作表/原文引文。
   - **端到端证据正确率（`evidence_e2e_acc`）**：全部预期证据中被正确命中的比例（文件漏召回直接计未命中）。
   - **返回时定位命中率（`evidence_loc_returned_acc`）**：仅当预期目标文件实际进入 `full` 返回时，其条件绑定的定位字段是否准确。
2. **明确 `forbidden_ids` 越界审计**：凡 `forbidden_ids` 中的反例/近邻干扰文件进入 `full`，立即计入 `forbidden_full_violations` 并判定该题失败；同步统计进入 `partial`（`forbidden_partial_count`）与 `related`（`forbidden_related_count`）的次数。
3. **分位数修正**：`P50` 采用严格中位数（`statistics.median`），`P95` 采用 `nearest_rank_ceil`（$\lceil 0.95 \cdot n \rceil - 1$），并显式报告 `n`、`min_ms`、`max_ms`。`first_result_ms` 标注同步检索返回特性，当前与 `e2e_ms` 一致。
4. **`mock` 定位限定**：`mock` 结果与 `mock_probes`（5 项异常/违约回退探针）**仅用于协议传输与原子回退校验**，不得作为模型解析效果依据。

### 1.2 `smart_search_v0_2` 语料与拆分（修复前冻结）

由 [build_corpus.py](../../core/benchmarks/datasets/smart_search_v0_2/build_corpus.py) 生成共 **54 份多格式文档**（保留 `v0.1` 全部 28 份 + 新增 26 份 `.pdf` / `.docx` / `.md` / `.html` 等）与 **46 个案例**（标注文件 [cases.json](../../core/benchmarks/datasets/smart_search_v0_2/cases.json)）：

- **`dev`（18 题 / 24 轮）**与 **`holdout`（12 题 / 16 轮）**：延续 `v0.1` 结构，仅修订 `C19_colloquial_supplier_contract`——保留「正式采购合同」文件身份要求，原前置评估报告 `contracts/supplier_eval_east_south.docx` 连同 `contracts/formal_procurement_2025.docx`、`office/supplier_east_south_web.html` 列入 `forbidden_ids`，`expected_full=[]`。
- **新增真实正例、反例与 16 题未见盲测集 `blind`（16 题 / 18 轮，修复前冻结，出结果后零调参）**：
  - `office_identity`（4 题，`B01–B04`）：华北/西南正式采购合同 vs 草稿/模板/评估报告、算力中心扩容正式立项批复 vs 草稿/会议纪要。
  - `method_and_negation`（4 题，`B05–B08`）：延迟退休断点回归论文、「断点回归的局限」非方法用法、新能源补贴政策效应（不要固定效应）、排除使用工具变量法（命中仅参考文献/未使用对照）。
  - `conjunction_and_scope`（4 题，`B09–B12`）：`采用 A 且包含 B`、`使用 A 并且采用 B`、`使用 A 且包含 B 和 C` 与 3 轮追问恢复。
  - `no_full_near_miss`（4 题，`B13–B16`）：无合同仅有备忘录+SLA 草稿、跨文件拆分「华北 / 西南 / 交付确认单」、仅否定/参考文献提及方法、「碳达峰与碳中和」仅中文无英文 PDF。

### 1.3 可复跑 PowerShell 命令

在临时隔离 PostgreSQL 就绪后（请勿使用日常业务库，且勿将密钥写入仓库或命令行脚本）：

```powershell
Set-Location -LiteralPath 'D:\1_yanjiusheng\实习项目\拾源\core'
$env:PYTHONUTF8 = '1'
# 设置测试库与临时密钥（示例变量名，值由当前会话注入）
# $env:SHIYUAN_DATABASE_URL = 'postgresql://postgres@127.0.0.1:55439/shiyuan_test'
# $env:SHIYUAN_EVAL_API_KEY = '<SESSION_KEY>'

# 1. v0.1 离线/模拟回归（写独立目录）
python benchmarks/smart_search_eval.py --mode rules --split dev --out benchmarks/datasets/smart_search_v0_2/results/rerun/legacy_dev_rules
python benchmarks/smart_search_eval.py --mode mock  --split dev --out benchmarks/datasets/smart_search_v0_2/results/rerun/legacy_dev_mock

# 2. v0.2 dev / holdout 三路由配对评测
python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_2 --mode rules --split dev --out benchmarks/datasets/smart_search_v0_2/results/rerun/v2_dev_rules
python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_2 --mode live --routing current --split dev --out benchmarks/datasets/smart_search_v0_2/results/rerun/v2_dev_live_current
python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_2 --mode live --routing on_demand --split dev --out benchmarks/datasets/smart_search_v0_2/results/rerun/v2_dev_live_on_demand

# 3. v0.2 blind 评测（含 thinking=disabled 对照）
python benchmarks/smart_search_eval.py --dataset benchmarks/datasets/smart_search_v0_2 --mode live --routing on_demand --thinking disabled --split blind --out benchmarks/datasets/smart_search_v0_2/results/rerun/blind_on_demand_nothink
```

---

## 2. 分阶段对照评测（严格分表）

### 2.1 `v0.1` 原基线 vs `v0.1` 新口径（旧代码 vs 新代码）

> 下表严格区分「旧代码 + 旧评估器（[smart_search_v0_1.md](smart_search_v0_1.md)）」「旧代码 + 新严格口径」「新代码 + 新严格口径」，避免混用口径或把改标计成代码收益。

#### `dev`（18 题 / 24 轮）

| 组别（`rules` / `live` / `mock`） | 条件整轮正确率 | 完全匹配精度 / 召回 | `no_ans` 误报 / `forbidden` 进 `full` | 证据 `e2e` / 返回定位 | 模型调用 / 回退 | 端到端 P50 / P95（`min–max` ms） |
| --- | --- | --- | --- | --- | --- | --- |
| `v0.1` 原基线 · `rules` | `22/24 (91.7%)` | `73/73` / `73/79 (92.4%)` | `0/3` / 未单独统计 | `27/31 (87.1%)` / — | `0 / 0` | `5.9 / 11.0` |
| `v0.1` 原基线 · `live`（`current`） | `24/24 (100.0%)` | `79/79` / `79/79 (100.0%)` | `0/3` / 未单独统计 | `31/31 (100.0%)` / — | `18 / 0` | `1598.0 / 2597.1` |
| `v0.1` 新口径旧代码 · `rules` | `22/24 (91.7%)` | `73/73` / `73/79 (92.4%)` | `0/3` / `0/35` | `27/31 (87.1%)` / `27/27 (100.0%)` | `0 / 0` | `5.9 / 23.1` (`n=24, 3.9–103.9`) |
| `v0.1` 新口径新代码 · `rules` | `22/24 (91.7%)` | `73/73` / `73/79 (92.4%)` | `0/3` / `0/35` | `27/31 (87.1%)` / `27/27 (100.0%)` | `0 / 0` | `5.6 / 19.6` (`n=24, 3.9–128.3`) |
| `v0.1` 新口径新代码 · `mock`（仅协议/回退） | `24/24 (100.0%)` | `79/79` / `79/79 (100.0%)` | `0/3` / `0/35` | `31/31 (100.0%)` / `31/31 (100.0%)` | `18 / 0` (`probes 5/5`) | `9.6 / 134.9` (`n=24, 4.9–134.9`) |

#### `holdout`（12 题 / 16 轮）

| 组别（`rules` / `live` / `mock`） | 条件整轮正确率 | 完全匹配精度 / 召回 | `no_ans` 误报 / `forbidden` 进 `full` | 证据 `e2e` / 返回定位 | 模型调用 / 回退 | 端到端 P50 / P95（`min–max` ms） |
| --- | --- | --- | --- | --- | --- | --- |
| `v0.1` 原基线 · `rules` | `13/16 (81.2%)` | `44/44` / `44/46 (95.7%)` | `0/2` / 未单独统计 | `15/20 (75.0%)` / — | `0 / 0` | `5.9 / 11.7` |
| `v0.1` 原基线 · `live`（`current`） | `13/16 (81.2%)` | `44/44` / `44/46 (95.7%)` | `0/2` / 未单独统计 | `15/20 (75.0%)` / — | `12 / 1` | `3701.8 / 7144.6` |
| `v0.1` 新口径旧代码 · `rules` | `13/16 (81.2%)` | `44/44` / `44/46 (95.7%)` | `0/2` / `0/19` | `15/20 (75.0%)` / `15/15 (100.0%)` | `0 / 0` | `5.9 / 16.7` (`n=16, 4.7–16.7`) |
| `v0.1` 新口径新代码 · `rules` | `14/16 (87.5%)` | `44/44` / `44/46 (95.7%)` | `0/2` / `0/19` | `15/20 (75.0%)` / `15/15 (100.0%)` | `0 / 0` | `6.5 / 16.9` (`n=16, 4.8–16.9`) |
| `v0.1` 新口径新代码 · `mock`（仅协议/回退） | `15/16 (93.8%)` | `45/45` / `45/46 (97.8%)` | `0/2` / `0/19` | `18/20 (90.0%)` / `18/20 (90.0%)` | `12 / 0` (`probes 5/5`) | `10.4 / 13.4` (`n=16, 6.2–14.1`) |

- 备注：`v0.1` 上新代码 `legacy_holdout_rules` 从 `13/16` 升至 `14/16`，源于本地规则修复 `C30` 方法作用范围（`区块链审计` 不再误承 `method`）；`C20` 仅影响 `live`/`mock`，在 `rules` 下仍等待模型或定语拆解。

---

### 2.2 `v0.2` 修订集：`dev` 与 `holdout` 旧代码 vs 新代码及三路由配对对照

#### 旧代码在 `v0.2` 修订集上（`baseline_old_code/v2_*`，作为改标后同集对照起点）

| 组别 | 条件整轮正确 | 完全匹配精度 / 召回 | `no_ans` / `forb_full` (`partial/rel`) | 证据 `e2e` / 返回定位 | 模型调用 / 回退 | 端到端 / 模型延迟 P50 & P95（ms） | API Token（`in / comp (reason)`） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `dev` · `rules` | `22/24 (91.7%)` | `92/92` / `92/98 (93.9%)` | `0/3` / `0/46` (`8/1`) | `27/31 (87.1%)` / `27/27 (100%)` | `0 / 0` | `e2e: 9.7 / 38.6` (`n=24, 4.7–111.8`) | `0 / 0 (0)` |
| `dev` · `live current` | `24/24 (100.0%)` | `98/98` / `98/98 (100.0%)` | `0/3` / `0/46` (`9/1`) | `31/31 (100.0%)` / `31/31 (100%)` | `18 / 4 (22.2%, 网络)` | `e2e: 2715.8 / 7331.4`<br>`model: 3144.2 / 8859.2` (`n=18, 197.2–8859.2`) | `4377 / 1978 (1256)` |
| `holdout` · `rules` | `13/16 (81.2%)` | `53/53` / `53/54 (98.1%)` | `0/3` / `0/23` (`1/0`) | `15/18 (83.3%)` / `15/15 (100%)` | `0 / 0` | `e2e: 8.2 / 17.2` (`n=16, 5.0–17.2`) | `0 / 0 (0)` |
| `holdout` · `live current` | `13/16 (81.2%)` | `53/53` / `53/54 (98.1%)` | `0/3` / `0/23` (`1/0`) | `15/18 (83.3%)` / `15/15 (100%)` | `12 / 2 (16.7%: C19网络, C20拒收)` | `e2e: 3091.8 / 9882.4`<br>`model: 3802.8 / 9856.1` (`n=12, 2499.5–9856.1`) | `3466 / 1697 (1095)` |

- 关键取证：旧代码 `v2_holdout_live.jsonl` 捕获到的 `C20` 原始响应已是 `{"conditions":[{"i":1,"kind":"term","text":"数字化转型"},{"i":1,"kind":"term","text":"企业生产率"},{"i":1,"kind":"method","text":"固定效应"}]}`，**直接坐实模型本身已正确识别「固定效应」为方法，是旧 `_merge` 过严校验触发整轮回退导致 0/1 失败**。

#### 新代码在 `v0.2` 修订集上的配对实验（`rules` vs `live current` vs `live on_demand`）

| 分集 & 组别 | 条件整轮正确 | 完全匹配精度 / 召回 | `no_ans` / `forb_full` (`partial/rel`) | 证据 `e2e` / 返回定位 | 模型调用率 / 回退率 | 延迟 P50 / P95（`min–max` ms） | API Token（`in / comp (reason)`） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `dev` · `rules` | `22/24 (91.7%)` | `92/92` / `92/98 (93.9%)` | `0/3` / `0/46` (`8/1`) | `27/31 (87.1%)` / `27/27 (100%)` | `0/24 (0.0%)` / `—` | `e2e/first: 8.0 / 22.8` (`n=24, 4.7–152.2`) | `0 / 0 (0)` |
| `dev` · `live current` | `23/24 (95.8%)` | `93/93` / `93/98 (94.9%)` | `0/3` / `0/46` (`9/1`) | `29/31 (93.5%)` / `29/29 (100%)` | `18/24 (75.0%)` / `5/18 (27.8%, 网络)` | `e2e/first: 3145.0 / 9071.2` (`6.2–11970.9`)<br>`model: 3746.5 / 11949.7` (`n=18, 213.5–11949.7`) | `5569 / 1764 (1129)` |
| `dev` · `live on_demand` | `23/24 (95.8%)` | `97/97` / `97/98 (99.0%)` | `0/3` / `0/46` (`8/1`) | `29/31 (93.5%)` / `29/29 (100%)` | **`2/24 (8.3%)`** / `1/2 (50.0%, 网络)` | **`e2e/first: 9.1 / 238.8`** (`5.6–2837.8`)<br>`model: 1518.1 / 2814.5` (`n=2, 221.7–2814.5`) | `413 / 156 (110)` |
| `dev` · `mock`（仅协议/回退） | `24/24 (100.0%)` | `98/98` / `98/98 (100.0%)` | `0/3` / `0/46` (`9/1`) | `31/31 (100.0%)` / `31/31 (100%)` | `18/24 (75.0%)` / `0/18` (`probes 5/5`) | `e2e/first: 13.4 / 158.1` (`6.7–158.1`) | `0 / 0 (0)` |
| `holdout` · `rules` | `14/16 (87.5%)` | `53/53` / `53/54 (98.1%)` | `0/3` / `0/23` (`1/0`) | `15/18 (83.3%)` / `15/15 (100%)` | `0/16 (0.0%)` / `—` | `e2e/first: 8.4 / 16.6` (`n=16, 4.9–16.6`) | `0 / 0 (0)` |
| `holdout` · `live current` | `15/16 (93.8%)` | `54/54` / `54/54 (100.0%)` | `0/3` / `0/23` (`4/0`) | `18/18 (100.0%)` / `18/18 (100%)` | `12/16 (75.0%)` / `3/12 (25.0%, 网络)` | `e2e/first: 3149.7 / 13588.6` (`10.0–13588.6`)<br>`model: 3509.1 / 13568.1` (`n=12, 221.4–13568.1`) | `3932 / 1264 (748)` |
| `holdout` · `live on_demand` | **`16/16 (100.0%)`** | **`54/54` / `54/54 (100.0%)`** | `0/3` / `0/23` (`4/0`) | **`18/18 (100.0%)`** / `18/18 (100%)` | **`2/16 (12.5%)`** / `0/2 (0.0%)` | **`e2e/first: 10.2 / 7759.8`** (`4.8–7759.8`)<br>`model: 6054.8 / 7743.1` (`n=2, 4366.5–7743.1`) | `871 / 467 (345)` |
| `holdout` · `mock`（仅协议/回退） | `15/16 (93.8%)` | `54/54` / `54/54 (100.0%)` | `0/3` / `0/23` (`4/0`) | `18/18 (100.0%)` / `18/18 (100%)` | `12/16 (75.0%)` / `0/12` (`probes 5/5`) | `e2e/first: 11.8 / 13.7` (`6.0–13.7`) | `0 / 0 (0)` |

- 注：`dev` 中 `live current` 仅 `C16` 因外部 API 偶发瞬时 `KnowledgeError`（`241.4 ms`）回退，其余 4 次回退均命中简单查询（`C12`/`C18`/`C22`/`C26`）且本地解析等价完成；`live on_demand` 只调用 `C16` 与 `C17`，其中 `C16` 成功救回 5 份文件，`C17` 遭遇瞬时 `KnowledgeError`（`221.7 ms`）回退（另有 `dev` 5 轮、`holdout` 2 轮已成功由 `on_demand` 在 `4–26 ms` 内本地完成，**0 损失召回且减少调用 `88.9%`（`18→2`）与 `83.3%`（`12→2`）**）。

---

### 2.3 思考预算交错重复实验（`thinking_ab`，同模型 `A-B / B-A`）

针对 `C05, C14, C16, C17, C19, C20` 共 6 题开展 2 轮交错重复测量（第 0 轮 `default→disabled`，第 1 轮 `disabled→default`，共 12 次/臂，结果见 [thinking_ab.json](../../core/benchmarks/datasets/smart_search_v0_2/results/thinking_ab/thinking_ab.json)）：

| 实验臂 | HTTP 成功 / 有效条件整轮 | 参数被降级剔除 | `model_latency` P50 / P95（`n`, `min–max` ms） | `prompt_tokens` | `completion_tokens`（含 `reasoning`） |
| --- | --- | --- | --- | --- | --- |
| `thinking=default` | `12/12` / `12/12` | `0` | `4141.9 / 5969.9` (`n=12, 3023.2–5969.9`) | `5190` | `3253`（含 `2453` 推理 token，占 `75.4%`） |
| `thinking=disabled` | `11/12` / `11/11`（`r0 C17` 发生 1 次 `12008.6 ms` 超时） | `0` | `2352.1 / 12008.6` (`n=12, 2015.0–12008.6`) | `4496` | `589`（`reasoning=0`） |

- 结论：`deepseek-v4-1-flash-261017` 支持 `extra_payload={"thinking": {"type": "disabled"}}` 且未发生 4xx 降级。关闭思考后输出 `completion_tokens` 从 `3253` 降至 `589`（`-81.9%`），`P50` 从 `4141.9 ms` 降至 `2352.1 ms`（`-43.2%`），但真实联网受云端抖动影响仍有偶发超 4–12s 长尾，**不承诺 2 秒内完成**。

---

### 2.4 `blind` 16 题（18 轮）一次盲测对比（代码已冻结，零后调参）

> 覆盖 `no_ans=4`、`forbidden_ids=31`、目标完全匹配 `gold=15`、预期证据 `ev=26`。

| 组别 | 条件整轮正确 | 完全匹配精度 / 召回 | `no_ans` 误报 / `forb_full` (`partial/rel`) | 证据 `e2e` / 返回定位 | 调用率 / 回退率 | 延迟 P50 / P95（`min–max` ms） | API Token（`in / comp (reason)`） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `blind` · `rules` | `12/18 (66.7%)` | `10/10` / `10/15 (66.7%)` | `0/4` / `0/31` (`17/1`) | `15/26 (57.7%)` / `17/20 (85.0%)` | `0/18 (0.0%)` / `—` | `e2e/first: 7.6 / 16.2` (`n=18, 4.3–19.4`) | `0 / 0 (0)` |
| `blind` · `live current` | `16/18 (88.9%)` | `13/14 (92.9%)` / `13/15 (86.7%)` | `0/4` / **`1/31 (3.2%)`** (`20/2`) | `22/26 (84.6%)` / `22/22 (100%)` | `15/18 (83.3%)` / `2/15 (13.3%)` | `e2e: 3770.1 / 7424.4` (`6.3–7424.4`)<br>`model: 5164.0 / 7357.7` (`n=15, 261.1–7357.7`) | `6136 / 3797 (2979)` |
| `blind` · `live on_demand` | `15/18 (83.3%)` | `12/13 (92.3%)` / `12/15 (80.0%)` | `0/4` / **`1/31 (3.2%)`** (`19/1`) | `20/26 (76.9%)` / `20/20 (100%)` | **`8/18 (44.4%)`** / `2/8 (25.0%)` | **`e2e: 8.8 / 4915.8`** (`4.7–4915.8`)<br>`model: 3345.9 / 4885.5` (`n=8, 186.9–4885.5`) | `3120 / 1418 (945)` |
| `blind` · `live on_demand + thinking=disabled` | **`16/18 (88.9%)`** | `13/14 (92.9%)` / `13/15 (86.7%)` | `0/4` / **`1/31 (3.2%)`** (`20/1`) | **`22/26 (84.6%)`** / `22/22 (100%)` | **`8/18 (44.4%)`** / `1/8 (12.5%)` | **`e2e: 8.8 / 5736.6`** (`4.7–5736.6`)<br>`model: 2642.2 / 5714.6` (`n=8, 203.1–5714.6`) | `2925 / 441 (0)` |

---

## 3. 逐题变化（改善 / 退化 / 持平）与失败根因

### 3.1 `v0.2` 已知集合（`dev` + `holdout`）新代码逐题变化

- **显著改善（`holdout` 2 题 + `dev` 2 题）**：
  - `C20_colloquial_fe_productivity`：新代码在 `live current` 与 `live on_demand` 均不再误拒 `固定效应`，条件整轮、完全匹配 `1/1` 与证据 `3/3` 全部通过（旧代码 `0/1`）。
  - `C30_absent_blockchain_audit_no_full`：`rules` 与 `live` 均正确识别 `random forest` 为 `method`、`blockchain audit` 为 `term`（旧代码 `rules` 把 `区块链审计` 误标 `method`）。
  - `C19`（`v0.2` 修订标注）：`live on_demand` 与模型一致解析出 `["华东","华南","供应商报价","验收标准","正式采购合同"]`，精准守住 `0` 答案且无 `forbidden` 误入 `full`。
  - `C16`（`on_demand` 与 `thinking_ab`）：模型正确切出 `数字经济` + `碳排放`，救回 `5/5` 论文（`live current` 组中该题偶发网络失败回退）。
- **无静态退化，仅偶发外部网络抖动**：
  - `dev` `live current` 的 `C16` 与 `live on_demand` 的 `C17` 各因 `241.4 ms` / `221.7 ms` `KnowledgeError`（外网连接失败）触发原子回退（`0.0%` 逻辑退化）。`holdout` `live current` 的 `C19` 出现 1 次模型多吐 `对比`（`extra=[('term','',('对比',))]`），同输入在 `on_demand` 下未复现，仍保持 `0` 误召回。

### 3.2 `blind` 16 题逐题对照（`rules` vs `live current` vs `live on_demand` vs `on_demand + thinking=disabled`）

| 题号 & 场景 | `rules` | `live current` | `live on_demand` | `on_demand + nothink` | 逐题说明与根因 |
| --- | --- | --- | --- | --- | --- |
| `B01_formal_north_west_contract` | 失败（`local_parse` `0/1`） | 召回 `1/1` 但 **新增 1 次 `forbidden` 进 `full`** | 召回 `1/1` 但 **`forbidden` 进 `full`** | 召回 `1/1` 但 **`forbidden` 进 `full`** | **高价值发现**：模型把语句正确拆出 `华北/西南/供应商报价/验收标准/正式采购合同`，但因查询未写「不要草稿」且草稿文件 `north_west_contract_draft.md` 正文也含「正式采购合同」字样，导致正/草稿双双完全匹配。 |
| `B02_north_west_eval_report` | 失败（`0/1`） | **改善 通过（`1/1`）** | **改善 通过（`1/1`）** | **改善 通过（`1/1`）** | 路由触发 `complex_relation_or_bilingual`，模型切分「对比华北和西南供应商报价」并定位 `.docx` 报告。 |
| `B03_computing_approval_not_draft` | 失败（`0/1`） | **改善 通过（`1/1`）** | 回退本地失败（网络 `KnowledgeError`） | **改善 通过（`1/1`）** | 仅 `long_cjk_phrase` 即成功送模型并救回 `1/1`；`on_demand` 默认 THINK 组碰巧遭遇 1 次外网请求报错。 |
| `B04_computing_meeting_notes` | **通过（`1/1`）** | **通过（`1/1`）** | **通过（`1/1`, 0 调用）** | **通过（`1/1`, 0 调用）** | `的评审会议纪要` 被 `smart_intent` 新文档尾后缀规则正确本地切分，`on_demand` 直接省下模型调用。 |
| `B05_attributive_rdd_paper` | 失败（`0/1`） | 失败（`invalid_json`: 空串） | 失败（`non_substring`） | 失败（`KnowledgeError`） | **复合核心 Bug（已定位，按盲测规范未后调）**：1）`smart_intent._ITEM_SPLIT` 在本地粗切时把「劳动参**与**率」按连词「与」错拆成 `评估延迟退休对劳动参` + `率影响的断点回归`，导致即使模型正确输出 `劳动参与率`，`_merge` 也因 `non_substring` 拒收；2）`live current` 中模型用满 **640/640 `reasoning_tokens`**，正式 JSON 为空串！ |
| `B06_method_limitation_term` | **通过（`1/1`）** | **通过（`1/1`）** | **通过（`1/1`, 0 调用）** | **通过（`1/1`, 0 调用）** | 「讨论断点回归的局限」本地/模型均未误判为 `method`。 |
| `B07_policy_effect_not_method` | 失败（`0/1`） | 失败（`model_parse`） | 失败（`model_parse`） | 失败（`model_parse`） | 模型未把定语复合短语 `新能源补贴政策效应` 进一步拆成 `新能源补贴` + `政策效应`（文档正文为「新能源补贴对…的政策效应」而非连续串），导致 `0/1` 漏召回（优点是均未把 `政策效应` 误标为方法）。 |
| `B08`–`B12`（含 `B12` 3 轮） | **全通过（`5/5` 题 / `7/7` 轮）** | **全通过（`7/7` 轮）** | **全通过（`7/7` 轮, 仅 B11 调用）** | **全通过（`7/7` 轮, 仅 B11 调用）** | 覆盖「排除使用工具变量法」「随机森林且包含区块链审计」「双方法协同」「随机森林且包含两项」「多轮追问/resume」；`on_demand` 仅 `B11` 调用 1 次模型（且 `B08/B09/B10/B12` 本地 0 损失）。 |
| `B13_no_formal_contract_near_miss` | **通过（`0/0`）** | **通过（`0/0`）** | **通过（`0/0`）** | **通过（`0/0`）** | `rules` 靠整串「SLA验收标准的正式合同」也空结果，但模型拆出了完整实体，条件正确性更可靠。 |
| `B14_split_north_west_delivery_no_full` | 条件错但无误报（`0/0`） | **改善（条件全对 `0/0`）** | **改善（条件全对 `0/0`）** | **改善（条件全对 `0/0`）** | 跨文件拆分反例：模型正确拆出 `华北/西南/供应商报价/交付确认单`，未把合同/评估报告误判 `full`。 |
| `B15`–`B16`（无答案反例） | **全通过（`2/2`）** | **全通过（`2/2`）** | **全通过（`2/2`, 0 调用）** | **全通过（`2/2`, 0 调用）** | 否定/参考文献方法与「碳达峰与碳中和」跨语言 PDF 反例均 `0` 误报、0 调用。 |

---

## 4. 关键结论、模型成本与后续优先级建议

### 4.1 按需调用结论（是否切换默认策略）

- 在 `v0.2` `dev`/`holdout` 上，`on_demand` 在零代码损失下把模型调用率从 **`75.0%` 分别降至 `8.3%`（`dev`，-88.9%）与 `12.5%`（`holdout`，-83.3%）**，使全局端到端 `P50` 从 **3.1 秒级别降至 9–10 ms**，Token 消耗降低 **77%–92%**。
- 在 `blind` 上，`on_demand + thinking=disabled` **在不丢失任何 `live current` 正确案例的前提下（同为 `16/18 (88.9%)` 整轮、`13/15 (86.7%)` 召回、`22/26 (84.6%)` 证据）**：
  - 调用率由 `15/18 (83.3%)` 降至 `8/18 (44.4%)`（`-46.7%`）；
  - 端到端 `P50` 由 `3770.1 ms` 降至 `8.8 ms`，模型 `P50` 由 `5164.0 ms` 降至 `2642.2 ms`；
  - API 输出 Token 由 `3797`（含 `2979` 推理 token）降至 `441`（`-88.4%`）。
- **稳健建议**：`blind` 同时暴露 `B05` 词内「与」被本地误切导致模型被拒，以及外部 API 存在单次 `~10–15%` 瞬时网络失败风险。**当前默认配置仍维持 `policy="current"`、不直接翻默认**；若先修好「与」词边界切分并上线轻量请求重试，再基于复测考虑把 `on_demand + thinking=disabled` 设为默认策略，同时保留「本地先出结果再异步细化」或 UI 开关给用户选择。

### 4.2 未测项目与局限

1. **网络与并发重试未测**：本次外网调用偶发 `KnowledgeError`（`~200 ms` 快速失败或偶发 `12s` 超时），当前 `_request` 对外层智能解析尚未做 1 次快速退避重试或异步超时保护。
2. **`blind` 新暴露问题按纪律尚未改码**：`B01` 未写排除时的草稿识别（`forbidden_full=1`）、`B05` 词内「与」切分 + 默认模式 640 token 耗尽、`B07` `新能源补贴政策效应` 复合长词拆解。
3. **前端与视觉回归**：本轮未修改 `desktop/` 前端代码（上轮已验 42 项前端测试与 `build`），因此本轮未重跑前端 `vitest`/`build`。
4. **遗留全库测试差异**：运行交接命令中的 `tests/test_knowledge.py::test_entities_and_relations_parsed_and_unique` 时，在隔离 PG UTF-8/Pinyin 排序环境下 `ORDER BY name` 返回 `['试剂 A', '样本量']`（测试硬编码预期 `['样本量', '试剂 A']`），其余 `test_smart_search.py`、`test_smart_search_eval.py`、`test_query_constraints.py`、`test_intelligence.py` 共 **33 项测试全部通过**（5 文件合计 `45 passed, 1 failed`）。

### 4.3 下一轮按 ROI 排序的优先事项

1. **P0（修复 `B05` 双根因 — 投入极小、收益最高）**：
   - 将 `smart_intent._ITEM_SPLIT` 从无条件单字 `与` 改为仅在词边界外或明显并列结构切分（避免切断「劳动参与率」「参与」「与会」等词内「与」）；同时若 `_merge` 对连续拼接原短语恢复完整子串校验时允许跨合并下标校验，可彻底消除误拒。
   - 在 `smart_model` 默认解析或 `thinking=default` 下提高 `max_tokens`（或按需默认使用 `thinking=disabled`），杜绝推理 token 占满 640 上限返回空 JSON。
2. **P0（`B01` 文档状态显式区分而非静默放行）**：对于标题/文件名显式标注「草稿/模板」的文档，即便正文出现「正式采购合同」字样，可在检索排序与状态徽章中明显标示并优先把非草稿正式版本置顶，或提示用户一键「排除草稿」。
3. **P1（提示词微调解决 `B07`/`C19` 修饰复合短语）**：在 `_PROMPT` 增加中文定中偏正复合词拆分示例（「新能源补贴政策效应」→「新能源补贴」「政策效应」），并考虑在明确支持时将 `thinking=disabled` 与 `on_demand` 路由推进至前端可控策略。
4. **P1（面向用户感知耗时：`on_demand` + 1 次短退避重试）**：针对偶发 `~200 ms` 快速失败的 API 错误增加 1 次快速重试，并评估在桌面端采用 `rules` 先即时展示、复杂查询后台静默细化结果体验。
