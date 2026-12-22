"""v0.11.1 回答修复回归：M 引用/决定顺序/事实边界/历史决定短答/K-01 设计限制（离线产品路径）。"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from shiyuan import api, db, indexer, knowledge, model_settings, scanner, store
from shiyuan.personal_agent import grounding, understanding

DECISION = "星桥第一轮先核对品牌熟悉度，再定稿"
PURCHASE = "先验收，再付款"
DESIGN = "星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。"
METHOD = "两个透明度水平只能比较两个点。若研究问题涉及中间水平的峰值，需要额外观测。"


def _uid() -> str:
    return uuid.uuid4().hex[:12]


def _parse_sse(resp) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in resp.text.replace("\r\n", "\n").split("\n\n"):
        lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if lines:
            events.append(json.loads("\n".join(lines)))
    assert events, resp.text[:200]
    return events, events[-1]


def _configure_external_model(conn) -> None:
    model_settings.update_settings(conn, {
        "provider": "openai",
        "base_url": "https://mock-llm.invalid/v1",
        "model": "stub-answer-grounding",
        "api_key": "sk-test-dummy",
        "allow_cloud": True,
    })


def _prompt_evidence(user_text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\[(E\d+)\][^\n]*\n([^\n]+)", user_text):
        if m.group(1) not in [x[0] for x in out]:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _answer_stub(answer_fields: dict[str, Any] | None = None, *, on_answer=None):
    def stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        if "短查询词" in system:
            return json.dumps({"queries": []})
        if on_answer is not None:
            return on_answer(system, user)
        fields = {
            "selected_ids": [], "used_memory_ids": [],
            "action": "建议先核对原文依据，再整理回答。",
            "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
        }
        if answer_fields:
            fields.update(answer_fields)
        return json.dumps(fields, ensure_ascii=False)
    return stub


@pytest.fixture()
def ag_empty_env(tmp_path):
    conn = db.connect(tmp_path / "v0111_answer_grounding_empty.db")
    db.init_db(conn)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield {"conn": conn, "client": client}
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


@pytest.fixture()
def ag_no_note_env(tmp_path):
    conn = db.connect(tmp_path / "v0111_answer_grounding_no_note.db")
    db.init_db(conn)
    lib_a = tmp_path / "lib_a2"
    lib_b = tmp_path / "lib_b2"
    lib_a.mkdir()
    lib_b.mkdir()
    (lib_a / "星桥第一轮方案.md").write_text(
        "# 星桥研究第一轮方案\n" + DESIGN + "\n", encoding="utf-8",
    )
    (lib_b / "组会记录.md").write_text(
        "# 星桥研究组会记录\n星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。\n",
        encoding="utf-8",
    )
    (lib_b / "星桥第二轮记录.md").write_text(
        "# 星桥研究第二轮记录\n星桥研究第二轮作答时间不足45秒的样本排除。\n", encoding="utf-8",
    )
    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield {"conn": conn, "client": client}
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


@pytest.fixture()
def ag_env(tmp_path):
    conn = db.connect(tmp_path / "v0111_answer_grounding.db")
    db.init_db(conn)
    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()
    (lib_a / "星桥第一轮方案.md").write_text(
        "# 星桥研究第一轮方案\n" + DESIGN + "\n", encoding="utf-8",
    )
    (lib_b / "方法笔记.md").write_text("# 方法笔记\n" + METHOD + "\n", encoding="utf-8")
    (lib_b / "组会记录.md").write_text(
        "# 星桥研究组会记录\n星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。\n",
        encoding="utf-8",
    )
    (lib_b / "星桥第二轮记录.md").write_text(
        "# 星桥研究第二轮记录\n星桥研究第二轮作答时间不足45秒的样本排除。\n", encoding="utf-8",
    )
    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    try:
        yield {"conn": conn, "client": client, "src_a": src_a, "src_b": src_b}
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


def _create_decision(client: TestClient, content: str = DECISION, *, user_confirmed: bool = True) -> str:
    resp = client.post("/api/personal-agent/memories", json={
        "category": "task_decision",
        "title": "星桥第一轮定稿决定",
        "content": content,
        "why_remembered": "用户确认的决定",
        "scope_type": "topic",
        "scope_topic": "星桥 第一轮 定稿",
        "use_cases": ["星桥第一轮", "定稿"],
        "user_confirmed": user_confirmed,
    })
    assert resp.status_code == 201, resp.text
    return resp.json()["memory_id"]


# ---------------------------------------------------------------- P0 grounding unit cases
def _verify(action: str, *, inference: str = "", basis: str = "", gaps=None,
            mems=(), used=None, message: str = "", snippet: str = "") -> dict:
    return grounding.verify_claims(
        message=message, action=action, inference=inference, basis=basis,
        gaps=list(gaps or []),
        selected_ids=["E1"] if snippet else [],
        evidence_pool=[{"id": "E1", "snippet": snippet}] if snippet else [],
        recalled_memories=[dict(m) for m in mems],
        used_memory_ids=list(used if used is not None else [m["id"] for m in mems]),
    )


def test_fact_boundary_control_variants_and_advice():
    dec = [{"id": "M1", "content": DECISION, "category": "task_decision", "user_confirmed": True}]
    assert _verify(f"本研究已控制年龄与性别（E1）。", snippet=DESIGN)["fallback_reason"] is not None
    assert _verify("问卷采集年龄和性别（E1）。", snippet=DESIGN)["fallback_reason"] is None
    assert _verify("本研究已控制年龄与性别（E1）。", snippet="本研究已控制年龄与性别。")["fallback_reason"] is None
    assert _verify("本研究将年龄与性别作为协变量纳入分析（E1）。",
                   snippet="本研究已控制年龄与性别。")["fallback_reason"] is None
    assert _verify("本研究已控制年龄与性别（E1）。",
                   snippet="本研究未控制年龄与性别。")["fallback_reason"] is not None
    assert _verify("本研究未控制年龄与性别（E1）。",
                   snippet="本研究未控制年龄与性别。")["fallback_reason"] is None
    assert _verify("本研究已控制年龄与性别（E1）。",
                   snippet="本研究已控制年龄。")["fallback_reason"] is not None
    assert _verify("本研究拟控制年龄与性别（E1）。",
                   snippet="本研究已控制年龄与性别。")["fallback_reason"] is not None
    assert _verify("本研究拟控制年龄与性别（E1）。",
                   snippet="本研究拟控制年龄与性别。")["fallback_reason"] is None
    assert _verify("另一组已控制年龄与性别（E1）。",
                   snippet="本研究已控制年龄与性别。")["fallback_reason"] is not None
    assert _verify("另一组已控制年龄与性别（E1）。",
                   snippet="另一组已控制年龄与性别。")["fallback_reason"] is None
    advice = grounding.verify_claims(
        action="分析时可考虑控制年龄与性别。", inference="", basis="", gaps=[],
        selected_ids=[], used_memory_ids=[], evidence_pool=[], recalled_memories=[],
    )
    assert advice["fallback_reason"] is None and "可考虑控制" in advice["action"]
    # 记忆决定不得升级为现行规则
    bad = _verify("按你此前的决定，星桥第一轮现行规则要求先核对品牌熟悉度，再定稿。", mems=dec)
    assert bad["fallback_reason"] is not None


def test_decision_fields_order_confirmation_and_dangling_cleanup():
    dec = [{"id": "M1", "content": DECISION, "category": "task_decision", "user_confirmed": True}]
    purchase = [{"id": "M1", "content": PURCHASE, "category": "task_decision", "user_confirmed": True}]
    # action / inference / basis / gaps 都按同口径核验
    for field in ("action", "inference", "basis"):
        kwargs = {field: f"你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。"}
        out = grounding.verify_claims(
            action=kwargs.get("action", ""), inference=kwargs.get("inference", ""),
            basis=kwargs.get("basis", ""), gaps=[], selected_ids=[], used_memory_ids=["M1"],
            evidence_pool=[], recalled_memories=[dict(dec[0])], message="我之前怎么决定的？",
        )
        visible = " ".join(str(out.get(k) or "") for k in ("action", "inference", "basis"))
        assert "先定稿，再核对品牌熟悉度" not in visible, (field, out)
    gaps_out = grounding.verify_claims(
        action="", inference="", basis="", gaps=["你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。"],
        selected_ids=[], used_memory_ids=["M1"], evidence_pool=[], recalled_memories=[dict(dec[0])],
    )
    assert "先定稿，再核对品牌熟悉度" not in " ".join(str(g) for g in (gaps_out.get("gaps") or []))
    # 正确顺序的显式编号保留
    ok = _verify("你此前决定先验收，再付款（M1）。", mems=purchase, message="我之前决定的付款顺序是什么？")
    assert ok["fallback_reason"] is None and "先验收，再付款" in ok["action"]
    # 未确认 / 借确认 / 未知编号 / 数字都拒绝
    for action, mems in (
        ("你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。", dec),
        ("你此前决定先付款，再验收（M1）。", purchase),
        ("你此前决定" + DECISION + "（M1），期限为30天。", dec),
    ):
        out = _verify(action, mems=mems)
        assert out["fallback_reason"] is not None or "（M1）" not in out["action"]
    # 删句后不留下“也可/此外”悬空衔接
    cleaned = _verify(
        "星桥研究第一轮已控制年龄与性别（E1）。也可支持比较两组信任评分（E1）。",
        snippet=DESIGN,
    )
    assert "已控制年龄与性别" not in cleaned["action"]
    assert not cleaned["action"].lstrip().startswith(("也可", "此外"))


# ---------------------------------------------------------------- P1 product path
def test_k01_supplement_unit_positive_covered_and_negative_controls():
    citations = [
        {"n": 1, "name": "方法笔记.md", "snippet": METHOD, "ref": {"asset_id": "a1", "location_id": "l1"}},
        {"n": 2, "name": "星桥第一轮方案.md", "snippet": DESIGN, "ref": {"asset_id": "a2", "location_id": "l2"}},
    ]
    q = "要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？"
    intent = understanding.classify_intent(q)
    block = understanding.supplement_method_limit_block(
        message=q, citations=citations, intent=intent,
        delivered_text="品牌熟悉度可能影响信任评分，导师尚未确认是否纳入。",
    )
    assert block and set(block["citations"]) == {1, 2}
    assert "中间水平" in block["content"] and "峰值" in block["content"]
    # 已有正文覆盖 -> 不重复
    assert understanding.supplement_method_limit_block(
        message=q, citations=citations, intent=intent,
        delivered_text="现有设计只能比较两个点，不能判断中间水平的峰值。",
    ) is None
    # 别扩展 / 只给原文 / 仅甲库 / 不同变量 / 缺方法笔记 -> 不补充
    for msg, cites in (
        (q + "只比较高低两组，别扩展。", citations),
        ("只给原文：" + q, citations),
        ("只看甲库：" + q, [citations[1]]),
        (q, [citations[1]]),
        ("星桥按高、低透明度分两组，有什么注意？", [
            {"n": 1, "name": "笔记.md", "snippet": "人员分班按名单分为两组，若涉及中间水平需要额外观测。",
             "ref": {"asset_id": "b1", "location_id": "m1"}},
            {"n": 2, "name": "方案.md", "snippet": "星桥按高、低透明度分两组。",
             "ref": {"asset_id": "b2", "location_id": "m2"}},
        ]),
    ):
        assert understanding.supplement_method_limit_block(
            message=msg, citations=cites, intent=understanding.classify_intent(msg),
            delivered_text="品牌熟悉度可能影响信任评分。",
        ) is None, msg


def test_product_m05_valid_inline_memory_delivered_and_replayed(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client)
    _configure_external_model(conn)
    fields = {
        "selected_ids": [], "used_memory_ids": ["M1"],
        "action": "你此前决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。",
        "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
    }
    monkeypatch.setattr(knowledge, "_request", _answer_stub(fields))
    c = client.post("/api/personal-agent/conversations", json={"title": "M05有效M1"}).json()
    q = "星桥第一轮的现行规则是什么？我之前怎么决定的？"
    events, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    assert msg["mode"] == "assisted"
    assert any("你此前决定" in b.get("content", "") and "M1" in b.get("content", "") for b in msg["blocks"])
    assert mem_id in (msg.get("used_memory_ids") or [])
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert card.get("used") is True
    assert any(ev.get("event") == "block" and "M1" in json.dumps(ev, ensure_ascii=False) for ev in events)
    # 重放与落库一致，下一轮上下文仍保留合法采用
    reloaded = client.get(f"/api/personal-agent/conversations/{c['conversation_id']}/messages").json()["items"]
    assert any("先核对品牌熟悉度" in json.dumps(it, ensure_ascii=False) for it in reloaded)
    replay_events, replay_done = _post_turn(client, c["conversation_id"], q, request_id=done["message"]["request_id"])
    assert replay_events[0].get("replayed") is True
    assert "先核对品牌熟悉度" in json.dumps(replay_done["message"], ensure_ascii=False)


def test_product_m05_model_fallback_assembles_local_short_answer_and_no_memory(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client)
    _configure_external_model(conn)
    # 模型回答错序 -> 核验整答回退 -> 本地短答交付具体决定，并分列现行规则缺口
    bad_fields = {
        "selected_ids": [], "used_memory_ids": ["M1"],
        "action": "你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。",
        "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
    }
    monkeypatch.setattr(knowledge, "_request", _answer_stub(bad_fields))
    c = client.post("/api/personal-agent/conversations", json={"title": "M05本地短答"}).json()
    q = "星桥第一轮的现行规则是什么？我之前怎么决定的？"
    events, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    assert msg["mode"] == "local"
    dumped = json.dumps(msg["blocks"], ensure_ascii=False)
    assert "先核对品牌熟悉度，再定稿" in dumped and "M1" in dumped
    assert "先定稿，再核对品牌熟悉度" not in dumped
    assert "没找到现行规则原文" in dumped or "现行规则" in dumped
    assert mem_id in (msg.get("used_memory_ids") or [])
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert card.get("used") is True
    # 撤销/删除后重放不得继续展示旧决定正文
    client.delete(f"/api/personal-agent/memories/{mem_id}")
    client.post(f"/api/personal-agent/memories/{mem_id}/purge", json={"confirm": True})
    reloaded = client.get(f"/api/personal-agent/conversations/{c['conversation_id']}/messages").json()["items"]
    assert "先核对品牌熟悉度，再定稿" not in json.dumps(reloaded, ensure_ascii=False)
    assert any(("记忆已变化" in json.dumps(it, ensure_ascii=False) or "记忆已删除" in json.dumps(it, ensure_ascii=False)) for it in reloaded)
    captured_next: list[dict[str, str]] = []

    def next_stub(settings, messages, *args, **kwargs):
        captured_next.append({
            "system": str((messages[0] or {}).get("content") or ""),
            "user": str((messages[-1] or {}).get("content") or ""),
        })
        if "短查询词" in captured_next[-1]["system"]:
            return json.dumps({"queries": []})
        return json.dumps({
            "selected_ids": [], "used_memory_ids": [],
            "action": "现有资料未提供相关依据。", "inference": "", "basis": "",
            "insufficient_evidence": True, "gaps": ["缺少原文依据"],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", next_stub)
    _post_turn(client, c["conversation_id"], "继续说说星桥第一轮方案")
    assert "先核对品牌熟悉度，再定稿" not in json.dumps(captured_next, ensure_ascii=False)

    # 无记忆（仍有文档）：不编造决定；历史缺口明确，现行规则按原文依据区分
    c2 = client.post("/api/personal-agent/conversations", json={"title": "M05无记忆"}).json()
    _, done2 = _post_turn(client, c2["conversation_id"], q)
    msg2 = done2["message"]
    dumped2 = json.dumps(msg2, ensure_ascii=False)
    assert msg2["mode"] == "local"
    assert "没有查到你之前确认的决定" in dumped2
    assert "先核对品牌熟悉度，再定稿" not in dumped2
    assert "现有材料未提供与“第一轮”直接相关的依据" not in dumped2


def test_product_m05_no_memory_no_docs_separates_both_gaps(ag_empty_env):
    env = ag_empty_env
    client = env["client"]
    q = "星桥第一轮的现行规则是什么？我之前怎么决定的？"
    c = client.post("/api/personal-agent/conversations", json={"title": "M05无记忆无原文"}).json()
    _, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    dumped = json.dumps(msg, ensure_ascii=False)
    assert msg["mode"] == "local"
    assert "没有查到你之前确认的决定" in dumped
    assert "没有找到现行规则原文" in dumped or "没找到现行规则原文" in dumped
    assert "先核对品牌熟悉度，再定稿" not in dumped
    assert "现有材料未提供与“第一轮”直接相关的依据" not in dumped
    assert not (msg.get("used_memory_ids") or [])


def test_product_m05_text_mentioned_memory_removed_not_marked_used(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client)
    _configure_external_model(conn)

    def on_answer(system, user):
        evs = _prompt_evidence(user)
        design_id = next((eid for eid, snip in evs if "高、低透明度" in snip or "分组" in snip), "")
        return json.dumps({
            "selected_ids": [design_id] if design_id else [],
            "used_memory_ids": [],
            "action": (
                f"星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除（{design_id}）。"
                "采用 M1 记录展开说明（M1）。"
            ),
            "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _answer_stub(on_answer=on_answer))
    c = client.post("/api/personal-agent/conversations", json={"title": "M05正文提及编号"}).json()
    _, done = _post_turn(client, c["conversation_id"], "星桥第一轮的设计是什么？")
    msg = done["message"]
    answer_text = "\n".join(str(b.get("content") or "") for b in msg.get("blocks") or [])
    assert "采用 M1 记录展开说明" not in answer_text
    assert not (msg.get("used_memory_ids") or [])
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert card.get("used") is False


def test_product_m05_only_current_rule_does_not_append_history(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    _create_decision(client)
    _configure_external_model(conn)
    monkeypatch.setattr(knowledge, "_request", _answer_stub({
        "selected_ids": [], "used_memory_ids": [], "action": "现有资料未提供现行规则原文。",
        "inference": "", "basis": "", "insufficient_evidence": True, "gaps": ["缺少现行规则原文"],
    }))
    c = client.post("/api/personal-agent/conversations", json={"title": "只问现行"}).json()
    _, done = _post_turn(client, c["conversation_id"], "星桥第一轮的现行规则是什么？")
    msg = done["message"]
    answer_blocks = [b for b in msg.get("blocks") or [] if b.get("kind") in {"suggestion", "inference", "notice"}]
    dumped_answer = json.dumps(answer_blocks, ensure_ascii=False)
    assert "先核对品牌熟悉度，再定稿" not in dumped_answer
    assert not (msg.get("used_memory_ids") or [])
    assert not any(b.get("kind") == "suggestion" and "历史决定" in str(b.get("label") or "") for b in answer_blocks)


def test_product_k01_supplements_design_limit_and_negative_controls(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    _configure_external_model(conn)

    def on_answer(system, user):
        evs = _prompt_evidence(user)
        design_id = next((eid for eid, snip in evs if "高、低透明度" in snip or "分组" in snip), "")
        meet_id = next((eid for eid, snip in evs if "品牌熟悉度" in snip), "")
        selected = [x for x in (design_id, meet_id) if x] or [eid for eid, _ in evs]
        return json.dumps({
            "selected_ids": selected,
            "used_memory_ids": [],
            "action": "星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。",
            "inference": "星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。",
            "basis": "", "insufficient_evidence": False, "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _answer_stub(on_answer=on_answer))
    c = client.post("/api/personal-agent/conversations", json={"title": "K01有笔记"}).json()
    q = "要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？"
    events, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    assert msg["mode"] == "assisted"
    blocks = msg.get("blocks") or []
    limit_blocks = [b for b in blocks if b.get("label") == "设计限制提示"]
    assert len(limit_blocks) == 1, blocks
    content = limit_blocks[0]["content"]
    assert "中间水平" in content and "峰值" in content and "额外观测" in content
    cited_names = {c["name"] for c in msg.get("citations") or [] if c["n"] in (limit_blocks[0].get("citations") or [])}
    assert {"星桥第一轮方案.md", "方法笔记.md"}.issubset(cited_names)
    assert any(ev.get("event") == "block" and ev.get("block", {}).get("label") == "设计限制提示" for ev in events)
    # 仅看甲库：方法笔记不在范围，不补充设计限制
    c2 = client.post("/api/personal-agent/conversations", json={"title": "K01只看甲库"}).json()
    _, done2 = _post_turn(client, c2["conversation_id"], "只看甲库：" + q)
    msg2 = done2["message"]
    assert not any(b.get("label") == "设计限制提示" for b in msg2.get("blocks") or [])
    assert "方法笔记.md" not in json.dumps(msg2, ensure_ascii=False)
    # 别扩展：不补充
    c3 = client.post("/api/personal-agent/conversations", json={"title": "K01别扩展"}).json()
    _, done3 = _post_turn(client, c3["conversation_id"], q + "只比较高低两组，别扩展。")
    msg3 = done3["message"]
    assert not any(b.get("label") == "设计限制提示" for b in msg3.get("blocks") or [])


def test_product_k01_without_method_note_same_question_no_limit_block(ag_no_note_env, monkeypatch):
    env = ag_no_note_env
    client, conn = env["client"], env["conn"]
    _configure_external_model(conn)

    def on_answer(system, user):
        evs = _prompt_evidence(user)
        design_id = next((eid for eid, snip in evs if "高、低透明度" in snip or "分组" in snip), "")
        meet_id = next((eid for eid, snip in evs if "品牌熟悉度" in snip), "")
        selected = [x for x in (design_id, meet_id) if x] or [eid for eid, _ in evs]
        return json.dumps({
            "selected_ids": selected, "used_memory_ids": [],
            "action": "星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。",
            "inference": "星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。",
            "basis": "", "insufficient_evidence": False, "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _answer_stub(on_answer=on_answer))
    q = "要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？"
    c = client.post("/api/personal-agent/conversations", json={"title": "K01无笔记同题"}).json()
    _, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    assert msg["mode"] == "assisted"
    assert not any(b.get("label") == "设计限制提示" for b in msg.get("blocks") or [])
    assert "方法笔记.md" not in json.dumps(msg, ensure_ascii=False)
    assert "中间水平" not in json.dumps(msg.get("blocks") or [], ensure_ascii=False)


# ---------------------------------------------------------------- Audit edge-case regressions (P0 & P1)
def test_p0_advice_gap_compound_ambiguity_and_used_ids():
    dec = {"id": "M1", "content": DECISION, "category": "task_decision", "user_confirmed": True}
    dec2 = {"id": "M2", "content": "星桥第二轮先核对品牌熟悉度，再定稿", "category": "task_decision", "user_confirmed": True}
    other = {"id": "M2", "content": "另一项目已选甲方案", "category": "task_decision", "user_confirmed": True}

    # 建议 / 缺口开头不能绕过历史决定核验
    r_adv = _verify("建议按你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。", mems=[dec], message="我之前怎么决定的？")
    assert "先定稿，再核对品牌熟悉度" not in r_adv["action"], r_adv
    r_gap = _verify("本次未找到现行规则，但你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。", mems=[dec], message="我之前怎么决定的？")
    assert "先定稿，再核对品牌熟悉度" not in r_gap["action"], r_gap

    # 复合句混用 M1 与 E1：不能借 E1 放行与 M1 矛盾的决定
    r_mix = grounding.verify_claims(
        message="我之前怎么决定的？",
        action="你此前决定先核对样本量，再定稿（M1），且本研究已控制年龄和性别（E1）。",
        inference="", basis="", gaps=[], selected_ids=["E1"], used_memory_ids=["M1"],
        evidence_pool=[{"id": "E1", "snippet": "星桥第一轮先核对样本量，再定稿，并已控制年龄和性别。"}],
        recalled_memories=[dec],
    )
    assert "先核对样本量" not in r_mix["action"], r_mix

    # 合法复合句（M1 支撑前半，E1 支撑后半）应保留
    r_mix_ok = grounding.verify_claims(
        message="星桥第一轮的现行规则是什么？我之前怎么决定的？",
        action="你此前决定星桥第一轮先核对品牌熟悉度，再定稿（M1）；星桥研究第一轮作答时间不足30秒的样本排除（E1）。",
        inference="", basis="", gaps=[], selected_ids=["E1"], used_memory_ids=["M1"],
        evidence_pool=[{"id": "E1", "snippet": DESIGN}],
        recalled_memories=[dec],
    )
    assert r_mix_ok["fallback_reason"] is None, r_mix_ok
    assert "先核对品牌熟悉度，再定稿" in r_mix_ok["action"]
    assert "30秒" in r_mix_ok["action"]

    # 同句附加无关 M2 不能通过
    r_extra = _verify("你此前决定" + DECISION + "（M1）（M2）。", mems=[dec, other], message="我之前怎么决定的？")
    assert r_extra["fallback_reason"] is not None or "（M2）" not in r_extra["action"], r_extra
    assert "M2" not in r_extra["used_memory_ids"], r_extra

    # 无内联编号且两条记录都匹配时属于歧义，不得静默放行
    r_amb = grounding.verify_claims(
        message="我之前怎么决定的？",
        action="你此前决定先核对品牌熟悉度，再定稿。",
        inference="", basis="", gaps=[], selected_ids=[], used_memory_ids=["M1", "M2"],
        evidence_pool=[], recalled_memories=[dec, dec2],
    )
    assert r_amb["fallback_reason"] is not None, r_amb

    # M1 句子被移除时，即使模型声明 used_memory_ids=["M1"] 也不能留在采用列表
    r_rm = grounding.verify_claims(
        message="第一轮规则和决定？",
        action="第一轮作答时间不足30秒的样本排除（E1）。你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。",
        inference="", basis="", gaps=[], selected_ids=["E1"], used_memory_ids=["M1"],
        evidence_pool=[{"id": "E1", "snippet": DESIGN}], recalled_memories=[dec],
    )
    assert r_rm["fallback_reason"] is None
    assert "M1" not in r_rm["used_memory_ids"], r_rm

    # 整答回退时不保留 used_memory_ids
    r_fb = _verify("你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。", mems=[dec])
    assert r_fb["fallback_reason"] is not None
    assert r_fb["used_memory_ids"] == [], r_fb

    # 非“决定”措辞的未确认记录 & 无“决定”提示词的倒序 M 引用均拦截
    r_unconf = _verify(
        "你之前选的是星桥第一轮先核对品牌熟悉度，再定稿（M1）。",
        mems=[{**dec, "user_confirmed": False}],
    )
    assert r_unconf["fallback_reason"] is not None, r_unconf
    r_bare_rev = _verify("星桥第一轮先定稿，再核对品牌熟悉度（M1）。", mems=[dec])
    assert r_bare_rev["fallback_reason"] is not None, r_bare_rev

    # 否定被吞掉（“不急定稿” -> “急定稿”）必须拦截
    r_neg = _verify(
        "你此前决定星桥第一轮先核对品牌熟悉度，急定稿（M1）。",
        mems=[{**dec, "content": "星桥第一轮先核对品牌熟悉度，不急定稿"}],
    )
    assert r_neg["fallback_reason"] is not None, r_neg

    # 删句后清理“也可”但保留“支持”，避免“该结论”残句
    r_lead = _verify("本研究已控制年龄与性别（E1）。也可支持该结论（E1）。", snippet=DESIGN)
    assert r_lead["fallback_reason"] is None
    assert r_lead["action"].startswith("支持该结论"), r_lead


def test_p0_product_model_m_tokens_and_control_edge_cases():
    dec = {"id": "M1", "content": DECISION, "category": "task_decision", "user_confirmed": True}

    # 产品型号 M1 不得因 recalled_memories 存在 M1 而被抹掉
    r_m1 = grounding.verify_claims(
        message="采购哪个型号？", action="采购型号M1设备（E1）。",
        inference="", basis="", gaps=[], selected_ids=["E1"], used_memory_ids=["M1"],
        evidence_pool=[{"id": "E1", "snippet": "采购型号M2设备。"}], recalled_memories=[dec],
    )
    assert r_m1["fallback_reason"] is not None, r_m1

    # 原文中真实存在的型号 M2 在无记忆时应保留并通过；错误型号 M3 仍拒绝
    r_m2_ok = _verify("采购型号M2设备（E1）。", snippet="采购型号M2设备。")
    assert r_m2_ok["fallback_reason"] is None and "M2" in r_m2_ok["action"], r_m2_ok
    r_m3_bad = _verify("采购型号M3设备（E1）。", snippet="采购型号M2设备。")
    assert r_m3_bad["fallback_reason"] is not None, r_m3_bad

    # 带括号的未知记忆引用即使原文含同型号也不能靠原文放行
    r_m99 = _verify("你此前决定" + DECISION + "（M99）。", mems=[dec], snippet="采购型号M99设备。")
    assert r_m99["fallback_reason"] is not None and "M99" not in r_m99["action"], r_m99

    # 被动语态控制表达：准确变量校验
    assert _verify("年龄和性别已被控制（E1）。", snippet="本研究已控制年龄与性别。")["fallback_reason"] is None
    assert _verify("年龄和性别已被控制（E1）。", snippet="本研究已控制收入。")["fallback_reason"] is not None
    assert _verify("年龄和性别已被控制（E1）。", snippet=DESIGN)["fallback_reason"] is not None

    # 转折并列（未控制 A 但已控制 B）不窜极性
    assert _verify("未控制年龄但已控制性别（E1）。", snippet="本研究未控制年龄，已控制性别。")["fallback_reason"] is None
    assert _verify("未控制年龄但已控制性别（E1）。", snippet="本研究未控制年龄，未控制性别。")["fallback_reason"] is not None

    # 其他批次主体不得借给本研究
    assert _verify("第一批已控制年龄与性别（E1）。", snippet="本研究已控制年龄与性别。")["fallback_reason"] is not None


def test_p1_empty_decision_wording_trailing_period_and_duplicate_limit():
    from shiyuan.personal_agent import conversations

    # 无记忆且无文档时不得说“这项决定”
    res_empty = conversations._decision_delivery_blocks(
        "星桥第一轮的现行规则是什么？我之前怎么决定的？", [], [], None,
    )
    txt_empty = res_empty["blocks"][0]["content"]
    assert "没有查到你之前确认的决定" in txt_empty
    assert "本次没有找到现行规则原文" in txt_empty
    assert "这项决定" not in txt_empty

    # 决定正文自带句号时不出现“。（M1）。"
    dec_period = {"id": "M1", "content": DECISION + "。", "category": "task_decision", "user_confirmed": True}
    res_period = conversations._decision_delivery_blocks("我之前怎么决定的？", [dec_period], [], None)
    txt_period = res_period["blocks"][0]["content"]
    assert "。（M1）" not in txt_period and "（M1）。" in txt_period

    # action 已覆盖设计限制时，discover_associations 不重复补“设计限制提示”
    citations = [
        {"n": 1, "name": "方法笔记.md", "snippet": METHOD, "ref": {"asset_id": "a1", "location_id": "l1"}},
        {"n": 2, "name": "星桥第一轮方案.md", "snippet": DESIGN, "ref": {"asset_id": "a2", "location_id": "l2"}},
    ]
    q = "要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？"
    assocs = understanding.discover_associations(
        message=q, citations=citations, recalled_memories=[],
        intent=understanding.classify_intent(q),
        delivered_text="两个透明度水平只能比较两个点，不能判断中间水平的峰值。",
    )
    assert not any(b.get("label") == "设计限制提示" for b in assocs), assocs


def test_product_m05_declared_used_memory_removed_not_marked_used(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client)
    _configure_external_model(conn)

    def on_answer(system, user):
        evs = _prompt_evidence(user)
        design_id = next((eid for eid, snip in evs if "高、低透明度" in snip or "分组" in snip), "")
        return json.dumps({
            "selected_ids": [design_id] if design_id else [],
            "used_memory_ids": ["M1"],
            "action": (
                f"星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除（{design_id}）。"
                "你此前决定星桥第一轮先定稿，再核对品牌熟悉度（M1）。"
            ),
            "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _answer_stub(on_answer=on_answer))
    c = client.post("/api/personal-agent/conversations", json={"title": "声明M1被移除"}).json()
    _, done = _post_turn(client, c["conversation_id"], "星桥第一轮的设计是什么？")
    msg = done["message"]
    assert "先定稿，再核对品牌熟悉度" not in json.dumps(msg["blocks"], ensure_ascii=False)
    assert mem_id not in (msg.get("used_memory_ids") or [])
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert card.get("used") is False


def test_product_m05_reverify_exception_scope_change_and_mode_persisted(ag_env, monkeypatch):
    from shiyuan.personal_agent import memories as pa_memories

    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client)
    _configure_external_model(conn)
    fields = {
        "selected_ids": [], "used_memory_ids": ["M1"],
        "action": "你此前决定星桥第一轮先核对品牌熟悉度，再定稿（M1）。",
        "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
    }
    monkeypatch.setattr(knowledge, "_request", _answer_stub(fields))
    c = client.post("/api/personal-agent/conversations", json={"title": "复核异常与mode落库"}).json()
    q = "星桥第一轮的现行规则是什么？我之前怎么决定的？"
    _, done = _post_turn(client, c["conversation_id"], q)
    msg_id = done["message"]["message_id"]
    assert done["message"]["mode"] == "assisted"

    # 1) 复核抛异常时必须 fail-closed：不得透出旧决定正文
    def boom(*args, **kwargs):
        raise RuntimeError("simulated verify failure")

    with monkeypatch.context() as m:
        m.setattr(pa_memories, "_sync_live_verification", boom)
        items_err = client.get(f"/api/personal-agent/conversations/{c['conversation_id']}/messages").json()["items"]
        old_err = next(it for it in items_err if it["message_id"] == msg_id)
        assert "先核对品牌熟悉度，再定稿" not in json.dumps(old_err, ensure_ascii=False)
        assert old_err["mode"] == "local"

    # 2) 二次读取仍须保持 mode=local（已落库）
    row = conn.execute("SELECT mode FROM pa_messages WHERE message_id = ?", (msg_id,)).fetchone()
    assert row["mode"] == "local"

    # 3) 范围收紧场景：新消息修订范围后重放不得透出旧决定
    mem_id2 = _create_decision(client, content="星桥第一轮先做小样预检，再定稿")
    c2 = client.post("/api/personal-agent/conversations", json={"title": "范围收紧"}).json()
    monkeypatch.setattr(knowledge, "_request", _answer_stub({
        "selected_ids": [], "used_memory_ids": ["M1"],
        "action": "你此前决定星桥第一轮先做小样预检，再定稿（M1）。",
        "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
    }))
    _, done2 = _post_turn(client, c2["conversation_id"], "星桥第一轮的现行规则是什么？我之前怎么决定的？")
    msg2_id = done2["message"]["message_id"]
    upd = client.patch(f"/api/personal-agent/memories/{mem_id2}", json={
        "base_revision": 1, "scope_type": "task", "scope_topic": "", "scope_task_id": None,
    })
    if upd.status_code == 200:
        reloaded2 = client.get(f"/api/personal-agent/conversations/{c2['conversation_id']}/messages").json()["items"]
        old2 = next(it for it in reloaded2 if it["message_id"] == msg2_id)
        assert "先做小样预检，再定稿" not in json.dumps(old2, ensure_ascii=False)
        assert old2["mode"] == "local"
    else:
        # API 要求 task scope 必填 scope_task_id 时，模拟直接收紧 category/local_only 状态变更
        conn.execute("UPDATE pa_memories SET scope_type = 'task' WHERE memory_id = ?", (mem_id2,))
        conn.commit()
        reloaded2 = client.get(f"/api/personal-agent/conversations/{c2['conversation_id']}/messages").json()["items"]
        old2 = next(it for it in reloaded2 if it["message_id"] == msg2_id)
        assert "先做小样预检，再定稿" not in json.dumps(old2, ensure_ascii=False)
        assert old2["mode"] == "local"
    assert mem_id


def test_product_k01_action_already_covers_limit_no_duplicate_block(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    _configure_external_model(conn)

    def on_answer(system, user):
        evs = _prompt_evidence(user)
        design_id = next((eid for eid, snip in evs if "高、低透明度" in snip or "分组" in snip), "")
        note_id = next((eid for eid, snip in evs if "中间水平" in snip or "两个点" in snip), "")
        selected = [x for x in (design_id, note_id) if x]
        return json.dumps({
            "selected_ids": selected, "used_memory_ids": [],
            "action": f"两个透明度水平只能比较两个点，若研究问题涉及中间水平的峰值需要额外观测（{note_id}）。",
            "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", _answer_stub(on_answer=on_answer))
    q = "要研究透明度与信任的关系，这版设计能支持哪些结论？还有什么值得注意？"
    c = client.post("/api/personal-agent/conversations", json={"title": "K01已覆盖不重复"}).json()
    _, done = _post_turn(client, c["conversation_id"], q)
    msg = done["message"]
    assert msg["mode"] == "assisted"
    assert not any(b.get("label") == "设计限制提示" for b in msg.get("blocks") or [])


def test_product_m05_conflict_distinguishes_memory_and_doc_sources(ag_env, monkeypatch):
    env = ag_env
    client, conn = env["client"], env["conn"]
    mem_id = _create_decision(client, content="星桥第一轮作答时间不足60秒的样本排除")
    _configure_external_model(conn)
    # 模型混淆把历史决定说成现行规则 -> 核验拦截 -> 本地短答分别展示 M1 与 E 原文
    monkeypatch.setattr(knowledge, "_request", _answer_stub({
        "selected_ids": [], "used_memory_ids": ["M1"],
        "action": "按你此前的决定，星桥第一轮现行规则要求作答时间不足60秒的样本排除（M1）。",
        "inference": "", "basis": "", "insufficient_evidence": False, "gaps": [],
    }))
    c = client.post("/api/personal-agent/conversations", json={"title": "M05与原文冲突"}).json()
    _, done = _post_turn(client, c["conversation_id"], "星桥第一轮的现行规则是什么？我之前怎么决定的？")
    msg = done["message"]
    assert msg["mode"] == "local"
    dumped = json.dumps(msg["blocks"], ensure_ascii=False)
    assert "历史决定不等同于现行规则" in dumped
    assert "60秒" in dumped and "M1" in dumped
    assert "30秒" in dumped  # 来自原文依据卡片/fact block
    assert "现行规则要求作答时间不足60秒" not in dumped
    assert mem_id in (msg.get("used_memory_ids") or [])
