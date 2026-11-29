from __future__ import annotations

import json

import pytest

from shiyuan import (db, evidence, families, indexer, projects, scanner, store,
                     topics)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "evidence.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _seed(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    shared = "广东省城市科技创新评价研究。" + "以二十一个地级市为样本。" * 60
    (root / "甲组").mkdir()
    (root / "乙组").mkdir()
    (root / "甲组" / "论文初稿.md").write_text(
        shared + "\n初稿样本量 42。", encoding="utf-8")
    (root / "甲组" / "论文终稿.md").write_text(
        shared + "\n终稿样本量 48。", encoding="utf-8")
    (root / "乙组" / "其他记录.md").write_text(
        "与城市创新无关的记录，样本量 99。", encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    families.rebuild(conn)
    topics.rebuild(conn)
    return root, source["source_id"]


def test_collect_dedupes_family_and_respects_budget(conn, tmp_path):
    _seed(conn, tmp_path)
    result = evidence.collect(conn, "样本量", limit=3, max_chars=400)

    assert result["primary_evidence"]
    assert result["budget"]["used_chars"] <= 400
    asset_ids = [unit["asset_id"] for unit in result["primary_evidence"]]
    assert len(asset_ids) == len(set(asset_ids))
    family_ids = [unit["family_id"] for unit in result["primary_evidence"]
                  if unit["family_id"]]
    assert len(family_ids) == len(set(family_ids))
    assert result["alternatives"]
    assert all(alt["reason"] == "family_version" for alt in result["alternatives"])
    assert any(alt["asset_id"] not in asset_ids for alt in result["alternatives"])
    assert result["coverage"]["statement"].startswith("主证据按排名")
    assert "topics" in result["related_resources"]
    assert "entities" in result["related_resources"]


def test_collect_returns_section_context_when_available(conn, tmp_path):
    _seed(conn, tmp_path)
    result = evidence.collect(conn, "样本量", limit=2, max_chars=1200)
    units = [unit for unit in result["primary_evidence"] if unit["section_id"]]
    assert units
    assert any(unit["context"] for unit in units)
    assert all(len(unit["context"] or "") <= unit["chars"]
               for unit in units)


def test_collect_scope_only_returns_project_assets(conn, tmp_path):
    root, _source_id = _seed(conn, tmp_path)
    project = projects.create_project(conn, "甲组项目")
    projects.add_source_path(conn, project["project_id"], root / "甲组")

    result = evidence.collect(conn, "样本量", project_id=project["project_id"],
                              limit=3, max_chars=800)
    assert result["primary_evidence"]
    assert all("甲组" in unit["path"] for unit in result["primary_evidence"])
    assert all("甲组" in alt["path"] for alt in result["alternatives"])


def test_mcp_collect_evidence(conn, tmp_path):
    from shiyuan.mcp_server import MCPServer

    _seed(conn, tmp_path)
    server = MCPServer(conn)
    response = server.handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "collect_evidence",
                   "arguments": {"query": "样本量", "limit": 2,
                                 "max_chars": 600}}})
    result = response["result"]
    assert result["isError"] is False, result
    payload = json.loads(result["content"][0]["text"])
    assert payload["primary_evidence"]
    assert payload["scope"]["used"] == "global"
    assert payload["budget"]["used_chars"] <= 600
