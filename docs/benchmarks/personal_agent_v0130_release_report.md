# SourceLoom v0.13.0 发布收口报告

> 结论：**Stage A 最终通过 → Stage B 打包与冻结二进制冒烟通过 → 已完成干净提交、创建 `v0.13.0` 标签并推送，GitHub Release 已发布并上传安装包与校验清单；官网静态资源已同步至 v0.13.0，并通过宝塔面板完成线上部署与全量校验**。安装包绝对路径、SHA-256 与中英文 Release Notes 见文末。

---

## 1. 最终结果总览

| 阶段 | 结果 | 关键证据 |
| --- | --- | --- |
| Stage A 真实模型小样本验证 | ✅ **通过** | 第三轮 G1–G3 修复后仅复测 L3/L1，新增请求 **8/10**；L3 `mode=assisted` 正确输出 `200000` 与 `66666.67`；累计 L2/L3/L5 = **3/4 assisted**（满足 `>= 3/4`）；L4 首轮零泄漏通过（0 外发 + 引擎级 `local_only_blocked`）；全程 0 HTTP 500、0 涉密标记外发 |
| Stage B 版本升级与打包 | ✅ **通过** | 7 处版本号统一 `0.13.0`；前端 `17 files / 119 tests passed` + `npm run build` 通过；全量离线门禁 UNIT 31 / RANKING 110 / PG_CORE 139；冻结附件 51/51；PyInstaller + robocopy + Tauri NSIS 构建成功；安装包 **186,423,571 字节（177.79 MiB）<= 195 MB 红线**；冻结二进制 `shiyuan-core.exe` 7 项冒烟全部通过 |
| Stage C 提交 / 标签 / 推送 / Release / 官网 | ✅ 已全部上线并校验通过 | 干净暂存提交（不含 `promo-video/`、`dist/`、`.exe`、密钥、临时文件）；创建 `v0.13.0` 标签并推送 `origin HEAD` 与 `v0.13.0`；通过 REST API 发布 GitHub Release `v0.13.0` 并上传 `SourceLoom_0.13.0_x64-setup.exe`（186,423,571 字节，digest 一致）与 `SHA256SUMS.txt`；官网源码更新至 0.13.0 并生成部署包，`website/check.py` 通过；通过宝塔面板完成线上文件同步，`website/verify-live.py` 通过（页面、两个下载按钮、全资源 HEAD 与安装包全量 SHA-256 校验一致） |

---

## 2. Stage A 最终摘要

- 授权模型/端点严格为 `deepseek-v4-1-flash-261214` @ `https://ark.cn-beijing.volces.com/api/v3`；密钥只从 `SHIYUAN_LIVE_API_KEY` 读取，未打印、未写入代码/日志/报告/Git；
- 最终通过路径：首轮 L4 零泄漏通过 + L5 `plan_first`/usage/trace/成品导出通过；第二轮 L2 通过；第三轮 G1–G3 修复后 L3 以 `assisted` 正确输出 `200000` / `66666.67`（trace 两步 `aggregate_table` + `verification passed 2/2`）；累计 assisted = **L2/L3/L5 3/4**；
- 第三轮实际新增请求 8/10，供应商真实 Token 合计 prompt 9,707 / completion 3,112（reasoning 1,686）/ total 12,819；全程 0 HTTP 500、0 字节涉密标记外发；L1 仍为 `local` 回退（真实 `number_or_unit` issues 已入 trace，不影响累计门禁）；
- 离线修复 G1/G2/G3 后新增 4 项离线单测；全量离线门禁与 5 份冻结附件全绿（详见 [personal_agent_v0130_live_dsflash.md](./personal_agent_v0130_live_dsflash.md) 第 6–7 节）。

---

## 3. Stage B 打包与冒烟结果

### 3.1 版本号更新（7 处）

- `core/shiyuan/__init__.py`：`__version__ = "0.13.0"`
- `core/pyproject.toml`：`version = "0.13.0"`
- `desktop/package.json` 与 `desktop/package-lock.json` 顶层/根包版本：`0.13.0`
- `desktop/src-tauri/tauri.conf.json`：`0.13.0`
- `desktop/src-tauri/Cargo.toml`：`0.13.0`（`Cargo.lock` 根包版本由 Tauri/Cargo 构建同步为 `0.13.0`）
- `desktop/src/App.tsx` 与 `desktop/src/views/SettingsView.tsx` 默认版本文案：`0.13.0`

### 3.2 打包前离线回归

- 前端测试：`npm test -- --run` → **17 passed / 119 passed**，rc=0；
- 前端构建：`npm run build` → `tsc --noEmit && vite build` 通过，rc=0；
- 全量测试金字塔：`python -B core/scripts/run_test_pyramid.py --tier all` → UNIT **31 passed**（1026 deselected）、RANKING **110 passed**、PG_CORE **139 passed**（首次全量运行末段曾出现测试 PG 实例瞬断 `AdminShutdown`，单独重跑 PG_CORE 139 passed 通过），`CLEANUP_OK: True`；
- 5 份冻结附件（临时目录、`PA_SCOPE_ISOLATED=1`）：**51/51 passed**，rc=0，`CLEANUP_OK: True`；
- `git diff --check` rc=0。

### 3.3 构建命令与产物

- `cd core; python -m PyInstaller shiyuan-core.spec --noconfirm` → 成功；
- `robocopy core\dist\shiyuan-core desktop\src-tauri\binaries\shiyuan-core /MIR` → 成功（rc=3，已复制并清理旧文件，<8 视为成功）；
- `cd desktop; CARGO_TARGET_DIR=D:\cargo-target .\node_modules\.bin\tauri.cmd build` → 成功；
- 安装包归档：`D:\1_yanjiusheng\实习项目\拾源\dist\v0.13.0\SourceLoom_0.13.0_x64-setup.exe`
  - bytes：**186,423,571**
  - MiB：**177.79 MiB**
  - 红线：`<= 195 MB (204,472,320 字节)` → ✅ 通过；相对 v0.12.0 `185,830,571` 字节 **+593,000 字节**
  - SHA-256：`52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c`
- `dist\v0.13.0\SHA256SUMS.txt` 已生成；
- `dist\v0.13.0\BUILD_INFO.txt` 已按 v0.12.0 规范生成（含字节、SHA-256、sidecar 文件数 1035 / 总字节 386,923,734、sidecar exe SHA-256 `880412326993c21aacf283cb5ab260c21b32641d35e0ecc371c534b0f8911ed5`、增量与校验记录）。

### 3.4 冻结二进制 `shiyuan-core.exe` 独立冒烟（未运行/未安装 NSIS 包）

在隔离临时 PG 18.7（随机端口）+ 临时 `SHIYUAN_HOME` 下启动 `desktop\src-tauri\binaries\shiyuan-core\shiyuan-core.exe`，全部 200 通过：
1. `GET /api/health` → `version: "0.13.0"`；
2. `GET /api/app-update/settings` → `current_version: "0.13.0"`（产品实际 app-update 路由为 `/api/app-update/settings`）；
3. `GET /api/personal-agent/skills` → 含 3 个内置技能：`多版本差异核查`、`资料证据清单汇总`、`跨批次适用范围审计`；
4. `GET /api/personal-agent/followups/routines` → `read_only: true`、3 个模板；
5. `GET /api/settings/privacy` → `cloud_redaction_enabled: false`、`cloud_redaction_preset: "strict_pii"`；
6. `GET /api/translate/engine` → `available: false`；
7. `GET /api/settings/ocr` → `rapidocr.available: true`（`PP-OCRv6 small`）。
- 已关闭 `shiyuan-core.exe` 与临时 PG，删除临时目录；`CLEANUP_OK: True`；**未在宿主机安装 NSIS 安装包**。

---

## 4. Stage C 收口说明

- 精准暂存并提交本轮产品代码、测试、版本号文件、规范文档与验收报告；**未提交** `promo-video/`、`dist/`、`.tmp/`、`.screenshots/`、任何 `.exe` 安装包、临时脚本或密钥；
- 提交信息：`feat: v0.13.0 — Personal Agent 多步工具循环、四层透明记忆、pgvector 双读与过程核验工作单`；
- 已创建注解标签：`v0.13.0`（`SourceLoom v0.13.0`）；
- 已推送 `origin HEAD` 与 `origin v0.13.0`；
- **GitHub Release**：已通过 Git Credential Manager 中已保存的 GitHub 推送凭据调用 GitHub REST API 发布（凭据未打印、未落盘）；
  - Release：`https://github.com/JunyangLian/SourceLoom/releases/tag/v0.13.0`（ID `494227545`，非草稿、非预发布、mark latest）
  - 资产 1：`SourceLoom_0.13.0_x64-setup.exe`，size `186423571`，digest `sha256:52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c`
  - 资产 2：`SHA256SUMS.txt`，size `99`，digest `sha256:014f600a55fd22b6e1ffd8e28957e36b7357aed79d002c8cc9739079fd4017d9`
  - Release Notes 使用第 5 节中英文内容。
- **官网静态资源同步与线上部署**：
  - `website/public/index.html` 版本号 / 下载链接 / 文件名 / 大小（177.8 MB）/ SHA-256 已切换至 `0.13.0`；
  - `website/package.ps1`、`website/check.py`、`website/verify-live.py`、`website/public/admin/common.php`（`RELEASE='0.13.0'`，`SIZES` 追加 `0.13.0=>186423571`）与 `website/README.md` 已同步；
  - `python -X utf8 website/check.py` 通过（390 / 1440 布局、安装包下载与 SHA-256 校验）；
  - 已生成部署包：`website\dist\SourceLoom-Web-Aliyun.zip`（196,899,946 字节）、`website\dist\SourceLoom.zip`、`website\dist\SourceLoom-Stats-Update.zip`；
  - 通过宝塔面板将线上 `/www/wwwroot/yangzz.online/SourceLoom/` 的 `index.html`、`admin/common.php` 更新至 0.13.0，并将 `assets/SourceLoom_0.13.0_x64-setup.exe`（186,423,571 字节）上传至线上；原 `0.7.0` / `0.11.0` / `0.12.0` 安装包保留；
  - 线上验证 `python -X utf8 website/verify-live.py` 通过：页面与两个下载按钮指向 `SourceLoom_0.13.0_x64-setup.exe`，全部静态资源 HEAD 大小一致，全量下载安装包 186,423,571 字节且 SHA-256 = `52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c`；`admin/common.php` 线上返回 200 无语法错误。

### 本地产物绝对路径

- 安装包：`D:\1_yanjiusheng\实习项目\拾源\dist\v0.13.0\SourceLoom_0.13.0_x64-setup.exe`
- 校验文件：`D:\1_yanjiusheng\实习项目\拾源\dist\v0.13.0\SHA256SUMS.txt`
- 构建信息：`D:\1_yanjiusheng\实习项目\拾源\dist\v0.13.0\BUILD_INFO.txt`

---

## 5. GitHub Release Notes（可直接粘贴）

### 中文

**SourceLoom（拾源）v0.13.0**

本版本聚焦 Personal Agent 的可靠性、透明过程核验与本地只读体验升级：

- **多步只读工具循环**：`agent_loop` 支持 `search_kb` / `read_chunk_window` / `compare_versions` / `recall_memory` / `verify_draft_claims` 及表格 `inspect_table` / `aggregate_table`，带预算护栏、可读自修与严格 fail-closed 核验；
- **四层透明记忆与 Skills**：用户偏好 / 项目记忆 / 技能库 / Markdown 预览；内置 3 个只读技能并支持新建、启停与 `/` 懒加载快捷插入；
- **过程核验工作单**：`TurnTraceCard` 展示检索与工具步骤、已排除资料与原因、记忆采纳明细与证据核验状态；`[E#]` 行内引用可直跳预览并高亮原文；
- **Studio 成品导出**：支持对比矩阵 Markdown / Excel、决策演进时间线与自包含安全 HTML 核查简报（无外链、无脚本）；
- **只读主动守护 Routines 与跟进面板**：`/api/personal-agent/followups/routines` 顶层 `read_only: true`；
- **隐私与本地隔离**：`local_only` 项目拦截、`cloud_redaction_preset`（`strict_pii` / `full_entity`）设置页可配，真实模型验证全程零涉密标记外发；
- **真实模型兼容性修复**：修复推理模型 `max_tokens` 预算、表格计算核验窗口、表格工具参数续传以及 `grounding_claims` 并列属性/CSV 格式词误杀；真实模型 `deepseek-v4-1-flash-261214` 小样本验证 L3 表格精确计算（`200000` / `66666.67`）与 L2 多版本防状态升级等场景通过。

安装包：`SourceLoom_0.13.0_x64-setup.exe`（186,423,571 字节）
SHA-256：`52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c`

### English

**SourceLoom v0.13.0**

Highlights:
- **Multi-step read-only agent loop**: `agent_loop` supports `search_kb`, `read_chunk_window`, `compare_versions`, `recall_memory`, `verify_draft_claims` and table tools (`inspect_table`, `aggregate_table`) with strict budgets, one readable self-repair attempt and fail-closed verification.
- **Four-layer transparent memory & Skills**: user preferences / project memory / skill library / Markdown preview; 3 built-in read-only skills plus custom skill creation, enable/disable and `/` lazy-loaded quick insertion.
- **Trace & verification card**: `TurnTraceCard` shows retrieval/tool steps, excluded sources and reasons, memory adoption and verification status; inline `[E#]` citations open the source preview with highlighted passages.
- **Studio exports**: comparison matrix MD/XLSX, decision timeline MD and safe self-contained HTML brief (no scripts, no external CDN).
- **Read-only Routines & Followups**: routines API returns top-level `read_only: true`; followup panel supports pause/resume and creation flow.
- **Privacy isolation**: `local_only` blocking and configurable `cloud_redaction_preset` (`strict_pii` / `full_entity`); real-model validation leaked zero secret markers.
- **Real-model compatibility fixes**: reasoning-model `max_tokens` budget, verified table-calculation window, transcript argument retention, and `grounding_claims` fixes for parallel single-subject clauses / CSV format words; small-sample validation with `deepseek-v4-1-flash-261214` passed L3 exact table calculation (`200000` / `66666.67`) and L2 multi-version status guard.

Installer: `SourceLoom_0.13.0_x64-setup.exe` (186,423,571 bytes)
SHA-256: `52d9565d5c0acd446bb766bfc2485629a081da80103db9f7a16d34588627d80c`
