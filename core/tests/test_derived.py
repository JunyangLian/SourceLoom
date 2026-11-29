"""Task 23：派生索引（实体/主题）的增量维护与脏标记。

正文变化时章节索引同步重建，实体与主题需要全量重建；这里验证：
- 新解析会标记脏状态，维护/构建完成后清除；
- 删除 chunk 会清理实体提及；
- 重新解析后章节标题按新内容更新。
"""

from __future__ import annotations

import pytest

from shiyuan import (db, derived, entities, indexer, scanner, search, store, topics,
                     upgrade)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "derived.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _write(root, text: str) -> None:
    (root / "记录.md").write_text(text, encoding="utf-8")


def _seed(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    _write(root, "# 记录\n样本 JL1 的编号是 GCA_000001.1。\n" * 20)
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source["source_id"]


def test_initial_status_is_clean(conn):
    status = derived.status(conn)
    assert status["entities_stale"] is False
    assert status["topics_stale"] is False


def test_indexing_marks_derived_stale(conn, tmp_path):
    _seed(conn, tmp_path)
    status = search.stats(conn)["derived"]
    assert status["entities_stale"] is True
    assert status["topics_stale"] is True


def test_rebuild_clears_marks(conn, tmp_path):
    _seed(conn, tmp_path)
    entities.rebuild(conn)
    topics.rebuild(conn)
    derived.clear_entities(conn)
    derived.clear_topics(conn)
    conn.commit()

    status = derived.status(conn)
    assert status["entities_stale"] is False
    assert status["topics_stale"] is False


def test_deleting_chunks_cleans_mentions(conn, tmp_path):
    _seed(conn, tmp_path)
    entities.rebuild(conn)
    before = conn.execute("SELECT COUNT(*) FROM doc_entity_mentions").fetchone()[0]
    assert before > 0

    conn.execute("DELETE FROM chunks")
    conn.commit()

    assert conn.execute(
        "SELECT COUNT(*) FROM doc_entity_mentions").fetchone()[0] == 0


def test_reindex_updates_section_titles(conn, tmp_path):
    root, source_id = _seed(conn, tmp_path)
    titles = [row["title"] for row in conn.execute(
        "SELECT title FROM document_sections ORDER BY ordinal")]
    assert any("记录" in title for title in titles)

    _write(root, "# 新标题\n新内容：样本 JL1 的编号是 GCA_000002.2。\n" * 20)
    scanner.scan_source(conn, source_id)
    indexer.index_pending(conn, source_id)

    titles = [row["title"] for row in conn.execute(
        "SELECT title FROM document_sections ORDER BY ordinal")]
    assert any("新标题" in title for title in titles)
    assert all("记录" not in title for title in titles)


def test_interrupted_index_batch_resumes(conn, tmp_path):
    root = tmp_path / "批量"
    root.mkdir()
    for index in range(3):
        (root / f"文档{index}.md").write_text(
            f"# 文档{index}\n内容 {index}。\n" * 10, encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])

    first = indexer.index_pending(conn, source["source_id"], batch=1,
                                  ignore_budget=True, pause_check=lambda: True)
    assert first["indexed"] == 1
    assert first["paused"] is True
    assert indexer.pending_count(conn, source["source_id"]) == 2

    second = indexer.index_pending(conn, source["source_id"], batch=10,
                                   ignore_budget=True)
    assert second["indexed"] == 2
    assert indexer.pending_count(conn, source["source_id"]) == 0


def test_upgrade_pending_detects_missing_indexes(conn, tmp_path):
    assert not any(upgrade.pending(conn)[key]
                   for key in ("bigram", "sections", "topics", "entities"))

    _seed(conn, tmp_path)
    todo = upgrade.pending(conn)
    assert todo["chunks"] > 0
    assert todo["bigram"] is False
    assert todo["sections"] is False
    assert todo["topics"] is True
    assert todo["entities"] is True

    # 模拟旧库：bigram 表为空。
    conn.execute("DELETE FROM chunk_bigram")
    conn.commit()
    assert upgrade.pending(conn)["bigram"] is True


def test_upgrade_run_fills_missing_indexes(conn, tmp_path):
    _seed(conn, tmp_path)
    conn.execute("DELETE FROM chunk_bigram")
    conn.commit()

    result = upgrade.run(conn)
    assert result["pending"]["bigram"] is True
    assert result["pending"]["entities"] is True
    assert "bigram" in result["steps"]
    assert "entities" in result["steps"]
    assert not any(result["remaining"][key]
                   for key in ("bigram", "sections", "topics", "entities"))
    assert conn.execute("SELECT COUNT(*) FROM chunk_bigram").fetchone()[0] > 0
    assert conn.execute("SELECT COUNT(*) FROM doc_entities").fetchone()[0] > 0
    # 主题数取决于语料里的文件夹/文件名主题词；这里只验证构建标记已写入。
    assert derived.built(conn, "topics") is True
