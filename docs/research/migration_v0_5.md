# 数据迁移实测（v0.5）

> 日期：2026-11-29  
> 目标：验证旧库（schema v2，v0.4.x）升级到当前 schema v3 时不丢数据、不破坏索引，
> 并说明升级后新增派生索引的补齐方式。  
> 样本：`data/shiyuan.bak-20261126-144441.db`（2.1 GB，382,678 chunk，13,012 资产）。

## 一、迁移方式

当前迁移策略仍是**只增不删**：

- `CREATE TABLE IF NOT EXISTS` 建新表；
- `ALTER TABLE ADD COLUMN` 补新列；
- 补数据与索引；
- 迁移前用 SQLite 在线备份写一份 `*.bak-<时间戳>.db`。

新增表：`chunk_bigram`、`document_sections`、`chunk_sections`、
`document_topics`、`topic_documents`、`doc_entities`、`doc_entity_aliases`、
`doc_entity_mentions`、`doc_entity_relations`。

## 二、实测结果

| 指标 | 迁移前 | 迁移后 |
| --- | ---: | ---: |
| schema_version | 2 | **3** |
| chunks | 382,678 | 382,678 |
| chunk_fts | 382,678 | 382,678 |
| asset_locations | 13,012 | 13,012 |
| content_versions | 13,012 | 13,012 |
| projects | 0 | 1（自动创建全局项目） |
| 新表 | 不存在 | 存在，初始为空 |
| `PRAGMA quick_check` | — | **ok** |
| `PRAGMA foreign_key_check` | — | **0 条违规** |
| 迁移耗时 | — | **75.0 s** |

结论：旧数据与 FTS 行数完全不变；新表建立；全局项目自动补齐；完整性与外键检查通过。

## 三、升级后的索引补齐

迁移只建表，不会自动生成内容。当前版本在核心启动时检查一次
`upgrade.pending(conn)`：

| 缺失项 | 判定 | 补齐方式 |
| --- | --- | --- |
| `chunk_bigram` | 行数少于 `chunks` | 按 rowid 水位分批回填 |
| `document_sections` | 存在“有 chunk 但没有章节”的版本 | 逐版本重建 |
| `doc_entities` | 从未成功构建 | 全量重建 |
| `document_topics` | 从未成功构建 | 全量重建 |

只要有缺失，就在后台启动 `organize` 维护任务，不阻塞启动。
真实库（697,140 chunk）的参考耗时：

| 步骤 | 参考耗时 |
| --- | ---: |
| bigram 回填 | 113.9 s |
| 章节回填 | 60 s |
| 实体重建 | 238.6 s |
| 主题重建 | 1.7 s |

合计约 7 分钟，一次性完成；之后增量解析只写脏标记，不再全量重建。

## 四、复现

```powershell
# 1. 复制旧备份为测试库
Copy-Item data\shiyuan.bak-20261126-144441.db D:\tmp\v05\migrate\old.db

# 2. 打开并执行迁移，打印前后计数与完整性检查
python D:\tmp\v05\migrate_test.py
```

测试脚本不在仓库内，核心调用等价于：

```python
conn = db.connect(path)
db.init_db(conn)
```
