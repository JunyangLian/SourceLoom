"""v0.11.1 多批次/多版本适用范围与“只查”歧义回归（离线合成材料与隔离 PostgreSQL）。"""
from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, knowledge, model_settings, scanner, store
from shiyuan.personal_agent import conversations, grounding

Q_BOTH = "远帆采购第一批的现行规定是什么？我之前怎么决定的？"
Q_CURRENT_ONLY = "只查远帆采购第一批的现行规定。"
Q_COMPARE = "比较远帆采购第一批和第二批的现行规定以及我之前的决定。"

M1 = dict(
    id="M1",
    memory_id="d1",
    category="task_decision",
    status="active",
    user_confirmed=True,
    revision=1,
    content="远帆采购第一批先验收，再付款",
)
M2 = dict(
    M1,
    id="M2",
    memory_id="d2",
    content="远帆采购第二批先付款，再验收",
)
DRAFT = dict(
    n=1,
    name="远帆采购第一批讨论稿.md",
    snippet="远帆采购第一批付款条款仅为提议，尚未批准。",
)
OTHER = dict(
    n=2,
    name="远帆采购第二批通知.md",
    snippet="远帆采购第二批现行规定为先付款，再验收。",
)
VALID = dict(
    n=3,
    name="远帆采购第一批现行规定.md",
    snippet="远帆采购第一批现行规定为先验收，再付款。",
)


def _uid() -> str:
    return uuid.uuid4().hex[:12]


def _parse_sse(resp) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in resp.text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    assert events, resp.text[:300]
    return events, events[-1]


def _configure_external_model(conn) -> None:
    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": "https://mock-scope.invalid/v1",
        "model": "stub-decision-scope",
        "api_key": "sk-test-dummy",
        "allow_cloud": True,
    })


def _answer_blocks_text(msg: dict[str, Any]) -> str:
    return "\n".join(
        str(b.get("content") or "")
        for b in (msg.get("blocks") or [])
        if isinstance(b, dict) and b.get("kind") in {"notice", "suggestion", "inference"}
    )


def _deliver(mems, docs, q=Q_BOTH, *, model_res=None, task_id=None, task_goal=""):
    r = conversations._decision_delivery_blocks(
        q,
        [dict(x) for x in mems],
        [dict(x) for x in docs],
        model_res,
        task_id=task_id,
        task_goal=task_goal,
    )
    blocks = (r or {}).get("blocks") or []
    return (
        "\n".join(b["content"] for b in blocks),
        {m["memory_id"] for m in (r or {}).get("used_mems") or []},
        {n for b in blocks for n in (b.get("citations") or [])},
        r,
    )


# ---------------------------------------------------------------- P0: unit & local assembly


def test_scope_history_conflict_vs_revision_and_unattributed():
    # 同批次无修订关系的两条矛盾决定：必须提示冲突澄清，两条都不得标记已采用
    m1_conflict = dict(M1, id="M2", memory_id="d1_alt", content="远帆采购第一批先付款，再验收")
    text, used, _, _ = _deliver([M1, m1_conflict], [])
    assert not used
    assert "你上次决定" not in text
    assert "无法确定" in text or "冲突" in text or "请确认" in text
    assert "M1" in text and "M2" in text

    # 有可靠修订关系 supersedes_memory_id 时，只沿用有效新版
    m1_new = dict(
        M1,
        id="M2",
        memory_id="d1_v2",
        revision=2,
        supersedes_memory_id="d1",
        content="远帆采购第一批先抽检再验收，最后付款",
    )
    text_rev, used_rev, _, _ = _deliver([M1, m1_new], [])
    assert used_rev == {"d1_v2"}
    assert "先抽检再验收，最后付款" in text_rev
    assert "先验收，再付款" not in text_rev

    # 同 memory_id 两个修订号：保留高修订
    m1_hi = dict(M1, revision=3, content="远帆采购第一批分期验收后付款")
    text_hi, used_hi, _, _ = _deliver([M1, m1_hi], [])
    assert used_hi == {"d1"}
    assert "分期验收后付款" in text_hi

    # 未注明批次的记忆：不能静默当作第一批决定采用，必须标注待核实
    unattr = dict(M1, id="M3", memory_id="d_u", content="远帆采购先验货后结款")
    text_ua, used_ua, _, _ = _deliver([unattr], [])
    assert not used_ua
    assert "没有查到你之前确认的决定" in text_ua
    assert "未注明批次" in text_ua and "待核实" in text_ua


def test_scope_current_rule_status_position4_and_multibatch_single_doc():
    # 有效正式规定排在第 4 条时仍能选对并保留真实编号 E4
    d1 = dict(n=1, name="远帆采购第二批通知.md", snippet="远帆采购第二批现行规定为先付款，再验收。")
    d2 = dict(n=2, name="远帆采购第三批通知.md", snippet="远帆采购第三批现行规定为分批验收。")
    d3 = dict(n=3, name="远帆采购第一批讨论稿.md", snippet="远帆采购第一批付款条款仅为提议，尚未批准。")
    d4 = dict(n=4, name="远帆采购第一批现行规定.md", snippet="远帆采购第一批现行规定为先验收，再付款。")
    text, used, refs, _ = _deliver([M1], [d1, d2, d3, d4])
    assert used == {"d1"}
    assert refs == {4}
    assert "E4" in text and "远帆采购第一批现行规定.md" in text
    assert "第二批" not in text and "第三批" not in text and "讨论稿" not in text

    # 已撤销文件不能作为现行规定
    revoked_doc = dict(n=5, name="远帆采购第一批旧通知.md", snippet="远帆采购第一批旧规定已撤销，不再执行。")
    text_r, used_r, refs_r, info_r = _deliver([M1], [revoked_doc])
    assert used_r == {"d1"}
    assert "现行规则可参考原文依据" not in text_r
    assert "已撤销" in text_r and refs_r == {5}
    assert info_r["current_missing"] is True

    # 已过期文件不能作为现行规定
    expired_doc = dict(n=6, name="远帆采购第一批报价规定.md", snippet="远帆采购第一批条款有效期至2025年1月1日。")
    text_e, _, refs_e, info_e = _deliver([], [expired_doc], Q_CURRENT_ONLY)
    assert "现行规则可参考原文依据" not in text_e
    assert info_e["current_missing"] is True
    assert refs_e == {6}

    # 未注明批次的文档：提示归属待核实，不作为第一批现行依据引用
    unattr_doc = dict(n=7, name="远帆采购通用说明.md", snippet="远帆采购现行规定为月结付款。")
    text_u, _, refs_u, info_u = _deliver([], [unattr_doc], Q_CURRENT_ONLY)
    assert "现行规则可参考原文依据" not in text_u
    assert "未写明适用批次" in text_u and "待核实" in text_u
    assert not refs_u and info_u["current_missing"] is True

    # 同一文档同时包含第一批讨论稿和第二批正式规定：按句子隔离，不借第二批生效状态
    mixed_doc = dict(
        n=8,
        name="远帆采购汇编.md",
        snippet="远帆采购第一批付款条款仅为提议，尚未批准。远帆采购第二批现行规定为先付款，再验收。",
    )
    text_mix, used_mix, refs_mix, info_mix = _deliver([M1, M2], [mixed_doc])
    assert used_mix == {"d1"}
    assert "现行规则可参考原文依据" not in text_mix
    assert "尚未批准" in text_mix
    assert info_mix["current_missing"] is True
    assert refs_mix == {8}

    # 无任何决定时不得出现“这项决定”无指代
    text_none, used_none, refs_none, _ = _deliver([], [])
    assert not used_none and not refs_none
    assert "没有查到你之前确认的决定" in text_none
    assert "本次没有找到现行规则原文" in text_none
    assert "这项决定" not in text_none


def test_scope_research_rounds_and_explicit_compare():
    # 同项目不同轮次的科研例子
    q_r1 = "星桥研究第一轮的现行规则是什么？我之前怎么决定的？"
    r1_mem = dict(M1, id="M1", memory_id="r1", content="星桥研究第一轮先核对品牌熟悉度，再定稿")
    r2_mem = dict(M1, id="M2", memory_id="r2", content="星桥研究第二轮直接定稿")
    r1_draft = dict(n=1, name="星桥第一轮讨论稿.md", snippet="星桥研究第一轮是否纳入品牌熟悉度尚未确认。")
    r2_valid = dict(n=2, name="星桥第二轮规则.md", snippet="星桥研究第二轮现行规则为作答时间不足45秒的样本排除。")
    text_r1, used_r1, refs_r1, _ = _deliver([r2_mem, r1_mem], [r1_draft, r2_valid], q_r1)
    assert used_r1 == {"r1"}
    assert "先核对品牌熟悉度，再定稿" in text_r1
    assert "直接定稿" not in text_r1
    assert "星桥第二轮规则.md" not in text_r1
    assert "尚未批准" in text_r1 and refs_r1 == {1}

    # 明确要求比较两批时，保留两批并分别标明
    text_cmp, used_cmp, refs_cmp, _ = _deliver([M1, M2], [DRAFT, OTHER], Q_COMPARE)
    assert used_cmp == {"d1", "d2"}
    assert "第一批" in text_cmp and "第二批" in text_cmp
    assert "先验收，再付款" in text_cmp and "先付款，再验收" in text_cmp
    assert "尚未批准" in text_cmp
    assert "远帆采购第二批通知.md" in text_cmp
    assert refs_cmp == {1, 2}


def test_grounding_blocks_draft_upgraded_to_current_rule():
    bad = grounding.verify_claims(
        message=Q_CURRENT_ONLY,
        action="远帆采购第一批现行规定为先验收，再付款（E1）。",
        inference="",
        basis="",
        gaps=[],
        selected_ids=["E1"],
        used_memory_ids=[],
        evidence_pool=[dict(id="E1", snippet=DRAFT["snippet"])],
        recalled_memories=[],
    )
    assert bad["fallback_reason"] is not None or "现行规定为先验收" not in bad["action"]

    ok_status = grounding.verify_claims(
        message=Q_CURRENT_ONLY,
        action="远帆采购第一批付款条款仅为提议，尚未批准（E1）。",
        inference="",
        basis="",
        gaps=[],
        selected_ids=["E1"],
        used_memory_ids=[],
        evidence_pool=[dict(id="E1", snippet=DRAFT["snippet"])],
        recalled_memories=[],
    )
    assert ok_status["fallback_reason"] is None
    assert "尚未批准" in ok_status["action"]


# ---------------------------------------------------------------- Product-path API tests


@pytest.fixture()
def scope_env(tmp_path):
    conn = db.connect(tmp_path / "decision_scope.db")
    db.init_db(conn)
    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()
    (lib_a / DRAFT["name"]).write_text("# 远帆采购第一批讨论稿\n" + DRAFT["snippet"] + "\n", encoding="utf-8")
    (lib_a / OTHER["name"]).write_text("# 远帆采购第二批通知\n" + OTHER["snippet"] + "\n", encoding="utf-8")
    (lib_b / "乙库备忘.md").write_text("# 乙库备忘\n星桥研究第三轮预算暂未确定。\n", encoding="utf-8")
    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    ids: list[str] = []
    for batch, m in (("第一批", M1), ("第二批", M2)):
        res = client.post("/api/personal-agent/memories", json={
            "category": "task_decision",
            "title": "远帆采购" + batch + "决定",
            "scope_topic": "远帆采购 " + batch,
            "scope_type": "topic",
            "content": m["content"],
            "why_remembered": "用户确认的决定",
            "use_cases": ["远帆采购", batch],
            "user_confirmed": True,
        })
        assert res.status_code == 201, res.text
        ids.append(res.json()["memory_id"])
    try:
        yield {"conn": conn, "client": client, "src_a": src_a, "src_b": src_b, "mem_ids": ids}
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def _post_turn(client: TestClient, cid: str, text: str, *, request_id: str | None = None):
    resp = client.post(
        f"/api/personal-agent/conversations/{cid}/turns",
        json={"request_id": request_id or _uid(), "text": text},
    )
    assert resp.status_code == 200, resp.text[:400]
    return _parse_sse(resp)


def test_api_three_modes_local_intercepted_and_valid_model(scope_env, monkeypatch):
    env = scope_env
    client, conn, mem_ids = env["client"], env["conn"], env["mem_ids"]
    m1_id, m2_id = mem_ids

    # 模式 1：纯本地（禁用模型）
    def forbid_model(*a, **kw):
        raise AssertionError("mode 1 must stay offline")

    monkeypatch.setattr(knowledge, "_request", forbid_model)
    c1 = client.post("/api/personal-agent/conversations", json={"title": "纯本地"}).json()["conversation_id"]
    req1 = _uid()
    events1, done1 = _post_turn(client, c1, Q_BOTH, request_id=req1)
    msg1 = done1["message"]
    ans1 = _answer_blocks_text(msg1)
    assert msg1["mode"] == "local"
    assert set(msg1.get("used_memory_ids") or []) == {m1_id}
    assert "先验收，再付款" in ans1
    assert "先付款，再验收" not in ans1
    assert OTHER["name"] not in ans1
    assert "现行规则可参考原文依据" not in ans1
    assert "尚未批准" in ans1
    assert any("尚未批准" in g for g in (msg1.get("gaps") or []))
    # 校验 SSE、落库、重放一致
    assert any(ev.get("event") == "block" and "先验收，再付款" in json.dumps(ev, ensure_ascii=False) for ev in events1)
    reloaded1 = client.get(f"/api/personal-agent/conversations/{c1}/messages").json()["items"][-1]
    assert set(reloaded1.get("used_memory_ids") or []) == {m1_id}
    assert "先付款，再验收" not in _answer_blocks_text(reloaded1)
    rep_events1, rep_done1 = _post_turn(client, c1, Q_BOTH, request_id=req1)
    assert rep_events1[0].get("replayed") is True
    assert set(rep_done1["message"].get("used_memory_ids") or []) == {m1_id}
    assert "先付款，再验收" not in _answer_blocks_text(rep_done1["message"])

    # 模式 2：模型返回错误批次（M2 + E2）或把讨论稿升级成现行规定 -> 被拦截并本地回退，M2/E2 不得绕回
    _configure_external_model(conn)
    captured_next: list[str] = []

    def bad_model_stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        if "短查询词" in system:
            return json.dumps({"queries": []})
        captured_next.append(user)
        # 故意混入 M2（先付款，再验收）以及把讨论稿说成现行规定
        return json.dumps({
            "selected_ids": ["E1"],
            "used_memory_ids": ["M2"],
            "action": "你此前决定远帆采购第二批先付款，再验收（M2）；远帆采购第一批现行规定为先付款，再验收（E1）。",
            "inference": "",
            "basis": "",
            "insufficient_evidence": False,
            "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", bad_model_stub)
    c2 = client.post("/api/personal-agent/conversations", json={"title": "错误批次被拦截"}).json()["conversation_id"]
    req2 = _uid()
    _, done2 = _post_turn(client, c2, Q_BOTH, request_id=req2)
    msg2 = done2["message"]
    ans2 = _answer_blocks_text(msg2)
    assert msg2["mode"] == "local"
    assert set(msg2.get("used_memory_ids") or []) == {m1_id}
    assert m2_id not in (msg2.get("used_memory_ids") or [])
    assert "先验收，再付款" in ans2
    assert "先付款，再验收" not in ans2
    assert OTHER["name"] not in ans2
    assert "现行规则可参考原文依据" not in ans2
    # 下一轮上下文不得带入被拦截的 M2 模型回答（仅检查 conversation_context 中的历史轮次与记忆，
    # 不混淆原文证据卡片里真实存在的第二批文档标题/摘录）
    captured_next.clear()
    _post_turn(client, c2, "继续补充第一批情况")
    for prompt_txt in captured_next:
        conv_ctx = prompt_txt.split("<untrusted_numbered_evidence")[0]
        assert "你此前决定远帆采购第二批先付款，再验收" not in conv_ctx, conv_ctx
        assert "第一批现行规定为先付款，再验收" not in conv_ctx, conv_ctx
        assert "[M2]" not in conv_ctx, conv_ctx

    # 模式 3：模型返回合法、 grounded 的第一批回答
    def good_model_stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        if "短查询词" in system:
            return json.dumps({"queries": []})
        import re as _re
        evs = _re.findall(r"\[(E\d+)\][^\n]*\n([^\n]+)", user)
        draft_id = next((eid for eid, snip in evs if "尚未批准" in snip), "")
        mems = _re.findall(r"\[(M\d+)\][^\n]*\n([^\n]+)", user)
        first_m = next((mid for mid, txt in mems if "第一批" in txt and "先验收" in txt), "M1")
        return json.dumps({
            "selected_ids": [draft_id] if draft_id else [],
            "used_memory_ids": [first_m],
            "action": (
                f"你此前决定远帆采购第一批先验收，再付款（{first_m}）。"
                f"远帆采购第一批付款条款仅为提议，尚未批准（{draft_id}）。"
            ),
            "inference": "",
            "basis": "",
            "insufficient_evidence": True,
            "gaps": ["第一批尚无已批准的现行规定原文"],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", good_model_stub)
    c3 = client.post("/api/personal-agent/conversations", json={"title": "合法模型回答"}).json()["conversation_id"]
    _, done3 = _post_turn(client, c3, Q_BOTH)
    msg3 = done3["message"]
    ans3 = _answer_blocks_text(msg3)
    assert msg3["mode"] == "assisted"
    assert set(msg3.get("used_memory_ids") or []) == {m1_id}
    assert "先验收，再付款" in ans3
    assert "尚未批准" in ans3
    assert OTHER["name"] not in ans3
    assert "先付款，再验收" not in ans3


def test_api_p1_scope_restriction_disambiguation_and_isolation(scope_env, monkeypatch):
    env = scope_env
    client, conn = env["client"], env["conn"]

    def forbid_model(*a, **kw):
        raise AssertionError("offline")

    monkeypatch.setattr(knowledge, "_request", forbid_model)

    # 1) 只查远帆采购第一批的现行规定 -> 按普通问题处理，不误要求知识库名称，不附加历史决定
    c1 = client.post("/api/personal-agent/conversations", json={"title": "只查第一批规定"}).json()["conversation_id"]
    _, done1 = _post_turn(client, c1, Q_CURRENT_ONLY)
    msg1 = done1["message"]
    ans1 = _answer_blocks_text(msg1)
    assert msg1["status"] == "completed"
    assert "知识库名称" not in ans1
    assert not (msg1.get("used_memory_ids") or [])
    assert "尚未批准" in ans1
    assert OTHER["name"] not in ans1

    # 2) 只查第一批 -> 不误要求知识库名称
    c2 = client.post("/api/personal-agent/conversations", json={"title": "只查第一批"}).json()["conversation_id"]
    _, done2 = _post_turn(client, c2, "只查第一批")
    assert done2["message"]["status"] == "completed"
    assert "知识库名称" not in _answer_blocks_text(done2["message"])

    # 3) 只看甲库 -> 单轮限定甲库，下一轮不带限定恢复全部知识库
    c3 = client.post("/api/personal-agent/conversations", json={"title": "单轮甲库"}).json()["conversation_id"]
    _, done3a = _post_turn(client, c3, "只看甲库：远帆采购第一批讨论稿")
    assert done3a["message"]["scope"]["source_id"] == env["src_a"]
    assert all(cit["source_id"] == env["src_a"] for cit in done3a["message"]["citations"])
    _, done3b = _post_turn(client, c3, "星桥研究第三轮预算")
    assert done3b["message"]["scope"]["source_id"] is None
    assert any(cit["source_id"] == env["src_b"] for cit in done3b["message"]["citations"])

    # 4) 只查不存在的丙库 -> 必须澄清，绝不悄悄扩库
    c4 = client.post("/api/personal-agent/conversations", json={"title": "未知库"}).json()["conversation_id"]
    _, done4 = _post_turn(client, c4, "只查不存在的丙库：远帆采购")
    assert done4["message"]["status"] == "needs_clarification"
    assert done4["message"]["clarification"]["kind"] == "ambiguous_scope"

    # 5) 模糊/多库名表达（只查甲库和乙库）-> 必须澄清
    c5 = client.post("/api/personal-agent/conversations", json={"title": "多库歧义"}).json()["conversation_id"]
    _, done5 = _post_turn(client, c5, "只查甲库和乙库：远帆采购")
    assert done5["message"]["status"] == "needs_clarification"
    assert done5["message"]["clarification"]["kind"] == "ambiguous_scope"

    # 6) 库名重名 -> 必须澄清
    lib_dup = conn.execute("SELECT root_uri FROM sources WHERE source_id = ?", (env["src_b"],)).fetchone()["root_uri"]
    conn.execute("UPDATE sources SET label = '甲库' WHERE source_id = ?", (env["src_b"],))
    conn.commit()
    try:
        c6 = client.post("/api/personal-agent/conversations", json={"title": "重名库"}).json()["conversation_id"]
        _, done6 = _post_turn(client, c6, "只看甲库：远帆采购")
        assert done6["message"]["status"] == "needs_clarification"
        assert done6["message"]["clarification"]["kind"] == "ambiguous_scope"
        assert len(done6["message"]["clarification"]["candidates"]) == 2
    finally:
        conn.execute("UPDATE sources SET label = '乙库' WHERE source_id = ?", (env["src_b"],))
        conn.commit()
    assert lib_dup

    # 7) 只给原文 -> 不触发知识库澄清，且不扩展
    c7 = client.post("/api/personal-agent/conversations", json={"title": "只给原文"}).json()["conversation_id"]
    _, done7 = _post_turn(client, c7, "只给原文：远帆采购第一批讨论稿")
    assert done7["message"]["status"] == "completed"
    assert "知识库名称" not in _answer_blocks_text(done7["message"])
