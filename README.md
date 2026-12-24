<div align="center">

<img src="docs/assets/sourceloom-wordmark.png" width="100%" alt="拾源 SourceLoom" />

**本地优先的个人知识工作台：随手收集，立即解析，按需入库，每条答案都能回到原文核对。**

[![Release](https://img.shields.io/github/v/release/JunyangLian/SourceLoom)](https://github.com/JunyangLian/SourceLoom/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/JunyangLian/SourceLoom/total?label=downloads&style=flat)](https://github.com/JunyangLian/SourceLoom/releases)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![Core](https://img.shields.io/badge/core-Python%203.10%2B-3776AB)
![Local-first](https://img.shields.io/badge/local--first-offline%20ready-2ea44f)

[官网下载](https://yangzz.online/SourceLoom/) · [GitHub Releases](https://github.com/JunyangLian/SourceLoom/releases/latest) · [快速开始](#快速开始) · [桌面小精灵](#桌面小精灵) · [核心能力](#核心能力) · [系统架构](#系统架构) · [MCP 接入](#mcp-接入) · [从源码运行](#从源码运行)

**[简体中文](#zh) | [English](#en)**

</div>

<a id="zh"></a>

## 拾源是什么

拾源（SourceLoom）是一款 Windows 桌面端的个人知识工作台。论文、报告、表格、邮件、扫描件往往散落在硬盘各处，拾源把它们收集到一处并解析成可检索的正文；当你提问时，它返回答案所依据的原文片段和出处，而不是一段无从核对的总结。

名字里的 **Source** 指始终追溯原始来源，**Loom** 指把分散的资料织成一张可检索的网。

它不要求你先把文件整理成规范的目录，也不把内容改写成笔记：

- **拖进来就解析**，不必等到入库；
- **勾选后才入库**，未选中的文件不会出现在检索结果里；
- **原件始终不动**，拾源只保存副本；
- **默认不联网**，解析、索引、检索都在本机完成，模型增强需要你自己开启。

它不是网盘、笔记软件或聊天机器人，也不做 Markdown 编辑器、团队协作与多租户服务。

## 桌面小精灵

<table>
  <tr>
    <td><img src="docs/assets/sprite-avatars.png" alt="小精灵的三种形象：小仓鼠、小猫和小狗" width="440" /></td>
    <td><img src="docs/assets/sprite-menu.png" alt="小精灵的右键菜单：粘贴到收件箱、打开收件箱、设置、关闭全部贴屏、隐藏" width="196" /></td>
  </tr>
</table>

小精灵是拾源的收集入口：一只待在桌面角落的透明小家伙，不占任务栏，也不打断你手头的事。

- **拖进来就收下**：把文件拖到它身上，文件立即进入收件箱并开始解析，原件保持不动。
- **剪贴板也能收**：复制的文字、截图或文件，在右键菜单里选「粘贴到收件箱」即可。
- **点击小精灵** 打开最近收集面板，输入关键词检索知识库，点击结果即可贴屏预览。
- **跟着屏幕走**：可以拖到任意位置；切换显示器或调整缩放后，它会自己回到可见区域。
- **三种形象**：小仓鼠、小猫、小狗，在「小精灵」页切换后立即生效。

## 工作流程

```mermaid
flowchart LR
    A["收集<br/>拖到小精灵 · 选择文件"] --> B["保存副本<br/>解析正文 · 按需 OCR"]
    B --> C{"加入知识库"}
    C -->|是| D["分块 · 全文索引<br/>版本归并 · 可选向量"]
    D --> E["检索 · 智能回答 · 知识包"]
    E --> F["桌面界面"]
    E --> G["MCP / 只读外部接口"]
    C -->|否| H["仅保留解析结果<br/>不进入检索"]
```

把收集和入库分开，是为了让你可以随手收集而不必先做取舍，同时不让无关文件进入索引、稀释检索结果。

## 核心能力

### 收集与入库

- **直接添加**：打开目标知识库，点击「添加文件」选择本地文件，拾源保存副本并直接入库。
- **拖入即解析**：文件进入收件箱后立即提取正文，扫描件与图片按需 OCR。
- **勾选才入库**：只有加入知识库的文件才进入检索、项目与外部接口。
- **入库记录**：每次入库都留下结果，解析失败的文件可以直接重试。

### 解析与 OCR

- **显式的格式清单**：纯文本与代码、Markdown、CSV / TSV、JSON / YAML 等配置文件、HTML、PDF 文本层、DOCX、PPTX、XLSX / XLSM（含公式）、旧版 Office 与开放文档（经 LibreOffice）、EML / MSG / MBOX 邮件、DXF。
- **不猜格式**：不在清单里的后缀一律「仅登记」，只记录文件名、路径与大小。压缩包默认同样只登记。
- **规模限制**：单个文件上限 64 MB，超限的纯文本只读取前 8 MB。
- **内置离线 OCR**：统一使用随包分发、离线运行的 PP-OCRv6 small（RapidOCR），开箱即用无需额外配置；识别结果保留页码与行坐标。
- **表格保留结构**：DOCX、PPTX、XLSX 中的表格输出为 GitHub 风格的 Markdown 表格。
- **逐类型策略**：每个数据源可以按文件类型设置深度解析、标准解析、仅登记或不参与。

### 检索与证据

- **三路召回**：文件夹路径、文件名、正文。正文检索基于 PostgreSQL 全文索引，中文由 jieba 分词，短词回退到子串匹配。
- **查询理解**：去掉疑问词与口语词，展开中文 2/3-gram 与内置同义词；采用线性时间查询归一化，并在 HTTP 与 MCP 入口施加显式查询长度上限。问题中点名某个数据源时，自动把检索限定在该数据源内。
- **智能检索（Smart Search）**：支持文件/版本精准定位、复合主题检索与中英文方法概念词表统一，结合正式文件/草稿/模板/表单身份识别与日期年份对齐防止误报；默认按需路由（高置信本地直出，复杂查询再调用外部模型），支持阶段反馈、取消与异常降级。
- **证据选择**：在条数与字数预算内优先覆盖不同的文档与版本，内容高度重合的片段会被跳过。每条证据都能打开原文件核对。
- **知识包与任务上下文**：一次返回事实、原文陈述、证据、相关实体 / 主题 / 文档，以及冲突、缺失证据与任务上下文包（Task Context / Task Memory）。尚未实现的字段返回空数组，不补造结论。
- **确定性知识引擎**：从正文中抽取数值、定义、DOI 与表头字段，经引文逐字校验后才会启用；模型或 Agent 提交的内容只进入待审池。
- **可选的语义检索**：接入 OpenAI 兼容或 Ollama 的 Embedding 服务后，向量结果会与关键词结果融合排序；内嵌数据库支持 **pgvector（`halfvec` HNSW）** 原生双读与自动回填（支持 SQL 作用域下推、回填完成后免占 Python 向量内存，并可通过 `SHIYUAN_PGVECTOR=off` 回退）。默认关闭。

### 智能回答

复杂问题可以交给智能回答：它先改写追问，把问题拆成 1 到 4 个子问题，逐个检索并阅读相关片段，最后由模型给出带编号引用的回答，无效引用会被剔除。如果尚未配置大模型，点击「智能回答」会弹出指引窗口，填写模型服务地址后即可一键保存并继续回答；若仍仅使用软件本身，也可回退为按检索结果整理引文。切换知识库会清空上一库的追问上下文。

支持**双模型路由与私有兜底**：保留主模型槽位（`main`），可按需启用快速子模型槽位（`fast`，用于查询改写、摘要与后台巡检，未启用时自动回退主模型）以及本机/局域网私有兜底槽位（`local_fallback`，RFC1918 私网需显式开启）供 `local_only` 范围使用。

云端脱敏默认关闭（`enabled=False`）以保留完整语义；开启后提供两档预设：`strict_pii`（推荐零语义损档，仅脱敏身份证、银行卡、手机号、邮箱、统一社会信用代码、护照、API Key/密钥与本机绝对路径）与 `full_entity`（额外覆盖人名与自定义词库）。涉及 `local_only` 项目或资产的资料在单轮与多跳工具链路上均会被硬拦截，严禁外发云端。

### 版式译文

对 PDF 或图片生成保留原版式的译文：识别可翻译的文字块，擦除后在原位置写入译文，标题、参考文献与 URL 保持不变。该功能依赖生成模型。

### 文档家族与版本

- 同一文档的多个版本自动归并为一个家族，按内容段落去重，各版本独有的段落仍然保留。
- 版本标签可以比较先后，例如 `终稿 10 > 终稿 9 > v1.2 > 修订 > 初稿 > 副本`。没有版本标签的文件不会被当作「最新版本」。
- 版本差异按共享、新增、删除、修改四组段落展示。
- **来源更新**：复制入库时会记下原始路径，源文件被修改后在知识库中提醒，可以选择使用新版本、两份都保留或保持旧版。
- **疑似重复**：按知识库检查内容相近的文件；选择只保留一份时，删除的只是拾源保存的副本。

### 本地翻译

从检索页的「翻译文本」或文档预览进入翻译。配置生成模型后可使用模型翻译；安装包不再内置 CTranslate2 离线小模型引擎（需要时可在源码环境安装 `ctranslate2` 与 `sentencepiece` 后运行）。翻译时会保留代码块、URL、表格结构与占位符。

### 项目知识空间（核心 API 与 MCP）

- 项目是逻辑上的工作空间，可以组合多个文件夹、其他项目的资料和零散文件，文件留在原位。
- 每份资料在项目中有三种关系：主资料、关联资料或排除资料。一个文件可以同时属于多个项目，不会重复解析和索引。
- 检索范围分三档：项目主资料、主资料加关联资料、全局。
- 隐私策略：`external_allowed` 允许外部读取；`local_only` 不开放 MCP 与外部令牌，也不会调用外部模型。

### Personal Agent（Beta）

- **多对话工作区与受控多步工具循环**：支持多会话创建、搜索、置顶、重命名与流式续接，严格与既有搜索、智能检索、MCP 和数据源保持单向隔离；提供有界只读 `tools-in-a-loop`（`search_kb`、`read_chunk_window`、`compare_versions`、`recall_memory`、`verify_draft_claims` 及按需表格工具），支持复杂任务先规划确认（`plan_first`）、不可压缩固定约束以及单轮 Token/估算费用透明展示（`usage_summary`）。
- **统一核验契约、过程工作单与原文高亮直跳**：采用 fail-closed 结构化 `claims` 核验契约（`verification.py`），拦截数值/单位编造、跨批次混用及将讨论稿/已撤销文件升级表述为现行规定；每条回答顶部附默认折叠的**过程与核验工作单（`TurnTraceCard`）**，清晰展示检索步骤、排除原因、记忆采纳与核验状态；点击正文 `[E#]` 引用可直跳预览并高亮对应原文片段（不暴露本机绝对路径）。
- **四层透明记忆与懒加载技能（Skills）**：区分不可修改的系统核验铁律（`SOUL`）、用户偏好（`user`）、项目决定（`project_memory`）与程序性技能（`pa_skills`）；支持渐进披露索引、冲突决定自动标记替代（`superseded_by`，保护已锁定记忆不被覆盖）、版本历史与回收站、人类可读 Markdown 预览导出，以及输入框 `/` 快捷调用技能与回答一键存为 Skill。
- **只读主动守护、本地表格计算与 Studio 成品导出**：内置只读 Routines（新文件入库冲突巡检、期限到期提醒、每周资料变更简报，依赖源变更即自动撤回）；提供零重依赖 `Decimal` 本地 CSV/XLSX 统计计算（`table_calc`）并绑定可核验计算引用；支持一键导出带样式的对比矩阵 Excel（`.xlsx`）、对比矩阵 Markdown、决策演进时间线与自包含零外链 HTML 核查简报（`ArtifactDrawer`）。
- **任务续接、证据对比与受控扩展边界**：支持基于原件证据的任务交接稿生成与失效复核、跨文档数值与口径差异对照、绑定硬约束的双方案决策记录，并提供受控 MCP Client 注册表与写操作 HITL 审批门禁（`ApprovalCard`），凭证仅在执行边界注入。

## 系统架构

```mermaid
flowchart TB
    subgraph DESKTOP["桌面端 · Tauri 2 + React"]
        MAIN["主窗口<br/>检索 · 智能检索 · 知识库 · 收件箱 · 小精灵 · Personal Agent（Beta） · 设置"]
        SPRITE["小精灵 · 最近收集 · 贴屏预览"]
    end

    subgraph CORE["本地核心 · Python + FastAPI · 127.0.0.1:8737"]
        API["HTTP API<br/>令牌校验 · 应用内更新"]
        INGEST["扫描 · 解析 · 内置 PP-OCR"]
        RETRIEVE["检索 · 智能检索 · 证据选择 · 知识包"]
        FEATURE["智能回答 · 版式译文 · 本地翻译 · Personal Agent（Beta）<br/>隐私门禁 · 自动脱敏 · 注入防护"]
    end

    PG[("内嵌 PostgreSQL<br/>资产 · 分块 · 全文索引 · pgvector 向量索引 · 迁移 · 任务队列")]
    FILES[("单一数据目录<br/>文件副本 · 模型 · 备份 · 缓存")]
    MCP["MCP 服务<br/>独立进程 · stdio"]
    MODELS["可选大模型<br/>主/快双槽位 · 本机/私网兜底"]

    MAIN -->|"HTTP + Bearer 令牌"| API
    SPRITE -->|"HTTP + Bearer 令牌"| API
    API --> INGEST
    API --> RETRIEVE
    API --> FEATURE
    INGEST --> PG
    INGEST --> FILES
    RETRIEVE --> PG
    MCP --> PG
    FEATURE -.->|"显式开启后才会调用"| MODELS
```

```text
core/
  shiyuan/            本地核心：HTTP API、扫描解析、OCR、检索、知识包、智能回答、
                      Personal Agent（Beta）、隐私门禁与脱敏、注入防护、版本迁移、
                      任务队列、应用内更新、翻译、MCP
  tests/              pytest 测试
  scripts/            分层测试金字塔（run_test_pyramid.py）与性能基准脚本
  benchmarks/         检索、扫描等基准脚本
  shiyuan-core.spec   PyInstaller 打包配置（onedir 核心）
desktop/
  src/                React 界面：检索、知识库、收件箱、翻译、小精灵、Personal Agent（Beta）、设置
  src-tauri/          Tauri 2 外壳（Rust）：窗口、系统集成、托管核心、优雅停机与无损更新
docs/                 产品设计、架构演进路线、基座评测、解析策略、项目知识空间与基准记录
```

几个贯穿全局的设计决定：

- **分层处理**：先盘点目录并登记元数据，再解析正文，最后才对需要 OCR 的页面做识别。每一层都可以单独重跑，策略性的跳过不会被显示成处理积压。
- **召回与知识分离**：检索片段只负责找出候选内容；证据在预算内选取并保留出处，确定性知识引擎另行产出经过校验的知识原子。两者通过 `chunk_id` 对应到同一批原文片段，模型生成的内容不直接成为事实。
- **一份内容只处理一次**：项目层只保存关系，不复制文件；文档家族把多个版本归并。同一篇论文属于十个项目，也只有一个分块和一份索引。
- **模型是可选层**：不配置任何模型时，解析、检索、证据与知识引擎都能独立工作。

## 快速开始

### 推荐：智能体一键安全安装（带系统与 SHA-256 校验）

如果不想手动下载安装，可以直接把下方指令发给当前正在使用的 AI 智能体；它会**先严格核对操作系统、本地已安装版本与 GitHub Releases 上的最新正式版和 SHA-256**，确认匹配并提醒备份后再下载安装（版本或校验不匹配会立即停止，绝不盲目运行安装包）：

```text
帮我安装 https://github.com/JunyangLian/SourceLoom 的 Windows 最新正式版：请先检查当前操作系统，确认是 Windows 10 / 11 x64；如果不是，请立即停止并告知原因，不要下载或运行安装包。在 GitHub Releases 查找最新正式版（跳过预发布）里的 SourceLoom_<版本>_x64-setup.exe 和 SHA256SUMS.txt；若版本号、安装包文件名或 SHA-256 任一无法确认或不完全匹配，请立即停止并告知原因，不要下载或运行安装包。确认完全匹配后，先检查本机是否已安装 SourceLoom，以及数据目录在哪里（默认是 C:\Program Files\SourceLoom\data\，也可能由 SHIYUAN_HOME、设置页或 %LOCALAPPDATA%\ShiyuanData 指定），提醒我备份数据并等我确认是否覆盖升级。随后下载安装包到临时目录并再次核对 SHA-256；先关闭正在运行的拾源和 shiyuan-core 进程，再运行安装程序（遇到 UAC 请让我确认），安装完成后启动拾源并核对版本号。不要修改或删除我的知识库数据与原始文件；若安装失败或版本不一致，请立即停止并说明恢复方式。
```

> **说明**：只想先检查系统适配、当前版本与校验状态，可删掉后半段的下载安装步骤。

1. **安装**：从 [拾源官网](https://yangzz.online/SourceLoom/) 或 [GitHub Releases](https://github.com/JunyangLian/SourceLoom/releases/latest) 下载 `SourceLoom_<版本>_x64-setup.exe` 并安装。后续可在「设置 → 软件更新」一键检查并无损升级。
2. **收集**：把文件拖到桌面小精灵，在收件箱预览。也可在目标知识库点「添加文件」直接入库。
3. **入库**：在「收件箱」切换列表或缩略图，勾选文件、选择目标库并点击「加入知识库」。丢弃会删除本地收件箱副本，剪贴板资料可能只有这一份。
4. **检索与智能回答**：在「检索」页用自然语言检索原文片段；需要跨文档综合归纳时点击「智能回答」（未配模型会自动弹出配置引导）。
5. **接入 Agent**：按下方「MCP 接入」生成配置并添加到客户端。

安装包面向 Windows 10 / 11（x64），自带本地核心与离线 OCR，无需另装 Python 或数据库。默认安装到 `C:\Program Files\SourceLoom\`；数据默认保存在安装目录下的 `data` 文件夹，在「设置 → 数据存储」更改位置时会自动迁移现有文件与关联记录。覆盖安装与应用内更新均保留全部数据，卸载不会删除数据目录。

## MCP 接入

拾源内置一个只读的 MCP 服务，Agent 可以通过它检索资料、读取证据与查询表格。它与桌面端读取同一个数据库，不扫描、不解析，也不修改任何文件。

源码运行时，在 `core` 目录执行：

```powershell
python -m shiyuan.mcp_server --print-config   # 打印客户端配置
```

```json
{
  "mcpServers": {
    "shiyuan": {
      "command": "python",
      "args": ["-m", "shiyuan.mcp_server"],
      "cwd": "<仓库路径>\\core",
      "env": { "SHIYUAN_HOME": "<数据目录>" }
    }
  }
}
```

实际输出中的 `command` 是你本机的 Python 路径。

安装版的核心位于安装目录下的 `binaries\shiyuan-core\shiyuan-core.exe`，参数为 `--mcp`。请按实际安装位置配置路径。

| 分类 | 工具 |
| --- | --- |
| 检索与证据 | `search_knowledge` · `search_assets` · `collect_evidence` · `get_evidence` |
| 知识包 | `get_knowledge_pack` · `submit_knowledge_candidate`（默认关闭，只写入待审池） |
| 文档与章节 | `get_document_text` · `list_sections` · `get_section` |
| 主题与实体 | `list_topics` · `get_topic` · `search_entities` · `get_entity` |
| 表格 | `query_table` · `intersect_tables` |
| 家族与版本 | `get_document_family` · `list_document_families` · `compare_versions` · `get_related_documents` |
| 项目 | `list_projects` · `get_project` |
| 状态 | `list_sources` · `get_source_status` · `knowledge_stats` |
| 资源 | `shiyuan://sources` · `shiyuan://stats` |

使用约定：

- 令牌绑定单个项目，传入其他项目的 ID 会直接报错。
- `weak=true` 只是弱线索；`match=name` 只说明文件名或路径命中，回答事实问题前应读取正文。
- `is_latest_version` 为 `null` 表示文件没有版本标签，不能称作「最新版本」。
- 知识包中的事实与证据相互独立，引用时请保留 `atom_id` 与 `chunk_id`；`conflicts` 为空只表示未检测到冲突。
- 服务默认只读。设置 `SHIYUAN_MCP_ALLOW_WRITE=1` 才开放 `submit_knowledge_candidate`，且提交只进入待审池。

## 从源码运行

前置条件：Windows 10 / 11、Python 3.10 及以上、Node.js 20 及以上。只有构建桌面壳时才需要 Rust 工具链。数据库使用随核心启动的内嵌 PostgreSQL，无需单独安装。

```powershell
git clone https://github.com/JunyangLian/SourceLoom.git
cd SourceLoom

# 1. 启动本地核心（http://127.0.0.1:8737）
cd core
python -m pip install -r requirements.txt
python -m shiyuan

# 2. 另开一个终端，启动桌面端
cd ..\desktop
npm install
npm run tauri dev
```

只想在浏览器里查看界面时，保持核心运行，执行 `npm run dev` 并打开 http://localhost:1420 。系统目录选择等依赖 Tauri 的能力在浏览器中不可用。

如果仓库路径包含中文等非 ASCII 字符，MinGW 工具链在链接时可能报 `cannot find ... .rlib`。把 `CARGO_TARGET_DIR` 指向一个纯 ASCII 路径即可：

```powershell
$env:CARGO_TARGET_DIR = "D:\cargo-target"
```

<details>
<summary><b>常用环境变量</b></summary>

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `SHIYUAN_HOME` | 安装目录 `data\`，源码运行时为 `%LOCALAPPDATA%\ShiyuanData` | 文件副本、令牌、模型与缓存的位置；优先级高于设置页保存的位置 |
| `SHIYUAN_DATABASE_URL` | 空，使用内嵌 PostgreSQL | 改用外部 PostgreSQL，设置后不再启动内嵌实例（也可用 `DATABASE_URL`） |
| `SHIYUAN_PG0_HOME` / `SHIYUAN_PG_PORT` | `%PROGRAMDATA%\ShiyuanPG` / `55432` | 内嵌 PostgreSQL 的数据目录与端口；目录必须是纯 ASCII 路径，端口只监听 127.0.0.1 |
| `SHIYUAN_HOST` / `SHIYUAN_PORT` | `127.0.0.1` / `8737` | 核心 HTTP 服务的监听地址 |
| `SHIYUAN_API_AUTH` | `1` | 设为 `0` 关闭令牌校验，仅用于本地排障 |
| `SHIYUAN_WATCH` / `SHIYUAN_RECONCILE_SECONDS` | `1` / `600` | 是否实时监听文件变化，以及周期对账的间隔（秒） |
| `SHIYUAN_ORIGIN_POLL_SECONDS` | `600` | 来源文件更新检测的间隔（秒），`0` 为关闭 |
| `SHIYUAN_DAILY_PARSE_BUDGET` / `SHIYUAN_DAILY_OCR_BUDGET` / `SHIYUAN_DAILY_KNOWLEDGE_BUDGET` | `500` / `200` / `200` | 每日解析、OCR 与知识生成的额度，`0` 为不限 |
| `SHIYUAN_MCP_TOOLSET` | `all` | 设为 `essential` 时只暴露 5 个常用工具 |
| `SHIYUAN_MCP_ALLOW_WRITE` | 关闭 | 开放候选知识提交，只写入待审池 |
| `SHIYUAN_TRANSLATION_INDEX_URL` | Argos 模型索引 | 翻译模型的下载地址，可指向内网镜像 |
| `SHIYUAN_AGENT_MAX_SUB` / `SHIYUAN_AGENT_MAX_READS` / `SHIYUAN_AGENT_TIMEOUT` | `4` / `8` / `120` | 智能回答的子问题数上限、阅读片段数上限与超时（秒） |
| `SHIYUAN_PA_AGENT_LOOP` | `auto` | Personal Agent 多步工具循环开关（`auto` / `on` / `off`） |
| `SHIYUAN_PGVECTOR` | `on` | 控制 pgvector `halfvec` HNSW 双读（设为 `off` 回退传统缓存） |

</details>

<details>
<summary><b>测试与打包</b></summary>

```powershell
cd core; python -m pytest -q -m "not libreoffice"   # LibreOffice 相关用例用 -m libreoffice 单独运行
python -B core/scripts/run_test_pyramid.py --tier all  # 分层测试金字塔（unit / ranking / pg_core）
cd desktop; npm test                               # Vitest
cd desktop; npm run build                          # 类型检查与前端构建
```

构建安装包分两步：先用 PyInstaller 生成 onedir 形式的核心，再用 Tauri 生成 NSIS 安装包。

```powershell
# 1. 核心
cd core
python -m pip install pyinstaller
python -m PyInstaller shiyuan-core.spec --noconfirm
# 把 dist\shiyuan-core 整个目录替换到 ..\desktop\src-tauri\binaries\shiyuan-core

# 2. 安装包（建议把 CARGO_TARGET_DIR 指到纯 ASCII 路径）
cd ..\desktop
npm run tauri build
```

产物位于 `<CARGO_TARGET_DIR>\release\bundle\nsis\SourceLoom_<版本>_x64-setup.exe`。

</details>

## 数据、存储与安全

拾源不修改你的原始文件。它自己的数据保存在两处：数据库与数据目录。

- **数据库**：内嵌的 PostgreSQL 只监听 127.0.0.1，保存文件资产、正文分块与全文索引、向量、文档家族、项目关系和设置。也可以通过 `SHIYUAN_DATABASE_URL` 改用外部 PostgreSQL。
- **数据目录**：按以下顺序确定：`SHIYUAN_HOME` 环境变量、设置页保存的位置、安装目录下的 `data\`、`%LOCALAPPDATA%\ShiyuanData`。

| 位置 | 内容 |
| --- | --- |
| `%PROGRAMDATA%\ShiyuanPG` | 内嵌 PostgreSQL 的数据 |
| `<数据目录>\inbox\`、`libraries\` | 收件箱与各知识库保存的文件副本 |
| `<数据目录>\models\`、`cache\` | 翻译模型与版式译文缓存 |
| `<数据目录>\backups\`、`updates\` | 升级前自动备份快照与已校验的安装包 |
| `<数据目录>\api-token` | 本机访问令牌，核心每次启动时重新生成 |

安全边界：

- 除跨域预检外，所有 `/api/*` 请求都必须携带令牌。
- 跨域来源只放行本地开发端口与 Tauri 窗口。
- 模型密钥使用 Windows DPAPI 加密后入库。
- 外部令牌绑定单个项目，只能调用只读接口，可以单独撤销。`local_only` 项目不签发外部令牌，且在单轮回答、多跳工具循环（`search_kb` / `recall_memory`）与公网 Ollama 判定中全程硬拦截云端模型外发。
- 云端脱敏默认关闭以保留完整语义；显式开启时默认采用零语义损的 `strict_pii` 预设（可选 `full_entity`），并配合随机边界标签隔离不可信文档原文以防范提示词注入。
- 查询归一化采用线性时间算法并对 HTTP 与 MCP 入口施加显式长度上限；监听地址改为非回环地址时，核心会强制开启令牌校验。

## 验证与基准

| 项目 | 结果 | 条件 |
| --- | --- | --- |
| 检索基线 | R@1、R@5、MRR 均为 1.000 | 120 篇带唯一标记的合成文档，140 道题 |
| 真实问句回归集 | Hit@1 0.574，Hit@10 0.877，MRR 0.675，P50 638 ms | 126 道题 |
| 目录扫描 | 首次 2.12 s，约 943 个文件每秒；再次扫描 0.56 s | 2000 个文件 |
| 真实资料库检索 | 中位延迟 1.93 s、1.97 s、2.33 s | 13,012 个资产、382,678 个分块；依次为项目主资料、加关联资料、全局 |
| pgvector 0.8.7 向量检索 | Recall@10 98.0%–99.3%，P50 2.24–2.90 ms，Python 向量内存 0 MB | 50,000 × 384 维合成向量，`halfvec` HNSW（旧 `int8` 缓存 P50 27.27 ms、18.7 MB） |

合成语料上的满分只说明召回链路按设计工作，不代表真实问句的效果。各项数字的来源见 [BREAKPOINT.md](docs/BREAKPOINT.md)、[PHASE3_AUDIT.md](docs/audit/PHASE3_AUDIT.md) 与 [PROJECTS.md](docs/PROJECTS.md)；涉及模型的组合多数标记为 untested，记录在 [docs/benchmarks](docs/benchmarks)。

## 已知限制

- **仅支持 Windows**：密钥加密、单实例控制与桌面窗口集成依赖 Windows 能力。
- **OCR 只保留行坐标**，不还原表格结构与版面，没有针对手写体的识别。
- **不内置生成模型**：智能回答与版式译文需要本机模型（如 Ollama / vLLM / LM Studio）或 OpenAI 兼容服务。
- **确定性知识只覆盖可抽取的内容**，例如数值、定义、DOI 与表头字段，其余结论仍需阅读原文。
- **跨盘移动**会被识别为「新增」加「失联」；新建、删除或重命名文件夹会触发整个数据源重新扫描。
- **脱敏基于规则匹配**：云端脱敏默认关闭；显式开启时 `strict_pii` 覆盖证件、银行卡、手机号、邮箱、统一社会信用代码、护照、密钥与本机路径，`full_entity` 额外覆盖人名与自定义词库，高度敏感业务资料仍建议纳入 `local_only` 项目。
- **家族归并依赖内容相似度**，改动过大的版本可能被拆成两个家族，暂不支持手动合并。

## Roadmap

SourceLoom 正沿着**「个人知识库 → 个人上下文引擎 → 个人认知引擎 → 个人 Agent 基础设施」**演进（完整设计与验收体系见 [COGNITIVE_ENGINE_ROADMAP.md](docs/architecture/COGNITIVE_ENGINE_ROADMAP.md)）：

- **当前基座**：版本化数据库迁移、持久化任务队列、全链路隐私门禁与云端自动脱敏、提示词注入边界防护、应用内双源无损更新，以及智能检索、文档身份识别与按需模型路由。
- **P0 任务上下文包**：项目范围、硬约束与最小必要证据上下文包（`get_task_context`）。
- **P1 可审议知识**：按需主张抽取、来源谱系与冲突分析，区分证据支持、时效性、创新性与任务适用性。
- **P2 知识演化与决策重审**：受预算与隐私约束的定向核查、变化追踪与受影响历史决策提醒。
- **P3 方案探索与决策辅助**：历史经验、隔离上下文独立探索与客观验证对比。
- **P4 经验反馈与 P5 Agent 基础设施**：沉淀成功与失败边界，向桌面工作台与外部 MCP Agent 提供受控认知服务。

## 参与开发

问题和改进建议欢迎通过 [Issue](https://github.com/JunyangLian/SourceLoom/issues) 或 Pull Request 提出。

| 想做的事 | 从哪里开始 |
| --- | --- |
| 支持新的文件格式 | `core/shiyuan/extractors.py` |
| 调整检索与排序 | `core/shiyuan/search.py`、`core/shiyuan/retrieval.py` |
| 新增 MCP 工具 | `core/shiyuan/mcp_server.py` |
| 修改或新增界面 | `desktop/src/views/` |

提交前请运行上文「测试与打包」中的测试命令。

## 文档

- [ARCHITECTURE_V013_ROADMAP.md](docs/ARCHITECTURE_V013_ROADMAP.md)：v0.13 架构瘦身、统一核验、pgvector 双读与测试金字塔路线图
- [PERSONAL_AGENT_NEXT_GEN_STRATEGY.md](docs/PERSONAL_AGENT_NEXT_GEN_STRATEGY.md)：Personal Agent 下一代演进战略与主流架构对比
- [COGNITIVE_ENGINE_ROADMAP.md](docs/architecture/COGNITIVE_ENGINE_ROADMAP.md)：技术愿景、架构设计与分阶段推进路线
- [V0_8_BASELINE_EVALUATION.md](docs/audit/V0_8_BASELINE_EVALUATION.md)：v0.8 基座代码级评测报告
- [PRD.md](docs/PRD.md)：产品需求与设计
- [INGESTION.md](docs/INGESTION.md)：解析与维护策略
- [PROJECTS.md](docs/PROJECTS.md)：项目知识空间与真实资料库实测
- [BREAKPOINT.md](docs/BREAKPOINT.md)：开发进度、验证结果与已知问题
- [benchmarks](docs/benchmarks)、[audit](docs/audit)、[research](docs/research)：评测记录、审计与调研笔记

---

<a id="en"></a>

## What is SourceLoom

SourceLoom (拾源) is a local-first personal knowledge workbench for the Windows desktop. Papers, reports, spreadsheets, emails and scans tend to be scattered across a hard drive. SourceLoom gathers them in one place and turns them into searchable text. When you ask a question, it returns the passages a given answer rests on, together with their location, rather than a summary you have no way to check.

The name combines two ideas: **Source**, because every result traces back to its original file, and **Loom**, because the goal is to weave scattered material into one searchable mesh.

It does not ask you to organise your files first, and it does not rewrite them into notes:

- **Files are parsed as soon as they arrive**, before you decide anything.
- **Only what you select enters the knowledge base**; everything else stays out of search results.
- **Your originals are never touched**; SourceLoom keeps its own copies.
- **Nothing leaves the machine by default**. Parsing, indexing and search run locally, and model assistance is opt-in.

It is not a file-sync service, a note-taking app or a chatbot. It does not aim to be a Markdown editor, a team workspace or a multi-tenant service.

## Desktop sprite

<table>
  <tr>
    <td><img src="docs/assets/sprite-avatars.png" alt="The three sprite characters: a hamster, a cat and a dog" width="440" /></td>
    <td><img src="docs/assets/sprite-menu.png" alt="The sprite's context menu: paste to inbox, open inbox, settings, close all pinned previews, hide" width="196" /></td>
  </tr>
</table>

The sprite is where collecting starts. It is a small transparent character that sits in a corner of your desktop. It takes no taskbar space and does not interrupt what you are doing.

- **Drop and it is collected.** Drop a file onto the sprite and it goes straight to the inbox and is parsed, while the original stays untouched.
- **Paste from the clipboard.** Copied text, screenshots and files can be collected through the Paste to inbox command in the context menu.
- **Click for recent captures.** A panel lists what you collected recently, and its contents can be pinned to the screen for preview.
- **It follows your screens.** Drag it wherever you like. After you switch monitors or change the display scale, it finds its way back into view.
- **Three characters.** Choose between a hamster, a cat and a dog on the Sprite page. The change applies immediately.

## How it works

```mermaid
flowchart LR
    A["Collect<br/>drop on the sprite · choose files"] --> B["Keep a copy<br/>parse text · OCR when needed"]
    B --> C{"Add to a library"}
    C -->|Yes| D["Chunk · full-text index<br/>group versions · optional vectors"]
    D --> E["Search · agentic answers · knowledge packs"]
    E --> F["Desktop app"]
    E --> G["MCP / read-only external API"]
    C -->|No| H["Parsed only<br/>excluded from search"]
```

Collecting and filing are kept apart so that you can gather material without deciding up front what matters, while keeping unrelated files out of the index and out of search results.

## Capabilities

### Collecting and filing

- **Add files directly.** Open a library and select Add files to save and index copies.
- **Parse on arrival**: text is extracted as soon as a file reaches the inbox, with OCR for scans and images when needed.
- **File only what you choose**: only files added to a library take part in search, projects and external interfaces.
- **Ingest records**: every import leaves a record, and files that failed to parse can be retried in place.

### Parsing and OCR

- **An explicit list of formats**: plain text and source code, Markdown, CSV / TSV, JSON / YAML and other config files, HTML, PDF text layers, DOCX, PPTX, XLSX / XLSM (formulas included), legacy Office and OpenDocument formats (through LibreOffice), EML / MSG / MBOX mail, and DXF.
- **No format guessing**: any extension outside the list is registered only, meaning its name, path and size are recorded and nothing is parsed. Archives are registered only by default.
- **Size limits**: 64 MB per file; oversized plain-text files are read up to their first 8 MB.
- **Built-in offline OCR**: standardized on bundled, offline PP-OCRv6 small (RapidOCR) with no extra setup required. Results keep page numbers and line coordinates.
- **Tables keep their structure**: tables in DOCX, PPTX and XLSX are rendered as GitHub-flavoured Markdown tables.
- **Per-type policies**: in each source, file types can be set to deep parsing, standard parsing, register only or excluded.

### Search and evidence

- **Three-way recall**: folder path, file name and body text. Body search uses a PostgreSQL full-text index with jieba segmentation for Chinese, and falls back to substring matching for short terms.
- **Query understanding**: question words and filler are stripped, Chinese 2/3-grams and built-in synonyms are expanded, linear-time normalization with explicit query-length caps is enforced on HTTP and MCP entry points, and a question that names a data source is restricted to that source.
- **Smart Search**: supports file/version targeting, multi-topic compound search, and unified bilingual method/concept lexicons, with formal-document/draft/template/form disambiguation and date alignment; defaults to on-demand LLM routing (high-confidence local results return immediately), with stage feedback, cancellation, and fallback.
- **Evidence selection**: within a budget of items and characters, coverage across documents and versions comes first, and passages that largely duplicate an already selected one are skipped. Every piece of evidence can be checked against the original file.
- **Knowledge Pack & Task Context**: a single response with facts, source statements, evidence, related entities, topics and documents, plus conflicts, missing evidence, and Task Context / Task Memory support. Fields that are not implemented return empty arrays instead of invented content.
- **Deterministic knowledge engine**: numbers, definitions, DOIs and table header fields are extracted from the text and enabled only after verbatim verification against the source. Anything a model or an agent submits goes to a review queue.
- **Optional semantic search**: once an OpenAI-compatible or Ollama embedding service is configured, vector results are fused with keyword results. The embedded database supports **pgvector (`halfvec` HNSW)** native dual-read and automatic backfill with SQL scope pushdown, zero Python RAM vector cache once backfilled, and `SHIYUAN_PGVECTOR=off` fallback. It is off by default.

### Agentic answers

For complex questions, agentic answers rewrite the follow-up question, split it into one to four sub-questions, search and read passages for each, and then have a model compose an answer with numbered citations. Invalid citations are removed. If no model is configured yet, clicking Agentic Answer opens a guided dialog so you can enter a model endpoint and continue immediately. Switching libraries clears the previous follow-up context.

Supports **dual-model routing and private fallback**: a main model slot (`main`), an optional fast sub-model slot (`fast`, falling back to `main` when unset, for query rewriting, summaries, and background routines), and an optional local/LAN private fallback slot (`local_fallback`, with opt-in RFC1918 LAN support) for `local_only` scopes.

Cloud redaction is **opt-in** (`enabled=False` by default) to preserve semantic fidelity. When enabled, two explicit presets are provided: `strict_pii` (recommended zero-semantic-loss: IDs, bank cards, phone numbers, emails, USCC, passports, API keys/tokens, and local absolute paths) and `full_entity` (adds names and custom terms). Material in `local_only` projects or assets is hard-blocked from cloud egress across both single-turn and multi-hop agent tools.

### Layout-preserving translation

For PDFs and images, SourceLoom can produce a translated copy that keeps the original layout: translatable text blocks are detected, erased and replaced with translations in place, while headings, references and URLs are left as they are. This feature requires a generative model.

### Document families and versions

- Multiple versions of the same document are grouped into a family. Content is deduplicated by paragraph, and passages unique to a version are kept.
- Version labels can be ordered, for example `终稿 10 > 终稿 9 > v1.2 > 修订 > 初稿 > 副本` (final with sequence number, final, numbered version, revision, draft, copy). A file without a version label is never reported as the latest version.
- Version differences are shown in four groups: shared, added, removed and modified passages.
- **Source updates**: the original path is recorded when a copy is filed. If the source file changes later, the library shows a notice, and you can adopt the new version, keep both or stay on the old one.
- **Near-duplicates**: similar files are reviewed per library. When you choose to keep a single copy, only the copy stored by SourceLoom is removed.

### Local translation

Chinese-to-English and English-to-Chinese translation is available through a configured generative model. The installer no longer bundles the CTranslate2 offline model engine; to use it, install `ctranslate2` and `sentencepiece` in a source environment. Code blocks, URLs, table structure and placeholders are preserved.

### Project knowledge spaces (core API and MCP)

- A project is a logical workspace. It can combine several folders, material from other projects and individual files, and the files stay where they are.
- Within a project, each item is primary material, related material or excluded material. A file can belong to any number of projects without being parsed or indexed twice.
- Search runs at three scopes: the project's primary material, primary plus related material, and everything.
- Privacy policy: `external_allowed` permits external read access. `local_only` disables MCP and external tokens and prevents external models from being called.

### Personal Agent (Beta)

- **Multi-conversation workspace & bounded tools-in-a-loop**: Create, search, pin, rename and stream follow-up conversations across local libraries with strict one-way isolation from legacy search, smart search, MCP and libraries; runs a bounded read-only `tools-in-a-loop` (`search_kb`, `read_chunk_window`, `compare_versions`, `recall_memory`, `verify_draft_claims`, plus on-demand table tools), optional `plan_first` plan-and-confirm mode, non-compressible pinned constraints, and transparent per-turn token/cost `usage_summary`.
- **Unified verification, turn trace & inline citation jump**: Fail-closed structured `claims` binding (`verification.py`) blocks fabricated numbers/units, cross-batch conflation, and upgrading drafts/revoked docs into current rules; every assistant answer includes a collapsible **turn trace card (`TurnTraceCard`)** showing steps, excluded sources, memory adoption and verification counts; clickable inline `[E#]` citations jump directly to highlighted passages without exposing absolute local paths.
- **Four-layer transparent memory & lazy-loaded Skills**: Separates immutable verification rules (`SOUL`), user preferences (`user`), project decisions (`project_memory`), and procedural skills (`pa_skills`); supports progressive disclosure index, automatic conflict superseding (`superseded_by`) while protecting `locked` entries, version history and trash recovery, human-readable Markdown preview export, `/` skill picker in chat, and one-click save-as-skill.
- **Read-only Routines, local table calc & Studio artifacts**: Read-only Routines (new-file conflict checks, deadline reminders, weekly change digests with automatic invalidation on source changes); zero-heavy-dependency `Decimal` local CSV/XLSX aggregation (`table_calc`) with deterministic verification binding; one-click export to styled comparison Excel (`.xlsx`), Markdown matrix, decision timeline, and self-contained zero-CDN HTML verification briefs (`ArtifactDrawer`).
- **Task handoff, comparison & governed extensions**: Evidence-backed task handoffs with staleness re-checks, cross-document comparison and decision evaluation against cited hard constraints, plus a governed MCP Client registry and write-action HITL approval gate (`ApprovalCard`) with boundary-injected secrets.

## Architecture

```mermaid
flowchart TB
    subgraph DESKTOP["Desktop · Tauri 2 + React"]
        MAIN["Main window<br/>search · smart search · libraries · inbox · sprite · Personal Agent (Beta) · settings"]
        SPRITE["Sprite · recent captures · pinned previews"]
    end

    subgraph CORE["Local core · Python + FastAPI · 127.0.0.1:8737"]
        API["HTTP API<br/>token check · in-app updater"]
        INGEST["Scan · parse · bundled PP-OCR"]
        RETRIEVE["Search · smart search · evidence · knowledge packs"]
        FEATURE["Agentic answers · layout translation · local translation · Personal Agent (Beta)<br/>privacy gate · auto redaction · prompt guard"]
    end

    PG[("Embedded PostgreSQL<br/>assets · chunks · full-text · pgvector HNSW · migrations · jobs")]
    FILES[("Single data directory<br/>file copies · models · backups · caches")]
    MCP["MCP server<br/>separate process · stdio"]
    MODELS["Optional LLMs<br/>main/fast slots · local/LAN fallback"]

    MAIN -->|"HTTP + bearer token"| API
    SPRITE -->|"HTTP + bearer token"| API
    API --> INGEST
    API --> RETRIEVE
    API --> FEATURE
    INGEST --> PG
    INGEST --> FILES
    RETRIEVE --> PG
    MCP --> PG
    FEATURE -.->|"called only when enabled"| MODELS
```

```text
core/
  shiyuan/            Local core: HTTP API, scanning and parsing, OCR, search,
                      knowledge packs, agentic answers, Personal Agent (Beta),
                      privacy gate & redaction, prompt guard, migrations,
                      job queue, in-app updater, translation, MCP
  tests/              pytest suite
  scripts/            tiered test pyramid (run_test_pyramid.py) and benchmarks
  benchmarks/         retrieval, scanning and other benchmark scripts
  shiyuan-core.spec   PyInstaller spec for the bundled core (onedir)
desktop/
  src/                React UI: search, libraries, inbox, translation, sprite, Personal Agent (Beta), settings
  src-tauri/          Tauri 2 shell (Rust): windows, OS integration, graceful shutdown & updater
docs/                 product design, cognitive engine roadmap, baseline evaluation, benchmarks
```

A few decisions shape the whole system:

- **Layered processing.** A folder is first inventoried and its metadata registered, then text is parsed, and only then are pages that need it sent through OCR. Each layer can be rerun on its own, and a deliberate skip is never presented as a backlog.
- **Recall is kept apart from knowledge.** Search passages exist to surface candidates. Evidence is selected within a budget and keeps its provenance, while the deterministic knowledge engine produces verified knowledge atoms. The two are linked to the same passages through `chunk_id`, and model output never becomes fact directly.
- **Content is processed once.** The project layer stores relations only and copies nothing; document families group versions. A paper that belongs to ten projects still has one set of chunks and one index entry.
- **Models are an optional layer.** With no model configured, parsing, search, evidence and the knowledge engine all work on their own.

## Quick start

### Recommended: one-click safe install with an AI agent (OS + SHA-256 gate)

If you would rather not download manually, paste the prompt below into the AI agent you are using. It will **first verify the operating system, your installed version, and the latest stable GitHub release with its SHA-256**, ask you to back up your data, and only then download and install (it must stop immediately if the version or checksum cannot be confirmed or does not match):

```text
Install the latest stable Windows release of https://github.com/JunyangLian/SourceLoom for me: first check the current OS and confirm it is Windows 10 / 11 x64; if not, stop immediately and explain why, without downloading or running the installer. Look up the latest stable (non-prerelease) release on GitHub Releases and find SourceLoom_<version>_x64-setup.exe together with SHA256SUMS.txt; if the version, installer filename or SHA-256 cannot be confirmed or does not match exactly, stop immediately and explain why, without downloading or running the installer. Once everything matches, check whether SourceLoom is already installed and where its data directory is (default C:\Program Files\SourceLoom\data\, or a custom path via SHIYUAN_HOME, Settings, or %LOCALAPPDATA%\ShiyuanData), remind me to back up my data, and wait for my confirmation before upgrading. Then download the installer to a temporary directory and verify SHA-256 again; close any running SourceLoom and shiyuan-core processes, run the installer (ask me to confirm any UAC prompt), then launch SourceLoom and verify the version. Do not modify or delete my library data or original files; if the install fails or the version does not match, stop and explain how to recover.
```

> **Note**: to only check OS compatibility, your current version and checksum status, remove the download-and-install part at the end.

1. **Install.** Download `SourceLoom_<version>_x64-setup.exe` from the [SourceLoom Website](https://yangzz.online/SourceLoom/) or [GitHub Releases](https://github.com/JunyangLian/SourceLoom/releases/latest) and run it. Future upgrades can be checked and applied losslessly from Settings → Software Updates.
2. **Collect.** Drop files onto the desktop sprite, or open a library and choose Add files to file them directly.
3. **File.** In the Inbox, select the files you want, choose a library and click Add to library.
4. **Search & Agentic Answer.** Search in natural language to inspect cited passages, or click Agentic Answer for multi-step synthesis (a guided setup dialog opens automatically if no model is configured yet).
5. **Connect an agent.** Use the MCP setup below to generate a configuration for your client.

The installer targets Windows 10 and 11 (x64) and bundles the local core and offline OCR, so neither Python nor a database needs to be installed separately. It installs to `C:\Program Files\SourceLoom\` by default, and keeps its data in a single `data` folder inside the installation directory; changing the path in Settings automatically migrates existing files and database records. Upgrading keeps all data, and uninstalling does not delete the data directory.

## MCP access

SourceLoom ships a read-only MCP server that lets an agent search your material, read evidence and query tables. It reads the same database as the desktop app. It does not scan, parse or modify any file.

When running from source, print the client configuration from the `core` directory:

```powershell
python -m shiyuan.mcp_server --print-config
```

```json
{
  "mcpServers": {
    "shiyuan": {
      "command": "python",
      "args": ["-m", "shiyuan.mcp_server"],
      "cwd": "<path to the repository>\\core",
      "env": { "SHIYUAN_HOME": "<data directory>" }
    }
  }
}
```

In the actual output, `command` is the path to Python on your machine.

For an installed copy, the core lives at `binaries\shiyuan-core\shiyuan-core.exe` inside the installation directory and takes the `--mcp` argument. Use the executable path from your installation.

| Area | Tools |
| --- | --- |
| Search and evidence | `search_knowledge` · `search_assets` · `collect_evidence` · `get_evidence` |
| Knowledge packs | `get_knowledge_pack` · `submit_knowledge_candidate` (off by default, writes to the review queue only) |
| Documents and sections | `get_document_text` · `list_sections` · `get_section` |
| Topics and entities | `list_topics` · `get_topic` · `search_entities` · `get_entity` |
| Tables | `query_table` · `intersect_tables` |
| Families and versions | `get_document_family` · `list_document_families` · `compare_versions` · `get_related_documents` |
| Projects | `list_projects` · `get_project` |
| Status | `list_sources` · `get_source_status` · `knowledge_stats` |
| Resources | `shiyuan://sources` · `shiyuan://stats` |

Conventions to keep in mind:

- A token is bound to one project. Passing a different project ID returns an error.
- `weak=true` marks a weak lead, and `match=name` means only the file name or path matched. Read the document text before answering a factual question.
- An `is_latest_version` of `null` means the file carries no version label and must not be described as the latest version.
- Facts and evidence in a knowledge pack are separate. Keep the `atom_id` and `chunk_id` when citing, and remember that an empty `conflicts` list only means no conflict was detected.
- The server is read-only by default. Setting `SHIYUAN_MCP_ALLOW_WRITE=1` enables `submit_knowledge_candidate`, which still writes to the review queue only.

## Running from source

You need Windows 10 or 11, Python 3.10 or later and Node.js 20 or later. A Rust toolchain is only required to build the desktop shell. The database is an embedded PostgreSQL instance started by the core, so there is nothing to install separately.

```powershell
git clone https://github.com/JunyangLian/SourceLoom.git
cd SourceLoom

# 1. Start the local core (http://127.0.0.1:8737)
cd core
python -m pip install -r requirements.txt
python -m shiyuan

# 2. In a second terminal, start the desktop app
cd ..\desktop
npm install
npm run tauri dev
```

To view the interface in a browser instead, keep the core running, run `npm run dev` and open http://localhost:1420 . Features that rely on Tauri, such as the native folder picker, are unavailable there.

If the repository path contains characters outside ASCII, such as Chinese, the MinGW toolchain may fail to link with `cannot find ... .rlib`. Point `CARGO_TARGET_DIR` at an ASCII-only path:

```powershell
$env:CARGO_TARGET_DIR = "D:\cargo-target"
```

<details>
<summary><b>Environment variables</b></summary>

| Variable | Default | Purpose |
| --- | --- | --- |
| `SHIYUAN_HOME` | `data\` in the installation directory, or `%LOCALAPPDATA%\ShiyuanData` from source | Location of file copies, tokens, models and caches; takes precedence over the location saved in Settings |
| `SHIYUAN_DATABASE_URL` | Empty, meaning the embedded PostgreSQL | Switch to an external PostgreSQL server; the embedded instance is no longer started (`DATABASE_URL` also works) |
| `SHIYUAN_PG0_HOME` / `SHIYUAN_PG_PORT` | `%PROGRAMDATA%\ShiyuanPG` / `55432` | Data directory and port of the embedded PostgreSQL. The path must be ASCII-only, and the port listens on 127.0.0.1 only |
| `SHIYUAN_HOST` / `SHIYUAN_PORT` | `127.0.0.1` / `8737` | Listen address of the core HTTP server |
| `SHIYUAN_API_AUTH` | `1` | Set to `0` to disable token checks, for local debugging only |
| `SHIYUAN_WATCH` / `SHIYUAN_RECONCILE_SECONDS` | `1` / `600` | Whether file changes are watched live, and the interval in seconds between reconciliation passes |
| `SHIYUAN_ORIGIN_POLL_SECONDS` | `600` | Interval in seconds for checking source files for updates; `0` disables it |
| `SHIYUAN_DAILY_PARSE_BUDGET` / `SHIYUAN_DAILY_OCR_BUDGET` / `SHIYUAN_DAILY_KNOWLEDGE_BUDGET` | `500` / `200` / `200` | Daily limits for parsing, OCR and knowledge generation; `0` means unlimited |
| `SHIYUAN_MCP_TOOLSET` | `all` | Set to `essential` to expose only the five most common tools |
| `SHIYUAN_MCP_ALLOW_WRITE` | Off | Enable candidate knowledge submission, which writes to the review queue only |
| `SHIYUAN_TRANSLATION_INDEX_URL` | Argos model index | Download location of the translation models; can point to an internal mirror |
| `SHIYUAN_AGENT_MAX_SUB` / `SHIYUAN_AGENT_MAX_READS` / `SHIYUAN_AGENT_TIMEOUT` | `4` / `8` / `120` | Limits for agentic answers: sub-questions, passages read, and timeout in seconds |
| `SHIYUAN_PA_AGENT_LOOP` | `auto` | Personal Agent bounded tools-in-a-loop mode (`auto` / `on` / `off`) |
| `SHIYUAN_PGVECTOR` | `on` | Toggle pgvector `halfvec` HNSW dual-read (`off` falls back to legacy cache) |

</details>

<details>
<summary><b>Tests and packaging</b></summary>

```powershell
cd core; python -m pytest -q -m "not libreoffice"   # Run LibreOffice cases separately with -m libreoffice
python -B core/scripts/run_test_pyramid.py --tier all  # Tiered test pyramid (unit / ranking / pg_core)
cd desktop; npm test                               # Vitest
cd desktop; npm run build                          # Type check and frontend build
```

Building the installer takes two steps: build the onedir core with PyInstaller, then build the NSIS installer with Tauri.

```powershell
# 1. Core
cd core
python -m pip install pyinstaller
python -m PyInstaller shiyuan-core.spec --noconfirm
# Replace ..\desktop\src-tauri\binaries\shiyuan-core with the whole dist\shiyuan-core directory

# 2. Installer (an ASCII-only CARGO_TARGET_DIR is recommended)
cd ..\desktop
npm run tauri build
```

The installer is written to `<CARGO_TARGET_DIR>\release\bundle\nsis\SourceLoom_<version>_x64-setup.exe`.

</details>

## Data, storage and security

SourceLoom never modifies your original files. Its own data lives in two places: the database and the data directory.

- **Database**: an embedded PostgreSQL instance that listens on 127.0.0.1 only. It holds file assets, text chunks and the full-text index, vectors, document families, project relations and settings. `SHIYUAN_DATABASE_URL` switches to an external PostgreSQL server.
- **Data directory**: resolved in this order: the `SHIYUAN_HOME` environment variable, the location saved in Settings, `data\` inside the installation directory, then `%LOCALAPPDATA%\ShiyuanData`.

| Location | Contents |
| --- | --- |
| `%PROGRAMDATA%\ShiyuanPG` | Data of the embedded PostgreSQL instance |
| `<data directory>\inbox\`, `libraries\` | File copies kept for the inbox and for each library |
| `<data directory>\models\`, `cache\` | Translation models and layout-translation cache |
| `<data directory>\backups\`, `updates\` | Pre-upgrade backup snapshots and verified installers |
| `<data directory>\api-token` | Local access token, regenerated each time the core starts |

Security boundaries:

- Every `/api/*` request must carry a token, with the single exception of cross-origin preflights.
- Cross-origin access is limited to the local development port and the Tauri windows.
- Model keys are encrypted with Windows DPAPI before they are stored.
- External tokens are bound to a single project, can call read-only endpoints only, and can be revoked individually. Projects marked `local_only` are never issued an external token and are hard-blocked from cloud model egress across single-turn answers, multi-hop agent tools (`search_kb` / `recall_memory`), and remote-URL Ollama checks.
- Cloud redaction is opt-in (off by default to preserve semantic fidelity); when enabled it defaults to the zero-semantic-loss `strict_pii` preset (with optional `full_entity`) and wraps untrusted passages with randomized nonce boundaries to mitigate prompt injection.
- Linear-time query normalization and explicit length caps are enforced on HTTP and MCP entry points; if the core listens on a non-loopback address, token checks are enforced.

## Verification and benchmarks

| Item | Result | Conditions |
| --- | --- | --- |
| Retrieval baseline | R@1, R@5 and MRR all 1.000 | 120 synthetic documents with unique markers, 140 questions |
| Real-question regression set | Hit@1 0.574, Hit@10 0.877, MRR 0.675, P50 638 ms | 126 questions |
| Directory scan | 2.12 s for the first pass, about 943 files per second; 0.56 s for a repeat scan | 2,000 files |
| Search on a real library | Median latency 1.93 s, 1.97 s and 2.33 s | 13,012 assets and 382,678 chunks; project primary material, primary plus related material, then everything |
| pgvector 0.8.7 vector search | Recall@10 98.0%–99.3%, P50 2.24–2.90 ms, 0 MB Python vector RAM | 50,000 × 384-dim synthetic vectors, `halfvec` HNSW (legacy `int8` cache: P50 27.27 ms, 18.7 MB) |

A perfect score on synthetic data shows that the recall pipeline behaves as designed. It says little about real questions. The sources for each figure are [BREAKPOINT.md](docs/BREAKPOINT.md), [PHASE3_AUDIT.md](docs/audit/PHASE3_AUDIT.md) and [PROJECTS.md](docs/PROJECTS.md). Most combinations that involve a model are marked untested; the records are in [docs/benchmarks](docs/benchmarks).

## Known limitations

- **Windows only.** Key encryption, single-instance control and desktop window integration depend on Windows.
- **OCR keeps line coordinates only.** It does not reconstruct table structure or page layout, and there is no dedicated handwriting recognition.
- **No built-in generative model.** Agentic answers and layout-preserving translation require a local model (such as Ollama, vLLM or LM Studio) or an OpenAI-compatible service.
- **Deterministic knowledge covers what can be extracted**, such as numbers, definitions, DOIs and table header fields. Other conclusions still require reading the source.
- **Moving a file to another drive** is detected as one addition and one lost file. Creating, deleting or renaming a folder triggers a full rescan of that source.
- **Rule-based cloud redaction.** Cloud redaction is off by default. When enabled, `strict_pii` covers IDs, bank cards, phone numbers, emails, USCC, passports, API keys and local paths, while `full_entity` adds names and custom terms. Highly sensitive domain material should still live in `local_only` projects.
- **Family grouping relies on content similarity.** A version that differs too much may end up in a separate family, and families cannot be merged by hand yet.

## Roadmap

SourceLoom is evolving along **Personal Knowledge Base → Personal Context Engine → Personal Cognitive Engine → Personal Agent Infrastructure** (see [COGNITIVE_ENGINE_ROADMAP.md](docs/architecture/COGNITIVE_ENGINE_ROADMAP.md)):

- **Current baseline**: versioned database migrations, persistent PostgreSQL job queue, end-to-end privacy gate and automatic cloud redaction, prompt-injection boundaries, lossless dual-source in-app updates, Smart Search with document identity disambiguation, and on-demand LLM routing.
- **P0 Task Context Pack**: project scope, hard constraints, and minimal evidence context packs (`get_task_context`).
- **P1 Deliberative Knowledge**: on-demand claim extraction, provenance lineage, and conflict analysis separating support, freshness, novelty, and task applicability.
- **P2 Knowledge Evolution & Decision Review**: budgeted, privacy-aware verification, change tracking, and alerts for affected past decisions.
- **P3 Exploration & Decision Support**: historical, clean-room, and external candidate comparison with executable validation.
- **P4 Reflection & P5 Agent Infrastructure**: reusable experience boundaries and governed cognitive services for the desktop workbench and external MCP agents.

## Contributing

Please report problems and suggest improvements through an [Issue](https://github.com/JunyangLian/SourceLoom/issues) or a Pull Request.

| If you want to | Start at |
| --- | --- |
| Support another file format | `core/shiyuan/extractors.py` |
| Change search or ranking | `core/shiyuan/search.py`, `core/shiyuan/retrieval.py` |
| Add an MCP tool | `core/shiyuan/mcp_server.py` |
| Change or add a screen | `desktop/src/views/` |

Run the tests listed under Tests and packaging before you submit a change.

## Documentation

- [ARCHITECTURE_V013_ROADMAP.md](docs/ARCHITECTURE_V013_ROADMAP.md): v0.13 architecture slimming, unified verification, pgvector dual-read and test pyramid roadmap
- [PERSONAL_AGENT_NEXT_GEN_STRATEGY.md](docs/PERSONAL_AGENT_NEXT_GEN_STRATEGY.md): next-gen Personal Agent strategy and architecture benchmark
- [COGNITIVE_ENGINE_ROADMAP.md](docs/architecture/COGNITIVE_ENGINE_ROADMAP.md): technical vision, architecture and phased execution roadmap
- [V0_8_BASELINE_EVALUATION.md](docs/audit/V0_8_BASELINE_EVALUATION.md): code-level baseline evaluation of v0.8
- [PRD.md](docs/PRD.md): product requirements and design
- [INGESTION.md](docs/INGESTION.md): parsing and maintenance policy
- [PROJECTS.md](docs/PROJECTS.md): project knowledge spaces and measurements on a real library
- [BREAKPOINT.md](docs/BREAKPOINT.md): progress, verification results and known issues
- [benchmarks](docs/benchmarks), [audit](docs/audit), [research](docs/research): evaluation records, audits and research notes

<div align="center">

**拾源 / SourceLoom** — 原件不动，知识自来。

</div>
