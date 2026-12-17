# SourceLoom · Personal Agent（Beta）开发与验收说明

**交付对象**　Antigravity（反重力）开发 Agent

**基线日期**　2026-12-16　　**本次里程碑**　Beta 2 · 跨次任务接续与依据复核

**工作目录**　`D:\1_yanjiusheng\实习项目\拾源`　　**应用版本**　0.9.0　　**文档性质**　开发任务书，未实现部分按下文标明

> **给执行 Agent 的指令**
>
> 请直接在上述现有工作区完成第 2 至 11 节的 Beta 2。先复核代码与旧数据契约，保存基线测试结果，再按第 9 节分批实现、联调、修复和复测。只提交方案、静态页面或模拟数据不算完成。保留其他人的改动。所有新业务功能只在 Personal Agent（Beta）内提供，现有检索、智能检索、知识库、收件箱、小精灵及原有任务工具保持可独立使用。
>
> 本轮完成一个可重复使用的工作流程。今天保存两条依据和一项下一步，明天重启，能恢复任务，准确指出哪份资料发生变化，允许用户核对、替换或保留原引用，并生成一份能交给别人继续工作的 Markdown。请使用所附测试数据完成这个场景。真实数据不可用时照常用隔离库推进。仅在确有依赖、权限或产品取舍无法自行解决时列出阻塞。第 12 节为后续设计，勿一并扩建。
>
> 最终按第 13 节交付。本文中的新增 API、表、组件和验收目标均为拟定设计；仓库中已经存在的能力见第 1 节。实现过程中若需调整内部命名，保持对外行为一致，并在交付报告中记下理由。

**快速入口**　[当前 Beta 说明](architecture/PERSONAL_AGENT_BETA.md) · [原认知路线图](architecture/COGNITIVE_ENGINE_ROADMAP.md) · [原任务工具](architecture/task_memory_v0_9.md) · [智能检索](architecture/smart_search_v0_9.md) · [16 个验收案例及文档素材](fixtures/personal_agent_beta2_cases.json)

---

## 1. 接手前核对工程

### 1.1 工作区和已有能力

编写时 HEAD 为 `cc22a68`，Beta 1 入口相关的 `App.tsx`、`App.test.tsx`、`Icon.tsx` 有未提交改动，`desktop/src/personal-agent/`、Beta 说明及截图尚未跟踪。**只取 Git 提交会缺少上一轮成果。** 先执行第 10 节预检，确认目录存在。若工作区已更新，以实际最新代码为准，逐项对照，避免重复实现。不要覆盖原始改动、清理未跟踪文件或动 `promo-video/`、`website/`。

| 已有位置 | 接手时必须理解的行为 |
| --- | --- |
| [App.tsx](../desktop/src/App.tsx) · [Entry.tsx](../desktop/src/personal-agent/Entry.tsx) | 入口在小精灵与设置之间。`?view=personal-agent` 直达。首次访问懒加载，访问过的页面隐藏保活。保留异常边界与导航折叠。 |
| [Workspace.tsx](../desktop/src/personal-agent/Workspace.tsx) · [brief.ts](../desktop/src/personal-agent/brief.ts) | 当前只有一份本机文字草稿。用户点击查找才取原文，用当次 `n` 勾选，预览或复制 Markdown。重启后原文勾选会丢失。 |
| [现有 Beta 测试](../desktop/src/personal-agent/Workspace.test.tsx) | 覆盖手选摘录、恢复草稿、范围不可用、离线和失败重试。保留这些行为。 |
| [api.ts](../desktop/src/api.ts) · [DocumentPreviewModal.tsx](../desktop/src/views/DocumentPreviewModal.tsx) | 复用桌面令牌、请求超时、401 刷新、库列表和原文预览。现有预览可接收 `focus.page/sheet/snippet/match`。 |
| [task_context.py](../core/shiyuan/task_context.py) | `task_context.build(conn, TaskRequest(...))` 是只读本地检索。按目标与关键词取候选，最多 8 段、单文件最多 2 段，默认 4,000 字符。返回 `evidence / coverage / missing_evidence / stale_warnings`，有召回和篇幅限制。 |
| [task_memory.py](../core/shiyuan/task_memory.py) | 参考其范围检查、引用复核、行锁和修订号。原系统把记录放在 `task_contexts / task_decisions`，与检索页、MCP 有既有语义。不得把 Beta 任务写进这些表。 |
| [api.py](../core/shiyuan/api.py) · [db.py](../core/shiyuan/db.py) · [迁移注册](../core/shiyuan/migrations/__init__.py) | FastAPI + PostgreSQL，现有 `SCHEMA_VERSION = 11`，迁移 9、10、11 已注册。连接为 autocommit，`with conn:` 才是事务。 |
| [versioning.py](../core/shiyuan/versioning.py) · [store.py](../core/shiyuan/store.py) | 复用现有文件、版本、来源及候选更新状态。只读，不能从 Beta 调用确认更新、移除或替换原件。 |

![当前 Beta 1 工作区，作为视觉和交互基线](assets/personal-agent-beta.png)

### 1.2 产品分工

| 用户的问题 | 负责入口 | 本轮边界 |
| --- | --- | --- |
| 哪个文件写过这句话？ | 检索 | 不改召回、排序和入口 |
| 哪些文档同时满足这些复杂条件？ | 智能检索 | 不改变模型策略，不产生额外检索会话 |
| 哪些文件入库、哪个版本被采用？ | 知识库 | 仍由原工作流决定 |
| 上次工作到了哪里，今天有什么需要重新确认？ | Personal Agent（Beta） | 负责任务、用户进度、依据和交接，所有新增入口留在该页 |

旧路线图的证据溯源、低打扰、用户确认、按需读取继续有效。暂缓全天监听、联网巡检、全库抽取、长期画像、自动执行和跨 Agent 调度。此次无需 API Key，不调用模型，不训练小模型。不要为展示“智能”而生成虚假的结论。

## 2. 本轮验收目标和用户故事

### 2.1 核心故事

第一天，用户在“项目资料”库创建“比较项目验收要求”。勾选采购合同中的“连续运行 72 小时”和执行方案中的“交付清单”，写下进度与下一步，点击保存。随后新建另一个科研任务。关闭应用并重启。

第二天，合同已有确认采用的新版，要求变成 96 小时。用户打开原任务，依然看见昨天写下的进度、下一步以及两个原始引用。其中执行方案显示“版本未变”，合同显示“版本已变，需复核”。系统展示旧引用的文件名、版本和位置，只有确实能读取时才展示相应原文。用户选中新版段落，确认替换并保存。此次交接稿只引用当前用户选择的新摘录；昨天的保存记录仍指向旧版本。

如果用户把知识库移除，任务笔记仍能打开。不能查找同名的其他库文件来顶替原依据。用户可以复制纯笔记，或明确选择新范围另建任务。

### 2.2 最低可交付范围

- 多任务并存，列表、按目标过滤、新建、保存、重开、继续修改、查看历史、删除。每次明确保存形成一个不可变检查点；打开不产生检查点。
- 保存用户选择的引用身份，重新打开时按原范围重验。区分仍有效、待采用更新、版本变化、已不可用。保留用户主动选择权。
- 选取或替换原文、核对关键字缺口、查看原文、交接预览、复制 Markdown。原有单草稿能继续编辑，保存失败不丢字。
- 支持同时打开两个窗口或异步请求乱序返回的情况，显式提示过期写入。原导航和其他功能不依赖 Beta 能否启动。
- 交付真实 PostgreSQL 测试、前端交互测试、应用联调、升级验证和复跑说明。不得让只有模拟接口的页面充当完成品。

### 2.3 不在本轮做

不自动生成决定、不给文档打真假分、不自动替用户采纳版本。不迁移已有检索任务，不新增全局设置、MCP 工具或后台服务。不直接接管文件系统或桌面操作。不自动发布、修改发行版本或安装到用户日常环境。产品版本号与 Beta 阶段号独立。

## 3. 使用流程与页面设计

### 3.1 单页布局

沿用白底、蓝色强调、MiSans 和现有图标，沿用标题 `Personal Agent` 与 Beta 徽标。避免额外加一级导航。采用紧凑的任务切换器或页内抽屉，主栏保留原文阅读宽度。下图的数字仅为样例。

```text
Personal Agent  [Beta]                [我的任务  ▾]  [+ 新建]
比较项目验收要求                         已保存 · 第 3 次
项目资料  ·  2 条依据  ·  1 条需复核           [历史记录]

下一步     向项目负责人确认交付日期
当前进度   已核对合同与方案，等待项目组确认             [编辑]

需要复核
设备采购合同.md                 版本已变 · 第 2 页
上次  v1｜片段 c1               [查看可用的旧出处]
本次  v2｜连续运行 96 小时…     [查看原文] [用这段替换]

已选依据                                        [重新查找]
✓ 项目执行方案.md               版本未变        [查看原文]
本次未找到 · 海上试验

[保存进度]                 [预览交接稿] [复制 Markdown]
```

- **首次进入** 若无已保存任务，直接显示当前输入表单。若有历史，显示最近任务和“继续”入口，保留未保存草稿。不要自动展开全部历史、查询全部文件或调用模型。
- **任务切换器** 按最近保存时间降序排列，同时间以 ID 稳定排序。显示目标、原范围名、最后保存时间、下一步摘要。支持搜索文字、取消过滤、加载更多。列表不逐个调用上下文接口，不用旧缓存冒充“所有依据最新”。
- **继续任务** 打开后先让用户读到下一步和进度，异常依据排在普通依据之前。明确上次保存时间与本次核验时间。没有变化只显示简短状态，无弹窗。
- **候选与已选** 两个区分开。勾选候选只更新本次编辑，保存后才进入历史。重新查找不会清空已有引用。新候选与已选相同则标注“已选”，不要重复加入。允许取消勾选或移除，移除任务中的引用不改动原文件。
- **修改范围** 新草稿可以选全部库或一个库。已保存任务固定范围，显示“换范围另建”，复制文字后清空原引用和候选。新任务保存成功前不覆盖旧任务。
- **历史与删除** 历史只读，不承诺恢复已被移除的文件正文。删除需显示目标和影响范围，确认文案为“将删除此任务及其保存记录。知识库文件不受影响。”有未保存编辑时先处理编辑。禁止将清空草稿等同删除任务。
- **原文预览** 使用已有预览组件，传入正确文件、页码或工作表及摘录。旧版无法定位时显示“仅保留旧引用信息”，不打开新文件冒充旧出处。
- **可访问性** 按钮具备清晰名称，状态不能只靠颜色。键盘可完成任务切换、选择、确认与取消。检查 960×640 和 1366×768，长文件名换行，窄屏用抽屉，切换原有页面后无 Beta 弹窗残留。

### 3.2 本地草稿、自动恢复与冲突

| 情况 | 期望行为 |
| --- | --- |
| 首次升级 | 识别 `sourceloom.personal-agent.draft.v1` 中的 `goal/source/terms/progress/next`。保留为“未保存草稿”，不自动写数据库。第一次主动保存成功并核实返回任务后，才可清理对应旧草稿。 |
| 输入文字 | 自动保存本地编辑副本，显式“保存进度”才写数据库。分别显示“草稿已保留在本机”“已保存到任务”“有未保存修改”。不要把 localStorage 成功当成已写库。 |
| 区分不同任务 | 新建草稿和已有任务使用不同的 Beta 专属键。已有任务草稿带 `task_id + base_revision`。不在该存储保存路径、原文、完整 API 响应或密钥。仅数据库成功保存过的引用保证跨重启恢复。 |
| 切换或新建 | 编辑未保存时提供“保存并切换 / 放弃本次编辑 / 取消”。不因切页或后台响应丢失输入。放弃只清本次编辑。 |
| 失联、写满、旧草稿损坏 | 保留可编辑文字与手动复制通道。损坏数据不得自动清空。核心未连接时可编辑本地草稿，禁止假装读取或保存成功。 |
| 任务已被另一窗口更新 | 旧修订保存收到 409，保持本地内容，提供“查看最新记录”“把我的文字另存为新任务”“复制本地草稿”。禁止自动覆盖或循环重试。 |
| 页面隐藏后再打开 | 保留输入。对当前任务做只读状态复核，若远端 revision 改变，有未保存内容时先提醒。过期响应不得切换当前任务。 |


## 4. 工程边界和目录

下列树中标“新增”的条目是建议文件，允许按实际规模合并。保持单向依赖，Beta 读取已有领域服务，原领域服务无需导入 Beta。

```text
core/shiyuan/
  personal_agent/                 新增 Python 包
    __init__.py
    router.py                     FastAPI 路由、请求模型和错误映射
    tasks.py                      任务、检查点、事务与冲突
    evidence.py                   候选转换、范围和引用状态、摘录定位
    models.py                     输入输出契约，规模小时可并入上面文件
  api.py                          只注册路由和注入连接
  migrations/__init__.py          只追加增量迁移
  db.py                           同步 SCHEMA_VERSION
desktop/src/
  personal-agent/
    Entry.tsx                     保留懒加载与错误边界
    Workspace.tsx                 主流程、路由切换和表单
    api.ts                        新增，仅封装 Beta API
    types.ts                      新增，任务和引用类型
    TaskPicker.tsx                新增，选择任务
    EvidenceReview.tsx            新增，复核与替换
    History.tsx                   新增，历史检查点
    brief.ts                      扩展交接稿与草稿兼容
    workspace.css                 只用模块前缀
    *.test.tsx                    交互与异常测试
  api.ts                          最小化暴露现有请求能力
core/tests/
  test_personal_agent.py          新增，API、隔离、迁移和并发
  test_personal_agent_evidence.py 新增，引用状态、范围和复核
```

**接入细节**

1. 后端可以采用 `build_router(get_conn)` 工厂，在 `api.py` 定义 `get_conn` 后 `app.include_router(...)`。新包不要从 `api.py` 反向导入 `app` 或 `get_conn`。保留现有中间件，不扩大 `_EXTERNAL_GET_PATHS / _EXTERNAL_POST_PATHS`。启用鉴权时只有桌面令牌可访问。
2. 既有 `desktop/src/api.ts` 的 `request<T>` 当前未导出，`requestOnce` 抛出普通 Error 会丢状态码。建议只新增薄导出和能携带 `status/detail` 的 Error 子类，保留旧 `message` 和 `instanceof Error` 行为。Beta 服务集中在自己的文件中。禁止另写一套令牌、硬编码端口或改动所有旧调用者。
3. 现有 GET 会合并同路径在途请求。保存后刷新、跨任务切换这类必须重取的数据传独立 `AbortSignal` 并加请求序号。请求完成后核对 task_id、编辑代次和 revision。取消 UI 等待不等于服务器已取消写入。
4. `GET`、`POST`、`PUT`、`DELETE` 已在 CORS 中可用，优先沿用。错误由新路由处理，避免改变其他路径的错误语义。
5. 在现有懒加载模块内拆组件。保留 `.pa-workspace` 前缀，弹窗也需独立样式。旧页面不挂载 Beta 的业务组件或定时器。关闭入口后，已有功能仍可单独工作。

## 5. 数据存储与事务设计

### 5.1 两张专属表

建议只存任务身份和不可变的历史快照。当前版本由任务表的 revision 指向对应检查点。笔记、目标、下一步只写一次。下面是新迁移的参考 DDL，按实际工程约定审查后落地。

```sql
CREATE TABLE IF NOT EXISTS pa_tasks (
    task_id          TEXT PRIMARY KEY,
    source_id        TEXT,
    source_label     TEXT NOT NULL DEFAULT '',
    revision         INTEGER NOT NULL CHECK (revision >= 1),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pa_tasks_recent
    ON pa_tasks(updated_at DESC, task_id);

CREATE TABLE IF NOT EXISTS pa_checkpoints (
    task_id          TEXT NOT NULL REFERENCES pa_tasks(task_id) ON DELETE CASCADE,
    revision         INTEGER NOT NULL CHECK (revision >= 1),
    request_id       TEXT NOT NULL UNIQUE,
    request_hash     TEXT NOT NULL,
    goal             TEXT NOT NULL,
    hard_constraints JSONB NOT NULL DEFAULT '[]'::jsonb,
    progress         TEXT NOT NULL DEFAULT '',
    next_step        TEXT NOT NULL DEFAULT '',
    evidence_refs    JSONB NOT NULL DEFAULT '[]'::jsonb,
    saved_at         TEXT NOT NULL,
    PRIMARY KEY (task_id, revision),
    CHECK (jsonb_typeof(hard_constraints) = 'array'),
    CHECK (jsonb_typeof(evidence_refs) = 'array')
);
```

- 编写时下一个迁移号为 12，建议 `0012_personal_agent_tasks`。开工先确认实际最大编号，若已被占用则顺延。同步 `db.SCHEMA_VERSION` 和 `MIGRATIONS`。保留迁移 9–11 的内容与校验值。遵循当前框架的单迁移事务，不直接修改线上数据库。
- `source_id = NULL` 只表示用户明确选过的“全部知识库”。任务的源 ID 是保存时的稳定标识，不对 sources 设级联删除或置空。保存时后端解析安全的显示名称，继承原范围；来源移除后仍能定位任务。Beta 2 暂不新增项目选择器。
- 时间沿用 `store.now_iso_us()`，ID 沿用 `store.new_id("pa")`。数据库使用参数化 SQL 和 `psycopg.types.json.Jsonb`。列表查询用任务表与当前 revision 的检查点关联，不读全部历史或每条引用正文。
- `request_id` 由客户端针对一次保存生成 UUID；重试同一次请求沿用。`request_hash` 是服务端对规范化操作、目标任务、基准 revision 和请求内容的摘要，不包含时钟、令牌或查询结果。限制其用途为存活任务内的重试去重。删除后不再自动重放旧请求。
- 列表、读取、核验、复制都不能改变 revision、updated_at 或历史数量。任务只在主动保存时创建新版本。数据量小的阶段可先用有界分页及目标子串过滤，不引入新索引服务。

### 5.2 引用保存格式

以下为示意值。真实 ID、名称、页码及指纹由后端根据当前允许读取的材料生成。

```json
{
  "source_id": "src_A",
  "location_id": "loc_7",
  "asset_id": "asset_12",
  "version_id": "ver_1",
  "chunk_id": "chunk_9",
  "name": "设备采购合同.pdf",
  "page": 2,
  "sheet": null,
  "start": 126,
  "end": 173,
  "normalization": "ws-v1",
  "quote_hash": "<服务端计算的 SHA-256 十六进制字符串>"
}
```

- 保存定位信息，不复制文件正文、整段快照、绝对路径和模型输出。字段 `name` 用于历史识别，不作为查找主键。原稿由用户手写，仍按用户原文保存。
- 当前候选编号 `n` 只是显示顺序。`task_context.build` 允许同一 chunk 因命中不同词出现多个摘录。把 `source_id/location_id/asset_id/version_id/chunk_id/start/end/quote_hash` 共同作为引用身份。每个检查点最多 8 条，保留用户勾选顺序，完全相同的身份只保留一条。
- 建议以 `" ".join(chunk_text.split())` 得到标准文本。`start/end` 是该文本中的 Python Unicode 字符索引，左闭右开。hash 对被选区间的 UTF-8 字节计算。展示用省略号与实际原文区分；先匹配原始 snippet，必要时只去除由窗口生成的边界省略号。若多个位置同样满足，不要猜第一个，改由服务端以确定性锚点重建带位置的候选，或提示此摘录暂不能固定，保留选择其他出处的能力。前端不按 UTF-16 长度自行计算偏移。
- 由后端核对位置、版本、资产、片段和来源关系。客户端的任意 ID、指纹及正文都不能代替范围验证。新增引用必须能匹配到当前任务输入产生的合法候选。已保存引用优先按身份直接核验，不要求重新进入搜索前八名。
- 只存引用意味着移除旧版本后可能无法复原历史原文。界面和交接稿要明确这一限制。不要用相似句、同名文件或新版本片段冒充旧证据。

### 5.3 写入顺序、并发和恢复

1. 解析入参，校验字段及 request_id。先识别同一已成功请求，完全相同则返回原提交的任务 ID 和保存 revision，不重复写。相同 ID 不同内容返回 409，不回显他人任务信息。
2. 需要查新候选时在短事务外执行本地只读收集。进入 `with conn:` 后，更新或删除先对任务行 `SELECT ... FOR UPDATE`，核对 revision。不允许在锁内调用外部模型或等待 UI。
3. 新建校验范围，创建 revision 1。更新只能沿用保存的范围。对新选和替换的引用在写事务内复核实际来源、位置、版本和摘要。已保存但失效的旧身份只允许原样保留为待复核记录或显式移除，不能作为新依据注入。允许在来源失效时只保存笔记。
4. 插入检查点并同步任务 revision 和更新时间，全部成功才提交。失败整体回滚。用数据库唯一约束处理并发重复 request_id，在事务退出后识别精确重放或冲突。客户端丢响应后用原 request_id 重试，不重复创建。
5. 旧修订、来源状态变化、新选摘录失效均返回有含义的冲突码。冲突发生时保留客户端输入。删除时同时检查 revision，在同一事务内只删除指定 Beta 任务及其检查点。成功后清理该任务的本地草稿。
6. **已知回归点**　[旧升级测试](../core/tests/test_task_context.py)的 `test_migration_from_9_keeps_existing_sources` 目前断言 `[10, 11]`。增加新迁移后要断言完整新序列，并保留二次为空及原来源未丢失检查；不能只删除断言。另测从 11 升级一次、重复启动和故障回滚。


## 6. 查找、复核与交接规则

### 6.1 三件事分别处理

- **查找新依据**　复用 `TaskRequest` 与 `task_context.build`。保留原始匹配、篇幅与缺口信息，用 Beta 适配器补充可稳定定位的引用。无须改全局检索或旧接口的默认返回。查找不自动保存或替换。改动目标与关键词只清候选和未确认的新选项，不删除已经保存的旧依据。
- **检查上次所选依据**　按保存的引用批量查当前状态。不要重新跑一遍全文检索就断言旧依据不存在。最好在一次数据库快照中完成单次核查，返回核查时刻。若位置、版本或片段与检查时不同，重新核验后再复制或保存。
- **选取新出处**　由用户明确发起。在同一范围内优先显示同一资产当前版本的有效匹配，清楚标明“当前可选出处”。没有匹配可手动再次查询，不自动寻找同名文件替代。替换只影响待保存编辑，原检查点不改。

### 6.2 引用状态判定优先级

读取 `sources / asset_locations / assets / content_versions / chunks / version_candidates`。沿用原来关于 `selected`、可用性、替代状态及版本的语义。在返回路径或正文之前完成资格核对，禁止缺少范围信息时扩大查询。

| 优先级 | 条件 | state 与 UI | 可用操作 |
| --- | --- | --- | --- |
| 1 | 来源已移除或停用、位置不在原库、位置已换资产、已取消入库、不可用、已被其他资产取代 | `unavailable` · 已移除或不在范围 | 只显示保存时名称和历史标识，不显示失效位置路径或正文。可保留、移除或重新选取 |
| 2 | 位置仍可见，但暂无当前版、版本 ID 变化、`l.mtime_ns > v.mtime_ns`、当前片段缺失或 hash 不符 | `changed` · 版本或内容已变 | 显示具体原因。禁止把新内容塞进旧引用。允许单独查找新版、确认替换 |
| 3 | 上述核验通过，原版仍有效，存在同 source/asset 的 `pending / confirming / failed` 候选 | `pending` · 有更新待确认 | 展示当前采用的原文和待确认标识。默认不附带，用户本次重新勾选时须带版本提醒 |
| 4 | 来源、位置、资产、当前版本、chunk 及摘录指纹全部一致 | `current` · 版本未变 | 可查看并加入本次交接。表示引用身份一致，不证明文中主张正确 |
| 非业务状态 | 数据库断开、请求取消、核验异常 | `check_failed` · 本次未能核验 | 保留笔记与旧标识，允许重试或纯文字交接。不当作已删除或无变化 |

**额外边界**

- 全部知识库任务允许不同来源的引用，每条仍绑定其原 source。指定库消失时返回 `scope_issue`；不得把缺失 ID 改为 null 后重新查全部库。
- 标记 `pending` 与用户在知识库执行“采用新版本”是两个动作。Beta 仅能替换交接引用，不能通过它改变入库状态。
- 源文档已重新切片但版本号相同，原 chunk 无法核对时标为需复核。文件改名但身份、范围和指纹一致时可保持 current，历史保留旧显示名。
- 版本判断基于本地核心已知状态，未扫描到的磁盘变化不能声称已检测。不要每次进页重新扫描文件夹或触发 OCR。
- 若任务目标或关键词变了，仍可保留来源版本未变的历史引用，但提示“请确认与新目标仍相关”。版本状态与内容相关性分开显示。

### 6.3 交接稿约定

继续使用 [brief.ts](../desktop/src/personal-agent/brief.ts) 的 Markdown 生成逻辑，增加任务 revision、核验时间和变更提醒。用户的进度和下一步原样展示。用户决定是否附带摘录，失效引用只列为待复核的历史信息。不要把检索命中称作审核通过。不要写入路径字段、密钥、内部请求信息或未选中的正文。

**建议输出示例**

```markdown
# 比较项目验收要求

资料范围 · 项目资料
保存记录 · 第 3 次

## 当前进度
已核对合同和执行方案，尚未确认交付日期。

## 下一步
向项目负责人确认交付日期。

## 本次选入的出处
[1] 设备采购合同.md · 版本 ver_2 · 片段 chunk_8
> 验收标准改为连续运行 96 小时。

## 待复核
- 执行方案有更新待确认，本次未附原文。

## 检索缺口
- 海上试验 · 本次未找到
```

“预览”与“复制”都按当前选择重新确认。若预览到复制期间状态发生变化，暂停复制，显示差异并刷新预览，不静默删减或替换。二次确认后复制与所见一致的文本。无原文时可跳过后端复核，仅复制笔记。剪贴板写入失败展示可手动选中的只读文本。复制是本地动作，不自动传送给 Antigravity、Codex 或其他应用。

## 7. 建议 HTTP 契约

以下为**待实现**接口，统一前缀 `/api/personal-agent`。只使用现有桌面端令牌与请求层。为避免泄漏旧接口语义，不把 Beta 写到 `/api/cognitive/tasks` 或 `/api/smart-search`。所有成功响应返回 JSON，包括删除。请求模型建议使用 Pydantic 严格校验，拒绝未声明字段。

| 方法和相对路径 | 作用 | 成功响应与约束 |
| --- | --- | --- |
| `GET /tasks?q=&limit=20&offset=0` | 搜索和分页 | `{items,total}`，按更新时间及 ID 稳定排序，limit 1–100。只取列表摘要和 revision，不回传整段原文 |
| `POST /candidates` | 只读收集 | 接收目标、关键词、范围，已有任务可传 task_id。校验原范围后返回与 TaskContext 兼容的 evidence、missing_evidence、coverage 等；每段新增 `ref`。无候选时正常 200 |
| `POST /tasks` | 首次保存 | 201，返回 `{task_id,revision,updated_at}`，初始 revision 1 |
| `GET /tasks/{id}` | 重开 | `{task,checkpoint,review}`。先读用户文字及旧标识，按原范围复核。范围失效返回 200 和 scope_issue，不用 404 代替任务仍存在 |
| `PUT /tasks/{id}` | 保存下一次检查点 | 完整可编辑字段、request_id 和 base_revision。200，返回新 revision。不得改变 source_id |
| `GET /tasks/{id}/history?limit=20&offset=0` | 读保存历史 | 新到旧，带 revision、saved_at、进度及引用元数据，按需展开。不要在列表阶段重验全部历史 |
| `POST /review` | 复制前或用户主动复核 | 已保存任务传 task_id、base_revision 及本次选择；未保存草稿传完整输入。返回带时间的 review，不改变任务，可传未保存的新候选 |
| `DELETE /tasks/{id}?revision=3` | 确认后删除 | 200 `{"deleted":true}`。修订号过期返回 409，任务不存在返回 404 |

**公共输入**

- `goal` 去首尾空白后 1–500 字。`hard_constraints` 顺序去重，最多 6 项，每项 1–100 字。候选默认复用 4,000 字符上限。
- `source_id` 为明确的库 ID 或 null；空字符串在前端转 null，存量非空库不能因 UI 暂未加载而转 null。已保存任务以服务器持有的原范围为准。`progress`、`next_step` 各最多 4,000 字，可为空。
- `references` 为完整的本次保留引用集合，最多 8 项。已有引用允许按上次检查点验证，新增引用和替换项必须来自本轮合法候选。引用序号 `n`、名称、路径或任意粘贴段落都不能作为唯一凭据。候选返回的 `ref` 为下例的定位字段，名称、页码等展示信息由服务端补全。
- `request_id` 每次新保存使用新 UUID。`base_revision` 为正整数，更新必传。重开和复核时返回的 revision 必须能让客户端检测过期状态。

**新建示例，摘录范围和摘要仅演示格式，实际请求应原样使用候选的 ref**

```json
{
  "request_id": "582c8da7-9a1d-49cb-9a63-3652860fe245",
  "goal": "比较项目验收要求",
  "source_id": "src_A",
  "hard_constraints": ["连续运行", "交付清单", "海上试验"],
  "progress": "已核对合同和执行方案，尚未确认交付日期。",
  "next_step": "向项目负责人确认交付日期。",
  "references": [{
    "source_id": "src_A", "location_id": "loc_7", "asset_id": "asset_12",
    "version_id": "ver_1", "chunk_id": "chunk_9",
    "start": 126, "end": 173, "normalization": "ws-v1",
    "quote_hash": "0000000000000000000000000000000000000000000000000000000000000000"
  }]
}
```

**review 摘要示例，实际响应还应带可识别原引用的 ref**

```json
{
  "checked_at": "2026-12-16T10:30:00+08:00",
  "scope_issue": null,
  "items": [
    {"name": "设备采购合同.md", "state": "changed", "reason": "version_changed",
     "saved_version_id": "ver_1", "current_version_id": "ver_2", "snippet": null},
    {"name": "项目执行方案.md", "state": "current", "reason": null,
     "saved_version_id": "ver_3", "current_version_id": "ver_3",
     "snippet": "交付清单包括验收单和使用说明书。"}
  ]
}
```

**错误契约**

| HTTP | 示例 code | 客户端行为 |
| --- | --- | --- |
| 400 / 422 | `invalid_input` 或 FastAPI 校验详情 | 定位输入项，保留所有合法文本 |
| 401 / 403 | 现有令牌鉴权 | 沿用一次刷新，外部令牌拒绝，禁止绕开 |
| 404 | `task_not_found` | 刷新列表，保留本地编辑供另存 |
| 409 | `revision_conflict / reference_changed / scope_unavailable / request_id_reused` | 区分记录冲突、引用失效和范围变化。阻止覆盖，给出对应操作 |
| 5xx / 网络异常 | `check_failed` 或现有网络错误 | 明确失败、允许重试、保留草稿。不返回 SQL、完整磁盘路径或异常堆栈 |

新业务错误建议采用 `{"detail":{"code":"revision_conflict","message":"任务已在其他窗口更新","current_revision":4}}`。不要假设旧端点也返回同一结构。


## 8. 测试计划与验收数据

配套文件 [personal_agent_beta2_cases.json](fixtures/personal_agent_beta2_cases.json) 包含任务输入、两座临时知识库、三份 Markdown 原文、合同新旧两个版本及 16 个独立案例。它是测试规格和数据源，不是已运行的测试。由执行 Agent 把规格转成 pytest、Vitest 与浏览器断言，禁止将测试别名写入产品代码。

### 8.1 复用真实索引

**交接时已经实测的基线**　使用临时 PostgreSQL 18.7、原 schema 11 和配套 JSON 的 A/B 两库，现有 `task_context.build` 在 A 内返回“设备采购合同.md”和“项目执行方案.md”，两条预期摘录均存在，未出现乙库独有标记。目标全文“比较项目验收要求”和“海上试验”均为 `no_match`，同时“连续运行”和“交付清单”有原文。由此可见，单个目标短语未命中不等于整次查找无结果。不要断言缺口数组只有一条。第 5 节参考 DDL 在同一隔离实例中连续执行两遍，并验证过插入和级联删除。这些检查不代表新 API、真实升级、换版和 16 项验收已经完成。

1. 复用 [test_task_context.py](../core/tests/test_task_context.py) 的 `corpus` 思路。在临时目录创建 A、B 两库，写入 v1，使用 `store.add_source → scanner.scan_source → indexer.index_pending`。记录运行时源 ID，禁止把测试中的 A 当成数据库真实 ID。
2. 真实调用候选、保存、重开、复核、查看历史及删除接口。测试追踪 `file` 别名和 `contains` 校验文字，持久化时使用服务端返回的原始 ref，不使用示例 hash。
3. PA03 等底层状态可用受控数据库夹具构造。PA04 还要跑一次真实换版流程，先确认所测路径是同一身份换版还是同位置换资产。两种情况的预期不同。不要为了通过测试强行覆写实际身份。
4. 每例重新建独立 schema 和临时文件目录。断言 A 范围内的任何响应、复制稿、候选及错误消息都不含 B 库独有标记。比对原件内容哈希、旧任务与智能检索表的记录数。只读流程不能新增索引任务、模型调用或 MCP 共享记录。

### 8.2 必测矩阵

| 案例 | 核心断言 |
| --- | --- |
| PA01–02 正常接续、候选降序 | 原引文保持 current，读取零写入，不依赖本轮候选排名 |
| PA03–04 有候选更新、已确认换版 | pending 与 changed 分开，旧检查点不变，替换由用户确认 |
| PA05–07 换资产、取消入库、移除库 | 禁止跨库回填、路径复用与旧正文误显示，用户笔记可读 |
| PA08–09 并发和伪造 | 使用两个独立连接，同一 revision 至多一次提交成功。跨范围引用和伪造摘要整体拒绝 |
| PA10–12 纯文字、升级、删除 | 能无证据保存，旧草稿不重复导入，删除只影响对应 Beta 记录 |
| PA13–14 同片段不同摘录、复制前失效 | 精确定位所选原文，变化后停下并给用户重新确认 |
| PA15–16 全部库和缺口 | 分别按每条引用的来源复核，不混淆 no_match 和 budget |

**附加工程测试**

- 数据库从版本 11 升级到新增版本，原任务、决策、智能检索历史和文件均可读。重复初始化不重复建表或重复迁移。人为制造一次写入异常，确保任务行和检查点均回滚。
- 请求重放、并发相同 request_id、同 ID 不同内容、更新与删除抢占，确认无重复检查点。旧的 `GET /api/cognitive/tasks` 与 MCP 读取看不到 Beta 记录，Beta 列表也看不到旧任务。
- [conftest.py](../core/tests/conftest.py) 默认关闭 API 鉴权。鉴权用例应显式启用，参考 [test_api_auth.py](../core/tests/test_api_auth.py)。验证无令牌、外部令牌和本地桌面令牌的实际结果。
- 前端测试涵盖首次懒加载、旧草稿损坏、存储写满、未保存切换、A 请求晚于 B、保存超时后重试、库暂不可用、409、复制失败和重开任务。确认输入在错误后仍可取回。
- 联调走完“新建并保存两项任务 → 刷新或重启 → 重开第一项 → 查看原文 → 模拟更新 → 复核并替换 → 查看旧检查点 → 复制 → 删除其中一项”。再走“知识库移除 → 恢复笔记 → 纯文字复制”。保存关键页面截图并注明测试环境。避免截图真实私人文件或令牌。

### 8.3 通过标准

| 验收项 | 要求 |
| --- | --- |
| 业务行为 | PA01–PA16 逐条有测试或可复核的实测记录，核心用例全部通过。无静默换源、无静默换版、无跨任务写入 |
| 保存一致性 | 并发、重复请求、写入异常后无半条记录。只读动作产生的新增记录和修订次数均为 0 |
| 模块隔离 | 原入口测试通过，旧任务和检索历史保持不变，未访问 Beta 时不发送 Beta 专属请求 |
| 原文可信 | 选入的摘录能回到对应版本和位置。失效或未经核实的正文不得冒充当前依据 |
| 性能与成本 | 本轮任务列表、保存、恢复、复核、交接均为零 LLM 调用。记录 100 项合成任务下列表首屏、单任务 8 引用核验和首张可操作卡的实测耗时，冷启动与热运行分开，至少 10 次热运行。数据仅用于发现瓶颈，不虚构达标阈值 |
| 回归与构建 | 新增测试、相关后端回归、前端测试、TypeScript 与 Vite 构建通过。未测的原生安装和生产规模需单列 |

如果旧基线本来失败，保留相同环境下的前后证据，查明是否受本轮影响。不得删断言、改用 mock 遮盖真实数据库问题、把跳过算通过，或把未跑过的旧测试写成已通过。

## 9. 分批开发顺序

| 顺序 | 要完成的工作 | 进入下一步的依据 |
| --- | --- | --- |
| 0　预检 | 读工作区、记录 Git 与版本、建测试库、保存旧回归结果 | 确认已在带 Beta 1 的工作区，现有故障与新增故障可区分 |
| 1　持久化 | 迁移、任务与检查点、无引用时的 CRUD、版本冲突和请求去重 | 零引用任务可以创建、重开、保存、冲突、删除，老库可升级 |
| 2　引用链路 | 封装只读候选、稳定 ref、范围核验、状态判定、替换与复制前复核 | PA01–09、13–16 的后端断言通过，旧引用不依赖召回排名 |
| 3　桌面工作区 | 任务切换器、草稿、保存、继续、历史、异常状态和错误恢复 | 两个任务切换不混淆，重启可恢复，冲突不覆盖本地编辑 |
| 4　交接与联调 | 预览和复制一致、原文跳转、真实换版与失效流程 | 用户故事在真实前端和本地后端跑通，旧入口可用 |
| 5　收尾 | 复跑第 10 节，检查 diff、文档、截图及未测项 | 交付第 13 节要求的报告和清单。停在 Beta 2 边界 |

每一批先补失败样例，修复后复跑受影响的测试。遇到真实阻塞时继续不依赖它的工作。没有明确要求时不提交到远程、不改变分支、不发布安装包。

## 10. Windows 环境和复跑命令

### 10.1 工作区检查

以下命令针对 PowerShell。项目已具备依赖时直接复用，不升级依赖或重建已有用户环境。

```powershell
$repo = 'D:\1_yanjiusheng\实习项目\拾源'
Set-Location -LiteralPath $repo
$env:PYTHONUTF8 = '1'
git status --short
git log -1 --oneline
Get-ChildItem -LiteralPath 'desktop/src/personal-agent' -Name
Get-Content -LiteralPath 'core/shiyuan/migrations/__init__.py' -Encoding utf8 | Select-String 'Migration\(version='
Get-Content -LiteralPath 'core/shiyuan/db.py' -Encoding utf8 | Select-String '^SCHEMA_VERSION'
$spec = Get-Content -LiteralPath 'docs/fixtures/personal_agent_beta2_cases.json' -Encoding utf8 -Raw | ConvertFrom-Json
if ($spec.cases.Count -ne 16) { throw '验收规格缺失或版本变化，请核对文档' }
python --version
node --version
npm.cmd --version
```

### 10.2 隔离环境

现有测试连接 PostgreSQL。`db.connect(tmp_path / "x.db")` 不会创建独立 SQLite。默认测试 DSN 不保证可用。优先使用专用测试库，明确检查目标，个人知识库所在数据库不得用于自动测试。当前机器已发现 PostgreSQL 18.7 的安装目录。没有可用专用库时，可在独立 PowerShell 会话执行以下示例，保持会话用于后续测试和停止。示例只创建本次独立实例，已有数据库无需重复初始化。

```powershell
$ErrorActionPreference = 'Stop'
$pgBin = 'C:\ProgramData\ShiyuanPG\installation\18.7.0\bin'
$paRun = Join-Path 'D:\cargo-target\tmp' ('pa-beta2-' + [guid]::NewGuid().ToString('N'))
$port = 56886
if (-not (Test-Path -LiteralPath "$pgBin\initdb.exe")) { throw '请定位现有 PostgreSQL 工具目录' }
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $port) {
    throw '端口被占用，请换一个空闲回环端口'
}
New-Item -ItemType Directory -Path $paRun | Out-Null
$env:TEMP = $paRun
$env:TMP = $paRun
$env:SHIYUAN_HOME = Join-Path $paRun 'app'
$env:SHIYUAN_WATCH = '0'
$env:SHIYUAN_DATABASE_SCHEMA = 'pa_beta2_demo'
$pwFile = Join-Path $paRun 'init-password'
$pass = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
Set-Content -LiteralPath $pwFile -Value $pass -Encoding ascii
try {
    & "$pgBin\initdb.exe" -D "$paRun\db" -U postgres --encoding=UTF8 --locale=C --auth=scram-sha-256 "--pwfile=$pwFile" > "$paRun\init.log"
    if ($LASTEXITCODE -ne 0) { throw '临时测试库初始化失败，检查 init.log' }
} finally {
    Remove-Item -LiteralPath $pwFile -ErrorAction SilentlyContinue
}
& "$pgBin\pg_ctl.exe" -D "$paRun\db" -l "$paRun\db.log" -o "-p $port -h 127.0.0.1" -w start
if ($LASTEXITCODE -ne 0) { throw '测试库启动失败，检查 db.log' }
$env:SHIYUAN_DATABASE_URL = "postgresql://postgres:$pass@127.0.0.1:$port/postgres"
```

不要在日志打印 DSN 或 token。测试中 conftest 按用例生成 schema；手工联调的进程也必须指向隔离环境。先确认应用没有连接已在运行的个人核心。如果 8737 已占用，优先用测试客户端与浏览器请求拦截做隔离联调，或临时使用独立代理端口。避免改生产地址和终止用户进程。

### 10.3 基线和最终回归

在同一会话从根目录执行。开发前运行已有测试，新增文件后再运行新增测试。若一组失败，保存日志并继续跑独立测试，修复后复测。以下命令不需要外部模型密钥。

```powershell
Set-Location -LiteralPath $repo
if (-not $env:SHIYUAN_DATABASE_URL) { throw '未设置专用测试数据库' }
Push-Location core
try {
    $old = @('tests/test_task_context.py','tests/test_smart_search.py','tests/test_smart_search_eval.py',
             'tests/test_knowledge.py','tests/test_api_auth.py','tests/test_v0_8_1_foundation.py',
             'tests/test_mcp.py','tests/test_selection_versions.py','tests/test_projects.py')
    python -m pytest -q @old --tb=short
    $oldExit = $LASTEXITCODE
    $added = @(Get-ChildItem -LiteralPath tests -Filter 'test_personal_agent*.py' -File | ForEach-Object { $_.FullName })
    if ($added.Count -gt 0) {
        python -m pytest -q @added --tb=short
        $addedExit = $LASTEXITCODE
    } else {
        $addedExit = '未发现新测试，只有基线阶段允许'
    }
} finally { Pop-Location }
Push-Location desktop
try {
    npm.cmd run test -- --silent --reporter=dot
    $uiExit = $LASTEXITCODE
    npm.cmd run build
    $buildExit = $LASTEXITCODE
} finally { Pop-Location }
git -c core.safecrlf=false diff --check
$diffExit = $LASTEXITCODE
git status --short
[pscustomobject]@{ Existing=$oldExit; Beta=$addedExit; UI=$uiExit; Build=$buildExit; Diff=$diffExit }
```

最终报告中五项退出结果应均为数字 0。`git diff --check` 不覆盖未跟踪文件，另查新增文件的编码、冲突标记、临时数据和密钥。检查 `desktop/dist` 的独立加载产物；前端 build 通过不等于 Windows 安装包验证完成。

### 10.4 结束隔离实例

仅当上述 `$paRun` 是本次创建的实例时，先停止自己的测试服务，再运行下列命令。需要保留的报告与截图先复制到项目文档目录。不要删除用户的其他数据库或应用目录。用完关闭临时 PowerShell 会话。

```powershell
if ($paRun -and (Test-Path -LiteralPath "$paRun\db\postmaster.pid")) {
    & "$pgBin\pg_ctl.exe" -D "$paRun\db" -m fast -w stop
    if ($LASTEXITCODE -ne 0) { throw '测试实例未正常停止，请仅检查本次实例' }
}
```


## 11. 交付前的隔离检查与退回方式

### 11.1 隔离清单

- 原检索页的“整理任务资料”、旧任务写入、决策、分享、删除仍按既有流程运行。Beta 任务不会出现在原列表，删除任一侧的记录都不影响另一侧。
- 智能检索的默认路由、提示词、证据等级、历史、调用次数没有因 Beta 发生变化。知识库的版本选择、扫描、索引、OCR 和小精灵拖入行为不变。
- 仅使用基础页面时不产生 Beta 业务查询、模型调用、外搜或常驻轮询。新建数据表属于正常增量迁移，不能在迁移内扫描或转换整个知识库。
- UI 异常由已有入口边界或业务错误状态接住，局部失败仍能切换原页面。数据库迁移失败要有事务回滚和明确失败记录，不允许假装版本已经升级。

### 11.2 可退回的改动

出现回归时，先关闭新增任务入口功能或恢复 Beta 1 的工作区实现和原请求行为，保留数据库中已提交的 Beta 记录。只回退本轮改动。不要删除迁移记录、降写版本号、清空个人资料或使用整仓重置。若必须处理迁移问题，用隔离库复现后设计前向修复，并在报告中说明影响。

## 12. 后续路线图，本次不执行

| 阶段 | 最小场景 | 可复用能力 | 进入下一步前应有的证据 |
| --- | --- | --- | --- |
| Beta 3 资料比较 | 用户选择两份材料，指出同一指标的数值、时间、样本或版本差异。并列展示原文，缺少条件就标“无法判断” | Beta 2 引用身份、版本复核、已有模型设置与用量记录 | 同条件真分歧、不同范围、无冲突、否定表达、数据不足都有实测。任何结论能回到两侧原文 |
| Beta 4 决策辅助 | 根据用户目标和硬约束给出候选方案、反例与最小验证步骤。用户决定是否保存 | 已选依据、检查点、用户进度及现有决策能力 | 不把模型建议自动写成用户决定，能找回采用原因和失败边界 |
| Beta 5 对外交接 | 先保留手动 Markdown，确有使用需求再加显式、限定任务范围的只读连接。外部结果以待确认草稿回传 | 既有 MCP 权限与交接稿 | 用户能看见交付内容、目标任务和接收范围，撤销后无法继续读取 |
| Beta 6 主动提醒 | 仅对用户主动关注的任务，在关键引用变化时提示一次并允许静音 | 引用复核、用户确认记录、现有作业队列 | 无变更不提醒，重复事件不轰炸，过期提醒可解释、可关闭 |

Beta 3 首个建议样例是同一项目的两个版本分别写有“72 小时”和“96 小时”。先核对是否同一件设备、相同验收条件、同一生效期。能解释为新版替代时显示版本变化。仅在条件一致且数值不相容时提示可能冲突。未找到有效依据时保留未知。此处属于设计示例，不应在 Beta 2 隐式生成这些判断。

## 13. 交付物与回复模板

在工作区内交付以下内容。

1. 前后端代码、增量迁移和可复跑测试。保留本任务书与原始样例作为基线，新增测试说明实际使用了哪些样例。
2. `docs/benchmarks/personal_agent_beta2.md`，写清应用与数据库版本、改动清单、核心接口、升级验证、PA01–16 逐项结果、回归命令与实际输出、性能样本、缺陷和仍未测的范围。表格至少有“编号、操作、预期、实际、证据、结论”六列。
3. 将隔离测试中的任务列表、来源变更、交接预览三张截图放入 `docs/assets/personal-agent-beta2/`。在原 [Beta 说明](architecture/PERSONAL_AGENT_BETA.md) 增加 Beta 2 的入口和限制说明，保留 Beta 1 历史。不要把完整运行日志、密钥、临时库或生成依赖塞进仓库。
4. 在最终回复中区分“已实现并验证”“已实现未验证”“延期或阻塞”，给出用户可以直接操作的两分钟试用路径。回答以下问题。

| 用户关心的问题 | 回答时给出的依据 |
| --- | --- |
| 重启后能否继续上一次工作？ | 实际重开任务、进度、下一步以及原先勾选的引用 |
| 如何知道之前的依据变了？ | 72 → 96 小时的换版案例、待复核入口、旧检查点与新版出处 |
| 会不会影响原来的使用习惯？ | 原导航、旧数据、旧 MCP、原检索回归和未访问时的网络请求记录 |
| 还有哪些做不到？ | 明确说明是否能恢复旧正文、离线限制、是否调用模型及是否验证了安装包 |

**完成定义**　用户隔天回来能接着做，知道哪些依据可靠地指向当前版本、哪些需要重新核对，并能把自己确认过的进度与原文交给下一位协作者。原有知识库和检索功能保持可用。
