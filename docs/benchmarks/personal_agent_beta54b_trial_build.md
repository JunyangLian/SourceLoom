# Personal Agent Beta 5.4B · v0.11.0 Windows 内测安装包构建与验证报告

2026 年 12 月 18 日 · 依据 [Windows 本地内测交接](../PERSONAL_AGENT_BETA54B_TRIAL_HANDOFF_20261218.md) · 仅本地构建，不安装、不推送、不发布

## 1. 交付物

| 项目 | 结果 |
|---|---|
| 归档目录 | `dist/v0.11.0-internal/` |
| 安装包 | `dist/v0.11.0-internal/SourceLoom_0.11.0_x64-setup.exe` |
| 绝对路径 | `D:\1_yanjiusheng\实习项目\拾源\dist\v0.11.0-internal\SourceLoom_0.11.0_x64-setup.exe` |
| 文件大小 | `241,765,912` 字节（约 230.57 MiB） |
| SHA-256 | `6d51a040b6560a65ff17e7eeffaa5dfdbd3013687b3bec1a86536ff943f1df28` |
| 安装包版本 | 文件版本/产品版本均为 `0.11.0`；NSIS x64 `perMachine` |
| 归档文件 | `SourceLoom_0.11.0_x64-setup.exe`、`SHA256SUMS.txt`、`BUILD_INFO.txt`、`TRIAL_GUIDE.md` |
| 构建时间 | 2026-12-18T10:37:55.4251534+08:00 |
| 旧产物保护 | `dist/v0.10.0/SourceLoom_0.10.0_x64-setup.exe`（241,714,315 字节，`af33452d...`）与 `dist/v0.9.0` 未修改、未覆盖 |

安装包内实际冻结核心（`desktop/src-tauri/binaries/shiyuan-core/`，由 `core/dist/shiyuan-core` 完整同步）：

- `shiyuan-core.exe` SHA-256：`2032e713decb941238fa7c72968ed0a407185c817100e8dd3023ed40dfd812de`
- 侧车目录：1,218 个文件，580,115,799 字节；与 `core/dist/shiyuan-core` 逐文件同源（`PYI_EXIT=0`）。

## 2. 版本同步（0.10.0 → 0.11.0）

已同步并核对：

- Python：`core/pyproject.toml`、`core/shiyuan/__init__.py`（`__version__`）
- 桌面端：`desktop/package.json`、`desktop/package-lock.json`（根与包版本）
- Tauri / Cargo：`desktop/src-tauri/tauri.conf.json`、`Cargo.toml`、`Cargo.lock`（`shiyuan` 包）
- 界面回退值：`desktop/src/App.tsx`、`desktop/src/views/SettingsView.tsx`
- 实测一致性：
  - 安装包 FileVersion/ProductVersion = `0.11.0`；`SourceLoom.exe` = `0.11.0`
  - 冻结核心 `GET /api/health` → `{"status":"ok","version":"0.11.0","db":"postgresql"}`
  - `GET /api/app-update/settings` → `current_version = "0.11.0"`
  - 全新库与升级库 `app_settings.app_version = "0.11.0"`
  - 构建产物 `desktop/dist` 包含 `0.11.0`、`帮我留意`、`有更新的跟进`

代码基线：`git HEAD 3285d4e9ac562b98e54686a1fddc1cebd632c679` + 工作区未提交的 5.3/5.4A/5.4B 改动与版本升级。关键输入文件指纹：

- `followups.py`：`27174491acecad47a11ebf188c2259db21abc171a125397017643b4b76d5d23e`
- `rule_matcher.py`：`b53e8d39959747e44ccdf619b143fe9b5fe6138910afae493667f06cdbd46ada`
- `migrations/__init__.py`：`ef2503595319971d7ac88843a13c32c51d872d5dba76a1fcabb14bcc85d443c7`
- `FollowupsPanel.tsx`：`a252cba4332461cc68daa40b02f9eec89f762d38f83d8ffaefe22f5b375bfa72`
- `FollowupEditor.tsx`：`36a71a18765afbff922f9c26cfce753fa00f245e48ffad19208efd0ccc7ecd71`

构建命令：

```powershell
# 1) 冻结核心（PyInstaller 6.22.3）
cd core; python -m PyInstaller shiyuan-core.spec --noconfirm
# 2) 同步侧车
copy core\dist\shiyuan-core -> desktop\src-tauri\binaries\shiyuan-core
# 3) 安装包（Tauri CLI 2.x + Rust/Cargo 1.96.0 + NSIS）
cd desktop; $env:CARGO_TARGET_DIR='D:\cargo-target'; .\node_modules\.bin\tauri.cmd build
```

## 3. 验证结果

### 3.1 测试与构建（最终代码态）

| 检查 | 结果 |
|---|---|
| 前端 Vitest | 12 文件 / **104 passed**（32.02s） |
| 前端类型检查与构建 | `tsc --noEmit && vite build` 通过（1.78s），构建产物含 0.11.0 与跟进界面 |
| 版本与跟进后端回归 | `test_v0_8_1_foundation.py` + `test_personal_agent_beta54b_followups.py`：**47 passed**（237.16s） |
| 源码全量后端基线 | 复用同工作区同日 **306 passed**（1404.67s，见 `personal_agent_beta54b_delivery_fixes.md`） |
| `git diff --check` | 退出码 0 |

### 3.2 冻结核心：全新初始化（`pa011_fresh_v21`）

使用安装包内 `shiyuan-core.exe`（`SHIYUAN_PORT=18737`，独立 `SHIYUAN_HOME`，独立临时 PostgreSQL 库，`SHIYUAN_WATCH=0`，`SHIYUAN_API_AUTH=1`）：

- 启动成功，`/api/health` = `0.11.0 / postgresql`；Schema 自动初始化到 **v21**；`pa_followups/pa_findings` 存在；`app_version=0.11.0`。
- 鉴权：匿名 `GET /api/libraries` 返回 `401`，携带令牌返回 `200`；`GET /api/app-update/settings.current_version = 0.11.0`。
- API 覆盖：创建甲库/乙库、知识库文件入库与索引、`sprite/collect` 收件箱暂存、选入知识库、`/api/search`、对话（SSE 提问缺材料问题）、记忆创建/读取（锁定记忆）。
- 端到端跟进（冻结核心）：
  1. 对话提问“星桥研究第一轮的样本排除标准是什么？”→ 助手返回缺口；
  2. 建立跟进（关联会话与消息）→ `active`，无发现；
  3. 资料放进收件箱 → 保持静默（`counts.new=0`、`unread_total=0`）；
  4. 选入乙库并索引 → 后台自行发现，卡片 `found/resolved`，`counts.new=1`、`unread_total=1`，摘要含“不足 30 秒”，来源对话“研究方法”；
  5. 证据核验接口 → `state=current`，片段“星桥研究规则：作答时间不足 30 秒的样本排除”，路径存在；
  6. “看过” → 未读清零（`counts.new=0`、`unread_total=0`）；
  7. 优雅退出（退出码 0）并重启 → 版本仍 `0.11.0`，跟进保持 `found/resolved`、发现 ID 不变、已读状态保持、记忆保留。

### 3.3 冻结核心：v0.10.0 Schema v16 → v21 升级

1. **旧库创建**：从 `git HEAD`（`3285d4e`，v0.10.0）提取真实旧代码，在独立库 `pa011_old_v16` 执行旧 `db.init_db()` 得到 **Schema v16**，用旧版 `create_task`、`create_conversation`、`create_memory`、`purge_memory` 建立合成数据：
   - 已选文件 `导师意见.md` 与未选文件 `草稿.md`（`selected=0`）；
   - 1 个任务与 1 条历史决定（`defer`，规则 `beta4.1.v1`）；
   - 1 个旧对话与 2 条历史消息；
   - 1 条锁定记忆；
   - 1 条经旧版 `purge_memory` 彻底删除的记忆，并保留 v0.10.0 旧残留（明文抑制键、维护动作/队列/助手消息中的旧正文）。
2. **备份与还原校验**：`pg_dump -Fc` 备份（146,054 字节）→ `pg_restore` 到 `pa011_restore_check`；逐表行数一致（migrations=16、sources=1、assets=2、locations=2、chunks=2、tasks=1、decisions=1、conversations=1、messages=2、memories=1、locked=1、memory_events=3、maint_actions=1），锁定记忆正文与残留标记存在。
3. **新核心直接升级**：用 v0.11.0 冻结核心指向旧库启动：
   - Schema 依次应用 `9..21`（新增 `17..21`），最终 **v21**；`app_version=0.11.0`；`app_upgraded` 记录 `0.10.0 -> 0.11.0`。
   - 任务目标/硬约束/进度保留；历史决定 `choice=defer` 与理由保留；旧对话 2 条消息保留。
   - 锁定记忆 `status=active`、`locked=true`、正文保留；已彻删记忆不在列表/详情。
   - 旧残留清理：明文抑制键迁移为 `sha256:v1:...`（1 条）；旧残留标记从助手消息、维护动作、维护事件、记忆事件中清除；用户原提问正文保持不变。
   - 已选/未选与原文定位：搜索“作答时间不足 30 秒”命中 `导师意见.md`、不含 `草稿.md`；搜索未选草稿内容不含 `草稿.md`；任务候选包含“不足 30 秒”；原定位 `location_id=loc_0ec6147cbf53 / version_id=ver_0a32d4be82ad / selected=1` 保持。
4. **重启两次**：连续两次停止并重启冻结核心，Schema 保持 v21、任务/锁定记忆可读、`app_upgraded` 仅记录一次、正常优雅退出（退出码 0）。

### 3.4 冻结核心 + 真实浏览器端到端

使用安装包内冻结核心（`0.11.0`）+ Vite 前端 + 系统 Chrome 无头模式，合成资料与隔离数据库 `pa011_trial_e2e`：

- 对话缺口点“帮我留意” → 保存（不新增伪造用户消息）；
- 收件箱暂存保持静默 → 选入乙库 → 后台自行发现；
- 侧栏与页头均显示 `1 条有更新的跟进`；
- “查看原文”打开预览并定位“作答时间不足 30 秒”；
- “回到原对话”高亮原助手消息；
- 点“看过”后重启冻结核心并刷新页面：卡片仍“已找到”、未读为 0、状态持久。
- 控制台/页面错误：`[]`；截图 5 张保存于 [docs/assets/personal-agent-beta54b-trial/](../assets/personal-agent-beta54b-trial/)：
  - `01-trial-followup-created.png`
  - `02-trial-background-found.png`
  - `03-trial-preview-highlight.png`
  - `04-trial-return-conversation.png`
  - `05-trial-after-restart.png`

### 3.5 未执行 / 仍待验证

1. **未执行原生 NSIS 安装程序（`SourceLoom_0.11.0_x64-setup.exe`）的实际安装与从 v0.10.0 覆盖升级测试**：按本轮“仅本地打包，不安装”要求，构建环境未运行安装器；已执行的是安装包内冻结核心的独立全新初始化、旧库升级、备份还原与重启验证，以及冻结核心 + 前端浏览器联调。原生安装/覆盖体验需用户自行在隔离 Windows 环境验证。
2. **未使用真实外部大模型联网复测**：无独立且已授权的隔离模型配置；离线直接证据可用、近似候选待核实行为沿用源码测试与联调结果。
3. 未执行 Git 推送、发布、GitHub Release、自动更新配置或操作本机既有安装/个人资料；未开发 5.4C。

## 4. 试用说明与备份范围

随包提供 `TRIAL_GUIDE.md`（归档目录内），要点：

- 安装前备份：应用数据目录（默认 `<安装目录>\data`；不可写时 `%LOCALAPPDATA%\ShiyuanData`；自定义数据目录见 `%LOCALAPPDATA%\ShiyuanData\data-location.txt`）+ 内嵌 PostgreSQL 数据 `C:\ProgramData\ShiyuanPG\data`；可另保留应用内 `backups/pre-update-*.dump`。
- 还原：退出应用 → 恢复数据目录与 PostgreSQL 数据（或 `pg_restore` 还原 dump）→ 重启应用，自动迁移。
- 当前安装方式：管理员运行 `SourceLoom_0.11.0_x64-setup.exe`（`perMachine`）；本包未自动更新、未发布。
- 一周试用：选 3–5 个跨天等待材料的真实任务，使用 `TRIAL_GUIDE.md` 内记录表记录“是否发现 / 是否有用 / 是否值得立即打扰 / 原文能否打开 / 是否误结束 / 漏检事件”。

## 5. 停止点

已完成版本同步、冻结核心重建、安装包实际生成、归档与校验清单/构建记录/试用说明生成，并完成冻结核心新库初始化、v16→v21 升级/备份还原/重启与真实浏览器联调。停在本地内测包交付；未安装、未推送、未发布。
