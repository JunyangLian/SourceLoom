# 拾源（SourceLoom）v0.13.0 · 最终核验误杀修复、L1/L3 复测与打包发布施工单（Antigravity → Trae）

> 给 Trae。第二轮复测中 **L2 已通过**（加上首轮 **L4 零泄漏** 与 **L5 `plan_first` / 成品导出**，5 场景已过 3 项）。本地脚本已 100% 复现并确认 L1 与 L3 被误杀的根因不在模型本身，而在旧版 `grounding_claims.py` 的两处误判正则及 `agent_loop.py` 缺少精确自修提示。
>
> **用户已正式授权本单全程执行**：  
> ① **先纯离线完成 G1–G3 三处修复并补单测**（必须保住 51/51 冻结附件全绿）→  
> ② **使用新增授权的 `<= 10` 次 `deepseek-v4-1-flash-261214` 预算仅复测 L1 与 L3**（L2、L4、L5 已通过，禁止重跑浪费额度）→  
> ③ **达标后自动接续 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 的 Stage B（`v0.13.0` 打包与冻结二进制冒烟）与 Stage C（干净提交、打标签 `v0.13.0`、推送与 Release 收口）**。

---

## 1. 三项精确离线修复（严禁放宽防幻觉红线）

### G1：`grounding_claims.py:_select_evidence_for_claim` 不再把单一主体的正式规定按逗号切碎
- **文件**：`core/shiyuan/personal_agent/grounding_claims.py`（L531–L548）
- **本地已复现根因**：
  - 原文整句：`远帆采购第一批正式付款规定：先验收再付款，账期 30 天，质保金 5%，批准日期 2026-11-15。`
  - 被 `re.split(r"[。；;，,\n]+", ev_clean)` 切成了 4 小段，自然句子 `"远帆采购第一批货验收后账期为 30 天，质保金为 5%[E1]。"` 只匹配到第 1 小段，丢失 `30 天` 后被误判 `number_or_unit`。
- **精确修改**：
  1. 先按句级分隔符 `r"[。；;\n]+"` 拆句；若存在多句，按与 `claim_clean` 的 `_cjk_words` 重合度选出最高分句子集合；
  2. 对选出的单句（或仅 1 句时），先检查其逗号分段 `r"[，,]+"` 是否存在**竞争性多主体 / 多日期 / 冲突数值**——**仅当**满足以下任一条件时，才进一步按逗号细选最高分分段：
     - 不同逗号段包含 `>= 2` 个不同批次/轮次（`semantics.extract_cohorts`）；
     - 不同逗号段包含 `>= 2` 个不同的非单位/非文件格式拉丁标识（如 `A设备` vs `B设备`）；
     - 不同逗号段包含 `>= 2` 个不同日期（如 `2024-01-01` vs `2025-01-01` 或 `YYYY年MM月`）；
     - 不同逗号段包含 `>= 2` 个**同单位但不同数值**的量词（如 `100元` vs `200元`、`30天` vs `15天`）；
  3. 若不满足上述竞争条件（即同一条规定的并列属性，如 `先验收再付款，账期 30 天，质保金 5%`），**保留整句，不再按逗号切碎**！

### G2：`grounding_claims.py:_object_mismatch` 豁免常见文件格式词
- **文件**：`core/shiyuan/personal_agent/grounding_claims.py`（L455 & L484–L489）
- **本地已复现根因**：模型顺着用户提问写 `"按采购明细 CSV，..."` 时，`_LATIN_LABEL_RE` 抽出 `"csv"`，因 CSV 正文不含 `"csv"` 三字被误判为对象替换拦截。
- **精确修改**：
  ```python
  _FILE_FORMAT_WORDS = {
      "csv", "tsv", "xlsx", "xlsm", "xls", "pdf", "docx", "doc",
      "pptx", "ppt", "md", "txt", "json", "html", "xml",
  }
  ```
  在 `_object_mismatch` 中将排除集合由 `_UNIT_WORDS` 改为 `_UNIT_WORDS | _FILE_FORMAT_WORDS`。

### G3：`agent_loop.py` 表格单位约束 + 将 `grounded["issues"]` 精确写入自修提示
- **文件**：`core/shiyuan/personal_agent/agent_loop.py`（`_TABLE_TOOL_GUIDE` 及 `grounding.verify_claims` 失败分支）
- **精确修改**：
  1. 在 `_TABLE_TOOL_GUIDE` 追加一句清晰约束：  
     `若表格列名或单元格原文未写明货币单位（如元/万元），回答中的数字不要擅自添加原文未出现的单位词（例如直接写“合计 200000、平均约 66666.67”，勿擅自加“元”）。`
  2. 当 `grounding.verify_claims(...)` 返回 `fallback_reason` 且允许触发 1 次自修时，在写入 `state.transcript` 的自修记录中携带 `grounded.get("issues") or []`（每条包含 `field`、`kind`、`detail`），并附带可读中文 `fix_instruction`：
     - 若含 `number_or_unit`：提示去掉原文未出现的单位词（如“元”）或核对数字是否与 `verified_quote`/原文逐字一致；
     - 若含 `unsupported_claim`：提示用已通过核验的 `claims` 原句组织 `action`，确保每句严格绑定对应 `E#`。

---

## 2. 离线验证门禁（发起任何真实调用前必先全绿）

1. 在 `core/tests/test_personal_agent_loop.py` 新增 4 项离线单测：
   - L1 真实语句回归：`"远帆采购第一批货验收后账期为 30 天，质保金为 5%[E1]。"` 与 `"第一批收货验收后 30 天结账，质保金为 5%[E1]。"` 对单句正式规定原文均返回 `fallback_reason is None`；
   - L3 真实语句回归：`"按采购明细 CSV，第一批金额合计为 200000，平均每项约 66666.67[E1]。"` 对含 `[已核验表格计算]` 的 CSV 窗口返回 `fallback_reason is None`；
   - 负例防回归护栏：竞争主体逗号句 `"A设备报价 100 元，B设备报价 200 元"` 对错误跨配 `"A设备报价 200 元[E1]。"` 仍必须拦截（`fallback_reason is not None`）；
   - `agent_loop` `grounding` 失败自修时，`state.transcript` 必须包含具体 `issues` 与中文 `fix_instruction`。
2. 跑通全量离线门禁：
   ```powershell
   python -B core/scripts/run_test_pyramid.py --tier all
   git diff --check
   ```
   并补跑 **5 份冻结附件**（复制到临时目录、`PA_SCOPE_ISOLATED=1`），确认 **51/51 全绿**（若任何冻结附件出现失败，立即回查 G1 竞争判断条件，严禁削弱任何核验规则）。

---

## 3. Stage A 第三轮复测（新授权硬上限 `<= 10` 次 `dsflash12.14` 请求）

- 严格沿用 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 全部安全、隔离与密钥红线；仓库内默认 `SHIYUAN_PA_AGENT_LOOP` 保持 `auto`，仅在验证进程设 `on`。
- **只复测 L1 与 L3**（L2、L4、L5 已在第一/二轮通过，绝不重跑浪费额度）。
- **过关门禁**：
  - **L3 必须以 `mode=assisted` 通过**，且最终回答正确输出 **`200000`** 与合理均值（`66666.67` 或等价精确值）；
  - 累计达到 **L1 / L2 / L3 / L5 至少 3/4 `mode=assisted`**（L3 过关即与已过的 L2/L5 达成 3/4；若 L1 也过即为 4/4）；
  - 0 次 HTTP 500、0 字节涉密标记外发、本轮新增请求 **`<= 10` 次**。
- 在 `docs/benchmarks/personal_agent_v0130_live_dsflash.md` 追加“第 7 节：第三轮复测（G1–G3 修复后）”与 L1–L5 最终总表（脱敏记录请求数、真实 Token/reasoning_tokens、耗时、mode 与回答摘录）。

---

## 4. 自动接续 Stage B 与 Stage C（`v0.13.0` 打包与发布）

**仅当第 2 节离线门禁 + 第 3 节 Stage A 全部达标后**，直接按 [PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md](PERSONAL_AGENT_V0130_LIVE_AND_RELEASE.md) 第 3 节（Stage B）与第 4 节（Stage C）执行到底：

1. 统一更新 7 处版本号 `0.12.0` → `0.13.0`；
2. 复跑前端 `npm test -- --run`、`npm run build`、全量测试金字塔、5 份冻结附件 51/51；
3. 按 `dist/v0.12.0/BUILD_INFO.txt` 规范执行 PyInstaller + robocopy + Tauri NSIS 构建，归档至 `dist/v0.13.0/`（含 `SHA256SUMS.txt`、`BUILD_INFO.txt`），校验安装包体积 **`<= 195 MB`**；
4. 在隔离临时 PG 18.7 下独立冒烟 `shiyuan-core.exe`（**禁止在宿主机安装 NSIS 包**），彻底清理临时进程与目录（`CLEANUP_OK: True`）；
5. 更新最终发布报告 `docs/benchmarks/personal_agent_v0130_release_report.md`；
6. 精准暂存提交（严禁提交 `promo-video/`、`dist/`、`.exe`、密钥）、打 `v0.13.0` 标签、推送分支与标签；若本机 `gh` 可用且已登录则创建 GitHub Release，否则输出可直接粘贴的中英文 Release Notes 与本地产物绝对路径后停止。

---

## 5. 止损条件

出现任一情况立即停止，不打包、不提交、不发布：
1. 缺少 `SHIYUAN_LIVE_API_KEY` 环境变量；
2. 51 份冻结附件出现任何回归失败；
3. 发生任何 `local_only` 涉密内容外发；
4. 本轮用完 10 次新预算后，L3 仍未以 `mode=assisted` 交付 `200000`；
5. 安装包体积 `> 195 MB` 或 `shiyuan-core.exe` 冒烟失败；
6. `git push` 或 `gh release` 因网络/认证失败（保留本地提交、标签与 `dist/v0.13.0/` 产物，汇报一键补推命令）。
