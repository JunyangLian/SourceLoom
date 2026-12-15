# SourceLoom 第四轮研发与个人试用准备报告（R4）

- 日期：2026-12-15
- 接续基线：[第四轮交接文档](../SMART_SEARCH_HANDOFF_20261215_R4.md) 与 [v0.3 评测报告](smart_search_v0_3.md)（完整保留既有工作区全部未提交改动，未重置或覆盖 `v0.1`–`v0.3` 原始语料、标注与历史结果；`DEFAULT_POLICY` 保持 `"on_demand"`，应用版本保持 `0.8.1`）
- 本轮评测模型（`live`）：`deepseek-v4-1-flash-261017`（密钥仅通过进程环境变量注入，不落盘、不写入代码、配置、JSON 或本报告）

---

## 1. 结论：是否具备开始 7 天个人试用的条件？

**结论：具备条件，可以开始 7 天个人日常试用（配套独立 Windows x64 安装包与 [七天个人试用记录表](smart_search_r4_trial_log.md) 已就绪）。**

- **三处 P0 漏检均已定位并修复**：
  - `R06`（`找包含与会人员和会议预算的碳中和通知`）：现由本地规则确定性拆出 4 个独立条件，`rules` 与 `live on_demand` 均 **0 次外部模型调用**、`7–22 ms` 完整命中 `carbon_neutral_meeting_notice.md`（证据 `3/3`）。
  - `R10`（`工具变量法` + `ESG rating` + `financing cost` 英文论文）：`KNOWN_METHOD_GROUPS` 与 `_ALIASES` 已统一为同一词源，`variants()` 在保持用户词表与大小写去重同时确保跨语种等价词稳居前 5 候选；双向中英检索与大库候选截断（`MAX_DOCS=5`）回归均精确命中第 2 页 `instrumental variable` 证据；`r4_accept_live_on_demand` 中 `R10` 为 `full=1/1, ev=2/2`。（注：在 `v3_blind_live_on_demand` 同批连跑中，`R10` 单次遇到上游 `empty_response`，属外部推理服务偶发空正文，详见第 3 节与第 6 节。）
  - `R07`（`不要倾向得分匹配`）：完整匹配已知方法时统一解析为 `avoid_method`（前端标签显示「`排除使用 · 倾向得分匹配`」），显式说「未使用倾向得分匹配」的论文 `green_credit_emission_2025.md` 命中 `full` 并保留 `未使用倾向得分匹配` 证据；实际采用或跨页矛盾均排除，未提及或仅参考文献保留为 `partial`；带“不含 / 不出现 / 排除关键词 / 引号”表达继续走字面 `exclude`；“不要草稿 / 不要会议纪要”不进方法分支。
- **按需路由保留，调用量与错误拦截更优**：在 `v0.3 blind live on_demand` 上模型调用进一步从 R3 的 `5/19` 降至 **`3/19 (15.8%)`**（`R03` 与 `R06` 已免模型本地直出），召回率由 R3 的 `14/17 (82.4%)` 升至 **`16/17 (94.1%)`**，端到端证据由 `21/28 (75.0%)` 升至 **`26/28 (92.9%)`**，`forbidden_full_violations` 保持 **`0/37`**。
- **试用包就绪**：已将最新 `shiyuan` 核心及 `jieba/dict.txt`（`5,071,852` 字节）随包打入独立输出的 Windows x64 安装包（见第 5 节），并完成冻结版二进制独立启动、入库与离线中文分词端到端验证。

---

## 2. 三处 P0 漏检修复前后对照（严格分开旧标注与新验收）

> 说明：严格遵守不篡改历史评测集的原则，[smart_search_v0_3/cases.json](../../core/benchmarks/datasets/smart_search_v0_3/cases.json) 原样冻结未改；另建独立验收文件 [r4_acceptance_cases.json](../../core/benchmarks/datasets/smart_search_v0_3/r4_acceptance_cases.json) 专门核验修订后的 `R07`（`avoid_method`）、`R06` 与 `R10`。下表严格区分「旧原题条件得分」「修订后条件得分」与「实际返回 `full` 文件」。

| 样例 | R3 修复前（`v0.3 blind live on_demand`） | R4 · 旧未改 `cases.json` 得分 | R4 · 独立 `r4_acceptance_cases.json` 得分 | 实际返回 `full` 文件与关键变化 |
| --- | --- | --- | --- | --- |
| **`R06`** 碳中和通知 | `cond=False`（`empty_response`），`full=0/1`，`ev=0/3`，`1` 次模型调用，`7956.6 ms` | `rules` & `live on_demand`：**`cond=True`**，`full=1/1`，`ev=3/3`，`forb=0`，**`0` 次模型调用**（`7.1 / 8.4 ms`） | `rules` & `live on_demand`：**`cond=True`**，`full=1/1`，`ev=3/3`，`forb=0` | 本地规则拆出 `与会人员` / `会议预算` / `碳中和` / `通知`，唯一 `full` 命中 `office/carbon_neutral_meeting_notice.md` |
| **`R07`** 绿色信贷减排（不要 PSM） | `cond=True`（旧标 `exclude`），`full=0/1`，`ev=0/2`，`0` 次模型调用，`6.8 ms`（正例因含「未使用倾向得分匹配」被排掉） | `rules` & `live on_demand`：`cond=False`（因旧标写 `exclude`，新代码拆出 `avoid_method`），但 **`actual_full` 已返回 `papers/green_credit_emission_2025.md`（`1/1, ev=2/2`）** | `rules` & `live on_demand`：**`cond=True`**，`full=1/1`，`ev=3/3`（含「未使用倾向得分匹配」），`forb=0`，**`0` 次模型调用**（`11.2 / 11.7 ms`） | 语义与真实返回修复为正例 `green_credit_emission_2025.md` 进 `full`，`green_credit_psm_2025.md` 仍完全排除 |
| **`R10`** 双语 ESG + 工具变量法 | `cond=True`（`model` 解析），`full=0/1`，`ev=0/2`，`1` 次模型调用，`6443.3 ms`（词表缺 `instrumental variable`） | `rules`：`0/1`（按设计须走模型）；`live on_demand`：该单次请求恰好遇上游 `empty_response`（`4350.6 ms`）回退至本地 | `live on_demand`：**`cond=True`**，`full=1/1`，`ev=2/2`（含第 2 页 `instrumental variable`），`forb=0`，`1` 次模型调用（`3581.5 ms`） | 词表打通后，模型正常解析即可直接命中 `papers/esg_iv_en_2025.pdf` 并给出第 2 页证据；仍受外部服务偶发空正文影响（见第 6 节） |

---

## 3. 全量回归验证与旧题退化核查

### 3.1 单元测试与前端构建

| 检查项 | 执行命令 | 最新结果（最终修改后） |
| --- | --- | --- |
| 后端 5 个测试文件（隔离 PostgreSQL 18.7 端口 55441） | `python -m pytest -q tests/test_smart_search.py tests/test_smart_search_eval.py tests/test_query_constraints.py tests/test_intelligence.py tests/test_knowledge.py --tb=short` | **`55 passed, 1 warning in 117.29s`**（含新增 R06/R07/R10/代理超时不重试 4 组完整单测） |
| 前端单元测试（`desktop`） | `npm.cmd run test -- --silent --reporter=dot` | **`3 files passed (45 tests)`**（含等待阶段/取消中断/回退提醒与 `排除使用` 移除 2 项新测试） |
| 前端类型检查与生产构建 | `npm.cmd run build` | **`tsc --noEmit` + `vite build` 通过（`built in 1.55s`）** |

### 3.2 `smart_search_v0_3` 与 `smart_search_v0_2` 盲测回归矩阵（输出：[results/smart_search_r4/20261215-153832](../../core/benchmarks/results/smart_search_r4/20261215-153832)）

| 数据集与模式/策略 | 条件整轮正确 | 完全匹配精度 / 召回 | Top5 覆盖 | `no_ans` / `forb_full` | 证据 `e2e` / 返回定位 | 模型调用 / 回退 | 端到端 P50 / P95（`min–max` ms） | API Token（`in / comp (reason)`） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v0.3 blind` · `rules` | `15/19 (78.9%)` | `14/14` / `14/17 (82.4%)` | `15/17 (88.2%)` | `0/3` / `0/37` | `21/28 (75.0%)` / `22/24 (91.7%)` | `0/19 (0.0%)` / `—` | `7.1 / 23.5` (`5.8–23.5`) | `0 / 0 (0)` |
| `v0.3 blind` · `mock`（`on_demand`，仅校验协议） | `15/19 (78.9%)` | `14/14` / `14/17 (82.4%)` | `15/17 (88.2%)` | `0/3` / `0/37` | `21/28 (75.0%)` / `22/24 (91.7%)` | `3/19 (15.8%)` / `0` (`probes 5/5`) | `6.7 / 13.9` (`5.0–13.9`) | `0 / 0 (0)` |
| `v0.3 blind` · `live on_demand` | `17/19 (89.5%)` | `16/16` / **`16/17 (94.1%)`** | **`16/17 (94.1%)`** | `0/3` / **`0/37`** | **`26/28 (92.9%)`** / **`26/26 (100.0%)`** | **`3/19 (15.8%)`** / `1/3` (`R10` 空正文) | `7.2 / 4350.6` (`6.3–4350.6`)<br>`model`: `3401.5 / 4338.4` (`n=3`) | `1437 / 1523 (1326)` |
| `r4_acceptance` · `rules` | `2/3 (66.7%)` | `2/2` / `2/3 (66.7%)` | `2/3 (66.7%)` | `N/A` / `0/4` | `6/8 (75.0%)` / `6/6 (100.0%)` | `0/3 (0.0%)` / `—` | `11.2 / 20.8` (`7.1–20.8`) | `0 / 0 (0)` |
| `r4_acceptance` · `live on_demand` | **`3/3 (100.0%)`** | **`3/3` / `3/3 (100.0%)`** | **`3/3 (100.0%)`** | `N/A` / **`0/4`** | **`8/8 (100.0%)`** / **`8/8 (100.0%)`** | **`1/3 (33.3%)`** / `0/1` | `22.1 / 3581.5` (`11.7–3581.5`)<br>`model`: `3552.4 / 3552.4` (`n=1`) | `468 / 429 (357)` |
| `v0.2 blind` · `rules` | `14/18 (77.8%)` | `11/11` / `11/15 (73.3%)` | `14/15 (93.3%)` | `0/4` / `0/31` | `17/26 (65.4%)` / `21/24 (87.5%)` | `0/18 (0.0%)` / `—` | `8.7 / 20.6` (`4.4–20.6`) | `0 / 0 (0)` |
| `v0.2 blind` · `live on_demand` | `16/18 (88.9%)` | `13/13` / `13/15 (86.7%)` | `14/15 (93.3%)` | `0/4` / `0/31` | `22/26 (84.6%)` / `24/24 (100.0%)` | `6/18 (33.3%)` / `1/6` (`B05` 空正文) | `9.5 / 4521.4` (`4.4–4521.4`)<br>`model`: `2526.4 / 4507.2` (`n=6`) | `2942 / 2066 (1687)` |

- **对旧题 `B07` 的如实披露（产品语义收敛后的预期变化，非意外退化）**：
  - `v0.2` 中 `B07` 题面为「帮我找分析新能源补贴政策效应的中文文件，**不要固定效应**」。按 R4 新规则，「不要 + 已知方法（`固定效应`）」统一解析为 **`avoid_method`**（排除使用 · 固定效应）。由于 [policy_effect_subsidy_2025.md](../../core/benchmarks/datasets/smart_search_v0_2/corpus/papers/policy_effect_subsidy_2025.md) 正文写的是「采用倾向得分匹配构建对照组，未使用面板回归」，**并未写明「未使用固定效应」**，核查严格遵守「没有提及某种方法，无法证明未使用」，故该文件从旧版 `full` 改为 **`partial`（`未确认 · 排除使用 · 固定效应`）**，`cond` 在旧 `v0.2 cases.json` 计为未通过。若用户确实只想按字面排查“正文不出现固定效应字样”，输入「**不含**固定效应」或「不出现“固定效应”」仍会把它放入 `full`（已在 `test_b07_compound_topic_and_proper_noun_guards` 双口径固化验证）。
  - 除 `B07` 口径变更外，`R01–R05`、`R08`、`R12–R16`、`B01–B04`、`B06`、`B08–B16` 零退化，所有历史强负例保持 `0/37` 与 `0/31` `forbidden_full_violations`。

---

## 4. 桌面端 7 阶段耗时拆解与体验改善

### 4.1 真实 WebView 7 阶段拆解（42 份多格式文件 / 49 chunks，隔离库 + Vite 代理 `http://127.0.0.1:1420/`）

通过 [SmartSearchView.tsx](../../desktop/src/views/SmartSearchView.tsx) 内 `performance.now()` + `requestAnimationFrame` 与 [smart_search.py](../../core/shiyuan/smart_search.py) 返回的 `timing` 字段在同库、同版本下完整记录提交到首卡绘制各阶段（完整毫秒，未混合自动化外部脚本耗时）：

| 场景与题目 | 请求发出 `fetchStart` | 后端解析 `parse` | 后端核对 `verify` | 后端落库 `persist` | 后端合计 `server_total` | HTTP 到达浏览器 `response` | 首卡可点绘制 `firstPaint`（`renderGap = firstPaint - response`） | 实际返回路径与说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **冷启动第 1 次**（`R06` 本地） | `0.0 ms` | `8.5 ms` | `39.5 ms` | `7.3 ms` | `55.3 ms` | `122.1 ms` | **`989.1 ms`**（`+867.0 ms`） | `本地解析`（`carbon_neutral_meeting_notice.md` `full`）；首次绘制多出的 `867 ms` 为 WebView 首次卡片排版/字体首次绘制 |
| **连续热跑 10 次**（`R06` 本地，新建→提交） | `0.0–0.2 ms`<br>中位 **`0.1 ms`** | `5.0–6.7 ms`<br>中位 **`5.8 ms`** | `34.6–37.2 ms`<br>中位 **`35.9 ms`** | `3.6–4.7 ms`<br>中位 **`3.9 ms`** | `44.4–47.1 ms`<br>中位 **`45.7 ms`** | `103.3–110.4 ms`<br>中位 **`106.5 ms`** | `209.1–542.9 ms`<br>中位 **`525.7 ms`**（`+421.0 ms`） | `本地解析` 10/10 精确命中（注：`+421 ms` 含从欢迎页整体切换到结果页及 Dev 模式重绘开销） |
| **同页交互**：`R07` 移除条件 `×` | `0.1 ms` | `0.0 ms` | `39.9 ms` | `6.0 ms` | `51.2 ms` | `115.2 ms` | **`144.0 ms`**（`+28.8 ms`） | `手动调整`（`0` 模型调用），`green_credit_psm_2025.md` 恢复进 `完全匹配 · 2` |
| **同页交互**：重开历史会话 | `0.1 ms` | `0.0 ms` | `39.8 ms` | `0.0 ms` | `44.8 ms` | `113.0 ms` | **`141.5 ms`**（`+28.5 ms`） | `本地解析`（`0` 模型调用），无缝恢复历史记录 |
| **外部模型** `R10`（双语 ESG + 工具变量法） | `0.0 ms` | **`3096.0 ms`** | `36.0 ms` | `3.0 ms` | `3135.0 ms` | `3332.4 ms` | **`3342.0 ms`**（`+9.6 ms`） | `模型解析`，`esg_iv_en_2025.pdf` 进 `完全匹配 · 1` 并定位第 2 页 `instrumental variable` |
| **外部模型** `B01`（华北西南正式采购合同） | `0.0 ms` | **`3008.8 ms`** | `43.8 ms` | `2.7 ms` | `3055.3 ms` | `3123.9 ms` | **`3573.1 ms`**（`+449.2 ms`） | `模型解析`，`north_west_formal_contract_2025.docx` 排首位，草稿/模板/评估报告仅在 `部分匹配 · 4` |
| **外部模型** `B05`（延迟退休断点回归论文） | `0.1 ms` | **`2472.5 ms`** | `37.1 ms` | `3.2 ms` | `2512.8 ms` | `2583.9 ms` | **`2642.0 ms`**（`+58.1 ms`） | `模型解析`，`rdd_retirement_age_2025.pdf` 进 `完全匹配 · 1` 并定位第 2 页断点回归 |

### 4.2 根因定位与体验改进

1. **彻底查清 R3 `1.35–1.48 秒` 差值来源**：
   - 本地查询从点击到拿到 HTTP JSON 响应只需 **`106.5 ms`**（其中后端检索核心仅 `45.7 ms`、`parse` 仅 `5.8 ms`）；欢迎页切换到结果页的实际首卡重绘中位数为 **`525.7 ms`**（同页移除/重开历史仅 **`141–144 ms`**），而 R3 中多余的 `~800–950 ms` 主要来自外部浏览器自动化脚本在 worker 与浏览器间来回传参轮询所致，**并非前端渲染卡死或后端解析慢**。
2. **修复底层超时叠加重试的潜在翻倍延迟**：
   - 在 [knowledge.py](../../core/shiyuan/knowledge.py) 中，原 `_is_proxy_tls_or_tunnel_error` 通过 `isinstance(reason, OSError)` 判断，而在 Python 3.10+ 中 `TimeoutError` 是 `OSError` 的子类，导致当存在系统代理且外部模型满 8 秒超时时，会再次触发直连 8 秒重试（放大成 14–16 秒）。现已显式过滤 `TimeoutError` 与 `"timed out"`，仅保留真正的代理 TLS/隧道断连直连容错。
3. **改善等待反馈、手动取消与陈旧响应防护**：
   - [SmartSearchView.tsx](../../desktop/src/views/SmartSearchView.tsx) 与 [api.ts](../../desktop/src/api.ts) 接入 `AbortController` 与请求序号比对：发起查询先展示「`正在解析条件并核对原文…`」，超过 `350 ms` 且已配置外部模型时升级为「`正在调用外部模型理解条件，完成后将在本机核对原文…`」，等待期间提供「**取消**」按钮可真正中止在途网络请求，任何已取消或过期的旧响应绝不覆盖当前画面；当发生模型故障或校验回退时，提示条改用高亮样式展示完整回退原因。

---

## 5. Windows x64 安装包（`0.8.1`）与七天个人试用记录表

- **安装包生成位置（独立目录，未覆盖既有 `0.8.0` 及原 `C:\Temp\shiyuan_cargo_target` 安装包）**：
  - 路径：`D:\1_yanjiusheng\实习项目\拾源\dist\r4-trial\SourceLoom_0.8.1_x64-setup.exe`
  - 体积：**`241,464,215` 字节（`230.28 MiB`）**
  - SHA256：**`9E4413506AE8959F9F2C0FE4A151002377A791DBA9C91388377AB169F8778F31`**
- **核心打包修改与冻结二进制实测验证范围**：
  - 已在 [shiyuan-core.spec](../../core/shiyuan-core.spec) 显式打入 `collect_data_files('jieba')`（确认产物包含 `core\dist\shiyuan-core\_internal\jieba\dict.txt`，`5,071,852` 字节）及 `shiyuan.smart_intent` / `shiyuan.smart_search` / `shiyuan.smart_model`；已同步更新 `desktop\src-tauri\binaries\shiyuan-core`。
  - 独立启动打包后的 `shiyuan-core.exe`（使用隔离 `SHIYUAN_HOME`、`SHIYUAN_PG0_HOME`、端口 `8739` / 内嵌 PG `55442`，不碰现有个人数据目录）验证完成：`/api/health` 正常启动内嵌 PostgreSQL 18.7，扫描并解析 `.md` 与 `.pdf` 样本后，调用 `/api/smart-search` 离线执行 `R06`（`["与会人员", "会议预算", "碳中和", "通知"]` → `carbon_neutral_meeting_notice.md`）与 `R05`（`["劳动参与率", "就业率"]` → `labor_employment_2025.pdf`）均精准命中并可优雅停机。
  - **未测范围**：未在干净无开发环境的另一台物理机运行 NSIS 图形安装向导本身（仅在本机完成安装程序打包与核心二进制独立启动验收）。请用户自行安装（覆盖或自选目录均可；若要保留现有在用版本环境，安装时选择新目录并设置独立数据存储路径）。
- **七天个人真实试用记录表**：见 [smart_search_r4_trial_log.md](smart_search_r4_trial_log.md)（含全部 8 项约定字段，不自动导入个人资料、不收集后台遥测）。

---

## 6. 未跑项、已知局限与下一轮按影响排序优先级

- **本轮暂停或未测项**：
  - 按交接要求，本轮暂停扩建新的合成评测题库（未跑 `v0.1` 全量复跑，亦未做万级个人盘冷启动压测）。
  - 外部模型实测仅在默认思考强度下的 `deepseek-v4-1-flash-261017` 验证（本地部署 Ollama/vLLM 模型未测）。
- **下一轮按真实影响排序的技术优先级（待 7 天试用反馈校准后最终定序）**：
  1. **P0 · 上游推理 `640 reasoning_tokens` 空正文缓解**：本轮复测中，`v3_blind_live`（`R10`）与 `v2_blind_live`（`B05`）仍各自出现过 1 次外部模型将 `640` 输出额度全消耗于思考推理而返回空正文（`empty_response`）回退。待收集 7 天真实复杂度查询分布后，评估针对明确支持服务按需增加 `max_tokens` 上限或提供轻量推理开关。
  2. **P1 · 首卡欢迎页切换到结果页的 `~420 ms` 重绘开销优化**（生产打包版中应更低，7 天试用在真实打包桌面端观察体验后再决定是否进一步拆包或骨架过渡）。
  3. **P2 · 基于 7 天试用记录高频失误补充自然口语与同义词表**。
