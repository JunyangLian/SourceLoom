"""Personal Agent（Beta 2）迁移、持久化、幂等、并发冲突与隔离回归测试。"""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from shiyuan import (
    api,
    db,
    external,
    indexer,
    migrations,
    personal_agent,
    projects,
    scanner,
    smart_search,
    store,
    task_context,
    task_memory,
)
from shiyuan.mcp_server import MCPServer


def _uuid() -> str:
    return uuid.uuid4().hex


@pytest.fixture()
def pg_env(tmp_path):
    conn = db.connect(tmp_path / "pa_beta2.db")
    db.init_db(conn)
    root = tmp_path / "lib"
    root.mkdir()
    (root / "说明.md").write_text("# 项目资料\n连续运行 72 小时验收。", encoding="utf-8")
    sid = store.add_source(conn, root, label="项目资料")["source_id"]
    scanner.scan_source(conn, sid)
    indexer.index_pending(conn, sid, ignore_budget=True)

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield conn, client, sid, root
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def test_migration_from_11_preserves_data_and_is_idempotent(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "upgrade_11_to_12.db")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version < 12))
            patch.setattr(db, "SCHEMA_VERSION", 11)
            db.init_db(conn)
            assert migrations.current_version(conn) == 11

            root = tmp_path / "docs"
            root.mkdir()
            (root / "a.md").write_text("老版本资料 正文 123", encoding="utf-8")
            sid = store.add_source(conn, root, label="老库")["source_id"]
            scanner.scan_source(conn, sid)
            indexer.index_pending(conn, sid, ignore_budget=True)

            old_task = task_memory.save(conn, task_memory.SaveRequest(goal="旧检索任务", source_id=sid))
            task_memory.append_decision(
                conn,
                old_task["task_id"],
                task_memory.DecisionRequest(revision=1, decision="继续观察", rationale="保留旧记录"),
            )
            smart_res = smart_search.run(conn, smart_search.Turn(text="老版本资料"))

        expected = [m.version for m in migrations.MIGRATIONS if m.version >= 12]
        assert migrations.apply_all(conn) == expected
        assert migrations.apply_all(conn) == []
        assert migrations.current_version(conn) == db.SCHEMA_VERSION
        db.init_db(conn)
        assert migrations.current_version(conn) == db.SCHEMA_VERSION

        # 既有来源、旧检索任务、决策与智能检索会话全部完整可读
        assert store.get_source(conn, sid) is not None
        resumed_old = task_memory.resume(conn, old_task["task_id"])
        assert resumed_old["task"]["goal"] == "旧检索任务"
        assert len(resumed_old["decisions"]) == 1
        resumed_smart = smart_search.resume(conn, smart_res["session_id"])
        assert resumed_smart["session_id"] == smart_res["session_id"]
    finally:
        conn.close()


def test_transaction_rollback_leaves_no_half_records(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "rollback.db")
    db.init_db(conn)
    try:
        from shiyuan.personal_agent import models, tasks

        orig_execute = conn.execute

        def failing_execute(sql, params=None):
            if "INSERT INTO pa_checkpoints" in sql:
                raise RuntimeError("simulated checkpoint write failure")
            return orig_execute(sql, params)

        monkeypatch.setattr(conn, "execute", failing_execute)
        with pytest.raises(RuntimeError, match="simulated checkpoint write failure"):
            tasks.create_task(
                conn,
                models.CreateTaskRequest(
                    request_id=_uuid(),
                    goal="写入失败回滚校验",
                    progress="一半",
                    next_step="验证",
                    references=[],
                ),
            )
        monkeypatch.undo()
        assert conn.execute("SELECT COUNT(*) FROM pa_tasks").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM pa_checkpoints").fetchone()[0] == 0
    finally:
        conn.close()


def test_pa10_text_only_crud_list_history_and_readonly_invariants(pg_env):
    conn, client, sid, _root = pg_env

    # 创建两项无引用任务（PA10），支持文字过滤、分页及只读不变性
    r1 = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "纯文字待办 100%_完成度",
            "source_id": sid,
            "hard_constraints": ["指标一", "指标二", "指标一"],
            "progress": "已整理初步想法",
            "next_step": "明天补充正文引用",
            "references": [],
        },
    )
    assert r1.status_code == 201, r1.text
    t1 = r1.json()
    assert t1["revision"] == 1

    r2 = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "第二个科研笔记",
            "source_id": None,
            "hard_constraints": [],
            "progress": "纯手写进度",
            "next_step": "查找资料",
            "references": [],
        },
    )
    assert r2.status_code == 201, r2.text
    t2 = r2.json()

    # 列表降序、LIKE 特殊字符转义、分页
    all_list = client.get("/api/personal-agent/tasks").json()
    assert all_list["total"] == 2
    assert [item["task_id"] for item in all_list["items"]] == [t2["task_id"], t1["task_id"]]

    filtered = client.get("/api/personal-agent/tasks", params={"q": "100%_"}).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["task_id"] == t1["task_id"]

    # 更新第 1 个任务形成 revision 2（硬去重：指标一、指标二）
    upd = client.put(
        f"/api/personal-agent/tasks/{t1['task_id']}",
        json={
            "request_id": _uuid(),
            "base_revision": 1,
            "goal": "纯文字待办 更新版",
            "hard_constraints": ["指标一", "指标二"],
            "progress": "更新了进度",
            "next_step": "继续执行",
            "references": [],
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["revision"] == 2

    # 禁止 PUT 传入未知字段（例如 source_id）
    bad_scope = client.put(
        f"/api/personal-agent/tasks/{t1['task_id']}",
        json={
            "request_id": _uuid(),
            "base_revision": 2,
            "source_id": None,
            "goal": "尝试偷改范围",
        },
    )
    assert bad_scope.status_code == 422

    # 只读重开、历史、review 均不得增加 checkpoint 或改 revision/updated_at
    before_reopen = conn.execute(
        "SELECT revision, updated_at FROM pa_tasks WHERE task_id = ?", (t1["task_id"],)
    ).fetchone()
    reopened = client.get(f"/api/personal-agent/tasks/{t1['task_id']}")
    assert reopened.status_code == 200
    body = reopened.json()
    assert body["task"]["revision"] == 2
    assert body["checkpoint"]["progress"] == "更新了进度"
    assert body["checkpoint"]["evidence_refs"] == []
    assert body["review"]["items"] == []

    hist = client.get(f"/api/personal-agent/tasks/{t1['task_id']}/history").json()
    assert hist["total"] == 2
    assert [item["revision"] for item in hist["items"]] == [2, 1]
    assert hist["items"][1]["goal"] == "纯文字待办 100%_完成度"

    rev_check = client.post(
        "/api/personal-agent/review",
        json={"task_id": t1["task_id"], "base_revision": 2, "references": []},
    )
    assert rev_check.status_code == 200
    assert rev_check.json()["stale_revision"] is False

    after_reads = conn.execute(
        "SELECT revision, updated_at FROM pa_tasks WHERE task_id = ?", (t1["task_id"],)
    ).fetchone()
    assert after_reads["revision"] == before_reopen["revision"]
    assert after_reads["updated_at"] == before_reopen["updated_at"]


def test_request_id_idempotency_replay_conflict_and_delete_cleanup(pg_env):
    conn, client, sid, _root = pg_env
    req_id = _uuid()
    payload = {
        "request_id": req_id,
        "goal": "幂等任务",
        "source_id": sid,
        "hard_constraints": [],
        "progress": "v1",
        "next_step": "n1",
        "references": [],
    }
    first = client.post("/api/personal-agent/tasks", json=payload)
    assert first.status_code == 201
    tid = first.json()["task_id"]

    # 完全相同的重放返回已有任务，不新建任务或检查点
    replay = client.post("/api/personal-agent/tasks", json=payload)
    assert replay.status_code == 201
    assert replay.json()["task_id"] == tid
    assert replay.json()["revision"] == 1
    assert conn.execute("SELECT COUNT(*) FROM pa_tasks").fetchone()[0] == 1

    # 同 request_id 不同内容返回 409 且不泄露原任务信息
    tampered = client.post(
        "/api/personal-agent/tasks",
        json={**payload, "goal": "完全不同的目标"},
    )
    assert tampered.status_code == 409
    detail = tampered.json()["detail"]
    assert detail["code"] == "request_id_reused"
    assert "幂等任务" not in str(detail)
    assert tid not in str(detail)

    # 错误修订号删除返回 409，正确修订号删除成功并级联清除 checkpoints
    assert client.delete(f"/api/personal-agent/tasks/{tid}?revision=9").status_code == 409
    deleted = client.delete(f"/api/personal-agent/tasks/{tid}?revision=1")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert conn.execute("SELECT COUNT(*) FROM pa_checkpoints").fetchone()[0] == 0
    assert client.get(f"/api/personal-agent/tasks/{tid}").status_code == 404


def test_pa08_real_concurrent_updates_allow_at_most_one_winner(tmp_path):
    from shiyuan.personal_agent import models, tasks

    conn_setup = db.connect(tmp_path / "pa_conc.db")
    db.init_db(conn_setup)
    try:
        created = tasks.create_task(
            conn_setup,
            models.CreateTaskRequest(
                request_id=_uuid(),
                goal="并发抢占任务",
                progress="初始进度",
                next_step="待并发保存",
                references=[],
            ),
        )
        tid = created["task_id"]
    finally:
        conn_setup.close()

    # PA08：两个独立数据库连接同时读取 revision 1 后先后/并发提交不同进度
    barrier = threading.Barrier(2)

    def worker(progress_text: str):
        c = db.connect()
        try:
            barrier.wait(timeout=10)
            res = tasks.update_task(
                c,
                tid,
                models.UpdateTaskRequest(
                    request_id=_uuid(),
                    base_revision=1,
                    goal="并发抢占任务",
                    progress=progress_text,
                    next_step="各自提交",
                    references=[],
                ),
            )
            return ("ok", res)
        except models.PaError as exc:
            return ("err", exc.status_code, exc.detail)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker, "窗口A保存的进度")
        f2 = pool.submit(worker, "窗口B保存的进度")
        outcomes = [f1.result(), f2.result()]

    winners = [o for o in outcomes if o[0] == "ok"]
    losers = [o for o in outcomes if o[0] == "err"]
    assert len(winners) == 1
    assert winners[0][1]["revision"] == 2
    assert len(losers) == 1
    assert losers[0][1] == 409
    assert losers[0][2]["code"] == "revision_conflict"
    assert losers[0][2]["current_revision"] == 2

    verify_conn = db.connect()
    try:
        assert verify_conn.execute("SELECT COUNT(*) FROM pa_checkpoints WHERE task_id = ?", (tid,)).fetchone()[0] == 2
        row = verify_conn.execute("SELECT revision FROM pa_tasks WHERE task_id = ?", (tid,)).fetchone()
        assert row["revision"] == 2
    finally:
        verify_conn.close()


def test_concurrent_same_request_id_and_put_vs_delete_race(tmp_path):
    from shiyuan.personal_agent import models, tasks

    conn_setup = db.connect(tmp_path / "pa_race2.db")
    db.init_db(conn_setup)
    conn_setup.close()

    # 1. 两个独立连接并发使用同一个 request_id 提交创建
    shared_req_id = _uuid()
    b1 = threading.Barrier(2)

    def create_worker():
        c = db.connect()
        try:
            b1.wait(timeout=10)
            return tasks.create_task(
                c,
                models.CreateTaskRequest(
                    request_id=shared_req_id,
                    goal="并发幂等创建",
                    progress="进度",
                    next_step="下一步",
                    references=[],
                ),
            )
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(create_worker)
        f2 = pool.submit(create_worker)
        r1 = f1.result()
        r2 = f2.result()
    assert r1["task_id"] == r2["task_id"]
    assert r1["revision"] == 1 and r2["revision"] == 1

    # 2. 两个独立连接对同一 revision 并发执行 PUT 与 DELETE
    tid = r1["task_id"]
    b2 = threading.Barrier(2)

    def put_worker():
        c = db.connect()
        try:
            b2.wait(timeout=10)
            return ("put_ok", tasks.update_task(
                c,
                tid,
                models.UpdateTaskRequest(
                    request_id=_uuid(),
                    base_revision=1,
                    goal="更新竞争",
                    progress="新进度",
                    next_step="继续",
                    references=[],
                ),
            ))
        except models.PaError as exc:
            return ("put_err", exc.status_code, exc.code)
        finally:
            c.close()

    def del_worker():
        c = db.connect()
        try:
            b2.wait(timeout=10)
            return ("del_ok", tasks.delete_task(c, tid, 1))
        except models.PaError as exc:
            return ("del_err", exc.status_code, exc.code)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_put = pool.submit(put_worker)
        f_del = pool.submit(del_worker)
        put_res, del_res = f_put.result(), f_del.result()

    if del_res[0] == "del_ok":
        assert put_res[0] == "put_err" and put_res[1] == 404
    else:
        assert put_res[0] == "put_ok"
        assert del_res == ("del_err", 409, "revision_conflict")


def test_pa12_beta_and_legacy_tasks_smart_search_mcp_stay_isolated(pg_env):
    conn, client, sid, root = pg_env
    # 建立旧检索任务、决策与智能检索历史
    old = task_memory.save(conn, task_memory.SaveRequest(goal="旧检索任务", source_id=sid, mcp_enabled=True))
    task_memory.append_decision(
        conn,
        old["task_id"],
        task_memory.DecisionRequest(revision=1, decision="旧结论", rationale="保留旧模块"),
    )
    smart = smart_search.run(conn, smart_search.Turn(text="连续运行", source_id=sid))
    pid = projects.create_project(conn, "外部项目")["project_id"]
    projects.add_source(conn, pid, sid)

    # 创建并删除 Beta 任务
    created = client.post(
        "/api/personal-agent/tasks",
        json={
            "request_id": _uuid(),
            "goal": "BETA_ONLY_TASK",
            "source_id": sid,
            "progress": "BETA_SECRET_PROGRESS",
            "next_step": "BETA_SECRET_NEXT",
        },
    ).json()
    tid = created["task_id"]

    # 旧列表与智能检索列表看不到 Beta 任务；Beta 列表看不到旧任务
    old_goals = [item["goal"] for item in client.get("/api/cognitive/tasks", params={"source_id": sid}).json()["items"]]
    assert "BETA_ONLY_TASK" not in old_goals
    beta_goals = [item["goal"] for item in client.get("/api/personal-agent/tasks").json()["items"]]
    assert beta_goals == ["BETA_ONLY_TASK"]
    assert old["task_id"] not in {item["task_id"] for item in client.get("/api/personal-agent/tasks").json()["items"]}

    # MCP 读取完全看不到 Beta 任务及其笔记
    mcp_server = MCPServer(conn, project_id=pid)
    mcp_by_tid = mcp_server.handle({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_task_context", "arguments": {"task_id": tid}},
    })["result"]
    assert mcp_by_tid["isError"] is True
    mcp_normal = mcp_server.handle({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "get_task_context", "arguments": {"goal": "连续运行"}},
    })["result"]
    assert not mcp_normal["isError"]
    assert "BETA_SECRET_PROGRESS" not in mcp_normal["content"][0]["text"]
    assert tid not in mcp_normal["content"][0]["text"]

    # 删除 Beta 任务不影响原文件、旧任务、智能检索及 MCP
    assert client.delete(f"/api/personal-agent/tasks/{tid}?revision=1").status_code == 200
    assert (root / "说明.md").read_text(encoding="utf-8") == "# 项目资料\n连续运行 72 小时验收。"
    assert task_memory.resume(conn, old["task_id"])["task"]["goal"] == "旧检索任务"
    assert smart_search.resume(conn, smart["session_id"])["session_id"] == smart["session_id"]


def test_personal_agent_auth_rejects_anonymous_and_external_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("SHIYUAN_HOME", str(tmp_path / "auth_home"))
    monkeypatch.setenv("SHIYUAN_WATCH", "0")
    monkeypatch.setenv("SHIYUAN_API_AUTH", "on")
    monkeypatch.setenv("SHIYUAN_API_TOKEN", "desktop-secret-token-value")

    conn = db.connect()
    db.init_db(conn)
    pid = projects.create_project(conn, "外部可读项目", privacy_policy="external_allowed")["project_id"]
    issued = external.create_client(conn, preset="custom", transport="http", name="ext-agent", project_id=pid)
    auth_header = external.client_config(conn, issued["client_id"])["http"]["authorization"]
    conn.close()

    ext_headers = {"Authorization": auth_header}
    desk_headers = {"Authorization": "Bearer desktop-secret-token-value"}

    with TestClient(api.app) as client:
        assert client.get("/api/personal-agent/tasks").status_code == 401
        assert client.get("/api/personal-agent/tasks", headers=ext_headers).status_code == 403
        assert client.post("/api/personal-agent/candidates", json={"goal": "测试"}, headers=ext_headers).status_code == 403
        assert client.post(
            "/api/personal-agent/tasks",
            json={"request_id": _uuid(), "goal": "越权"},
            headers=ext_headers,
        ).status_code == 403

        ok_list = client.get("/api/personal-agent/tasks", headers=desk_headers)
        assert ok_list.status_code == 200
        ok_create = client.post(
            "/api/personal-agent/tasks",
            json={"request_id": _uuid(), "goal": "桌面端已鉴权任务"},
            headers=desk_headers,
        )
        assert ok_create.status_code == 201
        tid = ok_create.json()["task_id"]
        assert client.delete(f"/api/personal-agent/tasks/{tid}?revision=1", headers=desk_headers).status_code == 200
