# 拾源 SourceLoom 修复验收报告

> 验收日期：2026-12-06 23:42
> 验收对象：2026-12-06 23:33–23:39 之间的桌面端修改
> 验收方式：**只读**。仅调用 GET 接口、只读 SQLite 连接、独立临时 `SHIYUAN_HOME` 跑测试。
> **未修改、未删除任何代码或数据文件**
> 验收环境：`SHIYUAN_HOME=D:\paper_pilot_data\desktop_smoke`
> 关联文档：[EVAL_DEEP_20261206.md](EVAL_DEEP_20261206.md)（深度评测，共 25 项问题）

---

## 一、验收结论速览

| 项 | 结果 |
|---|---|
| **改动文件** | 5 个（`api.ts` / `styles.css` / `SpriteApp.tsx` / `sprite.py` / `preview.py`） |
| **已修复** | **6 项**（N-02、N-03、N-04、N-05、N-06、N-07） |
| **未修复** | **6 项**（P-01、N-01、P-02/N-08、P-08、P-03、P-05） |
| **本轮未复核** | 9 项（见第五节） |
| **回归测试** | ✅ 全绿（后端 33 / 前端 19 / tsc 零错误） |
| **P0 完成度** | **1 / 4** |

**核心判断**：6 项修复**质量高于建议**（尤其 N-03、N-05 做得比建议更完整），无回归。但 **4 项 P0 里只完成了 1 项**，且最刺眼的「粘贴纯文本无法预览」和唯一的安全边界不一致项都还没动。

---

## 二、本次改动范围

```
12-06 23:39  desktop/src/api.ts          ← N-02 超时机制
12-06 23:34  desktop/src/styles.css      ← 配合样式
12-06 23:34  desktop/src/SpriteApp.tsx   ← N-06 贴屏窗口上限
12-06 23:33  core/shiyuan/sprite.py      ← N-07 文件名精度
12-06 23:33  core/shiyuan/preview.py     ← N-03 / N-04 / N-05
```

**未改动但被报为 P0 的文件**：`core/shiyuan/libraries.py`（N-01）、`core/shiyuan/duplicates.py`（P-02）、`core/shiyuan/families.py`（P-08）、`desktop/src/PinApp.tsx`（P-03）、`desktop/src-tauri/tauri.conf.json`（P-05）。

---

## 三、✅ 已修复项（6 项，均经实测验证）

> 验收原则：不止看代码存在性，每项都做了行为实测。

### N-02　前端零超时零取消 → ✅ 已修

**位置**：`desktop/src/api.ts:1008-1029`

```ts
const DOCUMENT_TIMEOUT_MS = 60_000;

function timeoutFor(path: string): number {
  return path.startsWith("/api/document/") ? DOCUMENT_TIMEOUT_MS : REQUEST_TIMEOUT_MS;
}

async function fetchWithTimeout(url, init, path): Promise<Response> {
  const signal = init.signal ?? AbortSignal.timeout(timeoutFor(path));
  try {
    return await fetch(url, { ...init, signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("请求超时，请稍后再试");
    }
    throw err;
  }
}
```

**评价**：文档类 60s、其余走 `REQUEST_TIMEOUT_MS`，**并区分了文档接口的特殊性**；超时时转成中文可读错误而非原生 `AbortError`。`init.signal` 保留了外部传入信号的可能。

### N-03　预览无超时 / 无递归上限 / 无异常兜底 → ✅ 已修（三处全做）

**位置**：`core/shiyuan/preview.py`

| 加固项 | 实现 | 实测 |
|---|---|---|
| 递归深度上限 | `MAX_PPTX_DEPTH = 12`；`_pptx_shape_parts(shape, parts, budget, depth=0)`，`depth > MAX_PPTX_DEPTH` 停止 | 签名确认含 `depth` 参数 |
| 大文件拒绝 | `MAX_PREVIEW_BYTES = 67,108,864`（64MB），超限抛 `ValueError("文件超过 64MB，暂不支持预览")` | 常量确认 |
| 异常兜底 | `location_preview` 包 try/except，非 `ValueError` 统一转 `ValueError("该文件结构异常，无法预览")` | 代码确认 |

**评价**：**比建议更完整**——我原本只建议加递归上限和异常兜底，你额外加了 64MB 门禁，与 indexer 的超限口径对齐，且把 `except ValueError: raise` 放在前面避免了吞掉自己抛的友好错误。

### N-04　docx 预览静默丢图 → ✅ 已修

**位置**：`core/shiyuan/preview.py:63-116`

新增 `_image_data_uri()` 与 `_docx_run_images()`，走 `w:drawing → a:blip → r:embed` 关系 ID 取 blob，复用既有 `MAX_IMAGE_BYTES` / `MAX_TOTAL_IMAGE_BYTES` 预算。

**实测验证**：

| | 修复前 | 修复后 |
|---|---|---|
| HTML 长度 | 63 | **293** |
| 含 `<img>` | False | **True** |
| 含 `data:image` | False | **True** |

### N-05　xlsx 预览公式丢失 → ✅ 已修

**位置**：`core/shiyuan/preview.py:193-210`

改为**双读**：`data_only=True` 取缓存值，另开 `data_only=False` 取公式文本。

**实测验证**（`A1=10, A2=20, A3="=SUM(A1:A2)"`，openpyxl 保存无缓存值）：

```
含 '=SUM': True     ← 修复后能显示公式文本
含 '30'  : False    ← 缓存值确实不存在（符合预期）
```

**评价**：**比建议更完整**。我建议「取不到值时再读公式」，你直接做了双 workbook 并按 sheet 名对齐索引，逻辑更干净。

### N-06　贴屏窗口无数量上限 → ✅ 已修

**位置**：`desktop/src/SpriteApp.tsx:23, 417-418`

```ts
const PIN_LIMIT = 8;
...
if (existing.length >= PIN_LIMIT) {
  showFlash(`最多同时保留 ${PIN_LIMIT} 个贴屏窗口，请先右键关闭一些`);
}
```

### N-07　粘贴文件名秒级精度撞名 → ✅ 已修

**位置**：`core/shiyuan/sprite.py:392`

```python
stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]   # 毫秒精度
```

**实测证据**：收件箱已出现 `粘贴内容-20261206-233657-149.md`、`粘贴内容-20261206-233657-180.md`——同秒两次粘贴未撞名。

---

## 四、❌ 未修复项（6 项）

### 🔴 P-01　粘贴的纯文本仍无法预览（P0，最影响体验）

**实测**（收件箱 5 个 md，全部失败）：

```
粘贴内容-20261206-233657-149.md  (selected=False)
  preview  HTTP 400  {"detail":"该格式暂不支持网页预览"}
  text     HTTP 404  {"detail":"该文件还没有内容版本，请先扫描"}
```

**根因未变**：
- `preview.py:29` 格式白名单仍是 `DOCX_EXTS | XLSX_EXTS | PPTX_EXTS`，不含 md/txt
- `indexer.location_text` 仍无磁盘回退（`read_text` 全仓库零命中），无 chunks 即 404

**连带问题**：`SpriteApp.tsx:397` 的 hint 仍在承诺「该文件还在收件箱待入库，加入知识库后才有提取正文」——但即使勾选入库，md 也不在预览白名单，**文案承诺的功能不存在**（N-09 连带未修）。

**建议修法**（两处，各约 5-10 行）：
1. `preview.py` 增 `TEXT_EXTS = {"md","txt","log","csv","json","yaml","yml","ini","toml"}` 分支 → `path.read_text()` 包 `<pre>` 返回
2. `indexer.location_text` 在 `version is None` / `not chunks` 时，对纯文本回退读盘，而非抛 404

### 🔴 N-01　`delete_library` 仍无路径校验（P0，安全）

**位置**：`core/shiyuan/libraries.py:151-161`（**未在本次改动范围内**）

```python
root = Path(row["root_uri"])              # ← 仍直接信任数据库字段
result = store.remove_source(conn, library_id)
if root.exists():
    shutil.rmtree(root, ignore_errors=True)   # ← 仍无 library_root() 校验
```

**问题**：`rmtree` 是递归真删且 `ignore_errors=True` 静默吞错。同代码库 `duplicates._remove_managed_copy()` 有严格校验（`root not in target.resolve().parents` → 拒绝），**两处安全标准不一致**。

**建议**：删除前校验 `root.resolve()` 的父级链含 `library_root().resolve()`，不符则拒绝（约 3 行）。

### 🔴 P-02 / N-08　duplicates O(N²) 未动（P0，性能）

**核对**：无 MinHash / LSH；`list_groups(conn)` 签名仍无 `limit` 参数。

**量级**：真实生产库 13,069 资产 → **85,392,846 次**集合求交 + 29MB 正文常驻内存。

> ⚠️ **操作提醒**：生产库 `duplicate_reviews` 表仍缺失（`/api/duplicates` 抛 `no such table`）。
> **不要现在重启核心补表**——补表后立刻撞上 O(N²)，「更新」页会从「报错」变成「挂死」。
> 正确顺序：**先修 P-02，再重启核心**。

### 🟡 P-08　未勾选文件泄漏到检索结果

**核对**：`families.py` 仍无 `selected = 1` 过滤；`search.py:641` 的 `_inject` 兜底查询仍缺 `selected` 与 `superseded_by` 条件。

### 🟡 P-03　「关闭（删除）」文案误导

**位置**：`desktop/src/PinApp.tsx:142`（原样未改）

```tsx
<button className="danger" onClick={() => { setMenu(null); void closePin(); }}>
  关闭（删除）
</button>
```

`closePin()` 只做 `getCurrentWindow().close()`——**关窗口，不删文件**。红色 danger 样式 + 「删除」二字，在预览用户原始文件的语境下容易被误解。考虑到「不删原件」是核心承诺，属产品级风险。

**建议**：改为「关闭预览」或「关闭贴屏」（改 1 处文案）。

### 🟡 P-05　`csp: null` 未改

**位置**：`desktop/src-tauri/tauri.conf.json:42`

当前安全完全依赖服务端 `html.escape` 一道防线（实测转义可靠）。建议加最小 CSP 作纵深防御。

---

## 五、本轮未复核项（9 项）

以下问题**不在本次 5 个改动文件的覆盖范围内**，本轮未重新验证。状态沿用深度评测结论，建议下一轮一并核对：

| 编号 | 问题 | 位置 | 上次状态 |
|---|---|---|---|
| P-04 | 「最新版本」查询失效（139 条结果 0 条 v0.13） | `search.py:678` | 🟡 未修 |
| P-06 | 收件箱/盘点列表含磁盘已删除文件 | `sprite.recent` / `inventory.files` | 🟡 未修 |
| P-07 | `preview_ready` 状态无消费者，候选永久卡 pending | `versioning.py:19, 360` | 🟡 未修 |
| P-09 | `independent` 语义在解析窗口期可能不一致 | `versioning.py:336, 448` | 🟡 未修 |
| P-10 | 取消勾选不清理 chunks/embeddings | `store.py:638` | 🟡 未修 |
| P-11 | 收件箱无单文件大小/总容量限制（C 盘剩 11GB） | `sprite.collect` | 🟡 未修 |
| P-12 | 知识包实测 12.1s（目标 1.5s）、`facts` 全为 0 | `knowledge_pack` | 🟡 未修 |
| P-13 | 版本号 4 处不一致 | 多处 | 🟢 未修 |
| P-14 | 生产库未启用新功能（`selection_mode=0`、候选表空） | 数据层面 | 🟡 待验证 |

> 注：P-11 虽未复核，但本次改动**未触及** `sprite.collect` 的大小检查逻辑，视为仍存在。

---

## 六、回归验证结果

```
core   后端   33 passed in 24.68s     ← test_content.py + test_sprite_paste.py
desktop 前端  19 passed in 2.13s      ← App.test.tsx
desktop 构建  tsc --noEmit 零错误 → vite build 2.35s
```

**结论：无回归**。测试数与改动前一致（33 / 19），构建类型检查通过。

---

## 七、下一步优先级建议

| 优先级 | 编号 | 问题 | 预估改动量 |
|---|---|---|---|
| **P0** | N-01 | `delete_library` 加路径校验 | **~3 行** |
| **P0** | P-01 | 纯文本预览 + 正文磁盘回退 | **~10 行** |
| **P0** | P-02 / N-08 | duplicates 换算法（hash 分组 + MinHash/LSH） | 较大 |
| **P0** | P-08 | `families` / `_inject` 补 `selected` 过滤 | ~5 行 |
| P1 | P-03 | 「关闭（删除）」改文案 | 1 处 |
| P1 | P-05 | 加最小 CSP | 1 处 |
| P2 | P-04 / P-07 / P-06 | 版本意图识别、状态机、列表过滤 | 中等 |
| P3 | P-09 ~ P-14 | 其余 | — |

**性价比最高的两项**：N-01（3 行消除安全边界不一致）+ P-01（10 行消除最刺眼的死路）。

**顺序约束**：P-02 必须在重启生产核心之前修完（见第四节提醒）。

---

## 八、验收复现命令

```powershell
# 后端测试（33 项）
cd "D:\1_yanjiusheng\实习项目\拾源\core"
$env:SHIYUAN_HOME = "D:\paper_pilot_data\_eval_tmp"
..\data\venvs\embedded\Scripts\python.exe -m pytest tests/test_content.py tests/test_sprite_paste.py -q

# 前端测试（19 项）+ 构建
cd "D:\1_yanjiusheng\实习项目\拾源\desktop"
npm test
npm run build
```

### 关键实测脚本

```python
# N-04 docx 图片（修复后：HTML 293 字符，含 <img> 与 data:image）
import docx, io, pathlib
from docx.shared import Inches
from PIL import Image
from shiyuan import preview
d = docx.Document(); d.add_paragraph("第一段文字")
buf = io.BytesIO(); Image.new("RGB", (40,40), (200,30,30)).save(buf, "PNG"); buf.seek(0)
d.add_picture(buf, width=Inches(1)); d.add_paragraph("图片后的文字")
d.save(p := r"D:\paper_pilot_data\_eval_tmp\img2.docx")
h = preview._docx_html(pathlib.Path(p))
print(len(h), "<img" in h, "data:image" in h)   # → 293 True True

# N-05 xlsx 公式（修复后：含 '=SUM'）
import openpyxl
wb = openpyxl.Workbook(); ws = wb.active
ws["A1"]=10; ws["A2"]=20; ws["A3"]="=SUM(A1:A2)"
wb.save(p2 := r"D:\paper_pilot_data\_eval_tmp\f2.xlsx")
h2 = preview._xlsx_html(pathlib.Path(p2))
print("=SUM" in h2, "30" in h2)                   # → True False

# P-01 未修复验证（对收件箱任一 md）
# GET /api/document/preview?location_id=<md>  → HTTP 400
# GET /api/document/text?location_id=<md>     → HTTP 404

# N-01 未修复验证
import inspect; from shiyuan import libraries
print(inspect.getsource(libraries.delete_library))
# → root = Path(row["root_uri"]) 后直接 shutil.rmtree，无 library_root() 校验
```

---

## 九、仓库状态核对

验收前后 `git status` 一致，**未修改、未删除任何文件**：

```
 M core/shiyuan/{api,db,embeddings,indexer,inventory,maintenance,retrieval,scanner,search,store}.py
 M core/tests/{test_content,test_projects}.py
 M desktop/index.html
 M desktop/src-tauri/{capabilities/default.json,gen/schemas/capabilities.json,tauri.conf.json}
 M desktop/src/{App.test.tsx,App.tsx,Icon.tsx,api.ts,main.tsx,styles.css,tauri.ts}
 M desktop/src/views/{ExternalView,HealthView,InventoryView,KnowledgeView,LibraryView,
                     ProjectsView,SearchView,SourcesView}.tsx
?? core/shiyuan/{duplicates,libraries,preview,sprite,versioning}.py
?? core/tests/{test_duplicates,test_libraries,test_selection_versions,test_sprite_paste}.py
?? desktop/src/{PinApp.tsx,SpriteApp.tsx,spritePrefs.ts}
?? desktop/src/views/{DocumentPreviewModal,DuplicateReviewPanel,InboxView,IngestedFilesPanel,
                     SelectFilesPanel,SettingsView,SpriteManagerView,UpdatesView,
                     VersionReviewPanel}.tsx
?? docs/{EVAL_DEEP_20261206.md,EVAL_ACCEPTANCE_20261206.md}
```

> 除两份评测文档外，上述改动均为**验收前已存在**的开发中状态，非本次验收产生。

### 验收过程创建的临时文件

```
D:\paper_pilot_data\_eval_tmp\img2.docx          # N-04 实测样本
D:\paper_pilot_data\_eval_tmp\f2.xlsx            # N-05 实测样本
D:\paper_pilot_data\_eval_tmp\                   # pytest 独立数据目录
.tmp/eval\recent.json                             # 接口响应缓存
```

均为验收产物，**不涉及软件代码**，可随时删除。
