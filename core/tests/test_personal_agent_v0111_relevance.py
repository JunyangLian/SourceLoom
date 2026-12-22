"""Personal Agent v0.11.1 收尾：回答相关性、比较完整性与评测口径回归。"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from benchmarks import personal_agent_v0111_eval as bench
from shiyuan import api, db, indexer, knowledge, model_settings, scanner, store
from shiyuan.personal_agent import models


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


def _configure_external_model(conn) -> None:
    model_settings.update_settings(
        conn,
        {
            "provider": "openai",
            "base_url": "https://mock-relevance.invalid/v1",
            "model": "stub-relevance-model",
            "api_key": "sk-test-relevance-secret",
            "allow_cloud": True,
        },
    )


def _build_env(tmp_path, docs_by_label: dict[str, dict[str, str]], name: str):
    conn = db.connect(tmp_path / f"{name}.db")
    db.init_db(conn)
    libs = {}
    src_ids = {}
    for idx, (label, docs) in enumerate(docs_by_label.items()):
        lib = tmp_path / f"{name}_lib_{idx}"
        lib.mkdir()
        for filename, text in docs.items():
            (lib / filename).write_text(text, encoding="utf-8")
        sid = store.add_source(conn, lib, label=label)["source_id"]
        scan = scanner.scan_source
        scan(conn, sid)
        indexer.index_pending(conn, sid, ignore_budget=True)
        libs[label] = lib
        src_ids[label] = sid
    api.app.dependency_overrides[api.get_conn] = lambda: conn
    client = TestClient(api.app)
    return {"conn": conn, "client": client, "tmp_path": tmp_path, "libs": libs, "src_ids": src_ids}


@pytest.fixture()
def relevance_env(tmp_path):
    env = _build_env(
        tmp_path,
        {
            "甲库": {
                "星桥第一轮方案.md": "# 星桥研究第一轮方案\n星桥研究第一轮按高、低透明度分两组，问卷采集年龄和性别，作答时间不足30秒的样本排除。\n",
            },
            "乙库": {
                "组会记录.md": "# 星桥研究组会记录\n星桥研究第一轮需要核对品牌熟悉度是否会影响信任评分。导师尚未确认是否纳入。\n",
                "方法笔记.md": "# 方法笔记\n两个透明度水平只能比较两个点。若研究问题涉及中间水平的峰值，需要额外观测。\n",
                "星桥第二轮记录.md": "# 星桥研究第二轮记录\n星桥研究第二轮作答时间不足45秒的样本排除。\n",
            },
        },
        "rel",
    )
    try:
        yield env
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        env["conn"].close()


@pytest.fixture()
def business_env(tmp_path):
    env = _build_env(
        tmp_path,
        {
            "业务库": {
                "采购合同.md": "# 采购合同\n本批采购金额为5万元，交付天数为10个工作日。\n",
                "保修批次.md": "# 保修批次\n第一批设备保修期为2年。第二批设备保修期为3年。\n",
                "方案成本.md": "# 方案成本\n甲方案成本为8万元，乙方案成本为6万元。\n",
                "杂项清单.md": "# 杂项清单\n办公用品清单包括纸张、笔和文件夹。\n",
            },
        },
        "biz",
    )
    try:
        yield env
    finally:
        api.app.dependency_overrides.pop(api.get_conn, None)
        env["conn"].close()


def _prompt_evidence(user_text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"\[(E\d+)\][^\n]*\n([^\n]+)", user_text):
        if m.group(1) not in [x[0] for x in out]:
            out.append((m.group(1), m.group(2).strip()))
    return out


def _stub(captured: list[dict[str, Any]], wrong_action: str, *, pick: str | None = None, inline_ids: bool = False):
    """answer 阶段始终返回指定（可能不完整）回答；selected_ids 覆盖实际收到的证据。"""

    def stub(settings, messages, *args, **kwargs):
        system = str((messages[0] or {}).get("content") or "")
        user = str((messages[-1] or {}).get("content") or "")
        is_plan = "短查询词" in system
        captured.append({"plan": is_plan, "system": system, "user": user})
        if is_plan:
            return json.dumps({"queries": []})
        evs = _prompt_evidence(user)
        if pick:
            selected = [eid for eid, snip in evs if pick in snip]
        else:
            selected = [eid for eid, _ in evs[:3]]
        action = wrong_action
        if inline_ids:
            for eid, snip in evs:
                if "第一轮" in snip and "第一轮" in action:
                    action = action.replace("[第一轮]", f"[{eid}]", 1)
                if "第二轮" in snip and "第二轮" in action:
                    action = action.replace("[第二轮]", f"[{eid}]", 1)
        return json.dumps({
            "selected_ids": selected,
            "used_memory_ids": [],
            "action": action,
            "inference": "",
            "basis": "",
            "insufficient_evidence": False,
            "gaps": [],
        }, ensure_ascii=False)

    return stub


def _suggestion_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in msg.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "suggestion"]


def _notice_blocks(msg: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in msg.get("blocks") or [] if isinstance(b, dict) and b.get("kind") == "notice"]


@pytest.mark.parametrize(
    "question,wrong,pick,missing_terms,label",
    [
        ("星桥第一轮预算金额是多少？", "星桥研究第一轮作答时间不足30秒的样本排除。", "不足30秒", ("预算", "金额"), "未找到所问依据"),
        ("只看乙库，星桥第一轮样本排除规则是什么？", "星桥研究第二轮作答时间不足45秒的样本排除。", "第二轮", ("第一轮", "乙库"), "未找到所问依据"),
        (
            "第一轮排除标准与第二轮有什么不同？",
            "星桥研究第二轮作答时间不足45秒的样本排除。",
            "第二轮",
            ("部分回答", "第一轮"),
            "部分回答",
        ),
    ],
    ids=["wrong_attribute_k06", "wrong_round_r04", "partial_comparison_c02"],
)
def test_relevance_production_sse_db_replay_and_followup(
    relevance_env, monkeypatch, question, wrong, pick, missing_terms, label,
):
    env = relevance_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(knowledge, "_request", _stub(captured, wrong, pick=pick))

    conv = client.post("/api/personal-agent/conversations", json={"title": "相关性生产路径"}).json()
    req_id = _uid()
    events, done = _post_turn(client, conv["conversation_id"], question, request_id=req_id)
    msg = done["message"]
    assert msg["mode"] == "local"
    for blk in _suggestion_blocks(msg):
        assert wrong not in (blk.get("content") or "")
    notices = _notice_blocks(msg)
    assert any(b.get("label") == label and all(t in str(b.get("content") or "") for t in missing_terms) for b in notices), notices
    gaps_text = "\n".join(msg.get("gaps") or [])
    assert all(t in gaps_text for t in missing_terms), gaps_text
    for evt in events:
        if evt.get("event") == "block":
            blk = evt.get("block") or {}
            if blk.get("kind") == "suggestion":
                assert wrong not in (blk.get("content") or "")
    row = conn.execute("SELECT * FROM pa_messages WHERE message_id = ?", (msg["message_id"],)).fetchone()
    persisted_blocks = json.loads(row["blocks_json"]) if isinstance(row["blocks_json"], str) else row["blocks_json"]
    assert not any(
        isinstance(b, dict) and b.get("kind") == "suggestion" and wrong in str(b.get("content") or "")
        for b in persisted_blocks
    )
    # 重放旧请求：零新模型调用，结果保持一致
    calls_before = len(captured)
    replay_events, done_replay = _post_turn(
        client, conv["conversation_id"], question, request_id=req_id,
    )
    assert replay_events[0].get("replayed") is True
    assert len(captured) == calls_before
    assert wrong not in json.dumps(
        [b for b in done_replay["message"]["blocks"] if b.get("kind") == "suggestion"], ensure_ascii=False,
    )
    # 追问同一缺失点：仍不得把无关/错轮次内容冒充回答
    follow_up = "能再确认一下，到底是哪一轮或哪项金额？" if "预算" in missing_terms else "能再确认一下第一轮的规则吗？"
    captured.clear()
    _, done_next = _post_turn(client, conv["conversation_id"], follow_up)
    assert not any(wrong in (b.get("content") or "") for b in _suggestion_blocks(done_next["message"]))


def test_relevance_local_fallback_gap_without_model_and_no_auto_followup(relevance_env):
    env = relevance_env
    client: TestClient = env["client"]
    conn = env["conn"]
    before_tasks = conn.execute("SELECT COUNT(*) AS n FROM pa_tasks").fetchone()["n"]
    before_followups = conn.execute("SELECT COUNT(*) AS n FROM pa_followups").fetchone()["n"]
    c = client.post("/api/personal-agent/conversations", json={"title": "本地缺口"}).json()
    _, d1 = _post_turn(client, c["conversation_id"], "星桥第一轮预算金额是多少？")
    m1 = d1["message"]
    assert not _suggestion_blocks(m1)
    assert any(b.get("label") == "未找到所问依据" and "预算" in str(b.get("content")) for b in _notice_blocks(m1))
    _, d2 = _post_turn(client, c["conversation_id"], "只看乙库，星桥第一轮样本排除规则是什么？")
    m2 = d2["message"]
    assert not _suggestion_blocks(m2)
    assert all(cit["source_label"] == "乙库" for cit in m2.get("citations") or [])
    assert any(b.get("label") == "未找到所问依据" and "乙库" in str(b.get("content")) and "第一轮" in str(b.get("content")) for b in _notice_blocks(m2))
    assert conn.execute("SELECT COUNT(*) AS n FROM pa_tasks").fetchone()["n"] == before_tasks
    assert conn.execute("SELECT COUNT(*) AS n FROM pa_followups").fetchone()["n"] == before_followups


def test_relevance_full_comparison_kept_with_both_rounds(relevance_env, monkeypatch):
    env = relevance_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    captured: list[dict[str, Any]] = []
    action = "第一轮作答时间不足30秒的样本排除[第一轮]。第二轮作答时间不足45秒的样本排除[第二轮]。"
    monkeypatch.setattr(knowledge, "_request", _stub(captured, action, inline_ids=True))
    c = client.post("/api/personal-agent/conversations", json={"title": "完整比较"}).json()
    _, done = _post_turn(client, c["conversation_id"], "第一轮排除标准与第二轮有什么不同？")
    msg = done["message"]
    suggestions = _suggestion_blocks(msg)
    assert suggestions and msg["mode"] == "assisted"
    text = suggestions[0]["content"].replace(" ", "")
    assert "30秒" in text and "45秒" in text
    assert "第一轮" in text and "第二轮" in text
    assert not any(b.get("label") == "部分回答" for b in _notice_blocks(msg))


def test_business_amount_delivery_partial_rejected_and_synonyms_accepted(business_env, monkeypatch):
    env = business_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    q = "本批采购金额和交付天数分别是多少？"
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "本批采购金额为5万元。", pick="采购金额"),
    )
    c = client.post("/api/personal-agent/conversations", json={"title": "金额交付缺项"}).json()
    _, d1 = _post_turn(client, c["conversation_id"], q)
    m1 = d1["message"]
    assert m1["mode"] == "local"
    assert not _suggestion_blocks(m1)
    assert any("天数" in str(b.get("content")) or "工期" in str(b.get("content")) for b in _notice_blocks(m1))
    # 同义改写：花费/交付周期覆盖所问金额与交付天数
    captured.clear()
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "本批花费5万元，交付周期10个工作日。", pick="采购金额"),
    )
    c2 = client.post("/api/personal-agent/conversations", json={"title": "金额交付同义"}).json()
    _, d2 = _post_turn(client, c2["conversation_id"], q)
    m2 = d2["message"]
    suggestions = _suggestion_blocks(m2)
    assert suggestions and m2["mode"] == "assisted"
    assert "5万元" in suggestions[0]["content"] and "周期" in suggestions[0]["content"]
    # 缺金额
    captured.clear()
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "交付天数为10个工作日。", pick="采购金额"),
    )
    c3 = client.post("/api/personal-agent/conversations", json={"title": "缺金额"}).json()
    _, d3 = _post_turn(client, c3["conversation_id"], q)
    m3 = d3["message"]
    assert not _suggestion_blocks(m3)
    assert any("金额" in str(b.get("content")) or "费用" in str(b.get("content")) for b in _notice_blocks(m3))


def test_business_warranty_batches_partial_and_full(business_env, monkeypatch):
    env = business_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    q = "第一批和第二批的保修期有什么不同？"
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "第一批设备保修期为2年。", pick="保修期"),
    )
    c = client.post("/api/personal-agent/conversations", json={"title": "保修批次缺项"}).json()
    _, d1 = _post_turn(client, c["conversation_id"], q)
    m1 = d1["message"]
    assert not _suggestion_blocks(m1)
    assert any(b.get("label") == "部分回答" and "第二批" in str(b.get("content")) for b in _notice_blocks(m1))
    # 通用说法“不同批次”也需覆盖证据中出现的两批
    captured.clear()
    c2 = client.post("/api/personal-agent/conversations", json={"title": "通用批次缺项"}).json()
    _, d2 = _post_turn(client, c2["conversation_id"], "不同批次的保修期有什么不同？")
    m2 = d2["message"]
    assert not _suggestion_blocks(m2)
    assert any("第二批" in str(b.get("content")) for b in _notice_blocks(m2))
    # 完整比较保留
    captured.clear()
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "第一批设备保修期为2年，第二批设备保修期为3年。", pick="保修期"),
    )
    c3 = client.post("/api/personal-agent/conversations", json={"title": "保修完整"}).json()
    _, d3 = _post_turn(client, c3["conversation_id"], q)
    m3 = d3["message"]
    suggestions = _suggestion_blocks(m3)
    assert suggestions and "2年" in suggestions[0]["content"] and "3年" in suggestions[0]["content"]


def test_business_plan_ab_cost_partial_and_synonym_labels(business_env, monkeypatch):
    env = business_env
    client: TestClient = env["client"]
    conn = env["conn"]
    _configure_external_model(conn)
    q = "甲方案和乙方案的成本有什么不同？"
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "甲方案成本为8万元。", pick="甲方案"),
    )
    c = client.post("/api/personal-agent/conversations", json={"title": "方案成本缺项"}).json()
    _, d1 = _post_turn(client, c["conversation_id"], q)
    m1 = d1["message"]
    assert not _suggestion_blocks(m1)
    assert any(b.get("label") == "部分回答" and "乙" in str(b.get("content")) for b in _notice_blocks(m1))
    # 同义改写并同时覆盖甲乙
    captured.clear()
    monkeypatch.setattr(
        knowledge, "_request",
        _stub(captured, "甲成本8万元，乙成本6万元。", pick="甲方案"),
    )
    c2 = client.post("/api/personal-agent/conversations", json={"title": "方案成本完整"}).json()
    _, d2 = _post_turn(client, c2["conversation_id"], q)
    m2 = d2["message"]
    suggestions = _suggestion_blocks(m2)
    assert suggestions and "8万元" in suggestions[0]["content"] and "6万元" in suggestions[0]["content"]


def test_ambiguous_material_reference_clarifies_then_explicit_file_answers(relevance_env):
    env = relevance_env
    client: TestClient = env["client"]
    c = client.post("/api/personal-agent/conversations", json={"title": "指代澄清"}).json()
    req_id = _uid()
    _, d1 = _post_turn(
        client, c["conversation_id"], "这份材料是不是写着样本不足45秒就排除？", request_id=req_id,
    )
    m1 = d1["message"]
    assert m1["status"] == "needs_clarification"
    clar = m1.get("clarification") or {}
    assert clar.get("kind") == "clarify_material"
    assert "文件" in str(clar.get("message") or "") and "材料" in str(clar.get("message") or "")
    assert not m1.get("citations")
    assert m1["stats"]["model_calls"] == 0
    # 明确指出文件名后正常检索原文并保持短答
    _, d2 = _post_turn(
        client, c["conversation_id"], "《星桥第一轮方案.md》是不是写着样本不足45秒就排除？",
    )
    m2 = d2["message"]
    assert m2["status"] == "completed"
    assert "星桥第一轮方案.md" in [cit["name"] for cit in m2.get("citations") or []]
    assert "不足30秒" in json.dumps(m2["blocks"], ensure_ascii=False)


def test_dataset_revised_ambiguity_and_removal_controls():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    by_id = {c["id"]: c for c in data["cases"]}
    assert "星桥第一轮方案.md" in by_id["R-05"]["question"] and "这份材料" not in by_id["R-05"]["question"]
    assert by_id["M-05"].get("remove_documents")
    assert "星桥第一轮方案.md" in by_id["M-05"]["remove_documents"]
    controls = data["controls"]["association_removal_controls"]
    for item in controls:
        assert item.get("remove_documents"), item
        assert all(str(x).endswith(".md") for x in item["remove_documents"])
    # K-01 只移除方法笔记，其余干扰文档保留
    k01 = next(x for x in controls if x["case_id"] == "K-01")
    assert k01["remove_documents"] == ["方法笔记.md"]


def test_eval_cli_dual_flags_errors_and_help(capsys):
    with patch("requests.post") as spy:
        with pytest.raises(SystemExit) as exc:
            bench.main(["--execute-product-path", "--execute-real-model"])
        assert exc.value.code != 0 and spy.call_count == 0
    err = capsys.readouterr().err
    assert "不能同时使用" in err
    with pytest.raises(SystemExit):
        bench.main(["--help"])
    out = capsys.readouterr().out
    assert "--execute-product-path" in out and "仅离线替身" in out and "不能与 --execute-real-model 同时使用" in out


def test_eval_product_metrics_split_groups_binding_and_revised_cases():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    by_id = {c["id"]: c for c in data["cases"]}
    mini_ids = ["K-06", "R-04", "C-02", "M-04", "M-05"]
    mini = {
        "visible_library": data["visible_library"],
        "cases": [by_id[cid] for cid in mini_ids],
        "controls": {},
    }
    summary = bench.run_product_path(mini, output=None, include_controls=False)
    assert summary["mode"] == "product_path_stub"
    metrics = summary["metrics"]
    assert "missed_answer" not in metrics
    assert metrics["evidence_lookup"]["denominator"] == 1
    assert metrics["gap_or_refusal"]["denominator"] == 2
    assert metrics["preference_isolation"]["denominator"] == 1
    assert metrics["historical_decision"]["denominator"] == 1
    rows = {r["id"]: r for r in summary["results"]}
    assert rows["K-06"]["outcome"] == "correct_gap_report"
    assert rows["R-04"]["outcome"] == "correct_gap_report"
    assert rows["C-02"]["outcome"] == "partial_answer"
    assert rows["M-04"]["outcome"] == "isolated"
    assert rows["M-05"]["outcome"] == "historical_decision_reported"
    assert "星桥第一轮方案.md" not in [c["name"] for c in rows["M-05"]["citations"]]
    # M-05 输入显式声明 used_memory_ids=["M1"]，评测侧保留合法编号与模型声明证据
    assert rows["M-05"]["model_declared_memory_codes"] == ["M1"]
    assert rows["M-05"]["memory_breakdown"]["model_declared_used"]
    assert rows["M-05"]["memory_breakdown"]["local_adopted"] == []
    # 块类型、文本与 citations 的映射保留，原文卡片与回答块分开
    k06 = rows["K-06"]
    assert isinstance(k06["blocks"], list) and k06["blocks"]
    assert any(b["kind"] == "fact" and b["citations"] for b in k06["blocks"])
    assert all("kind" in b and "content" in b and "citations" in b for b in k06["blocks"])
    assert k06["candidate_evidence_hit"] is False
    assert metrics["candidate_evidence_coverage"]["denominator"] == 1
    assert metrics["candidate_evidence_miss"]["denominator"] == 1
    assert metrics["manual_content_support_pending"] == 5


def test_eval_association_control_explicit_removal_keeps_distractors():
    data = bench.load_dataset(bench.DEFAULT_DATASET)
    case = next(c for c in data["cases"] if c["id"] == "K-05")
    mini = {
        "visible_library": data["visible_library"],
        "cases": [case],
        "controls": {
            "association_removal_controls": [
                {"case_id": "K-05", "remove_documents": ["方法笔记.md"]},
            ],
        },
    }
    summary = bench.run_product_path(mini, output=None, include_controls=True)
    controls = summary["controls"]
    assert len(controls) == 1
    item = controls[0]
    assert item["removed_documents"] == ["方法笔记.md"]
    assert "方法笔记.md" not in item["control_library_documents"]
    assert "方法笔记.md" in item["baseline_library_documents"]
    # 其余干扰文档仍然在库中，而不是只留评分标签指定的唯一文件
    assert "租约.md" in item["control_library_documents"]
    assert "采购报价.md" in item["control_library_documents"]
    assert "组会记录.md" in item["control_library_documents"]
    assert "方法笔记.md" not in item["control_citation_names"]
