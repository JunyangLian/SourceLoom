"""Personal Agent（Beta 5.3 修复）全面回归测试：彻删清理、规则匹配、并发、v16->v17 升级与隔离校验。"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, mcp_server, migrations, scanner, store
from shiyuan.personal_agent import conversations, evidence, maintenance, memories, models, rule_matcher
from shiyuan.personal_agent.maintenance import ResolveConflictRequest
from shiyuan.personal_agent.memory_models import ArchiveMemoryRequest, PurgeMemoryRequest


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


@pytest.fixture()
def maint_env(tmp_path):
    conn = db.connect(tmp_path / "beta53.db")
    db.init_db(conn)

    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()

    (lib_a / "星桥问卷.md").write_text(
        "# 星桥研究第一轮\n星桥研究已完成第一轮访谈初稿。\n",
        encoding="utf-8",
    )
    (lib_b / "导师意见.md").write_text(
        "# 导师组会意见\n星桥研究规则：作答时间不足 30 秒的样本排除。\n",
        encoding="utf-8",
    )
    (lib_b / "极光规范.md").write_text(
        "# 极光研究预处理规范\n极光研究规则：作答时间不足 15 秒的样本排除。\n",
        encoding="utf-8",
    )

    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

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
        }
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def _ask(client: TestClient, title: str, text: str) -> tuple[str, dict]:
    cid = client.post("/api/personal-agent/conversations", json={"title": title}).json()["conversation_id"]
    _, done = _parse_sse(
        client.post(f"/api/personal-agent/conversations/{cid}/turns", json={"request_id": _uid(), "text": text})
    )
    assert done["event"] == "done"
    return cid, done["message"]


def test_rule_matcher_precision_cohorts_direction_and_overlaps():
    """纯函数规则抽取与对齐：第二分片、重叠去重、轮次/组别隔离、方向翻转、单位缺失与粘连标题。"""
    tracked = rule_matcher.parse_rule_clause(
        "# 导师组会意见 星桥研究规则：作答时间不足 30 秒的样本排除",
        doc_name="导师意见.md",
    )
    assert tracked is not None
    assert tracked.project_entity == "星桥研究"
    assert tracked.metric_qualifier == "作答"
    assert tracked.direction == "lt"
    assert tracked.unit == "秒"
    assert tracked.action_group == "exclude"

    # 1. 目标在第二个分片（超过 500 字）且前有“7 天”回收上限干扰 + 分片重叠区出现同一规则重复片段
    long_intro = "背景说明。" * 150
    c_overlap_rule = "星桥研究规则：作答时间不足 45 秒的样本排除。"
    chunks = [
        {
            "chunk_id": "chk_0",
            "ordinal": 0,
            "page": 1,
            "sheet": None,
            "char_start": 0,
            "char_end": 580,
            "text": f"# 导师组会意见\n星桥研究规则：问卷回收时间上限 7 天。\n{long_intro[:480]}\n{c_overlap_rule}",
        },
        {
            "chunk_id": "chk_1",
            "ordinal": 1,
            "page": 2,
            "sheet": None,
            "char_start": 530,
            "char_end": 620,
            "text": f"{c_overlap_rule}\n附注：按新标准执行。",
        },
    ]
    cands, scan_ok = rule_matcher.extract_rules_from_chunks(chunks, doc_name="导师意见.md")
    assert scan_ok is True
    res = rule_matcher.match_tracked_rule(tracked, cands, scan_complete=scan_ok)
    assert res.outcome == "unique_update"
    assert res.matched is not None
    assert res.matched.value_text == "45"
    assert "不足 45 秒" in res.matched.rule_text

    # 2. 同项目不同组别/轮次 -> 保守阻断并给出 cohort_mismatch
    cands_cohort, _ = rule_matcher.extract_rules_from_chunks(
        [
            {
                "chunk_id": "chk_c",
                "ordinal": 0,
                "page": None,
                "sheet": None,
                "char_start": 0,
                "char_end": 80,
                "text": "## 第二轮对照组\n星桥研究规则：作答时间不足 45 秒的样本排除。",
            }
        ],
        doc_name="导师意见.md",
    )
    res_cohort = rule_matcher.match_tracked_rule(tracked, cands_cohort, scan_complete=True)
    assert res_cohort.outcome == "insufficient_evidence"
    assert res_cohort.reason == "cohort_mismatch"

    # 3. 比较方向翻转（不足 -> 超过）-> insufficient_evidence (direction_changed)
    cands_dir, _ = rule_matcher.extract_rules_from_chunks(
        [
            {
                "chunk_id": "chk_d",
                "ordinal": 0,
                "page": None,
                "sheet": None,
                "char_start": 0,
                "char_end": 80,
                "text": "星桥研究规则：作答时间超过 45 秒的样本排除。",
            }
        ],
        doc_name="导师意见.md",
    )
    res_dir = rule_matcher.match_tracked_rule(tracked, cands_dir, scan_complete=True)
    assert res_dir.outcome == "insufficient_evidence"
    assert res_dir.reason == "direction_changed"

    # 4. 单位缺失 -> insufficient_evidence (unit_missing_or_incompatible)
    cands_unit, _ = rule_matcher.extract_rules_from_chunks(
        [
            {
                "chunk_id": "chk_u",
                "ordinal": 0,
                "page": None,
                "sheet": None,
                "char_start": 0,
                "char_end": 80,
                "text": "星桥研究规则：作答时间不足 45 的样本排除。",
            }
        ],
        doc_name="导师意见.md",
    )
    res_unit = rule_matcher.match_tracked_rule(tracked, cands_unit, scan_complete=True)
    assert res_unit.outcome == "insufficient_evidence"
    assert res_unit.reason == "unit_missing_or_incompatible"

    # 5. 非重叠的两条不同值规则即使并列存在也不被错误去重 -> ambiguous
    cands_amb, _ = rule_matcher.extract_rules_from_chunks(
        [
            {
                "chunk_id": "chk_a",
                "ordinal": 0,
                "page": None,
                "sheet": None,
                "char_start": 0,
                "char_end": 120,
                "text": "星桥研究规则：作答时间不足 45 秒的样本排除。星桥研究规则：作答时间不足 60 秒的样本排除。",
            }
        ],
        doc_name="导师意见.md",
    )
    res_amb = rule_matcher.match_tracked_rule(tracked, cands_amb, scan_complete=True)
    assert res_amb.outcome == "ambiguous"


def test_purge_recall_scrub_partial_turn_re_remember_and_rollback(maint_env):
    """彻删边界与并发回滚：先跨会话召回再彻删其中一条、同轮保留另一条、上下文过滤、中途回滚与 409 竞争。"""
    client: TestClient = maint_env["client"]
    conn = maint_env["conn"]

    pref_marker = f"PREFMARK_{_uid()}"
    # 同轮自动记住 1 条偏好（直接通过对话表达），再单独问一次规则记住 1 条 source_note
    c1, _ = _ask(client, "轮次1", f"以后科研汇报都先列 {pref_marker}")
    _ask(client, "轮次1-规则", "星桥研究的排除规则怎么定？")

    mems_all = client.get("/api/personal-agent/memories").json()["items"]
    pref_row = next(m for m in mems_all if pref_marker in m["content"])
    note_row = next(m for m in mems_all if m["category"] == "source_note" and "不足 30 秒" in m["content"])
    pref_id = pref_row["memory_id"]

    # 先在新对话中跨会话召回该偏好
    c2, msg2 = _ask(client, "跨会话汇总", "帮我整理星桥研究的科研汇报进展")
    assert any(m["memory_id"] == pref_id for m in (msg2.get("memories") or []))

    # 1) 模拟彻删中途事务失败 -> 完整回滚，正文、动作与消息仍完好
    with pytest.raises(RuntimeError):
        memories.purge_memory(
            conn,
            pref_id,
            PurgeMemoryRequest(confirm=True),
            fail_hook=lambda: (_ for _ in ()).throw(RuntimeError("simulated purge failure")),
        )
    assert client.get(f"/api/personal-agent/memories/{pref_id}").status_code == 200

    # 2) 正常彻删偏好（同轮保留另一条 source_note，先测单轮两记忆情景下也保留 note_row）
    client.delete(f"/api/personal-agent/memories/{pref_id}").raise_for_status()
    client.post(f"/api/personal-agent/memories/{pref_id}/purge", json={"confirm": True}).raise_for_status()

    # 检查全部派生表与消息（含先召回后删除的 c2 assistant 消息）均无残留标记
    c2_msgs = client.get(f"/api/personal-agent/conversations/{c2}/messages").json()["items"]
    c2_asst = [m for m in c2_msgs if m["role"] == "assistant"][0]
    assert pref_marker not in json.dumps(c2_asst, ensure_ascii=False)
    assert all(m["memory_id"] != pref_id for m in (c2_asst.get("memories") or []))

    # c1 用户原始提问仍保留，派生表全部归零
    c1_msgs = client.get(f"/api/personal-agent/conversations/{c1}/messages").text
    assert pref_marker in c1_msgs
    derived = {
        "actions_api": client.get("/api/personal-agent/maintenance/actions").text,
        "actions_db": conn.execute(
            "SELECT summary, before_content, after_content, proposed_json FROM pa_maintenance_actions"
        ).fetchall(),
        "msg_cache": conn.execute(
            "SELECT memories_json, created_memories_json, maintenance_json FROM pa_messages"
        ).fetchall(),
        "asst_blocks": conn.execute(
            "SELECT content, blocks_json FROM pa_messages WHERE role = 'assistant'"
        ).fetchall(),
        "queue": conn.execute("SELECT payload_json FROM pa_maintenance_events").fetchall(),
        "suppression": conn.execute(
            "SELECT suppressed_norm_key, reason FROM pa_memory_events WHERE memory_id = ?", (pref_id,)
        ).fetchall(),
    }
    assert not [k for k, v in derived.items() if pref_marker.lower() in str(v).lower()]

    # 同轮/关联的另一条 source_note 保持完整可读；后续历史加载不包含已删偏好
    assert client.get(f"/api/personal-agent/memories/{note_row['memory_id']}").status_code == 200
    hist, _, _ = conversations._load_recent_valid_context(  # noqa: SLF001
        conn, c2, exclude_request_id="none", reply_to_message_id=None, turn_source_id=None, user_seq=999
    )
    assert pref_marker not in json.dumps(hist, ensure_ascii=False)

    # 重放同事件绝不复活已彻删记忆；但用户明确重新要求“记住：...”允许新建
    ev_row = conn.execute(
        "SELECT event_key, payload_json FROM pa_maintenance_events WHERE event_key LIKE ?",
        (f"turn:{c1}:%",),
    ).fetchone()
    if ev_row is not None:
        conn.execute(
            "UPDATE pa_maintenance_events SET status = 'pending', payload_json = ?::jsonb WHERE event_key = ?",
            (json.dumps({"conversation_id": c1, "message_id": "m1", "user_text": f"以后科研汇报都先列 {pref_marker}", "citations": []}), ev_row["event_key"]),
        )
        maintenance.process_pending_events(conn, max_batch=5)
        assert not [m for m in client.get("/api/personal-agent/memories").json()["items"] if pref_marker in m["content"]]

    _, msg_rem = _ask(client, "重申偏好", f"记住：科研汇报先列 {pref_marker}")
    assert len(msg_rem.get("created_memories") or []) == 1

    # 对已彻底删除动作再调 undo 返回 409 memory_purged
    purged_act = conn.execute(
        "SELECT action_id FROM pa_maintenance_actions WHERE memory_id = ? LIMIT 1", (pref_id,)
    ).fetchone()
    if purged_act:
        assert client.post(f"/api/personal-agent/maintenance/actions/{purged_act['action_id']}/undo").status_code == 409


def test_source_update_chunk2_stale_v2_and_withdrawn_history(maint_env):
    """多 chunk >500 字定位、v2->v3 陈旧冲突拒绝、历史来源保留不伤新版、撤出隐藏历史摘录、409 编辑竞争。"""
    client: TestClient = maint_env["client"]
    conn = maint_env["conn"]

    # 1. 创建 > 1400 字文档，使第二分片（ordinal >= 1）真正落入真实分片中
    filler = "研究背景与样本说明内容。" * 120  # > 1400 chars
    (maint_env["lib_b"] / "导师意见.md").write_text(
        f"# 导师组会意见\n{filler}\n\n## 第一轮排除条款\n星桥研究规则：作答时间不足 30 秒的样本排除。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, maint_env["src_b"])
    indexer.index_pending(conn, maint_env["src_b"], ignore_budget=True)
    client.post("/api/personal-agent/maintenance/run", json={"scan_sources": True}).raise_for_status()

    _, turn_msg = _ask(client, "多chunk查询", "星桥研究规则 作答时间")
    notes = client.get("/api/personal-agent/memories?category=source_note").json()["items"]
    note = next(m for m in notes if "不足 30 秒" in m["content"])
    nid = note["memory_id"]

    # 加一条锁定记忆指向同原件
    pkt = evidence.collect_candidates(conn, models.CandidatesRequest(goal="作答时间不足 30 秒", source_id=maint_env["src_b"], hard_constraints=[]))
    ref1 = next(it["ref"] for it in pkt["evidence"] if it.get("ref"))
    locked = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "source_note",
            "title": "锁定-星桥规则",
            "content": "星桥研究规则：作答时间不足 30 秒的样本排除",
            "scope_type": "topic",
            "scope_topic": "星桥研究",
            "locked": True,
            "sources": [{"source_kind": "document_ref", "ref": ref1, "doc_name": "导师意见.md", "excerpt": "不足 30 秒"}],
        },
    ).json()

    # v2 更新：7 天排在最前，45 秒在 >500 字第二段
    (maint_env["lib_b"] / "导师意见.md").write_text(
        f"# 导师组会意见（v2）\n星桥研究规则：问卷回收时间上限 7 天。\n{filler}\n\n## 第一轮排除条款\n星桥研究规则：作答时间不足 45 秒的样本排除。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, maint_env["src_b"])
    indexer.index_pending(conn, maint_env["src_b"], ignore_budget=True)
    client.post("/api/personal-agent/maintenance/run", json={"scan_sources": True}).raise_for_status()

    # 先发起另一次无关对话轮次 -> 聊天提示只显示本轮维护动作，绝不混入先前的 source_changed 动作
    _, chat_other = _ask(client, "另开轮次", "以后周报统一先列结论")
    other_acts = chat_other.get("maintenance_actions") or []
    assert all(a["memory_id"] != nid for a in other_acts)

    # 未锁定 note 自动演化至 rev 2，且现行 source 指向 45 秒精确 span（rev 1 标为 superseded 但不伤新版）
    detail_v2 = client.get(f"/api/personal-agent/memories/{nid}").json()
    assert detail_v2["current_revision"] == 2
    assert detail_v2["status"] == "active"
    assert "不足 45 秒" in detail_v2["content"]
    active_srcs = [s for s in detail_v2["sources"] if not s.get("is_historical")]
    hist_srcs = [s for s in detail_v2["sources"] if s.get("is_historical")]
    assert len(active_srcs) == 1 and active_srcs[0]["state"] == "current" and "不足 45 秒" in active_srcs[0]["excerpt"]
    assert active_srcs[0]["path"] and active_srcs[0]["ref"]
    vcheck = evidence.verify_references(conn, [active_srcs[0]["ref"]], None)
    assert vcheck["items"][0]["state"] == "current"
    assert "不足 45 秒" in (vcheck["items"][0].get("snippet") or "")
    assert len(hist_srcs) == 1 and hist_srcs[0]["state"] == "superseded"

    # 并发：用户对 note 做手工编辑后，试图 undo 旧更新返回 409 revision_conflict
    upd_u = client.patch(
        f"/api/personal-agent/memories/{nid}",
        json={"base_revision": 2, "content": "星桥研究规则：作答时间不足 45 秒的样本排除（手工核定）"},
    )
    assert upd_u.status_code == 200
    upd_act = conn.execute(
        "SELECT action_id FROM pa_maintenance_actions WHERE memory_id = ? AND action_type = 'updated' ORDER BY created_at DESC LIMIT 1",
        (nid,),
    ).fetchone()
    assert client.post(f"/api/personal-agent/maintenance/actions/{upd_act['action_id']}/undo").status_code == 409

    # 锁定项已在 v2 产生 conflict，此时原件再更新为 v3（50 秒）-> 直接采用旧 v2 冲突返回 409 source_version_stale
    v2_conf = next(
        a for a in client.get("/api/personal-agent/maintenance/actions").json()["items"]
        if a["memory_id"] == locked["memory_id"] and a["action_type"] == "conflict" and not a["resolved"]
    )
    (maint_env["lib_b"] / "导师意见.md").write_text(
        f"# 导师组会意见（v3）\n{filler}\n\n## 第一轮排除条款\n星桥研究规则：作答时间不足 50 秒的样本排除。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, maint_env["src_b"])
    indexer.index_pending(conn, maint_env["src_b"], ignore_budget=True)
    client.post("/api/personal-agent/maintenance/run", json={"scan_sources": True}).raise_for_status()

    stale_res = client.post(
        f"/api/personal-agent/maintenance/actions/{v2_conf['action_id']}/resolve",
        json={"choice": "adopt_new"},
    )
    assert stale_res.status_code == 409

    # 重新检查来源更新 -> 若 v3 尚未生成新冲突则触发，并保证仅存一条未处理 v3（50 秒）冲突
    v3_confs = [
        a for a in client.get("/api/personal-agent/maintenance/actions").json()["items"]
        if a["memory_id"] == locked["memory_id"] and a["action_type"] == "conflict" and not a["resolved"]
    ]
    if not v3_confs:
        client.post("/api/personal-agent/maintenance/run", json={"scan_sources": True}).raise_for_status()
        v3_confs = [
            a for a in client.get("/api/personal-agent/maintenance/actions").json()["items"]
            if a["memory_id"] == locked["memory_id"] and a["action_type"] == "conflict" and not a["resolved"]
        ]
    assert len(v3_confs) == 1 and "50 秒" in v3_confs[0]["after_content"]

    # v3 -> v4：原条款标题从第一轮变为第二轮 -> 触发 cohort_mismatch 待复核，不自动改写
    (maint_env["lib_b"] / "导师意见.md").write_text(
        f"# 导师组会意见（v4）\n{filler}\n\n## 第二轮排除条款\n星桥研究规则：作答时间不足 55 秒的样本排除。\n",
        encoding="utf-8",
    )
    scanner.scan_source(conn, maint_env["src_b"])
    indexer.index_pending(conn, maint_env["src_b"], ignore_budget=True)
    client.post("/api/personal-agent/maintenance/run", json={"scan_sources": True}).raise_for_status()
    cohort_chk = client.get(f"/api/personal-agent/memories/{nid}").json()
    assert cohort_chk["status"] == "needs_review"
    assert cohort_chk["verify_reason"] == "cohort_mismatch"
    assert "不足 45 秒" in cohort_chk["content"]

    # 撤出原件（selected = 0）后，active 与 historical 摘录全部隐藏，source_note 降级 needs_review
    conn.execute("UPDATE asset_locations SET selected = 0 WHERE source_id = ?", (maint_env["src_b"],))
    detail_unavail = client.get(f"/api/personal-agent/memories/{nid}").json()
    assert detail_unavail["status"] == "needs_review"
    assert detail_unavail["verify_state"] == "unavailable"
    assert all(not s.get("excerpt") and not s.get("path") for s in detail_unavail["sources"])


def test_v16_to_v17_repair_idempotent_and_sql_spy(maint_env, tmp_path, monkeypatch):
    """Schema v16 -> v17 存量迁移修复：清理历史彻删残留、哈希旧抑制键、纠错误改摘记、幂等启动与 SQL Spy 隔离。"""
    client: TestClient = maint_env["client"]
    conn = maint_env["conn"]

    # 1. SQL Spy 确认新旧逻辑检索零读取 pa_* 且原件顺序不变
    canary = f"FIX_CANARY_{_uid()}"
    (maint_env["lib_a"] / "基线文档.md").write_text(f"# 基线\n内容 {canary}。\n", encoding="utf-8")
    scanner.scan_source(conn, maint_env["src_a"])
    indexer.index_pending(conn, maint_env["src_a"], ignore_budget=True)
    before = client.get("/api/search", params={"q": canary}).json()
    assert before["total"] == 1

    pa_mark = f"PA_MARK_{_uid()}"
    _ask(client, "隔离验证", f"以后每次测试总结都要标注 {pa_mark}")

    sql_log: list[str] = []
    orig_exec, orig_raw = db.Connection.execute, db.Connection.execute_raw
    monkeypatch.setattr(db.Connection, "execute", lambda s, sql, p=None: (sql_log.append(str(sql)), orig_exec(s, sql, p))[1])
    monkeypatch.setattr(db.Connection, "execute_raw", lambda s, sql, p=None: (sql_log.append(str(sql)), orig_raw(s, sql, p))[1])
    try:
        assert client.get("/api/search", params={"q": pa_mark}).json()["total"] == 0
        after = client.get("/api/search", params={"q": canary}).json()
        assert [i["location_id"] for i in after["items"]] == [i["location_id"] for i in before["items"]]
        assert client.post("/api/smart-search", json={"text": pa_mark}).json().get("items", []) == []
        mcp = mcp_server.MCPServer(conn)
        mcp_res = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_knowledge", "arguments": {"query": pa_mark}}})
        assert json.loads(mcp_res["result"]["content"][0]["text"])["total"] == 0
    finally:
        monkeypatch.setattr(db.Connection, "execute", orig_exec)
        monkeypatch.setattr(db.Connection, "execute_raw", orig_raw)

    assert not [s for s in sql_log if re.search(r"\bpa_[a-z0-9_]+\b", s.lower())]

    # 2. 在独立 schema 构造真实 v16 历史残留数据库并升级至 v17
    upg_schema = f"upg17_{_uid()}"
    with monkeypatch.context() as p:
        p.setenv("SHIYUAN_DATABASE_SCHEMA", upg_schema)
        upg = db.connect(tmp_path / "upg17.db")
        try:
            with monkeypatch.context() as p2:
                p2.setattr(migrations, "MIGRATIONS", tuple(m for m in migrations.MIGRATIONS if m.version <= 16))
                p2.setattr(db, "SCHEMA_VERSION", 16)
                db.init_db(upg)

                # 初始化文件与误改/无法匹配的历史记忆
                up_dir = tmp_path / "upg_src"
                up_dir.mkdir()
                doc1 = up_dir / "导师意见.md"
                doc1.write_text("# 导师组会意见\n星桥研究规则：问卷回收时间上限 7 天。\n星桥研究规则：作答时间不足 45 秒的样本排除。\n", encoding="utf-8")
                doc2 = up_dir / "旧规范.md"
                doc2.write_text("# 旧规范\n极光研究规则：问卷回收时间上限 10 天。\n", encoding="utf-8")
                sid = store.add_source(upg, up_dir, label="升级库")["source_id"]
                scanner.scan_source(upg, sid)
                indexer.index_pending(upg, sid, ignore_budget=True)

                r1 = upg.execute("SELECT cv.asset_id, cv.version_id, c.chunk_id, al.location_id FROM content_versions cv JOIN chunks c ON c.version_id = cv.version_id JOIN asset_locations al ON al.asset_id = cv.asset_id WHERE al.path LIKE '%导师意见.md' AND cv.is_current = 1").fetchone()
                r2 = upg.execute("SELECT cv.asset_id, cv.version_id, c.chunk_id, al.location_id FROM content_versions cv JOIN chunks c ON c.version_id = cv.version_id JOIN asset_locations al ON al.asset_id = cv.asset_id WHERE al.path LIKE '%旧规范.md' AND cv.is_current = 1").fetchone()

                h1 = "0" * 64
                h2 = "1" * 64
                ref1 = {"source_id": sid, "location_id": r1["location_id"], "asset_id": r1["asset_id"], "version_id": r1["version_id"], "chunk_id": r1["chunk_id"], "start": 0, "end": 10, "normalization": "ws-v1", "quote_hash": h1}
                ref2 = {"source_id": sid, "location_id": r2["location_id"], "asset_id": r2["asset_id"], "version_id": r2["version_id"], "chunk_id": r2["chunk_id"], "start": 0, "end": 10, "normalization": "ws-v1", "quote_hash": h2}

                legacy_mark = "LEGACY_RESIDUE_999"
                # 造一条 v16 已彻删但带旧残留（动作/队列/消息/明文抑制键）的记忆记录
                purged_mid = "pamem_legacy_purged_1"
                upg.execute("INSERT INTO pa_conversations (conversation_id, title, status, created_at, updated_at) VALUES ('paconv_leg', '历史会话', 'active', '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z')")
                upg.execute(
                    "INSERT INTO pa_messages (message_id, conversation_id, seq, role, request_id, status, mode, scope_json, content, blocks_json, memories_json, created_memories_json, maintenance_json, created_at, updated_at) VALUES "
                    "('pamsg_u', 'paconv_leg', 1, 'user', 'req_l', 'completed', 'local', '{}', ?, '[]', '[]', '[]', '[]', '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z'),"
                    "('pamsg_a', 'paconv_leg', 2, 'assistant', 'req_l', 'completed', 'local', '{}', ?, ?::jsonb, ?::jsonb, '[]', ?::jsonb, '2026-12-17T00:01:00Z', '2026-12-17T00:01:00Z')",
                    (
                        f"以后都带 {legacy_mark}",
                        f"[M1] 偏好：{legacy_mark}",
                        json.dumps([{"kind": "progress", "label": "个人记忆（跨会话参考，点击可查详情）", "content": f"[M1] {legacy_mark}", "citations": []}], ensure_ascii=False),
                        json.dumps([{"id": "M1", "memory_id": purged_mid, "title": "旧偏好", "content": legacy_mark, "scope_label": "全局", "source_summary": "对话"}], ensure_ascii=False),
                        json.dumps([{"action_id": "pamact_leg", "memory_id": purged_mid, "action_type": "created", "summary": legacy_mark, "undone": False, "resolved": False}], ensure_ascii=False),
                    ),
                )
                upg.execute(
                    "INSERT INTO pa_maintenance_events (event_id, event_key, event_type, payload_json, status, created_at) VALUES ('pamev_leg', 'turn:paconv_leg:req_l', 'turn_completed', ?::jsonb, 'done', '2026-12-17T00:00:00Z')",
                    (json.dumps({"conversation_id": "paconv_leg", "message_id": "pamsg_u", "user_text": legacy_mark, "citations": []}, ensure_ascii=False),),
                )
                upg.execute(
                    "INSERT INTO pa_maintenance_actions (action_id, event_id, memory_id, action_type, summary, after_content, created_at) VALUES ('pamact_leg', 'pamev_leg', ?, 'created', ?, ?, '2026-12-17T00:00:00Z')",
                    (purged_mid, legacy_mark, legacy_mark),
                )
                upg.execute(
                    "INSERT INTO pa_memory_events (event_id, memory_id, event_type, actor, reason, source_event_key, suppressed_norm_key, suppressed, created_at) VALUES "
                    "('pamev_m1', ?, 'purge', 'user', '用户彻底删除（无正文记录）', 'turn:paconv_leg:req_l', ?, TRUE, '2026-12-17T00:02:00Z'),"
                    "('pamev_m2', 'pamem_forgot_1', 'forget', 'user', ?, NULL, ?, TRUE, '2026-12-17T00:02:00Z')",
                    (purged_mid, f"preference|global|||{legacy_mark.lower()}", f"用户指令忘掉：{legacy_mark}", f"preference|global|||forgot_{legacy_mark.lower()}"),
                )

                # 造一条 v0.10.0 误更新的 source_note（v1 是 30 秒排除，v2 被误写成 7 天上限）
                mis_mid = "pamem_mis_1"
                upg.execute(
                    "INSERT INTO pa_memories (memory_id, category, title, content, norm_key, why_remembered, scope_type, scope_topic, current_revision, status, created_by, updated_by, created_at, updated_at) "
                    "VALUES (?, 'source_note', '星桥摘记', '星桥研究规则：问卷回收时间上限 7 天', 'k_mis', '自动摘记', 'topic', '星桥研究', 2, 'active', 'agent', 'agent', '2026-12-17T00:00:00Z', '2026-12-17T00:01:00Z')",
                    (mis_mid,),
                )
                upg.execute(
                    "INSERT INTO pa_memory_versions (version_id, memory_id, revision, title, content, scope_type, scope_topic, why_remembered, change_reason, actor, created_at) VALUES "
                    "('pv1', ?, 1, '星桥摘记', '星桥研究规则：作答时间不足 30 秒的样本排除', 'topic', '星桥研究', '自动摘记', '初始记录', 'agent', '2026-12-17T00:00:00Z'),"
                    "('pv2', ?, 2, '星桥摘记', '星桥研究规则：问卷回收时间上限 7 天', 'topic', '星桥研究', '自动摘记', 'v16误更新', 'agent', '2026-12-17T00:01:00Z')",
                    (mis_mid, mis_mid),
                )
                upg.execute(
                    "INSERT INTO pa_memory_sources (memory_source_id, memory_id, revision, source_kind, ref_json, quote_hash, source_id, location_id, asset_id, version_id, doc_name, excerpt, state, created_at) "
                    "VALUES ('ps1', ?, 1, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, '导师意见.md', '不足 30 秒', 'current', '2026-12-17T00:00:00Z')",
                    (mis_mid, json.dumps(ref1), h1, sid, r1["location_id"], r1["asset_id"], r1["version_id"]),
                )

                # 再造一条 v16 误更新但新版已无原规则（仅剩 10 天）的极光摘记 -> 应转 needs_review
                unm_mid = "pamem_unm_1"
                upg.execute(
                    "INSERT INTO pa_memories (memory_id, category, title, content, norm_key, why_remembered, scope_type, scope_topic, current_revision, status, created_by, updated_by, created_at, updated_at) "
                    "VALUES (?, 'source_note', '极光摘记', '极光研究规则：问卷回收时间上限 10 天', 'k_unm', '自动摘记', 'topic', '极光研究', 2, 'active', 'agent', 'agent', '2026-12-17T00:00:00Z', '2026-12-17T00:01:00Z')",
                    (unm_mid,),
                )
                upg.execute(
                    "INSERT INTO pa_memory_versions (version_id, memory_id, revision, title, content, scope_type, scope_topic, why_remembered, change_reason, actor, created_at) VALUES "
                    "('pu1', ?, 1, '极光摘记', '极光研究规则：作答时间不足 15 秒的样本排除', 'topic', '极光研究', '自动摘记', '初始记录', 'agent', '2026-12-17T00:00:00Z'),"
                    "('pu2', ?, 2, '极光摘记', '极光研究规则：问卷回收时间上限 10 天', 'topic', '极光研究', '自动摘记', 'v16误更新', 'agent', '2026-12-17T00:01:00Z')",
                    (unm_mid, unm_mid),
                )
                upg.execute(
                    "INSERT INTO pa_memory_sources (memory_source_id, memory_id, revision, source_kind, ref_json, quote_hash, source_id, location_id, asset_id, version_id, doc_name, excerpt, state, created_at) "
                    "VALUES ('pu_s1', ?, 1, 'document_ref', ?::jsonb, ?, ?, ?, ?, ?, '旧规范.md', '不足 15 秒', 'current', '2026-12-17T00:00:00Z')",
                    (unm_mid, json.dumps(ref2), h2, sid, r2["location_id"], r2["asset_id"], r2["version_id"]),
                )

            # 升级到 v17 并二次幂等检查
            applied = migrations.apply_all(upg)
            assert 17 in applied
            assert migrations.apply_all(upg) == []

            # 验证彻删残留清零（且用户原输入 pamsg_u 完好）
            assert legacy_mark in upg.execute("SELECT content FROM pa_messages WHERE message_id = 'pamsg_u'").fetchone()["content"]
            for qsql in (
                "SELECT content, blocks_json, memories_json, maintenance_json FROM pa_messages WHERE message_id = 'pamsg_a'",
                "SELECT summary, after_content, proposed_json FROM pa_maintenance_actions WHERE action_id = 'pamact_leg'",
                "SELECT payload_json FROM pa_maintenance_events WHERE event_id = 'pamev_leg'",
                "SELECT reason, suppressed_norm_key FROM pa_memory_events WHERE event_id IN ('pamev_m1', 'pamev_m2')",
            ):
                assert legacy_mark.lower() not in str(upg.execute(qsql).fetchall()).lower()

            snk_rows = upg.execute("SELECT suppressed_norm_key FROM pa_memory_events WHERE suppressed = TRUE").fetchall()
            assert all(str(r["suppressed_norm_key"]).startswith(memories.SUPPRESSION_DIGEST_PREFIX) for r in snk_rows if r["suppressed_norm_key"])

            # 验证误改历史记录恢复对齐或降级待复核
            repaired = memories.get_memory(upg, mis_mid)
            assert repaired["status"] == "active"
            assert repaired["current_revision"] == 3
            assert "不足 45 秒" in repaired["content"]

            unmatched = memories.get_memory(upg, unm_mid)
            assert unmatched["status"] == "needs_review"
            assert unmatched["verify_reason"] == "no_matching_rule"
        finally:
            upg.close()
            try:
                with psycopg.connect(os.environ["SHIYUAN_DATABASE_URL"], autocommit=True) as _raw:
                    _raw.execute(f'DROP SCHEMA IF EXISTS "{upg_schema}" CASCADE')
            except Exception:
                pass
