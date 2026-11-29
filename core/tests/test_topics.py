from __future__ import annotations

import pytest

from shiyuan import db, indexer, projects, scanner, store, topics


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "topics.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _seed(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()

    def write(relative: str, text: str) -> None:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    write("甲组/褐篮子鱼样本.md", "# 样本\n褐篮子鱼样本量 42。\n")
    write("甲组/褐篮子鱼方法.md", "# 方法\n褐篮子鱼测序方法。\n")
    write("乙组/褐篮子鱼结果.md", "# 结果\n褐篮子鱼组装结果。\n")
    write("乙组/其他记录.md", "# 记录\n与主题无关的记录。\n")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source["source_id"]


def test_rebuild_creates_folder_and_term_topics(conn, tmp_path):
    _seed(conn, tmp_path)
    result = topics.rebuild(conn)

    assert result["topics"] >= 2
    assert result["by_kind"].get("folder", 0) >= 2
    assert result["by_kind"].get("term", 0) >= 1

    report = topics.coverage(conn)
    assert report["documents"] == 4
    assert report["coverage"] == 1.0

    found = topics.search(conn, "褐篮子鱼")
    assert found["items"]
    term_topic = next(item for item in found["items"] if item["kind"] == "term")
    assert term_topic["label"] == "褐篮子鱼"
    assert term_topic["doc_count"] >= 3
    assert term_topic["representatives"]


def test_topic_ids_are_stable_across_rebuild(conn, tmp_path):
    _seed(conn, tmp_path)
    topics.rebuild(conn)
    first = {row["topic_id"] for row in conn.execute(
        "SELECT topic_id FROM document_topics")}
    topics.rebuild(conn)
    second = {row["topic_id"] for row in conn.execute(
        "SELECT topic_id FROM document_topics")}
    assert first == second


def test_topic_scope_filters_counts(conn, tmp_path):
    root, source_id = _seed(conn, tmp_path)
    topics.rebuild(conn)
    project = projects.create_project(conn, "甲组项目")
    projects.add_source_path(conn, project["project_id"], root / "甲组")

    scoped = topics.search(conn, "褐篮子鱼", project_id=project["project_id"])
    term_topic = next(item for item in scoped["items"] if item["kind"] == "term")
    assert term_topic["doc_count"] >= 3
    assert 0 < term_topic["in_scope_count"] <= 2
    assert all("甲组" in rep["path"] for rep in term_topic["representatives"])

    detail = topics.get_topic(conn, term_topic["topic_id"],
                              project_id=project["project_id"])
    assert detail["in_scope_count"] <= 2


def test_mcp_exposes_topics(conn, tmp_path):
    import json as _json

    from shiyuan.mcp_server import MCPServer

    _seed(conn, tmp_path)
    topics.rebuild(conn)
    server = MCPServer(conn)

    response = server.handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "list_topics", "arguments": {"query": "褐篮子鱼"}}})
    result = response["result"]
    assert result["isError"] is False
    payload = _json.loads(result["content"][0]["text"])
    assert payload["items"]

    topic_id = payload["items"][0]["topic_id"]
    response = server.handle({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "get_topic", "arguments": {"topic_id": topic_id}}})
    detail = _json.loads(response["result"]["content"][0]["text"])
    assert detail["topic"]["topic_id"] == topic_id
    assert detail["documents"]
