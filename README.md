<div align="center">

<img src="docs/assets/sourceloom-wordmark.png" width="100%" alt="拾源 SourceLoom" />

**随手收集，立即解析，按需入库 —— 本地优先的个人知识工作台。**

[![Release](https://img.shields.io/github/v/release/JunyangLian/SourceLoom)](https://github.com/JunyangLian/SourceLoom/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/JunyangLian/SourceLoom/total)](https://github.com/JunyangLian/SourceLoom/releases)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![Version](https://img.shields.io/badge/version-0.6.0-005E9B)
![Local-first](https://img.shields.io/badge/local--first-offline%20ready-2ea44f)

[下载安装包](https://github.com/JunyangLian/SourceLoom/releases/latest) · [五分钟上手](#五分钟上手) · [核心能力](#核心能力) · [架构](#架构与数据流) · [MCP 接入](#外部-agent-接入mcp) · [源码运行](#源码运行)

</div>

---

## 为什么是拾源

拾源不要求你先整理出一个库，也不把内容重抄成笔记。它的工作方式是 **随手收集 → 立即解析 → 按需入库 → 自然语言检索**：

- 把文件拖到桌面**小精灵**或**收件箱**，拾源保存副本并**立即提取正文**（图片/扫描件按需 OCR），原件不动；
- 只有你勾选并「加入知识库」的资料，才会进入检索、项目检索与 MCP；
- 解析、索引与检索都在本地完成，模型增强需要你显式开启。

它既支持「随手收集」——拖进来就解析；也支持「主动筛选」——勾选后才入库。文件不会自动变成知识：先收集、再解析、由你决定是否入库，最后才进入检索与知识包。

名字来自两件事：**Source**——始终追溯原始来源与原件位置；**Loom**——把散落在各处的资料织成一张可检索的网。

它不是网盘，不是笔记软件，也不是只会聊天的机器人。

> 从 v0.2.0 起引入**项目知识空间**：文件仍是全局资产，项目只是逻辑工作上下文。同一篇论文可同时属于多个项目，但底层只解析一次、只切一份 Chunk、只生成一套向量。

| 设计原则 | 含义 |
| --- | --- |
| **原件不动** | 收件箱 / 知识库保存副本，不移动、不改名原件 |
| **放入才入库** | 未勾选的文件只解析不检索；加入知识库后才进入检索 / 项目 / MCP |
| **不默认联网** | 确定性知识引擎离线可用；本地 / 云端模型都需显式开启 |

## 五分钟上手

1. **安装**：下载 `SourceLoom_x.y.z_x64-setup.exe` 并安装，自带 Python 核心与 OCR 模型，无需另装依赖。
2. **收集**：把文件拖到桌面上的**小精灵**（或收件箱），拾源保存副本并**立即解析正文**（图片 / 扫描件按需 OCR）。
3. **入库**：在收件箱勾选需要的文件，选择目标知识库，点「加入知识库」；此后它们才进入检索。
4. **检索**：在「检索」页输入自然语言问题，查看知识包中的事实、原文陈述与证据是否落在正确的文件。
5. **给 Agent 用**：在项目中创建只读令牌，把生成的 MCP 配置贴进 Trae / Codex / Claude Code。

## 界面与模块

| 模块 | 一句话 |
| --- | --- |
| **检索** | 全文 / 路径 / 正文三路召回，返回可回溯的证据与知识包 |
| **知识库** | 放入、解析、预览、版本与文档家族管理；库内可处理疑似重复与来源文件更新，失败文件行内重试 |
| **收件箱** | 等待处理的资料 + 入库记录；拖入即解析，勾选后才进入检索 |
| **脱敏** | 姓名 / 证件 / 公司名替换为【姓名1】等占位符，附带 Agent 提示词与一键还原 |
| **翻译** | 本地中英互译，保留 Markdown 结构与占位符；模型按需下载 |
| **小精灵** | 桌面悬浮收集入口：显示/隐藏、位置管理 |
| **设置** | OCR、模型、向量、自动解析节奏、数据存储位置 |

## 核心能力

### 收集：小精灵 · 最近收集 · 收件箱

- **桌面小精灵**：固定 196×210 的透明置顶悬浮窗，把文件拖上去即复制到本地收件箱；支持剪贴板粘贴文本、图片或文件。
- **最近收集面板**：独立窗口展示最近 3 天收集的文件，**面板本身也能直接接收拖放**。
- **拖入即解析**：文件进入收件箱后立即在后台提取正文（图片/扫描件按需 OCR），无需等“入库”。
- **手动入库**：勾选文件并选择知识库后才进入检索、项目检索与 MCP；未勾选的文件只做解析，不会被搜到。
- **入库记录**：每次入库都留下记录，成功/失败**以解析结果为准**（解析成功=入库成功，失败/空=入库失败），处理中会自动刷新。
- **切屏自愈**：从小精灵位置到窗口尺寸，显示器/DPI 变化后会自动收回可见区域并恢复固定尺寸。

### 索引与解析

- 收件箱与知识库中的文件自动登记，记录文件名、路径、大小、修改时间与稳定文件 ID，支持增量对账与重扫。
- 实时监听（1.5s 去抖 + 10s 封顶），同盘移动/改名沿用同一 `asset_id`；周期对账兜住休眠与事件丢失。
- **支持显式格式清单**：TXT / MD / RST / 配置与源码、CSV / TSV、DOCX、PPTX、PDF 文本层、XLSX（值 + 公式）、
  旧版 Office 与开放文档（DOC / PPT / XLS / ODT / RTF / ODS / ODP，经 LibreOffice）、EML / MSG / MBOX、DXF；
  音视频只取元数据；超过 64MB 的纯文本按前 8MB 头部采样。
- 未知后缀一律「仅登记」，不按内容猜格式；压缩包（ZIP / 7Z / RAR）默认只登记、不解压，可在盘点策略改为标准解析。
- 解析结果区分「待解析 / 仅登记 / 暂不支持」，策略性跳过不会显示成处理积压。
- 应用内直接**预览提取正文**（按页 / 工作表拼接，去掉分块重叠），不依赖系统文件关联。
- **表格保留 Markdown**：DOCX / PPTX / XLSX 中的表格输出为带表头与分隔行的 GitHub 风格表格。
- **OCR 双引擎**：默认随包 PP-OCRv6 small（精度优先，超高图片自动分带识别，离线），可切换 Windows 本机 OCR；结果带页码与行坐标。

### 检索与知识包

- **三路召回**：文件夹路径 + 文件名 + 正文；目录层级越深权重越高，通用目录词（实验/数据/报告）不单独构成证据。
- **查询理解**：剥离疑问词与口水词，中文 2/3-gram 展开，内置科研同义词（样本数 ↔ 样本量）。
- 问题中点名数据源（「实验记录里…」）时，检索自动限定在该数据源内，避免跨库抢答。
- **动态证据选择**：先跨家族取样保证覆盖面，再补同家族细节；与已选片段高度重合的内容直接跳过。
- **Knowledge Pack**：一次检索返回正式知识（facts）、原文陈述、原文证据、关联实体/主题/文档、冲突与缺失证据；未实现字段返回空数组，不伪造结论。
- **确定性知识引擎**：从正文抽取数值、定义、DOI 与表头字段，经引文逐字校验、单位校验、`content_hash` 去重后进入 `active`；模型/Agent 提交只进入 `pending_review`。
- **三模式智能增强（可选）**：软件本身 / 软件 + 本地模型 / 软件 + 外部大模型；未配置模型时知识引擎照常工作。

### 文档家族与版本

- 同一知识的多版本自动归并为家族，家族 ID 基于成员哈希，重建后引用不失效。
- 按**内容段落**去重而非按文件：重复段落合并展示并保留全部来源，各版本独有或修改过的段落仍在。
- **版本新旧可判断**：`终稿/定稿`（带序号按序号，`终稿 10 > 终稿 9`）高于数字版本；数字版本按数字段比较（`0.13 > 0.9 > 0.8`），再往下是 `修订`、`初稿`、`副本`；`最新` 只是命名，不等于真正的最后修改。
- 没有版本标签的家族只是重复副本：`is_latest_version` 返回 `null`，不冒充“最新版本”。
- 版本差异视图：共享 / 仅左 / 仅右 / 近似修改（SimHash 预筛 + 序列相似度），可对比 `v0.12 → v0.13`。
- **文件更新**：复制入库时记录文件在你磁盘上的原始路径；源文件被修改后，在所属知识库的「文件更新」页签提醒。可选择「使用新版本」（旧版留在版本历史）、「两份都保留」（另存为 `原名 (更新版)`）或「保持旧版」。点击「查看差异」时才只读解析源文件，确认前库内副本不变；同目录改名通过文件 ID 找回，跨目录移动暂不支持。
- **疑似重复**：按知识库独立检查，只比较本库文件；「只保留一份」只删除拾源保存的副本，你的原始文件不受影响。
- **解析失败**：知识库文件列表直接显示失败原因并提供「重试」，不占每日解析预算。

### 脱敏与本地翻译

- **脱敏**：内置身份证（GB 11643 校验位 + 省份码）、手机号、邮箱、银行卡（Luhn + 常见卡组织 BIN，跳过 DOI 与小数）、统一社会信用代码（GB 32100 校验位 + 登记前缀）、护照、车牌与姓名识别；校验不过的数字不会被替换。邮箱会忽略 SSH 克隆地址与 example 示例域名。姓名支持「标准 / 保守 / 仅词库」三档：标准档在标签、称谓之外，用 jieba 人名词性 + 常用名字用字与词频过滤（避免把「罗非鱼 / 白名单 / 许可 / 宁德时代 / 元素 / 荣耀」当成姓名），并要求 OOV 人名出现在「我叫 / 张三说」等人称语境；独立姓名行只在简历语境（电话 / 邮箱 / 求职 / 学历附近）成立。
- **自定义词库**：维护公司全称、缩写、项目名等难检测词条；纯英文默认忽略大小写并要求词边界，长词优先匹配。
- **占位符与还原**：同一原文值复用同一占位符（如 `【姓名1】`），映射表只保存在本机数据库；页面同时生成给 Agent 的提示词，要求原样保留占位符。把 Agent 回复贴回来即可一键还原，括号被模型去掉或中间多了空格也能匹配。
- **本地翻译**：基于 CTranslate2 + OPUS-MT 中英互译（CPU int8，离线），模型按需下载到 `<数据目录>\models\translation\<方向>`；翻译时跳过代码块与 frontmatter，保护行内代码、URL、表格竖线与【占位符】。已配置生成模型时可切换为高质量后端。文件预览里的「提取正文」也可以直接点「翻译为中文」查看中文译文。
- **模型下载**：默认从 Argos 模型目录获取 CTranslate2 格式的模型包；离线机器可把 `model.bin`、`source.spm`、`target.spm` 手动放进上述目录。模型许可证以各自上游（OPUS-MT，CC-BY-4.0）为准。

### 项目知识空间

- 项目不是文件夹：可关联一个或多个本地文件夹、其他项目的部分资料、分散文件与全局公共资料。
- **全局项目**自动包含数据页录入的所有文件夹；子项目按需「从全局项目拉取」，不复制、不重扫。
- 三种关系：主资料（默认优先检索）、关联资料（扩展检索）、排除资料（仅本项目不参与）。
- 一个文件可属于多个项目；项目关系不复制资产，也不重复解析、切块、生成向量或摘要。
- 检索三档：项目主资料 → 项目 + 关联 → 全局；证据不足时按确定性规则逐级扩展。
- 隐私策略：`external_allowed` / `local_only`，后者同时拒绝 MCP 与 HTTP 外部令牌。

### 外部接口与运维

- 每个项目可创建独立**只读令牌**（MCP / HTTP），Agent 只能读取该令牌绑定的项目；换 `project_id` 直接报错。
- 内置只读 MCP 服务，直接读取同一个 PostgreSQL 库，不扫描、不解析、不改原件。
- 删除项目会一并撤销其外部令牌；`local_only` 项目不产生任何外部入口。
- 任务账本与失败重试、每日解析 / OCR 预算、低质量文本自动复核、一键重建索引与清理缓存。

<details>
<summary><b>检索是怎么打分的（点击展开）</b></summary>

1. **查询理解**：去掉疑问结构与口水词，按「的」切词，剥句尾方位词，展开同义词。
2. **项目范围**：Project 只查主资料；证据不足时扩展关联资料，再不足才进入全局；排除资料只影响当前项目。
3. **路径召回**：按数据源内相对路径打分（根目录名不参与），文件夹按深度加权，文件名权重更高。
4. **正文召回**：PostgreSQL `tsvector`（应用层 jieba 分词）+ 两字词 LIKE 兜底；项目范围用 `VALUES` CTE 下推到 SQL，先限定资产再取候选。
5. **版本判断**：家族按 `0.13 > 0.9`、`终稿 > 修订版 > 初稿` 标记最新版本；默认优先最新稿，明确问「历史 / v0.12」时保留对应版本。
6. **证据门槛**：按「最大词」计，避免 `创新 / 新点 / 创新点` 这类 gram 膨胀误杀；纯通用目录词不构成证据。
7. **选择与去重**：先每家族取一条凑够覆盖面，再补同家族第二条；4-gram 重合度 ≥ 0.88 的片段跳过；同一资产只返回一次。
8. **排序**：`追问词命中 × 120 + 最大词命中 × 10 + min(路径分, 300)`；主资料、最新版本与成稿路径额外加权。
9. **知识与证据分离**：检索片段用于召回；Knowledge Pack 再叠加确定性命中的知识原子，`facts` 与 `source_statements` 各自带 `atom_id` / `chunk_id`。

</details>

## 架构与数据流

```
core/                 Knowledge Core（Python + FastAPI + PostgreSQL）
  shiyuan/            scanner · watcher · ingest · extractors · ocr · indexer
                      knowledge_atoms · knowledge_pack · intelligence · evidence
                      projects · query · retrieval · families · entities · topics
                      ingest_records · external · mcp_server · inventory · api
  tests/              扫描 / 监听 / 检索 / 知识原子 / OCR / 家族 / 召回 / 项目 / 外部接口 / 安全 / 基准
desktop/              Tauri v2 + React + TypeScript
  src/                检索 · 知识库 · 收件箱 · 脱敏 · 翻译 · 小精灵 · 设置
  src-tauri/          Rust 外壳（dialog / opener / shell，托管核心进程）
docs/                 PRD、项目知识空间、解析说明、开发断点与基准
```

**数据流**：`扫描 → 解析/OCR → 正文分块 → 路径索引 + FTS + 家族归并 → 项目范围过滤 → 检索 → 证据 → 知识原子 / 知识包`。
项目层只维护 `project_sources` / `project_assets` 两张关系表，不进入解析与向量生成链路。

## 下载与安装

到 [Releases](https://github.com/JunyangLian/SourceLoom/releases/latest) 下载 `SourceLoom_x.y.z_x64-setup.exe`。

- 系统：Windows 10 / 11（x64）
- 安装目录：`C:\Program Files\SourceLoom\`（perMachine）
- 数据目录：默认 `%LOCALAPPDATA%\ShiyuanData\`；若安装目录可写则优先使用 `<安装目录>\data\`
- 安装版启动时自动拉起核心进程，窗口关闭时结束；若 8737 端口已有核心在跑则直接复用
- 安装包自带 Python 核心与 OCR 模型，无需另装 Python 或数据库

## 数据与存储

主库使用**内嵌 PostgreSQL（pg0，随核心一起分发）**（全文检索为 `tsvector`，中文由应用层 jieba 分词）；收件箱/知识库的文件副本、访问令牌与日志写入应用自有目录，**原文件目录只读**。

**数据库连接**：默认由核心自动启动内嵌 pg0（数据目录 `C:\ProgramData\ShiyuanPG`，必须是纯 ASCII 路径；端口 `55432`，仅监听 127.0.0.1），连接串写入数据目录的 `pg0-uri`；如需改用外部 PostgreSQL，设置 `SHIYUAN_DATABASE_URL` 即可（设置后不再启动 pg0）。首次启动自动建表。

**文件目录解析优先级：**

1. `SHIYUAN_HOME` 环境变量（最高优先级，适合把副本放到另一块盘）
2. 设置页保存的数据位置指针：`%LOCALAPPDATA%\ShiyuanData\data-location.txt`
3. 安装版：`<安装目录>\data\`；该目录不可写时自动回退 `%LOCALAPPDATA%\ShiyuanData\`
4. 源码运行：`%LOCALAPPDATA%\ShiyuanData\`

| 位置 | 内容 |
| --- | --- |
| 内嵌 PostgreSQL (pg0) | 文件资产、正文分块与 `tsvector`、向量、文档家族、项目关系、入库记录与全部设置（数据目录 `C:\ProgramData\ShiyuanPG`，运行记录 `pg0-uri`） |
| `api-token` | 本机进程级访问令牌（核心每次启动重写，桌面端与 MCP 都读这里） |
| `core.log` | 核心运行日志 |
| `inbox\` | 收件箱里的文件副本 |
| `libraries\<id>\` | 各知识库保存的文件副本 |
| `evals\` | 本地评测集（放进去才会用到） |

> **备份 / 迁移**：数据库用 `pg_dump` / `pg_restore`；`inbox\`、`libraries\` 与 `api-token` 可直接复制。
> **命名与兼容**：英文名是 SourceLoom，但为不破坏已有命令行与 MCP 配置，内部仍沿用 `shiyuan`：核心 `shiyuan-core.exe`、MCP 服务名 `shiyuan-mcp`（源码数据目录仍叫 `ShiyuanData`）。

## 源码运行

前置：Windows 10/11、Node 20+、Python 3.10+、Rust 1.80+（仅桌面壳需要）。核心自带内嵌 PostgreSQL（pg0），无需另装数据库。

```powershell
# 1. 本地核心（默认 http://127.0.0.1:8737）
cd core
python -m pip install -r requirements.txt
# 如需连接外部 PostgreSQL，取消下一行并填入连接串（否则自动启动内嵌 pg0）
# $env:SHIYUAN_DATABASE_URL = "postgresql://postgres:<密码>@127.0.0.1:5432/shiyuan"
python -m shiyuan

# 2. 另开终端启动桌面端
cd ..\desktop
npm install
npm run tauri dev
```

只看界面可用浏览器模式：`cd desktop; npm run dev` 后打开 http://localhost:1420
（浏览器无法调用系统目录选择框，会退化为手动输入路径）。

常用环境变量：

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `SHIYUAN_DATABASE_URL` | 空（使用内嵌 pg0） | 外部 PostgreSQL 连接串；设置后不再启动 pg0（也可用 `DATABASE_URL`） |
| `SHIYUAN_PG0_HOME` | `%PROGRAMDATA%\ShiyuanPG` | 内嵌 pg0 的数据/安装目录；必须是纯 ASCII 路径 |
| `SHIYUAN_PG_PORT` | `55432` | 内嵌 pg0 的监听端口（仅 127.0.0.1） |
| `SHIYUAN_DATABASE_SCHEMA` | 空（公共 schema） | 测试用：把连接限定到独立 schema |
| `SHIYUAN_HOME` | 安装目录 `data\`（源码为 `%LOCALAPPDATA%\ShiyuanData`） | 收件箱/知识库副本、令牌与日志位置（数据库在内嵌 pg0） |
| `SHIYUAN_WATCH` | `1` | 设为 `0` 关闭实时监听，只保留手动扫描 |
| `SHIYUAN_RECONCILE_SECONDS` | `600` | 周期对账间隔（最小 30 秒） |
| `SHIYUAN_ORIGIN_POLL_SECONDS` | `600` | 来源文件更新检测间隔（最小 60 秒，`0` 关闭；关掉 `SHIYUAN_WATCH` 时也不启动） |
| `SHIYUAN_TRANSLATION_INDEX_URL` | Argos 官方索引 | 翻译模型索引地址；离线环境可指向内网镜像 |
| `SHIYUAN_TRANSLATION_PACKAGE_ZH_EN` | 空 | 直接指定中→英模型包（`.argosmodel`）的下载地址 |
| `SHIYUAN_TRANSLATION_PACKAGE_EN_ZH` | 空 | 直接指定英→中模型包的下载地址 |
| `SHIYUAN_DAILY_PARSE_BUDGET` | `500` | 每日正文解析文件数上限，`0` 为不限 |
| `SHIYUAN_DAILY_OCR_BUDGET` | `200` | 每日 OCR 文件数上限，`0` 为不限 |
| `SHIYUAN_KNOWLEDGE_TIMEOUT` | `60` | 知识抽取/编译单次模型调用超时秒数 |

## 外部 Agent 接入（MCP）

```powershell
cd core
python -m shiyuan.mcp_server                 # stdio 模式
python -m shiyuan.mcp_server --print-config  # 打印客户端配置
```

安装版核心以 onedir 随包分发，位于安装目录的 `binaries\shiyuan-core\` 下：

```json
{
  "mcpServers": {
    "shiyuan": {
      "command": "C:\\Users\\<你>\\AppData\\Local\\SourceLoom\\binaries\\shiyuan-core\\shiyuan-core.exe",
      "args": ["--mcp"]
    }
  }
}
```

> 项目页的「外部接口」会按实际安装位置生成配置，并可直接测试连通性。

| 分类 | 工具 |
| --- | --- |
| 项目 | `list_projects` · `get_project` |
| 检索与证据 | `search_assets` · `search_knowledge` · `collect_evidence` · `get_evidence` |
| 知识包 | `get_knowledge_pack` · `submit_knowledge_candidate`（默认关闭，只进待审池） |
| 文档与版本 | `get_document_text` · `get_document_family` · `list_document_families` · `get_related_documents` · `compare_versions` |
| 表格 | `query_table` |
| 状态 | `get_source_status` · `list_sources` · `knowledge_stats` |
| 资源 | `shiyuan://sources` · `shiyuan://stats` |

使用约定（也写进了 MCP `instructions`）：

- 令牌绑定项目：普通项目固定 `expanded`，不能切到全局；传入其他 `project_id` 会报错。
- `weak=true` 只是弱线索；`match=name` 只说明文件名/路径命中，事实问题要读正文。
- `is_latest_version=null` 表示该文件没有版本标签（普通副本），不能描述成“最新版本”。
- 知识包的 `facts` 与 `evidence` 分离；引用时保留 `atom_id` 与 `chunk_id`，空 `conflicts` 只表示“未检测到”。
- 默认只读；`SHIYUAN_MCP_ALLOW_WRITE=1` 才开放候选知识提交，且只能进入 `pending_review`。
- 工具档位：`SHIYUAN_MCP_TOOLSET=essential` 只暴露检索、证据、表格与知识包 5 个常用工具。

## 本机安全边界

- **API 令牌**：核心启动生成进程级令牌写入 `api-token`，除 OPTIONS 预检外所有 `/api/*` 需携带。
- **CORS**：只允许 `localhost:1420` 与 Tauri 来源。
- **密钥加密**：知识增强 / Embedding 的 Key 用 Windows DPAPI 加密（`dpapi:v1:`）写入 PostgreSQL，旧明文自动迁移。
- **外部连接**：每个 Agent 独立令牌（`syext_`），绑定一个项目、可单独撤销；HTTP 令牌只放行只读接口，不开放任何写接口。
- `SHIYUAN_API_AUTH=0` 仅用于测试排障，不要长期关闭。

<details>
<summary><b>打包安装包（PyInstaller sidecar + Tauri NSIS，点击展开）</b></summary>

```powershell
# 1. 生成核心目录（onedir；需 pip install pyinstaller）
cd core
$root = Split-Path (Get-Location) -Parent
$env:TMP = Join-Path $root ".tmp\tmp"
$env:TEMP = $env:TMP
$env:PYINSTALLER_CONFIG_DIR = Join-Path $root ".tmp\pyinstaller"
New-Item -ItemType Directory -Path $env:TMP, $env:PYINSTALLER_CONFIG_DIR -Force | Out-Null
python -m PyInstaller shiyuan-core.spec --noconfirm
# 目标目录必须整体替换，直接 Copy-Item 到已存在目录会多套一层 shiyuan-core\
if (Test-Path ..\desktop\src-tauri\binaries\shiyuan-core) {
  Remove-Item -Recurse -Force ..\desktop\src-tauri\binaries\shiyuan-core
}
Copy-Item .\dist\shiyuan-core ..\desktop\src-tauri\binaries\shiyuan-core -Recurse -Force

# 2. 构建 NSIS 安装包（建议把 CARGO_TARGET_DIR 指到纯 ASCII 路径）
$env:CARGO_TARGET_DIR="D:\cargo-target"
cd ..\desktop
npm run tauri build
```

产物：`D:\cargo-target\release\bundle\nsis\SourceLoom_<版本>_x64-setup.exe`。
核心以 onedir 目录随安装包分发（`tauri.conf.json` 的 `bundle.resources`），Rust 外壳从资源目录拉起
`binaries\shiyuan-core\shiyuan-core.exe`。`desktop/src-tauri/binaries/` 是构建产物，不入库。

**Windows + MinGW 注意**：仓库路径含中文时 `ld.exe` 会按 GBK 解析 UTF-8 路径并报 `cannot find ... .rlib`，
把 `CARGO_TARGET_DIR` 指到纯 ASCII 路径即可；`crate-type` 只保留 `rlib`（MinGW 链接 `cdylib` 会报错）。

</details>

## 验证与基准

```powershell
cd core; python -m pytest -q -m "not libreoffice"   # LibreOffice 相关用例用 -m libreoffice 单独跑
cd desktop; npm test                                 # Vitest + jsdom
cd desktop; npm run build                            # tsc --noEmit + vite build
cd desktop/src-tauri; cargo check                    # 先设置 CARGO_TARGET_DIR
```

- 检索基线（120 篇 / 140 题）：R@1 = 1.000、R@5 = 1.000、MRR = 1.000（合成唯一标记语料）。
- 扫描基线：2000 个文件首次扫描约 2.1s（约 940 files/s），二次对账约 0.56s。
- 真实库（13,012 资产 / 382,678 chunk）：Project / Expanded / Global 三档检索中位约 1.9 / 2.0 / 2.3 秒。
- 三模式与知识飞轮评测见 [docs/benchmarks](docs/benchmarks)（未配置模型的组合标记为 untested）。

## 已知限制

- **OCR 只保留行坐标**，不还原表格结构与版面，没有手写专项。
- **不内置本地大模型**：Ollama 需自行安装；语义检索依赖外部 Embedding 服务，未使用 ANN。
- **确定性知识只覆盖可抽取句式**：数值、定义、DOI、表头字段之外的结论仍需读原文；抽取不到就返回缺口。
- **跨盘移动**识别为「新增 + 失联」，不做自动合并；网络盘 / SMB 监听可靠性主要依赖周期对账。
- **新建 / 删除 / 改名文件夹**会触发整源重扫，大目录会明显变慢；短词（<3 字符）走 LIKE 扫描。
- **不做表格汇总**：合计 / 平均 / 总额这类问题只定位表格与字段，不会真的计算。
- **压缩包默认不解压**；纯文本超过 64MB 只采样前 8MB，PDF/PPTX 超过 64MB 跳过。
- **全局项目是虚拟的**：不写成员表，不能在全局项目里单独排除文件；排除请在子项目里做。
- **Local-only 目前只约束外部出口**：字段级脱敏与完整 Privacy Gateway 尚未实现。
- **家族自动归并**：同一论文若前后版本标题与结构变化过大，可能被拆成两个家族，暂不支持手动合并。

## 文档

- [docs/PRD.md](docs/PRD.md) — 产品需求与设计
- [docs/PROJECTS.md](docs/PROJECTS.md) — 项目知识空间、范围检索、API / MCP 与迁移
- [docs/INGESTION.md](docs/INGESTION.md) — 解析与 OCR 策略
- [docs/BREAKPOINT.md](docs/BREAKPOINT.md) — 开发断点与已知问题
- [docs/benchmarks/](docs/benchmarks) — 检索、三模式、Knowledge Pack、证据核验等评测
- [docs/research/](docs/research) — 架构调研、迁移、存储与增量维护记录
- [docs/V0_6_SUMMARY.md](docs/V0_6_SUMMARY.md) · [docs/V0_7_SUMMARY.md](docs/V0_7_SUMMARY.md) — 版本总结
- [docs/EVAL_DEEP_20261206.md](docs/EVAL_DEEP_20261206.md) · [docs/EVAL_ACCEPTANCE_20261206.md](docs/EVAL_ACCEPTANCE_20261206.md) — 评测与验收

<div align="center">

**拾源 / SourceLoom** — 原件不动，知识自来。

</div>
