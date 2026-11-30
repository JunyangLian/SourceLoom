"""Task 51：候选分级治理、批量审核、积压统计与过期标记。"""

from __future__ import annotations

import pytest

from shiyuan import (db, indexer, knowledge_atoms, knowledge_governance,
                     scanner, store)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "governance.db")
    db.init_db(connection)
    yield connection
    connection.close()


def _chunk(conn, tmp_path, text: str = "本次实验共采集 70 批样本。\n"):
    root = tmp_path / "资料"
    root.mkdir(exist_ok=True)
    (root / "记录.md").write_text(text, encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return conn.execute("SELECT * FROM chunks LIMIT 1").fetchone()


def _submit(conn, chunk, *, source="external_model", value=70,
            subject="本次实验", quote="本次实验共采集 70 批样本",
            unit="批", knowledge_type="measurement", predicate="value",
            statement="本次实验共采集 70 批样本。"):
    result = knowledge_atoms.submit(conn, {
        "knowledge_type": knowledge_type, "subject": subject,
        "predicate": predicate, "value": value,
        "value_type": "number" if isinstance(value, (int, float)) else "string",
        "unit": unit, "statement": statement,
    }, source=source, evidence=[{
        "asset_id": chunk["asset_id"], "version_id": chunk["version_id"],
        "chunk_id": chunk["chunk_id"], "quote": quote,
    }])
    conn.commit()
    return result


def test_quote_verified_model_candidate_waits_for_review(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    result = _submit(conn, chunk)
    assert result["status"] == "needs_review"
    row = conn.execute(
        "SELECT * FROM knowledge_candidates WHERE candidate_id = ?",
        (result["candidate_id"],)).fetchone()
    assert row["tier"] == "B"
    assert row["verification_level"] == "quote_verified"
    assert row["priority"] >= 80
    atom = conn.execute(
        "SELECT * FROM knowledge_atoms WHERE atom_id = ?", (result["atom_id"],)
    ).fetchone()
    assert atom["lifecycle_status"] == "pending_review"


def test_unverifiable_candidate_is_tier_c(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    result = _submit(conn, chunk, value=99, quote="本次实验共采集 70 批样本")
    # 数值不在引文中：提交校验直接拒绝，reason 记录在候选上。
    assert result["status"] == "rejected"
    assert any("value_not_in_quote" in reason for reason in result["reason"])


def test_semantic_relation_needs_individual_review(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    result = _submit(
        conn, chunk, source="external_agent", knowledge_type="conclusion",
        predicate="conclusion", value="样本质量合格", unit="",
        subject="本次实验", quote="本次实验共采集 70 批样本",
        statement="本次实验的结论是样本质量合格。")
    assert result["status"] == "needs_review"
    row = conn.execute(
        "SELECT * FROM knowledge_candidates WHERE candidate_id = ?",
        (result["candidate_id"],)).fetchone()
    assert row["tier"] == "C"
    approved = knowledge_governance.bulk_review(
        conn, [row["candidate_id"]], "approve", actor="tester")
    assert approved["handled_count"] == 0
    assert approved["skipped"][0]["reason"] == "tier_requires_individual_review"


def test_single_review_approve_activates_atom(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    result = _submit(conn, chunk)
    candidate_id = result["candidate_id"]
    reviewed = knowledge_governance.review(
        conn, candidate_id, "approve", actor="tester", reason="人工核对原文")
    conn.commit()
    assert reviewed["status"] == "approved"
    atom = conn.execute(
        "SELECT lifecycle_status FROM knowledge_atoms WHERE atom_id = ?",
        (result["atom_id"],)).fetchone()
    assert atom["lifecycle_status"] == "active"
    assert knowledge_atoms.search(conn, "样本")["total"] == 1
    events = conn.execute(
        "SELECT action FROM knowledge_candidate_events WHERE candidate_id = ?",
        (candidate_id,)).fetchall()
    assert "review_approve" in {row["action"] for row in events}


def test_bulk_approve_handles_quote_verified_and_skips_semantic(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    good = _submit(conn, chunk)
    assert good["status"] == "needs_review"
    bad = _submit(
        conn, chunk, source="external_agent", knowledge_type="conclusion",
        predicate="conclusion", value="质量合格", unit="", subject="本次实验",
        quote="本次实验共采集 70 批样本",
        statement="本次实验的结论是质量合格。")
    ids = [row["candidate_id"] for row in conn.execute(
        "SELECT candidate_id FROM knowledge_candidates"
        " WHERE status = 'needs_review' ORDER BY created_at")]
    result = knowledge_governance.bulk_review(conn, ids, "approve", actor="tester")
    conn.commit()
    assert result["handled_count"] == 1
    assert result["skipped_count"] == 1


def test_backlog_counts_and_expire_keeps_audit(conn, tmp_path):
    chunk = _chunk(conn, tmp_path)
    result = _submit(conn, chunk)
    backlog = knowledge_governance.backlog(conn, overdue_days=0)
    assert backlog["review_queue"] == 1
    assert backlog["tiers"].get("B") == 1
    assert backlog["overdue"] == 1

    expired = knowledge_governance.expire_stale(conn, days=0, actor="tester")
    conn.commit()
    assert expired["expired"] == 1
    row = conn.execute(
        "SELECT status FROM knowledge_candidates WHERE candidate_id = ?",
        (result["candidate_id"],)).fetchone()
    assert row["status"] == "expired"
    actions = {row["action"] for row in conn.execute(
        "SELECT action FROM knowledge_candidate_events")}
    assert "expire" in actions
    # 过期只标记，不删除候选记录。
    assert conn.execute(
        "SELECT COUNT(*) FROM knowledge_candidates WHERE candidate_id = ?",
        (result["candidate_id"],)).fetchone()[0] == 1


def test_candidate_api_queue_and_review(conn, tmp_path, monkeypatch):
    chunk = _chunk(conn, tmp_path)
    result = _submit(conn, chunk)
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "apphome"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    from fastapi.testclient import TestClient

    from shiyuan.api import app, get_conn

    app.dependency_overrides[get_conn] = lambda: conn
    try:
        with TestClient(app) as client:
            queue = client.get("/api/knowledge/candidates").json()
            backlog = client.get(
                "/api/knowledge/candidates/backlog").json()
            reviewed = client.post(
                "/api/knowledge/candidates/review",
                json={"candidate_ids": [result["candidate_id"]],
                      "action": "approve", "reason": "api 测试"}).json()
    finally:
        app.dependency_overrides.clear()

    assert queue["total"] >= 1
    assert backlog["review_queue"] >= 1
    assert reviewed["handled_count"] == 1
    atom = conn.execute(
        "SELECT lifecycle_status FROM knowledge_atoms WHERE atom_id = ?",
        (result["atom_id"],)).fetchone()
    assert atom["lifecycle_status"] == "active"
