from __future__ import annotations

import json

import pytest

from shiyuan import db, entities, indexer, projects, scanner, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "entities.db")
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

    write("甲组/Siganus_fuscescens_组装报告.md",
          "# 组装\nGCA_000001.1 的物种为 Siganus fuscescens，样本代号 JL1。\n")
    write("甲组/样本记录.md", "# 记录\n样本 JL1 的测序批次为 PRJNA123456。\n")
    write("乙组/其他.md", "# 其他\n只提到 GCA_000001.1，没有物种名。\n")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source["source_id"]


def test_extract_entities_patterns():
    found = {canonical for _kind, canonical, _display, _offset in entities.extract_entities(
        "GCA_000001.1 PRJNA123456 Chr01 v0.13 Siganus fuscescens JL1", include_terms=True)}
    assert "GCA_000001.1" in found
    assert "PRJNA123456" in found
    assert "chr01" in found
    assert "v0.13" in found
    assert "siganus fuscescens" in found
    assert "JL1" in found


def test_rebuild_creates_entities_mentions_and_relations(conn, tmp_path):
    _seed(conn, tmp_path)
    result = entities.rebuild(conn)
    assert result["entities"] >= 4
    assert result["mentions"] > 0
    assert result["relations"] >= 1

    report = entities.coverage(conn)
    assert report["documents_with_entity"] == 3

    found = entities.search(conn, "GCA_000001.1")
    assert found["items"]
    item = found["items"][0]
    assert item["canonical"] == "GCA_000001.1"
    assert item["kind"] == "identifier"
    assert item["doc_count"] == 2
    assert item["mentions"]

    detail = entities.get_entity(conn, item["entity_id"], depth=1)
    assert detail["mentions"]
    assert detail["neighbors"]
    assert any(edge["entity"]["display"].lower() == "siganus fuscescens"
               or edge["entity"]["display"] == "JL1"
               for edge in detail["neighbors"])


def test_alias_and_code_search(conn, tmp_path):
    _seed(conn, tmp_path)
    entities.rebuild(conn)

    by_lower = entities.search(conn, "gca_000001.1")
    assert by_lower["items"]
    by_code = entities.search(conn, "JL1")
    assert by_code["items"]
    assert by_code["items"][0]["kind"] == "code"


def test_entity_scope_filters_mentions(conn, tmp_path):
    root, _source_id = _seed(conn, tmp_path)
    entities.rebuild(conn)
    project = projects.create_project(conn, "甲组项目")
    projects.add_source_path(conn, project["project_id"], root / "甲组")

    found = entities.search(conn, "GCA_000001.1", project_id=project["project_id"])
    item = found["items"][0]
    assert item["doc_count"] == 2
    assert item["in_scope_docs"] == 1
    assert all("甲组" in mention["path"] for mention in item["mentions"])


def test_mcp_exposes_entities(conn, tmp_path):
    from shiyuan.mcp_server import MCPServer

    _seed(conn, tmp_path)
    entities.rebuild(conn)
    server = MCPServer(conn)

    def call(name, arguments):
        response = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}})
        result = response["result"]
        assert result["isError"] is False, result
        return json.loads(result["content"][0]["text"])

    listing = call("search_entities", {"query": "Siganus fuscescens"})
    assert listing["items"]
    entity_id_value = listing["items"][0]["entity_id"]
    detail = call("get_entity", {"entity_id": entity_id_value})
    assert detail["entity"]["entity_id"] == entity_id_value
    assert detail["mentions"]
