from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, migrations, projects, scanner, store, task_context, task_memory
from shiyuan.mcp_server import MCPServer
from shiyuan.task_context import TaskRequest, build


@pytest.fixture()
def corpus(tmp_path):
    conn = db.connect(tmp_path / "context.db")
    db.init_db(conn)
    ids = []
    for label, body in [("试验", "检索实验 NovaSeq 试验方案 甲组 42"),
                        ("复盘", "检索实验 NovaSeq 失败原因 乙组 48")]:
        root = tmp_path / label
        root.mkdir()
        (root / (label + ".md")).write_text(body, encoding="utf-8")
        sid = store.add_source(conn, root)["source_id"]
        ids.append(sid)
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid)
    try:
        yield conn, ids
    finally:
        conn.close()


def test_multiple_sources_and_gaps(corpus, monkeypatch):
    conn, ids = corpus
    monkeypatch.setattr(task_context.search.embeddings, "semantic_chunks",
                        lambda *a, **kw: pytest.fail("unexpected vector call"))
    packet = build(conn, TaskRequest(goal="检索实验", hard_constraints=[
        "失败原因", "实验耗电量", "失败原因"], max_chars=200))
    assert len(packet["evidence"]) == 2
    assert packet["budget"]["used_chars"] == sum(len(e["snippet"]) for e in packet["evidence"]) <= 200
    assert all(e["version_id"] and e["chunk_id"] for e in packet["evidence"])
    assert packet["missing_evidence"] == [{"topic": "实验耗电量", "reason": "no_match"}]
    assert packet["meta"]["model_calls"] == 0
    one = build(conn, TaskRequest(goal="NovaSeq", source_id=ids[0]))
    assert [e["name"] for e in one["evidence"]] == ["试验.md"]
    conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=?", (ids[0],))
    assert not build(conn, TaskRequest(goal="NovaSeq", source_id=ids[0]))["evidence"]


def test_pending_update_remains_usable(corpus):
    conn, ids = corpus
    task = TaskRequest(goal="NovaSeq", source_id=ids[0])
    unit = build(conn, task)["evidence"][0]
    conn.execute("INSERT INTO version_candidates(candidate_id,source_id,asset_id,kind,created_at,updated_at)"
                 " VALUES('test',?,?,'origin_update','now','now')", (ids[0], unit["asset_id"]))
    packet = build(conn, task)
    assert packet["stale_warnings"] == ["试验.md"]
    assert packet["evidence"][0]["version_id"] == unit["version_id"]


def test_mcp_bound_scope_and_privacy(corpus):
    conn, ids = corpus
    pid = projects.create_project(conn, "项目甲")["project_id"]
    projects.add_source(conn, pid, ids[0])
    server = MCPServer(conn, project_id=pid)
    def call(**args):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "get_task_context",
                                         "arguments": {"goal": "NovaSeq", **args}}})["result"]
    def docs(**args):
        reply = call(**args)
        assert not reply["isError"], reply
        return json.loads(reply["content"][0]["text"])["evidence"]
    assert call(project_id="wrong")["isError"]
    assert call(hard_constraints=["x"] * 7)["isError"]
    assert docs(source_id=ids[1]) == []
    assert [d["name"] for d in docs()] == ["试验.md"]
    assert "path" not in docs()[0]
    private = projects.create_project(conn, "本地项目", privacy_policy="local_only")["project_id"]
    projects.add_source(conn, private, ids[0])
    assert docs() == []
    assert build(conn, TaskRequest(goal="NovaSeq", project_id=private))["evidence"]


def test_context_http_validation_and_scope(corpus):
    conn, ids = corpus
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    try:
        client = TestClient(api.app)
        def post(**args):
            return client.post("/api/cognitive/context", json={"goal": "NovaSeq", **args})
        assert post(goal=" ").status_code == 422
        assert post(project_id="missing").status_code == 400
        assert post(max_chars=10).status_code == 422
        assert post(source_id=ids[1]).json()["evidence"][0]["name"] == "复盘.md"
    finally:
        api.app.dependency_overrides.pop(api.get_conn)


def test_task_lifecycle_restores_after_reconnect(corpus):
    conn, ids = corpus
    client = TestClient(api.app)
    url = "/api/cognitive/tasks"
    payload = {"goal": "NovaSeq", "source_id": ids[0], "hard_constraints": ["试验方案"]}
    rec = client.post(url, json=payload)
    assert rec.status_code == 201, rec.text
    first = rec.json()
    endpoint = url + "/" + first["task_id"]
    assert not first["mcp_enabled"] and first["revision"] == 1
    assert client.get(url).json()["items"] == []
    assert client.get(url, params={"source_id": ids[1]}).json()["items"] == []
    assert client.get(url, params={"source_id": ids[0]}).json()["items"][0]["goal"] == "NovaSeq"
    context = client.get(endpoint).json()["context"]
    ref = context["evidence"][0]
    decision = {"revision": 1, "decision": "先扩大样本", "rationale": "试验只有42人", "next_step": "再核对",
                "references": [{k: ref[k] for k in ("location_id", "version_id", "chunk_id")}]}
    assert client.post(endpoint + "/decisions", json=decision).status_code == 201
    assert client.post(endpoint + "/decisions", json=decision).status_code == 409
    assert client.put(endpoint, json={**payload, "source_id": ids[1], "revision": 2}).status_code == 400
    assert client.put(endpoint, json={**payload, "goal": "试验方案", "revision": 2}).status_code == 200
    assert migrations.current_version(conn) >= 10
    db.init_db(conn)
    saved = client.get(endpoint).json()
    assert saved["task"]["revision"] == 3
    assert saved["task"]["hard_constraints"] == ["试验方案"]
    assert len(saved["decisions"]) == 1
    old = saved["decisions"][0]
    assert old["goal"] == "NovaSeq" and old["decision"] == "先扩大样本"
    assert old["evidence_refs"][0]["state"] == "current"
    assert not {"path", "snippet"} & old["evidence_refs"][0].keys()
    assert client.delete(endpoint + "?revision=1").status_code == 409
    assert client.delete(endpoint + "?revision=3").status_code == 200
    assert client.get(endpoint).status_code == 404
    assert conn.execute("SELECT count(*) FROM task_decisions").fetchone()[0] == 0
    assert build(conn, TaskRequest(goal="NovaSeq", source_id=ids[0]))["evidence"]


def test_decision_provenance_and_transitions(corpus):
    conn, ids = corpus
    saved = task_memory.save(conn, task_memory.SaveRequest(goal="NovaSeq", source_id=ids[0]))
    tid = saved["task_id"]
    packet = task_memory.resume(conn, tid)["context"]
    item = packet["evidence"][0]
    ref = {k: item[k] for k in ("location_id", "version_id", "chunk_id")}
    def record(**changes):
        data = task_memory.DecisionRequest(
            revision=1, decision="保留", rationale="已核对", references=[{**ref, **changes}])
        return task_memory.append_decision(conn, tid, data)
    with pytest.raises(task_memory.Changed):
        record(chunk_id="invented")
    record()
    def state():
        return task_memory.resume(conn, tid)["decisions"][0]["evidence_refs"][0]["state"]
    conn.execute("INSERT INTO version_candidates(candidate_id,source_id,asset_id,kind,created_at,updated_at)"
                 " VALUES('test',?,?,'origin_update','now','now')", (ids[0], item["asset_id"]))
    assert state() == "pending"
    conn.execute("UPDATE asset_locations SET mtime_ns=mtime_ns+100000000 WHERE source_id=?", (ids[0],))
    assert state() == "changed"
    conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=?", (ids[0],))
    assert state() == "unavailable"
    assert task_memory.resume(conn, tid)["context"]["evidence"] == []


def test_saved_tasks_require_opt_in_and_bound_scope(corpus):
    conn, ids = corpus
    pid = projects.create_project(conn, "甲")["project_id"]
    projects.add_source(conn, pid, ids[0])
    other = projects.create_project(conn, "乙")["project_id"]
    args = dict(goal="NovaSeq", project_id=pid)
    row = task_memory.save(conn, task_memory.SaveRequest(**args))
    tid = row["task_id"]
    def call(bound, **extra):
        return MCPServer(conn, project_id=bound).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "get_task_context", "arguments": {"task_id": tid, **extra}},
        })["result"]
    assert call(pid)["isError"]
    task_memory.save(conn, task_memory.UpdateRequest(**args, revision=1, mcp_enabled=True), tid)
    task_memory.append_decision(conn, tid, task_memory.DecisionRequest(
        revision=2, decision="内部结论", rationale="未公开记录"))
    assert call(other)["isError"] and call(pid, goal="覆盖")["isError"]
    result = call(pid)
    assert not result["isError"]
    data = json.loads(result["content"][0]["text"])
    assert "decisions" not in data
    assert [e["name"] for e in data["evidence"]] == ["试验.md"]
    assert "path" not in data["evidence"][0]
    conn.execute("UPDATE projects SET privacy_policy='local_only' WHERE project_id=?", (pid,))
    assert call(pid)["isError"]
    with pytest.raises(ValueError):
        task_memory.save(conn, task_memory.SaveRequest(**args, mcp_enabled=True))
    task_memory.save(conn, task_memory.UpdateRequest(**args, revision=3, mcp_enabled=False), tid)
    conn.execute("UPDATE projects SET privacy_policy='external_allowed' WHERE project_id=?", (pid,))
    assert call(pid)["isError"]


def test_project_deletion_cannot_broaden_saved_task(corpus, monkeypatch):
    conn, ids = corpus
    pid = projects.create_project(conn, "甲")["project_id"]
    projects.add_source(conn, pid, ids[0])
    row = task_memory.save(conn, task_memory.SaveRequest(goal="NovaSeq", project_id=pid, mcp_enabled=True))
    tid = row["task_id"]
    task_memory.append_decision(conn, tid, task_memory.DecisionRequest(
        revision=1, decision="保留", rationale="已核过"))
    projects.delete_project(conn, pid)
    monkeypatch.setattr(task_context, "build", lambda *_a, **_kw: pytest.fail("global fallback"))
    result = task_memory.resume(conn, tid)
    assert result["context"] is None and result["scope_issue"]
    assert result["decisions"][0]["decision"] == "保留"
    with pytest.raises(ValueError):
        task_memory.resume(conn, tid, external=True)
    assert task_memory.delete(conn, tid, 2)["deleted"]


def test_migration_from_9_keeps_existing_sources(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "upgrade.db")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version < 10))
            db.init_db(conn)
            assert migrations.current_version(conn) == 9
            sid = store.add_source(conn, tmp_path)["source_id"]
        assert migrations.apply_all(conn) == [m.version for m in migrations.MIGRATIONS if m.version >= 10]
        assert migrations.apply_all(conn) == []
        assert store.get_source(conn, sid)
    finally:
        conn.close()


def test_coverage_and_unlinked_source(corpus):
    conn, ids = corpus
    data = task_memory.SaveRequest(goal="NovaSeq", hard_constraints=["乙组", "从未出现的内容"])
    result = build(conn, data)
    assert [entry["documents"] for entry in result["coverage"]] == [2, 1, 0]
    assert result["coverage"][2]["references"] == []
    task = task_memory.save(conn, task_memory.SaveRequest(goal="NovaSeq", source_id=ids[0]))
    # Reproduce a removed library without altering unrelated test data.
    conn.execute("UPDATE task_contexts SET source_id='gone' WHERE task_id=?", (task["task_id"],))
    assert task_memory.list_saved(conn)["items"][0]["source_id"] == "gone"
    assert task_memory.resume(conn, task["task_id"])["context"] is None
