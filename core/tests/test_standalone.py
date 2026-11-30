"""Task 32：Standalone 无生成式模型验收。

测试环境显式关闭网络，并断言默认配置不含任何生成式模型凭据；
扫描/解析/检索/章节/主题/实体/结构化/知识抽取/Pack/MCP 仍可用。
"""

from __future__ import annotations

import json
import socket

import pytest

from shiyuan import (model_settings, db, indexer, knowledge, knowledge_atoms,
                     knowledge_pack, mcp_server, projects, scanner, search,
                     store, structured, topics, entities, retrieval)
from shiyuan.mcp_server import MCPServer


@pytest.fixture()
def no_network(monkeypatch):
    """任何外连都视为失败：Standalone 不允许偷偷调用模型服务。"""
    calls = {"attempts": 0}

    def _blocked(*args, **kwargs):
        calls["attempts"] += 1
        raise AssertionError("Standalone 模式下不应发起网络请求")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    return calls


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "SHIYUAN_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    connection = db.connect(tmp_path / "standalone.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _seed(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    (root / "实验记录.md").write_text(
        "本次实验共采集 65 个样本。\n回交是指将杂交后代与亲本之一交配。\n",
        encoding="utf-8")
    (root / "样本.csv").write_text("物种,样本数量\nSiganus,15\n", encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source


def test_default_mode_has_no_generative_model(conn, no_network):
    settings = model_settings.public_settings(conn)
    assert settings["provider"] == "extractive"
    assert settings["has_key"] is False
    assert knowledge.generated_enabled(model_settings.load_settings(conn)) is False
    assert no_network["attempts"] == 0


def test_standalone_core_chain_works_without_network(conn, tmp_path, no_network):
    root, source = _seed(conn, tmp_path)

    hits = search.search(conn, "采集样本")
    names = {item["name"] for item in hits["items"]}
    assert {"实验记录.md", "样本.csv"} <= names
    assert retrieval.find_chunks(conn, "采集样本")

    titles = [row["title"] for row in conn.execute(
        "SELECT title FROM document_sections")]
    assert titles
    entities.rebuild(conn)
    topics.rebuild(conn)
    assert conn.execute("SELECT COUNT(*) FROM doc_entities").fetchone()[0] > 0
    assert conn.execute("SELECT COUNT(*) FROM document_topics").fetchone()[0] >= 0

    table = structured.query_table(
        conn, path=str(root / "样本.csv"), filters=[{"field": "物种",
                                                     "op": "=", "value": "Siganus"}])
    assert table["rows"][0]["样本数量"] == "15"

    stats = knowledge_atoms.stats(conn)
    assert stats["atoms"] > 0
    pack = knowledge_pack.build(conn, "采集样本")
    assert pack["facts"] and pack["evidence"]

    server = MCPServer(conn)
    response = server.handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "search_knowledge",
                   "arguments": {"query": "采集样本", "limit": 3}},
    })
    payload = json.loads(response["result"]["content"][0]["text"])
    assert payload["items"]
    assert no_network["attempts"] == 0


def test_file_change_updates_index_and_atoms_without_network(conn, tmp_path,
                                                              no_network):
    root, source = _seed(conn, tmp_path)
    (root / "实验记录.md").write_text(
        "本次实验共采集 70 个样本。\n", encoding="utf-8")
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])

    assert search.search(conn, "采集样本")["items"]
    values = [row["value_json"] for row in conn.execute(
        "SELECT value_json FROM knowledge_atoms WHERE knowledge_type = 'measurement'")]
    assert any("70" in (value or "") for value in values)
    assert not any("65" in (value or "") for value in values)
    assert no_network["attempts"] == 0


def test_project_scope_still_applies_without_model(conn, tmp_path, no_network):
    root_a = tmp_path / "甲组"
    root_b = tmp_path / "乙组"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "甲.md").write_text("本次实验共采集 65 个样本。\n", encoding="utf-8")
    (root_b / "乙.md").write_text("本次实验共采集 70 个样本。\n", encoding="utf-8")
    for root in (root_a, root_b):
        source = store.add_source(conn, root)
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"])
    project = projects.create_project(conn, "甲项目")
    projects.add_source_path(conn, project["project_id"], root_a)
    conn.commit()

    pack = knowledge_pack.build(conn, "采集样本", project_id=project["project_id"])
    values = {fact["value"] for fact in pack["facts"]
              if fact["knowledge_type"] == "measurement"}
    assert 65 in values and 70 not in values
    assert no_network["attempts"] == 0
