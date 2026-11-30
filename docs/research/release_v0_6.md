# v0.6.0 交付、安装升级与回滚

> 日期：2026-11-30  
> 范围：Task 42（安装升级、v3→v4 迁移、回滚、最终 Benchmark）  
> 基线：v0.5.5（commit `5103081`）

## 一、版本与产物

| 项目 | 值 |
| --- | --- |
| 核心版本 | `core/shiyuan/__init__.py` → `0.6.0` |
| 桌面端版本 | `desktop/package.json`、`package-lock.json`、`tauri.conf.json`、`Cargo.toml`、`Cargo.lock` → `0.6.0` |
| Sidecar | `core/dist/shiyuan-core/`（PyInstaller onedir，随包分发） |
| 安装包 | `D:\cargo-target\release\bundle\nsis\SourceLoom_0.6.0_x64-setup.exe` |
| 安装包大小 | 145,280,605 字节（138.55 MiB） |
| SHA256 | `E2125F1542A240D7DA4DBC638330431AD25AE63867D7836BEDBEB2DD38724EEA` |

构建命令（与 README 一致）：

```powershell
cd core
$root = Split-Path (Get-Location) -Parent
$env:TMP = Join-Path $root ".tmp\tmp"
$env:TEMP = $env:TMP
$env:PYINSTALLER_CONFIG_DIR = Join-Path $root ".tmp\pyinstaller"
python -m PyInstaller shiyuan-core.spec --noconfirm
if (Test-Path ..\desktop\src-tauri\binaries\shiyuan-core) {
  Remove-Item -Recurse -Force ..\desktop\src-tauri\binaries\shiyuan-core
}
Copy-Item .\dist\shiyuan-core ..\desktop\src-tauri\binaries\shiyuan-core -Recurse -Force

$env:CARGO_TARGET_DIR="D:\cargo-target"
cd ..\desktop
npm run tauri build
```

## 二、安装验证

本轮使用 NSIS 静默安装到临时目录，避免覆盖现有用户安装：

```powershell
$setup = "D:\cargo-target\release\bundle\nsis\SourceLoom_0.6.0_x64-setup.exe"
Start-Process $setup -ArgumentList "/S","/D=D:\...\install-060" -Wait
```

验证结果：

| 检查项 | 结果 |
| --- | --- |
| 安装器退出码 | 0 |
| 安装目录 | `binaries\shiyuan-core\shiyuan-core.exe`、`SourceLoom.exe`、`uninstall.exe` 均存在 |
| **原地升级** | 先装 v0.5.5，再对同一目录装 v0.6.0：两次退出码均为 0，核心替换为新版本 |
| `/api/health` | `{"status":"ok","version":"0.6.0"}` |
| MCP `initialize` | `serverInfo.version = 0.6.0`，`name = shiyuan-mcp` |
| MCP 默认工具数 | 23（未开启写权限） |
| MCP 开启 `SHIYUAN_MCP_ALLOW_WRITE=1` | 24，含 `submit_knowledge_candidate` |
| MCP `SHIYUAN_MCP_TOOLSET=essential` | 5：`search_knowledge`、`collect_evidence`、`query_table`、`get_evidence`、`get_knowledge_pack` |
| 静默卸载 | 退出码 0，`SourceLoom.exe` 已移除 |

安装版数据目录仍是 `<安装根>\data`；从源码运行仍是 `%LOCALAPPDATA%\ShiyuanData`。
从 0.3.2 及更早版本升级时，按 README 把旧 `shiyuan.db*` 复制到新数据目录或设置 `SHIYUAN_HOME`。

## 三、v3 → v4 数据库迁移

v0.6 只做**增量建表**，不删列、不改旧表语义：

- 新增 `knowledge_atoms`、`knowledge_atom_evidence`、`knowledge_candidates`、
  `knowledge_atom_assets` 及索引；
- `app_settings.schema_version` 更新为 `4`；
- 迁移前自动在线备份为同目录 `<库名>.bak-<YYYYMMDD-HHMMSS>.db`；
- 启动后 `upgrade.pending()` 发现 `atoms` 为空时，后台执行
  `knowledge_atoms.backfill(limit=500)`，分批补齐，不阻塞核心启动；
- 重复运行 `init_db()` 是幂等的，不会重复备份或重复建表。

自动化证据：

- `tests/test_projects.py::test_v3_to_v4_migration_keeps_data_and_adds_knowledge_tables`
  —— 删除 v4 表并回写 `schema_version=3`，重新 `init_db()` 后：
  版本变 4、原数据源保留、四张知识表重建、只生成一份 `.bak-*.db`；
- `tests/test_projects.py::test_migration_is_idempotent_and_backs_up`
  —— 从 v1 迁移后再次运行不重复备份。

真实规模验证（2026-11-30）：

- 活库 `data/shiyuan.db` 为 **schema v3**（4.4 GB，697,271 chunk）；
- 用 SQLite backup 复制到临时副本后运行 v0.6 `init_db()`：
  `schema_version` 变为 4，自动生成 4.4 GB 的 `shiyuan.bak-20261130-131229.db`，
  原数据源、项目、chunk 均保留；
- 在迁移后的副本上抽取 gold 资产：100 个资产、1,079 条原子，无迁移相关异常。

## 四、回滚

v0.6 的回滚有两条路径，优先第一条：

1. **恢复迁移前备份**：退出拾源，把 `<数据目录>\shiyuan.db` 连同
   `-wal` / `-shm` 移走，将迁移时生成的 `shiyuan.bak-<时间戳>.db` 改名为
   `shiyuan.db`，再安装并启动 v0.5.5。
2. **直接降级**：v4 只新增表，v0.5.5 不读取这些表，通常可以启动；但由于旧版本
   不知道 `schema_version=4`，仍建议先备份，确认检索与项目数据正常后再继续使用。

回滚备份已通过自动化测试验证：
`tests/test_projects.py::test_migration_backup_can_be_used_to_roll_back`
打开迁移前生成的 `.bak-*.db`，确认 `schema_version=3`、原数据源仍在、
且没有 `knowledge_atoms` 表，说明该备份可直接作为回滚点。

回滚后建议：

- 用 v0.5.5 的 `/api/health` 确认版本；
- 跑一次项目检索与 MCP `search_knowledge`；
- 如果曾开启 `SHIYUAN_MCP_ALLOW_WRITE=1`，回滚后该能力自然消失（旧版本没有候选提交工具）；
- 历史会话表与数据在 v0.6 中未删除；Chat 入口已退出，但表仍保留，便于需要时另行导出。

## 五、最终 Benchmark

同一 SQLite 快照、120 题真实集、同库同题集：

| 指标 | K0 检索 | K1 检索 + Knowledge Pack |
| --- | ---: | ---: |
| hit@1 | 见 `three_modes_v0_6.md` | 同 K0 |
| hit@10 | 见 `three_modes_v0_6.md` | 同 K0 |
| Fact Coverage（检索片段） | 见报告 | 见报告 |
| Pack Fact Coverage | — | 见报告 |
| P50 / P95 | 见报告 | 见报告 |

最终数字、运行环境与负结果统一记录在
[`docs/benchmarks/three_modes_v0_6.md`](../benchmarks/three_modes_v0_6.md)；
飞轮实验记录在
[`docs/benchmarks/knowledge_flywheel_v0_6.md`](../benchmarks/knowledge_flywheel_v0_6.md)。

Agent 对照（A0–A7）见 [`agent_benchmark_v0_6.md`](agent_benchmark_v0_6.md)；
需要模型/Agent 的档位按“未配置即 untested”记录，不编造结果。
