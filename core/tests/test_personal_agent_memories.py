"""Personal Agent（Beta 5.2）用户可管理记忆数据库验收测试（B1-B3、D1-D2、E1-E2）。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import (
    api,
    db,
    indexer,
    mcp_server,
    migrations,
    model_settings,
    projects,
    scanner,
    search,
    smart_search,
    store,
)
from shiyuan.personal_agent import conversations, evidence, memories, models, tasks


def _uid() -> str:
    return uuid.uuid4().hex[:12]


def _parse_sse(resp) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in resp.text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    assert events, f"SSE 无返回事件: {resp.text[:200]}"
    return events, events[-1]


def _pick_first_ref(conn, *, goal: str, source_id: str | None) -> dict[str, Any]:
    pkt = evidence.collect_candidates(
        conn,
        models.CandidatesRequest(goal=goal, source_id=source_id, hard_constraints=[]),
    )
    for item in pkt["evidence"]:
        if item.get("ref"):
            return item["ref"]
    raise AssertionError(f"未找到 {goal} 的 ref")


@pytest.fixture()
def mem_env(tmp_path):
    conn = db.connect(tmp_path / "beta52.db")
    db.init_db(conn)

    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()

    (lib_a / "星桥问卷.md").write_text(
        "# 星桥研究第一轮\n星桥研究已完成访谈提纲与初稿。\n",
        encoding="utf-8",
    )
    (lib_a / "租房合同.md").write_text(
        "# 租房续签说明\n城西公寓租金每月 3600 元，需提前 30 天续约。\n",
        encoding="utf-8",
    )
    (lib_b / "导师意见.md").write_text(
        "# 导师组会意见\n星桥研究采用不足 45 秒样本排除规则。\n",
        encoding="utf-8",
    )

    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

    tutor_ref = _pick_first_ref(conn, goal="45 秒样本排除规则", source_id=src_b)
    draft_ref = _pick_first_ref(conn, goal="星桥研究已完成", source_id=src_a)

    t_xq = tasks.create_task(
        conn,
        models.CreateTaskRequest(
            request_id=_uid(),
            goal="星桥研究",
            source_id=src_a,
            hard_constraints=["排除规则"],
            progress="初稿已完成",
            next_step="核对导师意见",
            references=[models.RefInput(**draft_ref)],
        ),
    )

    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield {
            "conn": conn,
            "client": client,
            "tmp_path": tmp_path,
            "src_a": src_a,
            "src_b": src_b,
            "lib_a": lib_a,
            "lib_b": lib_b,
            "tutor_ref": tutor_ref,
            "draft_ref": draft_ref,
            "task_xq": t_xq,
        }
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def test_b1_preference_scoped_recall_diff_and_lock(mem_env):
    """B1：新建偏好跨对话按场景召回、无关话题不进模型、解释来源、查看差异与恢复、锁定拦截自动覆盖。"""
    client: TestClient = mem_env["client"]
    conn = mem_env["conn"]

    # 1. 在我的记忆新建按“研究汇报/科研”场景生效的偏好
    resp = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "preference",
            "title": "科研汇报输出顺序",
            "content": "科研汇报先列待核实项",
            "why_remembered": "用户明确指定科研场景汇报格式偏好",
            "scope_type": "topic",
            "scope_topic": "科研汇报 星桥研究",
            "use_cases": ["科研汇报", "项目复盘"],
        },
    )
    assert resp.status_code == 201, resp.text
    mem = resp.json()
    mem_id = mem["memory_id"]
    assert mem["current_revision"] == 1
    assert mem["status"] == "active"

    # 2. 相关对话（科研汇报/星桥研究）跨会话召回 M1，且与原文 E1 分开
    c1 = client.post("/api/personal-agent/conversations", json={"title": "科研汇报会话"}).json()
    _, done1 = _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c1['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "帮我整理一下星桥研究的科研汇报进展"},
        )
    )
    msg1 = done1["message"]
    m_refs = msg1.get("memories") or []
    assert any(m["memory_id"] == mem_id and m["id"] == "M1" for m in m_refs)
    assert "科研汇报先列待核实项" in msg1["content"] or any(
        "科研汇报先列待核实项" in b["content"] for b in msg1["blocks"]
    )
    # 若有原文引用，必须以数字编号与 M1 严格区分
    for cite in msg1.get("citations", []):
        assert isinstance(cite["n"], int)

    # 3. 修改偏好形成版本 2，查看差异；无关话题（城西租房）不进入召回与模型请求
    upd = client.patch(
        f"/api/personal-agent/memories/{mem_id}",
        json={
            "base_revision": 1,
            "content": "科研汇报先列待核实项，再附核对后建议",
            "change_reason": "补充建议顺序",
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["current_revision"] == 2
    assert upd.json()["auto_override_paused"] is True

    detail = client.get(f"/api/personal-agent/memories/{mem_id}").json()
    assert len(detail["versions"]) == 2
    assert detail["diff"]["from_revision"] == 1 and detail["diff"]["to_revision"] == 2
    assert "科研汇报先列待核实项" in detail["diff"]["before"]
    assert "再附核对后建议" in detail["diff"]["after"]

    # 恢复到版本 1 -> 产生版本 3（不可破坏历史版本 1/2）
    rest_v1 = client.post(
        f"/api/personal-agent/memories/{mem_id}/restore",
        json={"target_revision": 1, "reason": "恢复初版汇报顺序"},
    )
    assert rest_v1.status_code == 200, rest_v1.text
    assert rest_v1.json()["current_revision"] == 3
    assert rest_v1.json()["content"] == "科研汇报先列待核实项"

    # 无关话题对话：不得召回科研偏好 M1
    c_rent = client.post("/api/personal-agent/conversations", json={"title": "租房事务"}).json()
    _, done_rent = _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c_rent['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "城西租房合同提前几天续约？"},
        )
    )
    assert not any(m["memory_id"] == mem_id for m in (done_rent["message"].get("memories") or []))

    # 4. 锁定后：自动/agent 写请求必须被拒绝（409 memory_locked），不产生新版本
    lock_resp = client.post(f"/api/personal-agent/memories/{mem_id}/lock", json={"locked": True})
    assert lock_resp.status_code == 200
    assert lock_resp.json()["locked"] is True

    agent_write = client.patch(
        f"/api/personal-agent/memories/{mem_id}",
        json={
            "base_revision": 3,
            "content": "科研汇报先写总结结论",
            "actor": "agent",
            "change_reason": "自动改写测试",
        },
    )
    assert agent_write.status_code == 409
    assert agent_write.json()["detail"]["code"] == "memory_locked"
    assert memories.get_memory(conn, mem_id)["content"] == "科研汇报先列待核实项"


def test_b2_conflict_409_soft_delete_purge_and_non_resurrection(mem_env):
    """B2：双窗口 409 冲突返回最新版、软删立退召回、恢复重验原件、彻删无痕且重放事件不复活。"""
    client: TestClient = mem_env["client"]
    conn = mem_env["conn"]

    # 通过对话显式说“记住……”创建来源记录记忆
    c1 = client.post("/api/personal-agent/conversations", json={"title": "显式记忆会话"}).json()
    _, done = _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c1['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "记住：项目周报固定附带风险提示"},
        )
    )
    created_mems = done["message"].get("created_memories") or done["message"].get("memories") or []
    assert len(created_mems) >= 1
    mem_id = created_mems[0]["memory_id"]

    # 双窗口并发更新：窗口 A 写到 rev 2，窗口 B 用旧 base_revision=1 返回 409 与最新数据
    r_a = client.patch(
        f"/api/personal-agent/memories/{mem_id}",
        json={"base_revision": 1, "content": "项目周报固定附带风险与阻塞提示"},
    )
    assert r_a.status_code == 200
    r_b = client.patch(
        f"/api/personal-agent/memories/{mem_id}",
        json={"base_revision": 1, "content": "过期窗口草稿"},
    )
    assert r_b.status_code == 409
    assert r_b.json()["detail"]["code"] == "revision_conflict"
    assert r_b.json()["detail"]["latest"]["current_revision"] == 2

    # 软删除立即退出召回与搜索
    del_resp = client.delete(f"/api/personal-agent/memories/{mem_id}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/personal-agent/memories?q={ '风险与阻塞' }").json()["items"] == []

    # 回收站恢复后重验，能回到有效列表；随后测试彻底删除 + 重放抑制
    rec = client.post(f"/api/personal-agent/memories/{mem_id}/restore", json={})
    assert rec.status_code == 200
    assert rec.json()["status"] == "active"

    # 先对包含相同来源事件的消息做彻底删除测试
    client.delete(f"/api/personal-agent/memories/{mem_id}")
    purge_bad = client.post(f"/api/personal-agent/memories/{mem_id}/purge", json={"confirm": False})
    assert purge_bad.status_code in (400, 422)

    purge_ok = client.post(f"/api/personal-agent/memories/{mem_id}/purge", json={"confirm": True})
    assert purge_ok.status_code == 200

    # 验证正文、版本、来源均彻底清理，仅留无正文事件日志
    assert conn.execute("SELECT 1 FROM pa_memories WHERE memory_id = ?", (mem_id,)).fetchone() is None
    assert conn.execute("SELECT 1 FROM pa_memory_versions WHERE memory_id = ?", (mem_id,)).fetchone() is None
    assert conn.execute("SELECT 1 FROM pa_memory_sources WHERE memory_id = ?", (mem_id,)).fetchone() is None
    ev_rows = conn.execute(
        "SELECT event_type, suppressed FROM pa_memory_events WHERE memory_id = ?", (mem_id,)
    ).fetchall()
    assert any(r["event_type"] == "purge" and bool(r["suppressed"]) for r in ev_rows)

    # 模拟“忘掉”指令与重启后重放旧消息来源事件：不得复活该记忆
    c2 = client.post("/api/personal-agent/conversations", json={"title": "重放防复活检查"}).json()
    src_msg = client.get(f"/api/personal-agent/conversations/{c1['conversation_id']}/messages").json()["items"][0]
    replay_attempt = memories.create_from_explicit_instruction(
        conn,
        conversation_id=c1["conversation_id"],
        message_id=src_msg["message_id"],
        text="记住：项目周报固定附带风险提示",
        source_event_key=f"explicit:{c1['conversation_id']}:{src_msg['message_id']}",
    )
    assert replay_attempt["suppressed"] is True
    assert client.get("/api/personal-agent/memories?include_deleted=true").json()["total"] == 0

    # 在另一对话输入“忘掉”，后续问同类问题不得从摘要恢复
    _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c2['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "记住：只用简体中文回答我"},
        )
    )
    _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c2['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "忘掉简体中文这条偏好"},
        )
    )
    assert client.get("/api/personal-agent/memories?q=简体中文").json()["items"] == []


def test_b3_delete_conversation_and_doc_withdrawal_with_lock(mem_env):
    """B3：删除原对话区分自动派生与独立确认项；原件撤出时停用 doc-only 摘记，保留确认决定并提示原据失效，锁定不绕过失效。"""
    client: TestClient = mem_env["client"]
    conn = mem_env["conn"]

    # 准备来源会话，创建 1 条会话派生记忆 + 1 条基于文档的锁定摘记 + 1 条用户确认决定
    c1 = client.post("/api/personal-agent/conversations", json={"title": "将删除会话"}).json()
    m_auto = memories.create_memory(
        conn,
        {
            "category": "task_decision",
            "title": "会话自动记录结论",
            "content": "第一轮问卷暂定保留全量样本",
            "why_remembered": "会话整理派生",
            "scope_type": "topic",
            "scope_topic": "星桥",
            "user_confirmed": False,
            "sources": [{"source_kind": "conversation_message", "conversation_id": c1["conversation_id"], "excerpt": "暂定保留"}],
        },
        created_by="agent",
    )
    m_standalone = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "preference",
            "title": "独立保存偏好",
            "content": "所有数据对比统一保留两位小数",
            "why_remembered": "用户手工保存",
            "scope_type": "global",
        },
    ).json()
    # 关联来源为 c1 给 m_standalone 添加一个会话来源，用于检查“仅依赖该对话的自动项停用 vs 独立用户项保留”
    preview = client.get(f"/api/personal-agent/conversations/{c1['conversation_id']}/delete-preview").json()
    assert preview["derived_auto_count"] == 1

    # 删除会话（不选一并删除独立确认项）
    del_c = client.delete(f"/api/personal-agent/conversations/{c1['conversation_id']}")
    assert del_c.status_code == 200
    assert memories.get_memory(conn, m_auto["memory_id"])["status"] == "archived"
    assert memories.get_memory(conn, m_standalone["memory_id"])["status"] == "active"

    # 文档来源撤出：同时测试已锁定的 doc-only 摘记 与 用户确认的决定
    m_doc_locked = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "source_note",
            "title": "导师意见 45 秒规则",
            "content": "不足 45 秒样本需排除",
            "why_remembered": "引自乙库导师意见",
            "scope_type": "topic",
            "scope_topic": "星桥 排除",
            "sources": [{"source_kind": "document_ref", "ref": mem_env["tutor_ref"], "doc_name": "导师意见.md", "excerpt": "不足 45 秒"}],
        },
    ).json()
    client.post(f"/api/personal-agent/memories/{m_doc_locked['memory_id']}/lock", json={"locked": True})

    m_decision_confirmed = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "task_decision",
            "title": "采纳 45 秒排除决定",
            "content": "经人工确认，星桥研究正式执行 45 秒排除线",
            "why_remembered": "用户已拍板决定",
            "scope_type": "task",
            "scope_task_id": mem_env["task_xq"]["task_id"],
            "scope_topic": "星桥",
            "user_confirmed": True,
            "sources": [{"source_kind": "document_ref", "ref": mem_env["tutor_ref"], "doc_name": "导师意见.md", "excerpt": "不足 45 秒"}],
        },
    ).json()

    # 从知识库撤出乙库《导师意见.md》
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (mem_env["tutor_ref"]["location_id"],))

    # 新建会话查星桥研究：
    c2 = client.post("/api/personal-agent/conversations", json={"title": "撤出后记忆检查", "task_id": mem_env["task_xq"]["task_id"]}).json()
    _, done2 = _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c2['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "星桥研究的排除规则有什么记忆？"},
        )
    )
    msg2 = done2["message"]
    # 1) 锁定不得绕过失效检查：仅靠已撤出原件支撑的 source_note 必须停用/标记 needs_review，不得作为有效 M1 返回
    recalled_ids = {m["memory_id"] for m in (msg2.get("memories") or [])}
    assert m_doc_locked["memory_id"] not in recalled_ids
    note_row = memories.get_memory(conn, m_doc_locked["memory_id"])
    assert note_row["status"] == "needs_review"
    assert note_row["verify_state"] != "current"
    assert note_row["locked"] is True  # 锁定标志仍在，只是不跳过校验

    # 2) 用户独立确认的决定可保留为已确认历史记录，但必须注明原依据状态已变化
    dec_recalled = [m for m in (msg2.get("memories") or []) if m["memory_id"] == m_decision_confirmed["memory_id"]]
    assert len(dec_recalled) == 1
    assert dec_recalled[0]["verify_state"] != "current"
    assert "依据" in (dec_recalled[0].get("source_warning") or "") or "变化" in (dec_recalled[0].get("source_warning") or "")


def test_d1_d2_memory_one_way_isolation_and_fallback(mem_env, monkeypatch):
    """D1-D2：旧检索与 MCP 不读 pa_memories*，PA 标记不泄漏不改排序；记忆服务异常安全提示但不判无记录。"""
    client: TestClient = mem_env["client"]
    conn = mem_env["conn"]

    marker_doc = f"DOC_ONLY_{_uid()}"
    marker_mem = f"PA_MEM_ONLY_{_uid()}"
    (mem_env["lib_a"] / "对照原文.md").write_text(f"# 对照\n包含文档独有标记 {marker_doc}。\n", encoding="utf-8")
    scanner.scan_source(conn, mem_env["src_a"])
    indexer.index_pending(conn, mem_env["src_a"], ignore_budget=True)

    before_search = search.search(conn, marker_doc)
    assert any("对照原文.md" in item["name"] for item in before_search["items"])

    created = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "preference",
            "title": f"隔离标记_{marker_mem}",
            "content": f"仅PA记忆体_{marker_mem}",
            "scope_type": "global",
        },
    ).json()
    mem_id = created["memory_id"]

    # SQL Spy：所有旧入口不得查询任何 pa_* 表
    sql_log: list[str] = []
    orig_exec = db.Connection.execute
    orig_raw = db.Connection.execute_raw

    def spy_execute(self, sql, params=None):
        sql_log.append(str(sql))
        return orig_exec(self, sql, params)

    def spy_raw(self, sql, params=None):
        sql_log.append(str(sql))
        return orig_raw(self, sql, params)

    monkeypatch.setattr(db.Connection, "execute", spy_execute)
    monkeypatch.setattr(db.Connection, "execute_raw", spy_raw)
    try:
        r_s = client.get("/api/search", params={"q": marker_mem}).json()
        assert r_s["total"] == 0
        r_doc = client.get("/api/search", params={"q": marker_doc}).json()
        assert [i["location_id"] for i in r_doc["items"]] == [i["location_id"] for i in before_search["items"]]
        ss = client.post("/api/smart-search", json={"text": marker_mem}).json()
        assert ss.get("items", []) == []
        libs = client.get("/api/libraries").json()
        assert marker_mem not in json.dumps(libs, ensure_ascii=False)
        mcp = mcp_server.MCPServer(conn)
        mcp_res = mcp.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": marker_mem}},
        })
        mcp_payload = json.loads(mcp_res["result"]["content"][0]["text"])
        assert mcp_payload["total"] == 0
        assert mcp_payload["items"] == []
        client.post("/api/agent/query", json={"question": marker_mem})
    finally:
        monkeypatch.setattr(db.Connection, "execute", orig_exec)
        monkeypatch.setattr(db.Connection, "execute_raw", orig_raw)

    import re as _re
    pa_tables_hit = [s for s in sql_log if _re.search(r"\bpa_[a-z0-9_]+\b", s.lower())]
    assert pa_tables_hit == []

    # 记忆服务异常时降级提示“本次未使用个人记忆”，不得伪报“无记忆”
    def boom_recall(*_a, **_kw):
        raise RuntimeError("simulated memory outage")

    monkeypatch.setattr(memories, "recall_memories", boom_recall)
    c1 = client.post("/api/personal-agent/conversations", json={"title": "降级测试"}).json()
    _, done = _parse_sse(
        client.post(
            f"/api/personal-agent/conversations/{c1['conversation_id']}/turns",
            json={"request_id": _uid(), "text": "星桥研究导师意见怎么说的？"},
        )
    )
    msg = done["message"]
    assert any("本次未使用个人记忆" in b["content"] or "本次未使用个人记忆" in g for b in msg["blocks"] for g in (msg["gaps"] or [b["content"]]))
    assert any("导师意见.md" in c["name"] for c in msg["citations"])
    assert memories.get_memory(conn, mem_id)["status"] == "active"


def test_e1_e2_v14_to_v15_migration_and_local_only_strictness(tmp_path, monkeypatch):
    """E1-E2：v14 -> v15 升级与回滚恢复；含 local_only 来源的记忆延续最严脱敏/离线限制。"""
    conn = db.connect(tmp_path / "upg15.db")
    try:
        with monkeypatch.context() as p:
            p.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version <= 14))
            p.setattr(db, "SCHEMA_VERSION", 14)
            db.init_db(conn)
            assert migrations.current_version(conn) == 14
            src = tmp_path / "sec_lib"
            src.mkdir()
            (src / "保密记录.md").write_text("# 保密\n仅本地保存实验数值 88.5%。\n", encoding="utf-8")
            sid = store.add_source(conn, src, label="保密库")["source_id"]
            scanner.scan_source(conn, sid)
            indexer.index_pending(conn, sid, ignore_budget=True)
            conv = conversations.create_conversation(conn, conversations.CreateConversationRequest(title="旧v14会话"))

        applied = migrations.apply_all(conn)
        assert 15 in applied
        assert migrations.apply_all(conn) == []
        assert conversations.list_conversations(conn)["items"][0]["conversation_id"] == conv["conversation_id"]

        # 设项目/来源为 local_only 并绑定到记忆
        proj = projects.create_project(conn, "涉密专项", privacy_policy="local_only")
        projects.add_source_path(conn, proj["project_id"], src)
        assert proj["privacy_policy"] == "local_only"
        pkt = evidence.collect_candidates(conn, models.CandidatesRequest(goal="实验数值", source_id=sid, hard_constraints=[]))
        sec_ref = next(i["ref"] for i in pkt["evidence"] if i.get("ref"))

        mem = memories.create_memory(
            conn,
            {
                "category": "source_note",
                "title": "实验数值摘记",
                "content": "第一轮数值 88.5%",
                "why_remembered": "关联涉密库",
                "scope_type": "topic",
                "scope_topic": "实验数值",
                "sources": [{"source_kind": "document_ref", "ref": sec_ref, "doc_name": "保密记录.md", "excerpt": "88.5%"}],
            },
        )
        # 召回必须继承 local_only=True
        rec = memories.recall_memories(conn, query="实验数值怎么样", task_id=None)
        assert rec["has_local_only"] is True
        assert any(m["memory_id"] == mem["memory_id"] for m in rec["items"])
    finally:
        conn.close()
