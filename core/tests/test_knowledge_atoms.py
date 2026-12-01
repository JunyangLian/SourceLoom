"""Phase 4A：确定性知识抽取与候选治理（Task 27–29）。"""

from __future__ import annotations

import json

import pytest

from shiyuan import (db, indexer, knowledge_atoms, knowledge_pack, projects,
                     scanner, store)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "atoms.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _source(conn, tmp_path, files: dict[str, str]):
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    for name, content in files.items():
        (root / name).write_text(content, encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return root, source


def _atoms(conn, **where) -> list:
    sql = "SELECT * FROM knowledge_atoms"
    if where:
        sql += " WHERE " + " AND ".join(f"{key} = ?" for key in where)
    return conn.execute(sql, list(where.values())).fetchall()


def test_measurement_atom_has_source_evidence(conn, tmp_path):
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})

    rows = _atoms(conn, knowledge_type="measurement")
    assert rows
    atom = rows[0]
    assert atom["lifecycle_status"] == "active"
    assert atom["verification_level"] == "source_supported"
    assert json.loads(atom["value_json"]) == 65
    assert atom["unit"] == "个"
    evidence = conn.execute(
        "SELECT * FROM knowledge_atom_evidence WHERE atom_id = ?",
        (atom["atom_id"],)).fetchone()
    assert "65" in evidence["quote"]
    assert evidence["chunk_id"]


def test_definition_and_doi_relation_are_extracted(conn, tmp_path):
    _source(conn, tmp_path, {"方法.md":
            "回交是指将杂交后代与亲本之一交配。\n"
            "参考文献 DOI 为 10.1234/abc.567。\n"})

    assert _atoms(conn, knowledge_type="definition")
    doi = [row for row in _atoms(conn, knowledge_type="relation")
           if "10.1234/abc.567" in (row["value_json"] or "")]
    assert doi


def test_negated_uncertain_and_external_claims_are_not_extracted(conn, tmp_path):
    _source(conn, tmp_path, {"说明.md":
            "本研究未使用 GATK 进行变异检测。\n"
            "该基因可能参与脂质代谢。\n"
            "已有研究表明样本为 88 个。\n"})

    assert not _atoms(conn, knowledge_type="measurement")
    assert not _atoms(conn, knowledge_type="definition")


def test_semantic_gate_blocks_auto_promotion(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge_atoms.embedded, "verify",
                        lambda premise, claim: {"status": "ok",
                                                "supported": False})
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})

    rows = _atoms(conn, knowledge_type="measurement")
    assert rows
    assert rows[0]["lifecycle_status"] == "pending_review"
    candidate = conn.execute(
        "SELECT status, reason FROM knowledge_candidates"
        " WHERE status = 'needs_review' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    assert candidate is not None
    assert "semantic_not_supported" in (candidate["reason"] or "")


def test_deterministic_subject_must_appear_in_quote(conn, tmp_path):
    _source(conn, tmp_path, {"记录.md": "本实验共采集 65 个样本。\n"})
    chunk = conn.execute("SELECT * FROM chunks LIMIT 1").fetchone()

    result = knowledge_atoms.submit(conn, {
        "knowledge_type": "measurement", "subject": "另一研究",
        "predicate": "value", "value": 65, "value_type": "number",
        "unit": "个", "statement": "另一研究采集 65 个样本。",
    }, evidence=[{"asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
                  "chunk_id": chunk["chunk_id"], "quote": "本实验共采集 65 个样本"}])
    conn.commit()

    assert result["status"] == "rejected"
    assert "subject_not_in_quote" in result["reason"]


def test_deterministic_unsupported_predicate_is_rejected(conn, tmp_path):
    _source(conn, tmp_path, {"记录.md": "本实验共采集 65 个样本。\n"})
    chunk = conn.execute("SELECT * FROM chunks LIMIT 1").fetchone()

    result = knowledge_atoms.submit(conn, {
        "knowledge_type": "measurement", "subject": "本实验",
        "predicate": "estimated_value", "value": 65, "value_type": "number",
        "unit": "个", "statement": "本实验共采集 65 个样本。",
    }, evidence=[{"asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
                  "chunk_id": chunk["chunk_id"], "quote": "本实验共采集 65 个样本"}])
    conn.commit()

    assert result["status"] == "rejected"
    assert "unsupported_predicate" in result["reason"]


def test_extractor_capability_declarations():
    assert "numeric_statement_extractor" in knowledge_atoms.EXTRACTORS
    extractor = knowledge_atoms.EXTRACTORS["numeric_statement_extractor"]
    assert extractor["knowledge_types"] == {"measurement"}
    assert extractor["predicates"] == {"value"}
    assert extractor["auto_promote"] is True
    assert extractor["known_failure"]
    assert knowledge_atoms.EXTRACTOR_VERSION == "1.1"


def test_same_statement_from_two_files_shares_one_atom(conn, tmp_path):
    _source(conn, tmp_path, {
        "甲.md": "甲文件补充说明。\n实验共采集 12 个样本。\n",
        "乙.md": "乙文件其他说明。\n实验共采集 12 个样本。\n",
    })

    rows = _atoms(conn, knowledge_type="measurement")
    assert len(rows) == 1
    evidence = conn.execute(
        "SELECT COUNT(DISTINCT asset_id) FROM knowledge_atom_evidence"
        " WHERE atom_id = ?", (rows[0]["atom_id"],)).fetchone()[0]
    assert evidence == 2


def test_quote_not_in_source_is_rejected(conn, tmp_path):
    _source(conn, tmp_path, {"记录.md": "普通说明文字。\n"})
    chunk = conn.execute("SELECT * FROM chunks LIMIT 1").fetchone()

    result = knowledge_atoms.submit(conn, {
        "knowledge_type": "measurement", "subject": "样本",
        "predicate": "value", "value": 99, "value_type": "number",
        "unit": "个", "statement": "样本 99 个。",
    }, evidence=[{"asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
                  "chunk_id": chunk["chunk_id"], "quote": "样本 99 个"}])
    conn.commit()

    assert result["status"] == "rejected"
    assert "quote_not_found" in result["reason"]
    assert not _atoms(conn, knowledge_type="measurement")


def test_model_source_enters_review_instead_of_active(conn, tmp_path):
    _source(conn, tmp_path, {"记录.md": "模型提到 33 个样本。\n"})
    chunk = conn.execute("SELECT * FROM chunks LIMIT 1").fetchone()

    result = knowledge_atoms.submit(conn, {
        "knowledge_type": "measurement", "subject": "模型",
        "predicate": "value", "value": 33, "value_type": "number",
        "unit": "个", "statement": "模型提到 33 个样本。",
    }, source="external_model",
        evidence=[{"asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
                   "chunk_id": chunk["chunk_id"],
                   "quote": "模型提到 33 个样本"}])
    conn.commit()

    # 候选状态如实反映“待审核”，而不是把 pending_review 原子称作已晋升。
    assert result["status"] == "needs_review"
    atom = _atoms(conn, knowledge_type="measurement")[0]
    assert atom["lifecycle_status"] == "pending_review"
    assert knowledge_atoms.search(conn, "样本")["total"] == 0
    candidate = conn.execute(
        "SELECT tier, verification_level, status FROM knowledge_candidates"
        " WHERE candidate_id = ?", (result["candidate_id"],)).fetchone()
    assert candidate["tier"] == "B"
    assert candidate["verification_level"] == "quote_verified"
    assert candidate["status"] == "needs_review"


def test_changed_file_replaces_old_atoms(conn, tmp_path):
    root, source = _source(conn, tmp_path, {"记录.md": "本次实验共采集 65 个样本。\n"})
    assert _atoms(conn, knowledge_type="measurement")

    (root / "记录.md").write_text("本次实验共采集 70 个样本。\n", encoding="utf-8")
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])

    values = [json.loads(row["value_json"]) for row in _atoms(conn)]
    assert 70 in values
    assert 65 not in values


def test_table_field_is_materialized_without_cell_rows(conn, tmp_path):
    _source(conn, tmp_path, {"样本.csv": "物种,样本数量\nSiganus,15\n"})

    rows = [row for row in _atoms(conn, predicate="table_field")]
    assert rows
    assert any("样本数量" in (row["value_json"] or "") for row in rows)
    # 不应对每个单元格生成原子知识。
    assert len(rows) <= 2


def test_stats_and_pending_cover_all_assets(conn, tmp_path):
    _source(conn, tmp_path, {"甲.md": "本次实验共采集 5 个样本。\n",
                             "乙.md": "本次实验共采集 6 个样本。\n"})

    stats = knowledge_atoms.stats(conn)
    assert stats["atoms"] > 0
    assert stats["coverage"]["pending"] == 0
    assert stats["coverage"]["extracted"] == stats["coverage"]["documents"]


def test_pack_exposes_facts_and_evidence(conn, tmp_path):
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})

    pack = knowledge_pack.build(conn, "采集了多少样本", level=2)

    assert pack["facts"]
    assert pack["facts"][0]["knowledge_type"] == "measurement"
    assert pack["source_statements"]
    assert pack["related_documents"]
    assert pack["conflicts"] == []
    assert pack["budget"]["used_facts"] == len(pack["facts"])


def test_pack_respects_project_scope(conn, tmp_path):
    root_a = tmp_path / "甲组"
    root_b = tmp_path / "乙组"
    root_a.mkdir()
    root_b.mkdir()
    (root_a / "甲.md").write_text("本次实验共采集 65 个样本。\n", encoding="utf-8")
    (root_b / "乙.md").write_text("本次实验共采集 70 个样本。\n", encoding="utf-8")
    source_a = store.add_source(conn, root_a)
    source_b = store.add_source(conn, root_b)
    for source in (source_a, source_b):
        scanner.scan_source(conn, source["source_id"])
        indexer.index_pending(conn, source["source_id"])
    project = projects.create_project(conn, "甲项目")
    projects.add_source_path(conn, project["project_id"], root_a)
    conn.commit()

    pack = knowledge_pack.build(conn, "采集样本", project_id=project["project_id"])

    values = {fact["value"] for fact in pack["facts"]
              if fact["knowledge_type"] == "measurement"}
    assert 65 in values
    assert 70 not in values


def test_empty_pack_does_not_fabricate(conn):
    pack = knowledge_pack.build(conn, "")

    assert pack["facts"] == []
    assert pack["missing_evidence"] == []
    assert pack["coverage"]["reason"] == "empty_query"


def test_compiled_page_is_derived_and_source_linked(conn, tmp_path):
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})

    page = knowledge_pack.compile_page(conn)
    sections = {section["id"]: section for section in page["sections"]}
    assert sections["measurement"]["items"]
    item = sections["measurement"]["items"][0]
    assert item["atom_id"].startswith("kn_")
    assert item["evidence_assets"]
    assert sections["sources"]["items"]
    assert page["statement"].startswith("知识页是派生视图")


def test_pack_runs_single_search_per_question(conn, tmp_path, monkeypatch):
    """Knowledge Pack 复用同一次检索，避免昂贵查询被重复执行。"""
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})
    from shiyuan import search as search_module

    calls = {"n": 0}
    original = search_module.search

    def _counting(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(search_module, "search", _counting)
    knowledge_pack.build(conn, "采集样本", level=2)

    assert calls["n"] == 1


def test_pack_api_route_uses_knowledge(conn, tmp_path, monkeypatch):
    _source(conn, tmp_path, {"实验记录.md": "本次实验共采集 65 个样本。\n"})
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    from fastapi.testclient import TestClient

    from shiyuan.api import app, get_conn

    app.dependency_overrides[get_conn] = lambda: conn
    try:
        with TestClient(app) as client:
            payload = client.get("/api/knowledge/pack",
                                 params={"q": "采集样本"}).json()
    finally:
        app.dependency_overrides.clear()

    assert payload["facts"]
    assert payload["facts"][0]["knowledge_type"] == "measurement"
    assert payload["evidence"]
