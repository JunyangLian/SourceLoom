from __future__ import annotations

import pytest

from shiyuan import db, indexer, scanner, sections, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "sections.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _index(conn, root) -> str:
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return source["source_id"]


def test_detect_heading_is_conservative():
    assert sections.detect_heading("# 实验结果\n正文") == (1, "实验结果")
    assert sections.detect_heading("## 1.2 方法\n内容") == (2, "1.2 方法")
    assert sections.detect_heading("第一章 绪论\n内容") == (1, "绪论")
    assert sections.detect_heading("一、研究背景\n内容") == (1, "研究背景")
    assert sections.detect_heading("2.1 数据来源\n内容") == (2, "数据来源")
    # 表格行、长句、数据行都不算标题
    assert sections.detect_heading("42.5 45.2 12.7 | 0.91\n") is None
    assert sections.detect_heading("这是一段完整的说明文字，不应该被当成章节标题。\n") is None


def test_markdown_builds_hierarchy_and_maps_chunks(conn, tmp_path):
    root = tmp_path / "层级"
    root.mkdir()
    body = "样本量 42，实验重复三次。" * 60
    text = "\n".join([
        "# 第一章 材料",
        body,
        "## 1.1 样本",
        body,
        "## 1.2 方法",
        body,
        "# 第二章 结果",
        body,
    ])
    (root / "论文.md").write_text(text, encoding="utf-8")
    source_id = _index(conn, root)

    version = conn.execute(
        "SELECT version_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE l.source_id = ? AND v.is_current = 1", (source_id,)).fetchone()
    # 索引时已自动建层级；强制重建一次验证幂等与稳定 ID。
    built = sections.rebuild_version(conn, version["version_id"], force=True)
    assert built["skipped"] is False
    assert built["sections"] >= 2

    rows = conn.execute(
        "SELECT section_id, title, level, parent_section_id, chunk_count"
        " FROM document_sections ORDER BY ordinal").fetchall()
    titles = [row["title"] for row in rows]
    assert any("第一章" in title for title in titles)
    assert any("第二章" in title for title in titles)
    assert all(row["chunk_count"] > 0 for row in rows)
    # 子章节必须挂在更低层级父节点下。
    children = [row for row in rows if row["level"] > 1]
    assert children and all(row["parent_section_id"] for row in children)

    total_chunks = conn.execute(
        "SELECT COUNT(*) FROM chunks c JOIN chunk_sections cs"
        " ON cs.chunk_id = c.chunk_id WHERE c.version_id = ?",
        (version["version_id"],)).fetchone()[0]
    assert total_chunks == conn.execute(
        "SELECT COUNT(*) FROM chunks WHERE version_id = ?",
        (version["version_id"],)).fetchone()[0]

    # 重建不改变 section_id（稳定 ID）。
    first_ids = [row["section_id"] for row in rows]
    sections.rebuild_version(conn, version["version_id"], force=True)
    second_ids = [row["section_id"] for row in conn.execute(
        "SELECT section_id FROM document_sections ORDER BY ordinal")]
    assert first_ids == second_ids


def test_sheet_files_group_by_sheet(conn, tmp_path):
    root = tmp_path / "表格"
    root.mkdir()
    (root / "数据.csv").write_text(
        "城市,样本量,年份\n广州,42,2021\n" * 40, encoding="utf-8")
    source_id = _index(conn, root)
    version = conn.execute(
        "SELECT version_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE l.source_id = ?", (source_id,)).fetchone()

    sections.rebuild_version(conn, version["version_id"])
    rows = conn.execute("SELECT title, level, sheet FROM document_sections").fetchall()
    assert len(rows) == 1
    assert rows[0]["title"] == "正文"
    assert rows[0]["level"] == 1


def test_context_expands_neighbouring_chunks(conn, tmp_path):
    root = tmp_path / "上下文"
    root.mkdir()
    body = "实验记录 " * 400
    (root / "记录.md").write_text("# 记录\n" + body + "\n结尾标记 99\n", encoding="utf-8")
    source_id = _index(conn, root)
    version = conn.execute(
        "SELECT version_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE l.source_id = ?", (source_id,)).fetchone()
    sections.rebuild_version(conn, version["version_id"])

    chunk_ids = [row["chunk_id"] for row in conn.execute(
        "SELECT chunk_id FROM chunks WHERE version_id = ? ORDER BY ordinal",
        (version["version_id"],))]
    assert len(chunk_ids) >= 2
    contexts = sections.contexts_for(conn, chunk_ids, radius=1)
    assert set(contexts) == set(chunk_ids)
    texts = {row["chunk_id"]: row["text"] for row in conn.execute(
        "SELECT chunk_id, text FROM chunks WHERE version_id = ?",
        (version["version_id"],))}
    assert "结尾标记 99" in texts[chunk_ids[-1]]
    # 最后一个块的上下文应包含前一个块的结尾，而不是只返回自身。
    previous_tail = " ".join(texts[chunk_ids[-2]][-30:].split())
    assert previous_tail in contexts[chunk_ids[-1]]
    assert len(contexts[chunk_ids[-1]]) > len(texts[chunk_ids[-1]])


def test_mcp_lists_and_reads_sections(conn, tmp_path):
    import json as _json

    from shiyuan.mcp_server import MCPServer

    root = tmp_path / "MCP层级"
    root.mkdir()
    body = "样本量 42，实验重复三次。" * 60
    (root / "论文.md").write_text(
        "\n".join(["# 第一章 材料", body, "# 第二章 结果", body]), encoding="utf-8")
    source_id = _index(conn, root)
    location = conn.execute(
        "SELECT location_id FROM asset_locations WHERE source_id = ?",
        (source_id,)).fetchone()

    server = MCPServer(conn)

    def call(name, arguments):
        response = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}})
        result = response["result"]
        assert result["isError"] is False, result
        return _json.loads(result["content"][0]["text"])

    listing = call("list_sections", {"location_id": location["location_id"]})
    assert listing["total"] >= 2
    assert listing["coverage"] == "indexed_sections"

    first = listing["items"][0]
    detail = call("get_section", {"section_id": first["section_id"]})
    assert detail["section"]["section_id"] == first["section_id"]
    assert detail["text"].strip()
    assert detail["chars"] >= len(detail["text"])


def test_chunk_delete_cleans_mapping(conn, tmp_path):
    root = tmp_path / "清理"
    root.mkdir()
    (root / "短.md").write_text("# 标题\n样本量 42\n", encoding="utf-8")
    source_id = _index(conn, root)
    version = conn.execute(
        "SELECT version_id FROM content_versions v"
        " JOIN asset_locations l ON l.asset_id = v.asset_id"
        " WHERE l.source_id = ?", (source_id,)).fetchone()
    sections.rebuild_version(conn, version["version_id"])
    assert conn.execute("SELECT COUNT(*) FROM chunk_sections").fetchone()[0] > 0

    conn.execute("DELETE FROM chunks WHERE version_id = ?", (version["version_id"],))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM chunk_sections").fetchone()[0] == 0
