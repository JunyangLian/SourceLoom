# Task 23：派生索引的增量维护（v0.5）

> 日期：2026-11-29  
> 范围：章节、实体、主题三类派生索引在正文增量变化后的行为。  
> 原则：不把“需要全量重建”的索引伪装成实时一致；状态可查询、可恢复、可重跑。

## 一、问题

正文索引（`chunks`）是增量写入的：新增、修改、删除文件只影响对应版本。
派生索引的成本差异很大：

| 索引 | 构建成本 | 能否随单文件增量 | 现状 |
| --- | ---: | --- | --- |
| 章节 `document_sections` | 单个版本内解析，毫秒级 | **能** | 解析完成即 `rebuild_version(force=True)` |
| 实体 `doc_entities` | 全库扫描，真实库约 239 s | 否 | 需要显式重建 |
| 主题 `document_topics` | 全库扫描，真实库约 1.7 s | 否 | 需要显式重建 |

因此 Task 23 不追求“三者都实时”，而是保证：

1. 章节随正文同步更新，删除 chunk 时映射立即清理；
2. 实体/主题在正文变化后**立即可见地**标记为落后；
3. 清理与重建有统一入口，重建完成后状态自动恢复；
4. 实体提及在 chunk 删除时立即失效，不把已删正文当证据。

## 二、实现

### 2.1 脏标记

新增 `core/shiyuan/derived.py`，用 `app_settings` 保存两个键：

- `derived_entities_dirty`：`1` 表示实体索引落后于正文；
- `derived_topics_dirty`：`1` 表示主题索引落后于正文。

写入时机：

- `indexer.index_version` 成功写入 L1 正文后；
- `indexer.index_ocr_pending` 成功追加 OCR chunk 后；
- `maintenance._delete_artifacts` 删除旧产物时。

清除时机：

- `maintenance` 的 `organize` 动作完成实体 + 主题重建后；
- `benchmarks/build_entities.py`、`benchmarks/build_topics.py` 完成后。

状态通过 `search.stats()["derived"]` 暴露：

```json
{
  "entities_stale": true,
  "topics_stale": true,
  "statement": "实体/主题索引落后于正文索引；可运行维护 organize 或对应构建脚本。"
}
```

### 2.2 删除清理

`db.py` 新增触发器：

```sql
CREATE TRIGGER IF NOT EXISTS chunks_entity_mentions_cleanup
AFTER DELETE ON chunks
BEGIN
    DELETE FROM doc_entity_mentions WHERE chunk_id = OLD.chunk_id;
END;
```

与已有的 `chunks_sections_cleanup`、`chunks_bigram_cleanup` 一致，
覆盖重索引、维护清理、家族清理与权限撤销等所有删除路径。
实体聚合计数与共现关系仍由下一次全量重建修正（见“已知限制”）。

### 2.3 维护入口

`maintenance.ACTIONS` 新增 `organize`：

```text
organize → upgrade.run(conn)
         → 缺 bigram 则回填；缺章节则补建；缺实体/主题则重建
         → derived.clear_entities / derived.clear_topics
         → maintenance_organize 事件
```

API：`POST /api/maintenance/organize`（202，复用串行维护线程与扫描锁）。
`source_id` 仍会校验存在性，但实体/主题是全库索引，忽略具体数据源范围。

### 2.4 升级补齐

旧库升级到新版本时只执行 `CREATE TABLE IF NOT EXISTS`，新表是空的。
新增 `core/shiyuan/upgrade.py`：

- `pending(conn)`：检查 `chunk_bigram` 是否少于 `chunks`、是否还有
  “有 chunk 但没有章节”的版本、实体/主题是否从未成功构建过；
- `run(conn)`：缺什么补什么，完成后写构建标记；
- 构建标记 `derived_entities_built` / `derived_topics_built` 区分
  “从未构建”和“构建过但为空”（例如语料里没有可提取主题的情况）。

核心启动时检查一次 `pending`：只要有一项缺失，就在后台启动 `organize`，
不阻塞启动、不要求用户手动点按钮。补齐完成后不会每次启动都重跑。

## 三、验证

新增 `core/tests/test_derived.py`（6 项）：

| 测试 | 验证点 |
| --- | --- |
| `test_initial_status_is_clean` | 新库默认不脏 |
| `test_indexing_marks_derived_stale` | 解析成功后 `search.stats()["derived"]` 两个标记都为真 |
| `test_rebuild_clears_marks` | 重建 + 清除后状态恢复 |
| `test_deleting_chunks_cleans_mentions` | 删除全部 chunk 后 `doc_entity_mentions` 归零 |
| `test_reindex_updates_section_titles` | 修改文件并重新解析后，章节标题按新内容更新，旧标题消失 |
| `test_interrupted_index_batch_resumes` | 解析暂停后 `pending_count` 保留剩余文件，再次运行全部完成 |
| `test_upgrade_pending_detects_missing_indexes` | 新库不触发；有正文但未建实体/主题时标记缺失；bigram 清空后标记缺失 |
| `test_upgrade_run_fills_missing_indexes` | `upgrade.run` 补齐 bigram/实体/主题并写入构建标记，剩余缺失为 0 |

`core/tests/test_maintenance.py` 的 API 测试新增 `organize`：
调用后 `/api/stats` 的 `derived` 两个标记都变为 `false`。

全量测试：**367 passed**（2026-11-29，含 Task 22/23 新增测试）。

## 四、真实库数据（引用 Task 18/17）

| 项目 | 数值 |
| --- | ---: |
| 实体重建 | 4,636 实体 / 707,180 提及 / 9,465 关系 / 238.6 s |
| 实体覆盖 | 1,839 / 4,661 份有正文文档（39.46%） |
| 主题重建 | 2,138 主题 / 30,524 关联 / 1.7 s |
| 主题覆盖 | 12,480 / 13,069 份文档（95.49%） |

这些数字是“重建一次”的成本，也是 `organize` 的预期耗时来源。
日常增量解析不会触发全量重建，只写脏标记。

## 五、已知限制

1. **实体计数与关系在删除后可能短暂偏大**：提及已被触发器清理，但
   `doc_entities.doc_count` 与 `doc_entity_relations` 需要下一次 `organize`
   才重算。界面应把 `entities_stale=true` 解释为“可查询但可能不完整”。
2. **主题成员不实时**：与实体相同，正文变化后主题覆盖可能少/多一份文档，
   直到重建。
3. **`organize` 目前在 API 层，不在桌面端按钮**：HealthView 只暴露了
   “生成衍生知识”和“重建文档家族”；实体/主题重建需要调用维护接口或
   构建脚本。后续若把 `derived.stale` 显示到界面，应同时加按钮。
4. **脏标记是全局的**：不区分具体数据源；多项目场景下任一项目变化都会
   让整库标记为脏。这是有意的保守策略，避免漏重建。

## 六、复现

```powershell
# 查看状态
curl -H "X-Shiyuan-Token: <token>" http://127.0.0.1:8737/api/stats

# 触发重建（后台串行执行）
curl -X POST -H "X-Shiyuan-Token: <token>" http://127.0.0.1:8737/api/maintenance/organize

# 或直接运行构建脚本
cd core
python -m benchmarks.build_entities --db <shiyuan.db>
python -m benchmarks.build_topics --db <shiyuan.db>
```
