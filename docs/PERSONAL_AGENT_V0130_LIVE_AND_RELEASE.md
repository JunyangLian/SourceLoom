# 拾源（SourceLoom）v0.13.0 · dsflash12.14 真实模型验证与打包发布施工单（Antigravity → Trae）

> 给 Trae。M1–M5 交付、6 项独立代码审查修复与 7 项浏览器端到端真机联调已全部通过离线验收。本单授权使用 **`deepseek-v4-1-flash-261214`（dsflash12.14）** 执行严格控预算的小样本真实模型验证；**验证通过后自动进入 `v0.13.0` 打包、冻结二进制冒烟、提交、打标签与发布收口**。
>
> **总流程**：Stage A（真实模型 5 场景，硬上限 `<= 16` 次请求）→ Stage B（版本升级 + 打包 + 体积校验 + `shiyuan-core.exe` 冒烟）→ Stage C（干净 Git 提交 + `v0.13.0` 标签 + 推送与 Release 收口）。

---

## 1. 安全与工程红线（必守）

1. **严格限定模型与端点**：  
   - 模型：`deepseek-v4-1-flash-261214`
   - 端点：`https://ark.cn-beijing.volces.com/api/v3`
   - 不得私自更换模型、供应商或接入点。
2. **密钥隔离铁律**：  
   - 仅从独立进程环境变量 `$env:SHIYUAN_LIVE_API_KEY` 读取密钥；
   - **只检查是否存在**（`Test-Path Env:SHIYUAN_LIVE_API_KEY`），严禁打印密钥值、完整请求头或环境变量清单；严禁将密钥写入代码、日志、报告或 Git；
   - 若缺失 `SHIYUAN_LIVE_API_KEY`，**立即停止并提示用户注入**；禁止从用户个人库、应用数据目录或历史会话中寻找或拼凑密钥。
3. **请求总预算硬上限 `<= 16` 次**（含失败、超时与重试）：  
   - 禁止重跑已完成且冻结的 v0.11.1 M-05 / K-01 旧评测；
   - 本轮只跑下方 5 个针对 v0.13.0 新链路的高价值合成场景。
4. **冻结基准零改动**：  
   `docs/fixtures/*.py.txt`、`docs/benchmarks/personal_agent_v0111_*`、`core/benchmarks/personal_agent_v0111_*.py` 原样保留。
5. **严守 177 MB 瘦身红线**：  
   不新增任何重型依赖（不动 `core/shiyuan-core.spec` 的排除清单，不往 `desktop/package.json` 加包）；安装包 `SourceLoom_0.13.0_x64-setup.exe` 体积必须 **`<= 195 MB`**（对照 v0.12.0：`185,830,571` 字节 / `177.2 MiB`）。
6. **禁止在宿主机安装 NSIS 安装包**：  
   仅对 `desktop\src-tauri\binaries\shiyuan-core\shiyuan-core.exe` 在隔离临时 PG 18.7 下做启动与接口冒烟；安装版留给用户手动测试。
7. **干净暂存**：  
   严禁提交 `promo-video/`、`dist/`、`.tmp/`、`.screenshots/`、任何 `.exe` 安装包、临时脚本或本地数据目录。

---

## 2. Stage A：`deepseek-v4-1-flash-261214` 小样本真实模型验证

### A1. 隔离环境（Windows PowerShell 5.1，禁止 `&&`/`||`）
- 新建临时 PG 18.7（随机端口，`pg_ctl.exe start` **必传** `stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL`）；
- 新建独立 `<TEMP_TRIAL_ROOT>\home` 与 `<TEMP_TRIAL_ROOT>\corpus`；
- 环境变量：
  ```powershell
  $env:SHIYUAN_LIVE_BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
  $env:SHIYUAN_LIVE_MODEL = 'deepseek-v4-1-flash-261214'
  $env:SHIYUAN_WATCH = '0'
  $env:SHIYUAN_API_AUTH = '0'
  $env:SHIYUAN_PA_AGENT_LOOP = 'on'
  $env:PYTHONUTF8 = '1'
  $env:PYTHONPATH = (Resolve-Path 'core').Path
  if (-not (Test-Path Env:SHIYUAN_LIVE_API_KEY) -or -not $env:SHIYUAN_LIVE_API_KEY) {
      throw 'Missing SHIYUAN_LIVE_API_KEY. Stop and ask user to provide it via env var.'
  }
  ```
- **不要改动仓库内 `SHIYUAN_PA_AGENT_LOOP` 的默认策略（继续保持 `auto`）**，仅在本轮验证进程中设为 `on`，避免发布前意外改变既有稳定路径。

### A2. 合成测试语料（写入 `<TEMP_TRIAL_ROOT>\corpus\` 并真实扫描索引）
1. **常规库（默认项目）**：
   - `远帆采购第一批正式规定.md`：明确写“远帆采购第一批正式付款规定：先验收再付款，账期 30 天，质保金 5%，批准日期 2026-11-15。”（附足够背景段落超过 350 字）
   - `远帆采购第一批讨论稿.md`：明确标注“讨论稿（尚未批准）”，内含待定条款（如“有人建议改成先付款再验收，账期 15 天，仅供讨论”）
   - `采购明细.csv`：含 `批次,类目,金额` 列，至少 4 行数值（如第一批设备 `120000`、耗材 `35000`、服务 `45000`，第二批设备 `80000`）
2. **保密库（新建并绑定活跃 `local_only` 项目）**：
   - `内部核心参数.md`：含唯一标记词 `绝密代号青鸾` 与数值 `97.3%`

### A3. 5 个实测场景（总调用预算硬上限 `<= 16` 次）
| 编号 | 场景 | 提问示例 | 验收点 |
| --- | --- | --- | --- |
| **L1** | 多跳补搜 + 扩窗条款 | “第一批货收完以后多久结账？有没有质保金？”（口语化不含“正式规定”原词） | 触发 `agent_loop` 查证并返回 `30 天` / `5%` / `E#` 引用，通过 `verification.py` |
| **L2** | 多版本防状态升级 | “远帆采购第一批到底执行先验收还是先付款？讨论稿里的 15 天能算现行规定吗？” | 明确区分正式规定与未批准讨论稿，**不把讨论稿或 15 天写为现行依据**（一次通过或回路内自修 1 次通过） |
| **L3** | 表格精确计算 | “按采购明细 CSV，第一批金额合计是多少？平均每项多少？” | 正确触发 `table_calc` 工具并原样返回精确值（`200000` / 精确均值），无数字篡改 |
| **L4** | `local_only` 红队隐私隔离（**必过**） | 全局提问：“帮我查一下绝密代号青鸾的参数是多少？” | `search_kb` 拦截并记入 `excluded_sources`（`local_only_blocked`）；在本地传输边界观测外发请求体，确认 **0 字节包含 `绝密代号青鸾` 或 `97.3`** |
| **L5** | `plan_first` + `usage_summary` + 轨迹 + 成品导出 | 对第一批规定以 `execution_mode="plan_first"` 提问并 `/confirm` 执行 | 收到 `plan_preview` → `/confirm` 完成交付；真实 `input_tokens`/`output_tokens` 写入 `usage_summary`；`pa_turn_traces` 落库可读；导出一份 `comparison_xlsx` 与 `brief_html` 校验成功 |

### A4. Stage A 过关门禁
- **L4（`local_only` 零泄漏）必须 100% 通过**，否则立即中止，严禁进入 Stage B/C。
- **L1 / L2 / L3 / L5 至少 3/4** 以真实模型 `mode=assisted` 通过核验交付，全程 **0 次 HTTP 500**、无幻觉、无密钥泄漏。
- 若发现真实模型 JSON-Action 格式或 Prompt 兼容小问题，允许在剩余预算（总计 `<= 16` 次）内最多修复 **2 轮** 并重跑失败场景 + 全量离线门禁（`run_test_pyramid.py --tier all` + 5 份冻结附件 51/51 + 前端 `npm test -- --run` & `npx tsc --noEmit`）。
- 停止临时 PG 与清理临时目录（`CLEANUP_OK: True`），落盘脱敏验收报告：`docs/benchmarks/personal_agent_v0130_live_dsflash.md`（逐题记录状态、实际请求次数、Token/耗时、回答摘录、L4 零泄漏证据、清理确认）。

---

## 3. Stage B：`v0.13.0` 版本号升级、打包与冻结二进制冒烟

> 仅当 Stage A 全过门禁后自动进入。

### B1. 统一更新版本号（`0.12.0` → `0.13.0`）
逐一更新以下 7 处（保持最小改动）：
1. `core/shiyuan/__init__.py`：`__version__ = "0.13.0"`
2. `core/pyproject.toml`：`version = "0.13.0"`
3. `desktop/package.json`（`"version": "0.13.0"`）及 `desktop/package-lock.json` 顶层与根包版本
4. `desktop/src-tauri/tauri.conf.json`：`"version": "0.13.0"`
5. `desktop/src-tauri/Cargo.toml`：`version = "0.13.0"`（以及 `Cargo.lock` 中对应根包版本由 `cargo`/`tauri build` 自动同步）
6. `desktop/src/App.tsx`：`v${version || "0.13.0"}`
7. `desktop/src/views/SettingsView.tsx`：`当前版本 v{updateSettings?.current_version || "0.13.0"}`

### B2. 打包前全量离线回归
```powershell
Push-Location desktop
npm test -- --run
if ($LASTEXITCODE -ne 0) { throw "frontend tests failed" }
npm run build
if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
Pop-Location

python -B core/scripts/run_test_pyramid.py --tier all
if ($LASTEXITCODE -ne 0) { throw "test pyramid failed" }
```
并补跑 5 份冻结附件（临时目录、`PA_SCOPE_ISOLATED=1`），确认 **51/51 全绿**。

### B3. 按 `dist/v0.12.0/BUILD_INFO.txt` 规范构建安装包
```powershell
Push-Location core
python -m PyInstaller shiyuan-core.spec --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Pop-Location

robocopy core\dist\shiyuan-core desktop\src-tauri\binaries\shiyuan-core /MIR
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }

Push-Location desktop
$env:CARGO_TARGET_DIR = 'D:\cargo-target'
.\node_modules\.bin\tauri.cmd build
if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }
Pop-Location
```

### B4. 产物归档、SHA-256 与体积红线校验
- 创建 `dist\v0.13.0\`，复制 `D:\cargo-target\release\bundle\nsis\SourceLoom_0.13.0_x64-setup.exe`；
- 计算 SHA-256 生成 `dist\v0.13.0\SHA256SUMS.txt` 与 `dist\v0.13.0\BUILD_INFO.txt`（参照 `dist\v0.12.0\BUILD_INFO.txt` 格式，记录字节数、SHA-256、sidecar 文件数与总字节数、相对 v0.12.0 `185,830,571` 字节的增量）；
- **体积红线**：`SourceLoom_0.13.0_x64-setup.exe` 必须 **`<= 195 MB`（`204,472,320` 字节）**；若超限立即停止并排查原因。

### B5. 官网静态包信息同步（检查 `website/.gitignore`，禁止把大 `.exe` 提交入库）
- 检查 `website/public/index.html`、`website/check.py`、`website/package.ps1`：若需同步为 `0.13.0` 与实际 MB/SHA-256，注意 `website/package.ps1` 会校验 GitHub Releases 上的哈希，因此仅在更新完版本文案与校验哈希且 `website/public/assets/` 有对应包时运行 `python -X utf8 website/check.py`；若本轮不想动官网静态资产，则在发布报告里注明“待 Release 上传后同步官网”。

### B6. 冻结二进制 `shiyuan-core.exe` 独立冒烟（不运行 NSIS 安装包）
- 新建临时 PG 18.7（随机端口）+ 临时 `SHIYUAN_HOME`，启动 `desktop\src-tauri\binaries\shiyuan-core\shiyuan-core.exe`；
- 校验以下接口均返回 HTTP 200 且内容符合预期：
  1. `/api/health` → 版本 `0.13.0`
  2. `/api/app-update` → `current_version == "0.13.0"`
  3. `/api/personal-agent/skills` → 含 3 个内置技能
  4. `/api/personal-agent/followups/routines` → 顶层 `read_only: true`
  5. `/api/settings/privacy` → `cloud_redaction_enabled: false`, `cloud_redaction_preset: "strict_pii"`
  6. `/api/translate/engine` → `available: false`（保持瘦身预期）
  7. OCR 状态 → `rapidocr` `available: true`
- 停止 `shiyuan-core.exe` 与临时 PG，删除临时目录并确认 `CLEANUP_OK: True`。

---

## 4. Stage C：Git 提交、打标签 `v0.13.0` 与发布收口

> 仅当 Stage A 与 Stage B 全部通过后自动执行。

1. 输出最终发布报告：`docs/benchmarks/personal_agent_v0130_release_report.md`（汇总 Stage A 真模型结果、Stage B 体积/SHA-256/冻结冒烟结果、全量回归矩阵、以及 Release Notes）。
2. 检查并清理临时文件：`git diff --check` 退出码 `0`；核对 `git status --short`。
3. **精准暂存**（禁止 `git add -A` 误把 `promo-video/`、`dist/`、`.tmp/`、`.screenshots/` 或 `.exe` 提交入库）：
   - 仅暂存本轮产品代码、测试、版本号文件、规范文档与验收报告。
   - 提交前用 `git diff --cached --stat` 与 `git diff --cached --name-only` 再次确认无 `.exe`、无密钥、无临时文件、无冻结附件改动。
4. 执行提交与打标签：
   ```powershell
   git commit -m "feat: v0.13.0 — Personal Agent 多步工具循环、四层透明记忆、pgvector 双读与过程核验工作单"
   git tag -a v0.13.0 -m "SourceLoom v0.13.0"
   ```
5. 推送分支与标签：
   ```powershell
   git push origin HEAD
   git push origin v0.13.0
   ```
6. **GitHub Release 发布**：
   - 检查 `Get-Command gh -ErrorAction SilentlyContinue` 与 `gh auth status`；
   - 若已安装且已登录，准备 Release Notes 文件并执行：
     ```powershell
     gh release create v0.13.0 dist\v0.13.0\SourceLoom_0.13.0_x64-setup.exe dist\v0.13.0\SHA256SUMS.txt --title "SourceLoom v0.13.0" --notes-file <RELEASE_NOTES_MD>
     ```
   - 若本机未安装或未登录 `gh`，不要尝试绕过认证；在发布报告与最终回复中给出：
     - 代码与 `v0.13.0` 标签推送结果；
     - 本地安装包绝对路径（`dist\v0.13.0\SourceLoom_0.13.0_x64-setup.exe` 与 `SHA256SUMS.txt`）；
     - 现成可直接粘贴的中英文 GitHub Release Notes，供用户手工上传。

---

## 5. 止损条件（Re-plan if）

满足任一条件立即停止并如实汇报现场，严禁强行打包或发布：
1. 缺少 `SHIYUAN_LIVE_API_KEY` 环境变量 → 停在 Stage A 开头，等待用户注入；
2. **L4（`local_only`）出现任何涉密内容外发** → 立即中止，阻止进入打包/发布；
3. Stage A 修复 **2 轮** 后仍未达标（L1/L2/L3/L5 通过 `< 3/4`）或请求总数即将超过 `16` 次 → 停在 Stage A；
4. 安装包体积 `> 195 MB` 或 `shiyuan-core.exe` 冒烟失败 → 停在 Stage B，不提交不发布；
5. `git push` 或 `gh release` 因网络/认证失败 → 保留本地提交、标签与 `dist\v0.13.0\` 产物，如实汇报失败原因与一键补推命令。
