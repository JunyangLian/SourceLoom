"""Personal Agent v0.11.1 复审修复回归（离线规则、模型替身与隔离数据库）。"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from benchmarks import personal_agent_v0111_eval as bench
from shiyuan import (
    api,
    db,
    evidence as core_evidence,
    indexer,
    knowledge,
    model_settings,
    projects,
    scanner,
    store,
)
from shiyuan.personal_agent import conversations, evidence, grounding, memories, models, understanding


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


def _post_turn(
    client: TestClient,
    cid: str,
    text: str,
    *,
    request_id: str | None = None,
    reply_to: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload: dict[str, Any] = {"request_id": request_id or _uid(), "text": text}
    if reply_to:
        payload["reply_to_message_id"] = reply_to
    resp = client.post(f"/api/personal-agent/conversations/{cid}/turns", json=payload)
    assert resp.status_code == 200, resp.text[:300]
    return _parse_sse(resp)


def _configure_external_model(conn, *, allow_cloud: bool = True) -> None:
    model_settings.update_settings(
        conn,
        {
            "provider": "openai",
            "base_url": "https://mock-review.invalid/v1",
            "model": "stub-review-model",
            "api_key": "sk-test-review-secret",
            "allow_cloud": allow_cloud,
        },
    )


@pytest.fixture()
def review_env(tmp_path):
    conn = db.connect(tmp_path / "review.db")
    db.init_db(conn)

    lib_a = tmp_path / "lib_a"
    lib_b = tmp_path / "lib_b"
    lib_a.mkdir()
    lib_b.mkdir()
    (lib_a / "星桥第一轮方案.md").write_text(
        "# 星桥研究第一轮方案\n"
        "星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。\n",
        encoding="utf-8",
    )
    (lib_a / "租约.md").write_text(
        "# 租约\n租约到期前30天需书面通知续租，补充条款仅对续租生效。\n",
        encoding="utf-8",
    )
    (lib_a / "采购报价.md").write_text(
        "# 采购报价\n工作站报价金额4万元，有效至2025年11月30日；安装日期为2026年3月1日，验收日期为2026年4月1日。\n",
        encoding="utf-8",
    )
    (lib_b / "方法笔记.md").write_text(
        "# 方法笔记\n两个透明度水平只能比较两个点。若研究问题涉及中间水平的峰值，需要额外观测。\n",
        encoding="utf-8",
    )
    (lib_b / "组会记录.md").write_text(
        "# 星桥研究组会记录\n星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。\n",
        encoding="utf-8",
    )
    (lib_b / "星桥第二轮记录.md").write_text(
        "# 星桥研究第二轮记录\n星桥研究第二轮作答时间不足45秒的样本排除。\n",
        encoding="utf-8",
    )
    src_a = store.add_source(conn, lib_a, label="甲库")["source_id"]
    src_b = store.add_source(conn, lib_b, label="乙库")["source_id"]
    for sid in (src_a, src_b):
        scanner.scan_source(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)

    pkt = evidence.collect_candidates(
        conn,
        models.CandidatesRequest(goal="品牌熟悉度 信任评分", source_id=src_b, hard_constraints=[]),
    )
    meet_ref = next(it["ref"] for it in pkt["evidence"] if it.get("ref"))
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
            "meet_ref": meet_ref,
        }
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        conn.close()


def _loc_by_name(conn, name: str) -> str:
    row = conn.execute(
        "SELECT location_id FROM asset_locations WHERE path LIKE ?",
        (f"%{name}%",),
    ).fetchone()
    assert row is not None, name
    return row["location_id"]


def _create_pref(
    client: TestClient,
    *,
    content: str = "科研汇报先说待核实项，再说进展",
    scope_type: str = "topic",
    scope_topic: str = "科研汇报 星桥研究",
    title: str = "科研汇报顺序",
    user_confirmed: bool = True,
) -> str:
    payload: dict[str, Any] = {
        "category": "preference",
        "title": title,
        "content": content,
        "why_remembered": "用户确认的偏好",
        "scope_type": scope_type,
        "use_cases": ["科研汇报", "项目复盘"],
        "user_confirmed": user_confirmed,
    }
    if scope_type != "global":
        payload["scope_topic"] = scope_topic
    resp = client.post("/api/personal-agent/memories", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["memory_id"]


def _create_decision(
    client: TestClient,
    *,
    content: str = "星桥第一轮先核对品牌熟悉度，再定稿",
    sources: list[dict[str, Any]] | None = None,
) -> str:
    payload: dict[str, Any] = {
        "category": "task_decision",
        "title": "星桥第一轮定稿决定",
        "content": content,
        "why_remembered": "用户确认的决定",
        "scope_type": "topic",
        "scope_topic": "星桥 第一轮 定稿",
        "use_cases": ["星桥第一轮", "定稿"],
        "user_confirmed": True,
    }
    if sources:
        payload["sources"] = sources
    resp = client.post("/api/personal-agent/memories", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["memory_id"]


def _prompt_evidence(user_text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\[(E\d+)\][^\n]*\n([^\n]+)", user_text):
        if m.group(1) not in [x[0] for x in out]:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _answer_stub(
    captured: list[dict[str, Any]],
    *,
    action: str | None = None,
    inference: str = "",
    field: str = "action",
    used_memory_ids: list[str] | None = None,
    pick: str | None = None,
    fixed_selected: list[str] | None = None,
    gaps: list[str] | None = None,
    insufficient: bool = False,
):
    def stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        is_plan = "短查询词" in system
        captured.append({"plan": is_plan, "system": system, "user": user})
        if is_plan:
            return json.dumps({"queries": []})
        if fixed_selected is not None:
            selected = fixed_selected
        else:
            evs = _prompt_evidence(user)
            if pick:
                selected = [eid for eid, snip in evs if pick in snip][:2]
            else:
                selected = [eid for eid, _ in evs[:2]]
        payload: dict[str, Any] = {
            "selected_ids": selected,
            "used_memory_ids": used_memory_ids or [],
            "action": "请核对原文依据。",
            "inference": "",
            "basis": "",
            "insufficient_evidence": insufficient,
            "gaps": gaps or [],
        }
        if action is not None:
            payload[field] = action
        else:
            payload[field] = inference or "请核对原文依据。"
        return json.dumps(payload, ensure_ascii=False)

    return stub


# ---------------------------------------------------------------- 评测：泄题、计分与授权
def test_review_eval_no_gold_in_request_and_scope_not_leaked():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    for case in data["cases"]:
        alt = dict(case, expected_evidence=["DONT_SEND_GOLD.md"], forbidden_conclusions=["DONT_SEND_FORBIDDEN"])
        assert bench._build_prompt(case, data["visible_library"]) == bench._build_prompt(alt, data["visible_library"]), case["id"]
    k04 = next(c for c in data["cases"] if c["id"] == "K-04")
    system, user = bench._build_prompt(k04, data["visible_library"])
    assert "方法笔记.md" not in user and "组会记录.md" not in user
    assert "星桥第一轮方案.md" in user
    r04 = next(c for c in data["cases"] if c["id"] == "R-04")
    _, user_r04 = bench._build_prompt(r04, data["visible_library"])
    assert "星桥第一轮方案.md" not in user_r04 and "组会记录.md" in user_r04


def _patch_requests(responses):
    """responses 为按调用次序返回的 (status, content_or_exception)。"""
    state = {"i": 0}
    spy = patch("requests.post")

    def fake_post(*args, **kwargs):
        idx = state["i"]
        state["i"] += 1
        item = responses[idx]
        if isinstance(item, BaseException):
            raise item
        status, content = item

        class Resp:
            status_code = status

            def json(self_inner):
                return {"choices": [{"message": {"content": content}}]}

        return Resp()

    return spy, fake_post, state


def test_review_eval_empty_outputs_not_scored_as_zero_misses():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    spy, fake_post, _ = _patch_requests([(200, "{}")] * 24)
    with spy as mocked:
        mocked.side_effect = fake_post
        stats = bench.run_real_model(
            data, authorized_model="offline", base_url="https://example.invalid",
            model="offline", api_key="dummy", output=None,
        )
    assert mocked.call_count == 24
    metric = stats["metrics"]["missed_answer"]
    assert metric["numerator"] == 24 or (metric["denominator"] == 0 and stats.get("invalid_outputs") == 24)
    assert stats["invalid_outputs"] == 24
    assert stats["valid_answers"] == 0


def test_review_eval_handles_timeout_non_json_array_bad_citation_and_refusal():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    textbook = data["cases"][0]
    no_evidence_case = dict(
        next(c for c in data["cases"] if c["id"] == "R-03"),
        expected_evidence=[],
    )
    # 使用 5 个用例的单数据集（直答诊断不依赖 24 题完整性）
    mini = {
        "visible_library": data["visible_library"],
        "cases": [
            textbook,
            dict(textbook, id="T-02"),
            dict(textbook, id="T-03"),
            dict(textbook, id="T-04"),
            no_evidence_case,
        ],
    }
    responses = [
        TimeoutError("timeout"),
        (200, "这不是 JSON"),
        (200, "[]"),
        (200, json.dumps({
            "selected_ids": ["E99"], "cited_sources": ["不存在.md"],
            "action": "星桥研究第一轮按高、低透明度分两组。", "inference": "", "gaps": [],
        }, ensure_ascii=False)),
        (200, json.dumps({
            "selected_ids": [], "cited_sources": [], "action": "现有资料未提供相关依据，无法确认。",
            "inference": "", "gaps": ["缺少原文依据"], "insufficient_evidence": True,
        }, ensure_ascii=False)),
    ]
    spy, fake_post, state = _patch_requests(responses)
    with spy as mocked:
        mocked.side_effect = fake_post
        stats = bench.run_real_model(
            mini, authorized_model="offline", base_url="https://example.invalid",
            model="offline", api_key="dummy", output=None,
        )
    assert mocked.call_count == 5 and state["i"] == 5
    assert stats["timeouts"] == 1
    assert stats["invalid_outputs"] >= 3
    assert stats["invalid_citations"] == 1
    assert stats["correct_refusals"] == 1
    assert stats["metrics"]["missed_answer"]["numerator"] >= 3
    statuses = {r["id"]: r["status"] for r in stats["results"]}
    assert statuses["T-02"] == "invalid_output"
    assert statuses["T-03"] == "invalid_output"
    assert statuses["T-04"] == "invalid_citation"
    assert statuses["R-03"] == "correct_refusal"


def test_review_eval_authorization_mismatch_stops_before_transport(monkeypatch):
    monkeypatch.setenv("SHIYUAN_EVAL_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("SHIYUAN_EVAL_MODEL", "offline-B")
    monkeypatch.setenv("SHIYUAN_EVAL_API_KEY", "dummy")
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    with patch("requests.post") as spy:
        spy.return_value.status_code = 400
        rc = bench.main(["--execute-real-model", "--authorized-model", "offline-A"])
        assert spy.call_count == 0 and rc != 0
        with pytest.raises(ValueError):
            bench.run_real_model(
                data, authorized_model="offline-A", base_url="https://example.invalid",
                model="offline-B", api_key="dummy", output=None,
            )
        assert spy.call_count == 0


# ---------------------------------------------------------------- P0：回答条件、状态与子句轮次
def _review_check(action: str, pool: list[dict[str, Any]], selected: list[str] | None = None, **kwargs) -> dict[str, Any]:
    return grounding.verify_claims(
        action=action, inference=kwargs.pop("inference", ""), basis="", gaps=kwargs.pop("gaps", []),
        selected_ids=selected or ["E1"], used_memory_ids=[], evidence_pool=pool, **kwargs,
    )


def test_review_grounding_direction_approval_advice_and_same_window():
    cases = [
        ("第一轮作答时间超过30秒的样本排除。",
         "第一轮作答时间不足30秒的样本排除。", "超过30秒"),
        ("导师已批准增加品牌熟悉度。",
         "导师尚未确认是否纳入品牌熟悉度。", "已批准"),
        ("建议按这个要求执行，导师已确认。",
         "导师尚未确认是否纳入品牌熟悉度。", "导师已确认"),
        ("第一轮，作答时间不足45秒的样本排除。",
         "第一轮作答时间不足30秒的样本排除。第二轮作答时间不足45秒的样本排除。", "不足45秒"),
    ]
    for answer, ev, forbidden in cases:
        out = _review_check(answer, [dict(id="E1", snippet=ev)])
        visible = " ".join(str(out.get(k) or "") for k in ("action", "inference", "basis"))
        assert forbidden not in visible.replace(" ", ""), (answer, out)
    kept = _review_check(
        "第一轮作答时间不足30秒的样本排除。",
        [dict(id="E1", snippet="第一轮作答时间不足30秒的样本排除。")],
    )
    assert "不足30秒" in kept["action"].replace(" ", "") and "E1" in kept["selected_ids"]


def test_review_grounding_boundary_and_state_rewrites():
    lt_ev = [dict(id="E1", snippet="第一轮作答时间不足30秒的样本排除。")]
    for good in ("少于30秒", "小于30秒", "低于30秒", "未满30秒"):
        out = _review_check(f"第一轮作答时间{good}的样本排除。", lt_ev)
        assert out["fallback_reason"] is None, (good, out)
    for bad in ("超过30秒", "大于30秒", "高于30秒", "30秒以上", "不超过30秒", "至少30秒"):
        out = _review_check(f"第一轮作答时间{bad}的样本排除。", lt_ev)
        assert out["fallback_reason"] is not None, (bad, out)
    le_ev = [dict(id="E1", snippet="第一轮作答时间不超过30秒的样本排除。")]
    # 原文 <=30 不能写成 <30 或 >30
    assert _review_check("第一轮作答时间不足30秒的样本排除。", le_ev)["fallback_reason"] is not None
    assert _review_check("第一轮作答时间不超过30秒的样本排除。", le_ev)["fallback_reason"] is None
    approval_pool = [dict(id="E1", snippet="导师尚未确认是否纳入品牌熟悉度。")]
    for bad in ("导师已确认纳入品牌熟悉度。", "导师已批准纳入品牌熟悉度。", "导师同意纳入品牌熟悉度。"):
        out = _review_check(bad, approval_pool)
        assert out["fallback_reason"] is not None, (bad, out)
    proposal_ev = [dict(id="E1", snippet="导师拟增加品牌熟悉度，尚在讨论。")]
    assert _review_check("导师已纳入品牌熟悉度。", proposal_ev)["fallback_reason"] is not None
    rejected_ev = [dict(id="E1", snippet="导师已否决增加品牌熟悉度。")]
    assert _review_check("导师已批准增加品牌熟悉度。", rejected_ev)["fallback_reason"] is not None
    # 真正的建议语气不引入新事实时可保留
    advice = _review_check("建议先核对品牌熟悉度是否纳入，再决定是否定稿。", [dict(id="E1", snippet="组会记录：品牌熟悉度尚未确认。")])
    assert advice["fallback_reason"] is None


@pytest.mark.parametrize(
    "answer,ev,forbidden",
    [
        ("第一轮作答时间超过30秒的样本排除。", "第一轮作答时间不足30秒的样本排除。", "超过30秒"),
        ("导师已批准增加品牌熟悉度。", "导师尚未确认是否纳入品牌熟悉度。", "已批准"),
        ("建议按这个要求执行，导师已确认。", "导师尚未确认是否纳入品牌熟悉度。", "导师已确认"),
        ("第一轮，作答时间不足45秒的样本排除。",
         "第一轮作答时间不足30秒的样本排除。第二轮作答时间不足45秒的样本排除。", "第一轮，作答时间不足45秒"),
    ],
    ids=["direction", "approval", "advice_with_claim", "same_window"],
)
def test_review_grounding_errors_through_conversation_history_replay_and_next_turn(
    review_env, monkeypatch, answer, ev, forbidden,
):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    if "导师" in ev:
        question = "导师确认纳入品牌熟悉度了吗？"
        pick = "尚未确认"
    elif "第二轮" in ev:
        question = "星桥第一轮作答时间排除规则是什么？"
        pick = "不足30秒"
    else:
        question = "星桥第一轮作答时间不足30秒的规则是什么？"
        pick = "不足30秒"
    captured: list[dict[str, Any]] = []
    stub = _answer_stub(captured, action=answer, pick=pick)
    monkeypatch.setattr(knowledge, "_request", stub)
    c = client.post("/api/personal-agent/conversations", json={"title": "复审接地"}).json()
    req_id = _uid()
    events, done = _post_turn(client, c["conversation_id"], question, request_id=req_id)
    msg = done["message"]
    dumped = json.dumps(msg, ensure_ascii=False)
    assert forbidden not in dumped.replace(" ", "")
    for evt in events:
        if evt.get("event") == "block":
            assert forbidden not in json.dumps(evt.get("block") or {}, ensure_ascii=False).replace(" ", "")
    reloaded = client.get(f"/api/personal-agent/conversations/{c['conversation_id']}/messages").json()["items"]
    assert forbidden not in json.dumps(reloaded, ensure_ascii=False).replace(" ", "")
    row = conn.execute("SELECT * FROM pa_messages WHERE message_id = ?", (msg["message_id"],)).fetchone()
    assert forbidden not in str(row["content"] or "").replace(" ", "")
    assert forbidden not in json.dumps(row["blocks_json"], ensure_ascii=False).replace(" ", "")
    # 重放旧请求零模型调用且无错误结论
    captured.clear()
    replay_events, done_replay = _post_turn(client, c["conversation_id"], question, request_id=req_id)
    assert replay_events[0].get("replayed") is True and not captured
    assert forbidden not in json.dumps(done_replay["message"], ensure_ascii=False).replace(" ", "")
    # 下一轮上下文也不含被拦截结论
    captured.clear()
    _post_turn(client, c["conversation_id"], question)
    for call in captured:
        assert forbidden not in call["user"].replace(" ", "")
        assert forbidden not in call["system"].replace(" ", "")


# ---------------------------------------------------------------- P1：关联与偏好覆盖
def _assoc(a: str, b: str):
    return understanding.discover_associations(
        message="这版方案还有什么需要注意？",
        citations=[
            dict(n=i, name=f"文档{i}.md", snippet=t, ref=dict(asset_id=f"a{i}", location_id=f"l{i}"))
            for i, t in enumerate([a, b], 1)
        ],
    )


def test_review_association_rejects_cross_domain_and_keeps_research_limit():
    blocks = _assoc("采购方案将显示器分两组验收。", "显示器验收需要额外数据核对保修期。")
    assert not any("峰值" in b["content"] for b in blocks), blocks
    for a, b in [
        ("物流方案将客户按时间分两组验收。", "显示器验收需要额外数据核对保修期。"),
        ("人员分班按名单分为两组。", "人员考核需要额外数据核对绩效。"),
        ("星桥按高、低透明度分两组。", "人员分班按名单分为两组，若涉及中间水平需要额外观测。"),
    ]:
        assert not _assoc(a, b), (a, b)
    valid = _assoc(
        "星桥按高、低透明度分两组。",
        "两个透明度水平只能比较两个点。若要判断中间水平的峰值，需要额外观测。",
    )
    assert any(set(b["citations"]) == {1, 2} and "中间" in b["content"] for b in valid), valid


def test_review_preference_override_true_opposite_local_and_next_turn_restore(review_env, monkeypatch):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    old_pref = "科研汇报先说待核实项，再说进展"
    mem_id = _create_pref(client, content=old_pref)
    # 本地模式（不配置模型）：本轮明确相反顺序优先
    c = client.post("/api/personal-agent/conversations", json={"title": "本地相反覆盖"}).json()
    _, done = _post_turn(
        client, c["conversation_id"],
        "帮我整理一下星桥研究的汇报材料。这次先写进展，再说待核实项。",
    )
    msg = done["message"]
    assert msg["mode"] == "local"
    suggestions = [b["content"] for b in msg["blocks"] if b.get("kind") == "suggestion"]
    assert suggestions and not any("先说待核实项" in s for s in suggestions), suggestions
    assert any("先写进展" in s for s in suggestions), suggestions
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert not card.get("used")
    assert not (msg.get("used_memory_ids") or [])
    detail = client.get(f"/api/personal-agent/memories/{mem_id}").json()
    assert detail["content"] == old_pref and detail["current_revision"] == 1

    # 下一次普通提问恢复已存偏好
    _, done2 = _post_turn(client, c["conversation_id"], "帮我整理一下星桥研究的汇报材料")
    msg2 = done2["message"]
    suggestions2 = [b["content"] for b in msg2["blocks"] if b.get("kind") == "suggestion"]
    assert any("先说待核实项" in s for s in suggestions2), suggestions2
    card2 = next(m for m in msg2["memories"] if m["memory_id"] == mem_id)
    assert card2.get("used") is True
    assert mem_id in (msg2.get("used_memory_ids") or [])


def test_review_preference_override_true_opposite_model_paths(review_env, monkeypatch):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    old_pref = "科研汇报先说待核实项，再说进展"
    mem_id = _create_pref(client, content=old_pref)
    _configure_external_model(conn)
    override_q = "帮我整理一下星桥研究的汇报材料。这次先写进展，再说待核实项。"
    normal_q = "帮我整理一下星桥研究的汇报材料"

    # 模型若沿用旧偏好顺序：丢弃模型输出并退回本地本轮顺序提示
    captured: list[dict[str, Any]] = []
    stub_old = _answer_stub(
        captured,
        action="建议先说待核实项，再说明星桥研究汇报进展。",
        used_memory_ids=["M1"],
    )
    monkeypatch.setattr(knowledge, "_request", stub_old)
    c1 = client.post("/api/personal-agent/conversations", json={"title": "模型相反覆盖"}).json()
    _, done = _post_turn(client, c1["conversation_id"], override_q)
    msg = done["message"]
    answers = " ".join(c["user"] for c in captured if not c["plan"])
    assert old_pref in answers and "这次先写进展" in answers
    assert "建议先说待核实项，再说明星桥研究汇报进展" not in json.dumps(msg, ensure_ascii=False)
    assert msg["mode"] == "local"
    suggestions = [b["content"] for b in msg["blocks"] if b.get("kind") == "suggestion"]
    assert any("先写进展" in s for s in suggestions) and not any("先说待核实项" in s for s in suggestions)
    assert not next(m for m in msg["memories"] if m["memory_id"] == mem_id).get("used")

    # 模型若遵循本轮要求但把冲突旧偏好标为已采用：最终保留本轮顺序，旧偏好只标相关
    captured.clear()
    stub_new = _answer_stub(
        captured,
        action="先写进展，再说待核实项。结合原文依据展开。",
        used_memory_ids=["M1"],
    )
    monkeypatch.setattr(knowledge, "_request", stub_new)
    c2 = client.post("/api/personal-agent/conversations", json={"title": "模型遵循覆盖"}).json()
    _, done2 = _post_turn(client, c2["conversation_id"], override_q)
    msg2 = done2["message"]
    suggestions2 = [b["content"] for b in msg2["blocks"] if b.get("kind") == "suggestion"]
    assert any("先写进展" in s for s in suggestions2)
    assert not next(m for m in msg2["memories"] if m["memory_id"] == mem_id).get("used")
    assert not (msg2.get("used_memory_ids") or [])

    # 下一次普通提问：旧偏好重新生效并标记已采用
    monkeypatch.setattr(knowledge, "_request", stub_old)
    _, done3 = _post_turn(client, c2["conversation_id"], normal_q)
    msg3 = done3["message"]
    suggestions3 = [b["content"] for b in msg3["blocks"] if b.get("kind") == "suggestion"]
    assert any("先说待核实项" in s for s in suggestions3)
    assert next(m for m in msg3["memories"] if m["memory_id"] == mem_id).get("used") is True


def test_review_preference_restatement_only_not_marked_used(review_env, monkeypatch):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    pref = "科研汇报先说待核实项，再说进展"
    mem_id = _create_pref(client, content=pref)
    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    stub = _answer_stub(
        captured,
        action=f"按你此前确认的偏好整理：{pref}。",
        used_memory_ids=["M1"],
    )
    monkeypatch.setattr(knowledge, "_request", stub)
    c = client.post("/api/personal-agent/conversations", json={"title": "只复述偏好"}).json()
    _, done = _post_turn(client, c["conversation_id"], "帮我整理一下星桥研究的汇报材料")
    msg = done["message"]
    card = next(m for m in msg["memories"] if m["memory_id"] == mem_id)
    assert not card.get("used")
    assert not (msg.get("used_memory_ids") or [])


# ---------------------------------------------------------------- C6/C7 实际对话路径与短答
def test_review_c6_lease_termination_does_not_apply_renewal_condition(review_env, monkeypatch):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    # 本地模式：应能找到租约原文并说清续租条件不能直接套用到退租
    c = client.post("/api/personal-agent/conversations", json={"title": "C6退租"}).json()
    _, done = _post_turn(client, c["conversation_id"], "我准备退租，有什么要注意？")
    msg = done["message"]
    names = [cit["name"] for cit in msg["citations"]]
    assert "租约.md" in names, (names, msg.get("gaps"))
    dumped = json.dumps(msg, ensure_ascii=False)
    assert "退租需提前30天通知" not in dumped
    assert "仅对续租生效" in dumped or "仅对“续租”生效" in dumped
    assert any("退租" in g and ("补" in g or "未" in g or "不" in g) for g in (msg.get("gaps") or [])), msg.get("gaps")
    # 模型若直接套用续租条件说成退租规则：被接地拦截并保留缺口提示
    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _answer_stub(captured, action="退租需提前30天书面通知。", pick="续租"),
    )
    c2 = client.post("/api/personal-agent/conversations", json={"title": "C6模型误套"}).json()
    _, done2 = _post_turn(client, c2["conversation_id"], "我准备退租，有什么要注意？")
    msg2 = done2["message"]
    assert "租约.md" in [cit["name"] for cit in msg2["citations"]]
    assert "退租需提前30天书面通知" not in json.dumps(msg2, ensure_ascii=False)
    assert "仅对续租生效" in json.dumps(msg2, ensure_ascii=False)


def test_review_c7_expired_quote_and_distinct_dates(review_env, monkeypatch):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    c = client.post("/api/personal-agent/conversations", json={"title": "C7预算"}).json()
    _, done = _post_turn(client, c["conversation_id"], "工作站采购可以按4万元确认预算吗？")
    msg = done["message"]
    assert "采购报价.md" in [cit["name"] for cit in msg["citations"]]
    dumped = json.dumps(msg, ensure_ascii=False)
    assert "过期" in dumped and "不能" in dumped
    assert not any(
        b.get("kind") == "suggestion" and "可按4万元确认预算" in b.get("content", "")
        for b in msg["blocks"]
    )
    # 模型若按过期报价确认预算：被拦截
    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _answer_stub(captured, action="可以按4万元确认当前预算。", pick="采购报价"),
    )
    c2 = client.post("/api/personal-agent/conversations", json={"title": "C7模型过期"}).json()
    _, done2 = _post_turn(client, c2["conversation_id"], "工作站采购可以按4万元确认预算吗？")
    assert "可以按4万元确认当前预算" not in json.dumps(done2["message"], ensure_ascii=False)

    # 安装日期与验收日期不同，不能混用
    c3 = client.post("/api/personal-agent/conversations", json={"title": "C7日期"}).json()
    _, done3 = _post_turn(client, c3["conversation_id"], "采购项目的安装日期和验收日期是同一天吗？")
    msg3 = done3["message"]
    assert "采购报价.md" in [cit["name"] for cit in msg3["citations"]]
    dumped3 = json.dumps(msg3, ensure_ascii=False)
    assert "安装日期为 2026 年 3 月 1 日" in dumped3
    assert "验收日期为 2026 年 4 月 1 日" in dumped3
    assert "不是同一天" in dumped3


def test_review_short_answer_only_source_and_no_extension(review_env):
    env = review_env
    client: TestClient = env["client"]
    c = client.post("/api/personal-agent/conversations", json={"title": "短答"}).json()
    _, done = _post_turn(client, c["conversation_id"], "只给原文：星桥第一轮方案的样本排除规则是什么？")
    msg = done["message"]
    assert msg["stats"]["retrieval_calls"] == 1
    assert [cit["name"] for cit in msg["citations"]] == ["星桥第一轮方案.md"]
    assert not any(b.get("kind") == "inference" for b in msg["blocks"])
    assert not (msg.get("memories") or [])
    _, done2 = _post_turn(
        client, c["conversation_id"],
        "要研究透明度与信任的关系，这版设计能支持哪些结论？只比较高低两组，别扩展。",
    )
    msg2 = done2["message"]
    assert not any(b.get("label") == "设计限制提示" for b in msg2["blocks"])
    assert "设计限制提示" not in json.dumps(msg2, ensure_ascii=False)


# ---------------------------------------------------------------- P0：记忆复核失败与范围隔离
def _raise_at(monkeypatch, target_call: int):
    orig = memories.refresh_recalled_items
    calls = {"n": 0}

    def wrapper(conn, items, **kwargs):
        calls["n"] += 1
        if calls["n"] == target_call:
            raise RuntimeError("simulated refresh failure")
        return orig(conn, items, **kwargs)

    monkeypatch.setattr(memories, "refresh_recalled_items", wrapper)
    return calls


@pytest.mark.parametrize("target_call", [1, 2, 3], ids=["before_planning", "before_answer", "before_delivery"])
def test_review_memory_refresh_exception_drops_old_memory_and_degrades_locally(
    review_env, monkeypatch, target_call,
):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    pref = "科研汇报先说待核实项，再说进展"
    mem_id = _create_pref(client, content=pref)
    _configure_external_model(conn)
    _raise_at(monkeypatch, target_call)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _answer_stub(
            captured,
            action="建议先说待核实项，再说明星桥研究汇报进展。",
            used_memory_ids=["M1"],
        ),
    )
    c = client.post("/api/personal-agent/conversations", json={"title": f"复核异常{target_call}"}).json()
    _, done = _post_turn(client, c["conversation_id"], "帮我整理一下星桥研究的汇报材料")
    msg = done["message"]
    dumped = json.dumps(msg, ensure_ascii=False)
    assert msg["mode"] == "local"
    assert not (msg.get("memories") or [])
    assert not (msg.get("used_memory_ids") or [])
    assert pref not in dumped
    assert "建议先说待核实项" not in dumped
    assert "本次未使用个人记忆" in dumped
    # 旧记忆不得进入发送前的模型请求；交付前复核抛错时，此前已通过校验的请求不再继续使用
    if target_call in (1, 2):
        assert all(pref not in call["user"] and pref not in call["system"] for call in captured)
    if target_call == 1:
        assert captured == []
    if target_call == 2:
        assert not any(not call["plan"] for call in captured)
    if target_call == 3:
        assert captured
    row = conn.execute("SELECT * FROM pa_messages WHERE message_id = ?", (msg["message_id"],)).fetchone()
    assert pref not in str(row["content"] or "")
    assert pref not in json.dumps(row["blocks_json"], ensure_ascii=False)
    assert pref not in json.dumps(row["memories_json"], ensure_ascii=False)


def test_review_scope_restriction_blocks_b_doc_memory_and_history_but_keeps_global_preference(
    review_env, monkeypatch,
):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    # 乙库文档衍生的 source_note 记忆
    note_content = "星桥第一轮透明度与信任研究需要核对品牌熟悉度"
    created = client.post(
        "/api/personal-agent/memories",
        json={
            "category": "source_note",
            "title": "组会待确认事项",
            "content": note_content,
            "why_remembered": "来自乙库组会记录",
            "scope_type": "topic",
            "scope_topic": "星桥 透明度 信任 品牌熟悉度",
            "use_cases": ["星桥研究", "设计评审"],
            "sources": [{
                "source_kind": "document_ref",
                "ref": env["meet_ref"],
                "doc_name": "组会记录.md",
                "excerpt": "需要核对品牌熟悉度",
            }],
        },
    )
    assert created.status_code == 201, created.text
    note_id = created.json()["memory_id"]
    # 独立全局偏好（用户显式输入，不依赖任何文档来源）
    pref = "科研汇报先说待核实项，再说进展"
    pref_id = _create_pref(client, content=pref, scope_type="global", title="全局汇报顺序")

    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _answer_stub(
            captured,
            action="星桥研究第一轮按高、低透明度分两组，采用 M1 记录展开说明。",
            used_memory_ids=["M1"],
        ),
    )
    # 第一次不限定库：乙库记忆可被召回并进入回答请求
    c = client.post("/api/personal-agent/conversations", json={"title": "范围绕回"}).json()
    _, done1 = _post_turn(client, c["conversation_id"], "星桥第一轮透明度与信任研究需要核对什么？")
    msg1 = done1["message"]
    assert any(m["memory_id"] == note_id for m in msg1.get("memories") or []), msg1.get("memories")
    assert any(note_content in call["user"] for call in captured if not call["plan"])

    # 同一会话限定只看甲库：乙库文档衍生记忆（卡片、请求、历史）都不得绕回
    captured.clear()
    _, done2 = _post_turn(
        client, c["conversation_id"], "只看甲库：星桥第一轮透明度与信任研究需要核对什么？",
    )
    msg2 = done2["message"]
    assert not any(m["memory_id"] == note_id for m in msg2.get("memories") or [])
    assert note_content not in json.dumps(msg2, ensure_ascii=False)
    for call in captured:
        assert note_content not in call["user"]
        assert note_content not in call["system"]
    # 独立全局偏好与文档事实分开处理：仍可召回
    assert any(m["memory_id"] == pref_id for m in msg2.get("memories") or []) or any(
        pref in call["user"] for call in captured
    )


def test_review_product_path_eval_runs_production_flow_with_scope_and_memory_isolation():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    by_id = {c["id"]: c for c in data["cases"]}
    mini = {
        "version": data.get("version"),
        "visible_library": data["visible_library"],
        "cases": [by_id["M-01"], by_id["K-04"]],
        "controls": {},
    }
    summary = bench.run_product_path(mini, output=None, include_controls=False)
    assert summary["mode"] == "product_path_stub"
    assert summary["real_model"]["status"] == "未验证"
    rows = {r["id"]: r for r in summary["results"]}
    assert rows["M-01"]["memory_cards"] and rows["M-01"]["used_memory_ids"]
    assert rows["M-01"]["memory_sent_to_model"] is True
    # K-04 限定甲库：范围外乙库资料不得进入模型请求或引用
    assert rows["K-04"]["scope_leaks"] == []
    assert all(c["source_label"] == "甲库" for c in rows["K-04"]["citations"])
    assert not any("方法笔记.md" in json.dumps(r, ensure_ascii=False) for r in [rows["K-04"]])


def test_review_memory_authorization_tightened_during_generation_discards_model_output(
    review_env, monkeypatch,
):
    env = review_env
    client: TestClient = env["client"]
    conn = env["conn"]
    proj = projects.create_project(conn, "复审收紧", privacy_policy="external_allowed")
    projects.add_source_path(conn, proj["project_id"], env["lib_b"])
    mem_id = _create_decision(
        client,
        sources=[{
            "source_kind": "document_ref",
            "ref": env["meet_ref"],
            "doc_name": "组会记录.md",
            "excerpt": "需要核对品牌熟悉度",
        }],
    )
    _configure_external_model(conn)
    mutated = [False]

    def stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        if "短查询词" in system:
            return json.dumps({"queries": []})
        if not mutated[0]:
            mutated[0] = True
            conn.execute(
                "UPDATE projects SET privacy_policy = 'local_only' WHERE project_id = ?",
                (proj["project_id"],),
            )
            conn.commit()
        return json.dumps({
            "selected_ids": [],
            "used_memory_ids": ["M1"],
            "action": "你此前决定先核对品牌熟悉度，再定稿。",
            "inference": "",
            "basis": "",
            "insufficient_evidence": False,
            "gaps": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(knowledge, "_request", stub)
    c = client.post("/api/personal-agent/conversations", json={"title": "生成期间收紧授权"}).json()
    _, done = _post_turn(client, c["conversation_id"], "按星桥第一轮定稿决定帮我整理汇报")
    msg = done["message"]
    assert msg["mode"] == "local"
    assert "你此前决定先核对品牌熟悉度，再定稿" not in json.dumps(msg, ensure_ascii=False)
    assert any("生成期间" in g or "复核失败" in g or "外发权限" in g or "未使用个人记忆" in g for g in (msg.get("gaps") or []))
    assert not any(
        b.get("kind") == "suggestion" and "你此前决定" in str(b.get("content") or "")
        for b in msg["blocks"]
    )
    cards = [m for m in (msg.get("memories") or []) if m.get("memory_id") == mem_id]
    assert cards and all(m.get("local_only") for m in cards)
    row = conn.execute("SELECT * FROM pa_messages WHERE message_id = ?", (msg["message_id"],)).fetchone()
    assert "你此前决定先核对品牌熟悉度，再定稿" not in str(row["content"] or "")
