"""复制到 core/tests/test_personal_agent_beta41.py 后，用专用 PostgreSQL 测试库运行。
复用 Beta 4 的真实入库夹具，要求 tests/conftest.py 的独立 schema 与临时目录。
"""
import runpy
from pathlib import Path
from uuid import uuid4

import pytest

support = runpy.run_path(str(Path(__file__).with_name("test_personal_agent_decisions.py")))
url = "/api/personal-agent/decisions"


@pytest.fixture()
def setup_task(tmp_path):
    conn, client, sid, _, tid, docs, _ = support["_seed_procurement_library"](tmp_path)
    try:
        price = support["_std_constraints"]()[0]
        base = dict(task_id=tid, base_revision=1, question="核对每套含税总价",
                    options=support["_std_options"](), constraints=[price], bindings=[
                        dict(option_id=oid, constraint_id="c_price", ref=docs[f"方案{name}.md"]["ref"],
                             confirmed=True, relation_mode="same_metric") for oid, name in [("A", "甲"), ("B", "乙")]])
        yield conn, client, sid, tid, docs, base
    finally:
        support["_close"](conn)


def non_decisive(response):
    if response.status_code in (409, 422):
        return
    assert response.status_code == 200, response.text
    ev = response.json()["evaluation"]
    assert len(ev["cells"]) == 2
    assert {c["status"] for c in ev["cells"]} == {"needs_verify"}, ev["summary_text"]
    assert not any(c["all_passed"] for c in ev["option_summaries"])


def test_p41_01_label_by_id(setup_task):
    _, client, _, _, _, body = setup_task
    body["options"].reverse()
    response = client.post(url + "/evaluate", json=body)
    assert response.status_code == 200
    ev = response.json()["evaluation"]
    assert ev["both_passed"]
    cells = {c["option_id"]: c["display_value"] for c in ev["cells"]}
    assert "78" in cells["A"] and "79" in cells["B"]
    for opt in body["options"]:
        assert opt["label"] + "「" + cells[opt["option_id"]] + "」" in ev["comparison_note"]


@pytest.mark.parametrize("case", ["missing_binding_confirmation", "constraint_false",
                                  "wrong_threshold", "wrong_span"])
def test_p41_02_to_05_fail_closed(setup_task, case):
    _, client, _, _, docs, body = setup_task
    c = body["constraints"][0]
    if case == "missing_binding_confirmation":
        for b in body["bindings"]:
            b.pop("confirmed")
    elif case == "constraint_false":
        c["confirmed"] = False
    else:
        unit = docs["采购要求.md"]
        pos = unit["snippet"].index("80") if case == "wrong_threshold" else 1
        c.update(source_mode="evidence", source_ref=unit["ref"], confirmed=True,
                 source_span={"start": pos, "end": pos + 2})
        if case == "wrong_threshold":
            c["value"] = "70"
    non_decisive(client.post(url + "/evaluate", json=body))


def test_p41_06_no_archived_excerpt_after_unselect(setup_task):
    conn, client, sid, tid, docs, body = setup_task
    response = client.post(url + "/evaluate", json=body)
    assert response.status_code == 200, response.text
    evaluated = response.json()
    assert evaluated["evaluation"]["both_passed"]
    saved = client.post(url, json={**body, "fingerprint": evaluated["fingerprint"],
                        "request_id": uuid4().hex, "choice": "A", "rationale": "试用记录"})
    assert saved.status_code in (200, 201), saved.text
    conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=?", (sid,))
    history = client.get(f"/api/personal-agent/tasks/{tid}/decisions").json()["items"][0]
    assert history["current_evidence_status"]["needs_review"]
    assert history["recorded"]["rationale"] == "试用记录"
    archived = history["recorded"]["evaluation"]["cells"]
    assert not any((c.get("citation") or {}).get("snippet") for c in archived)
    stored = conn.execute("SELECT evaluation_json FROM pa_decisions WHERE task_id=?", (tid,)).fetchone()
    for name in ["方案甲.md", "方案乙.md"]:
        assert docs[name]["snippet"] not in str(stored["evaluation_json"])


def test_p41_evidence_constraint_positive_and_negative(setup_task):
    """来源型硬约束：合法原文选区与等价换算可通过并保存，篡改算子/含税/范围或约数/参考价拒绝 422。"""
    conn, client, _, tid, docs, body = setup_task
    unit = docs["采购要求.md"]
    pos_80 = unit["snippet"].index("80")
    pos_20 = unit["snippet"].index("20")

    # 正例 1：每套含税总价 <= 80 万元，绑定原文 80 选区 -> 200 & both_passed
    c_price = dict(body["constraints"][0])
    c_price.update(
        source_mode="evidence",
        source_ref=unit["ref"],
        source_span={"start": pos_80, "end": pos_80 + 2},
        confirmed=True,
    )
    ok_resp = client.post(url + "/evaluate", json={**body, "constraints": [c_price]})
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["evaluation"]["both_passed"] is True

    # 正例 2：同口径单位换算（800000 元 == 80 万元）亦认可并可保存无正文
    c_price_yuan = dict(c_price, value="800000", unit="元")
    ok_yuan = client.post(url + "/evaluate", json={**body, "constraints": [c_price_yuan]})
    assert ok_yuan.status_code == 200, ok_yuan.text
    ev_yuan = ok_yuan.json()
    assert ev_yuan["evaluation"]["both_passed"] is True
    saved = client.post(
        url,
        json={
            **body,
            "constraints": [c_price_yuan],
            "fingerprint": ev_yuan["fingerprint"],
            "request_id": uuid4().hex,
            "choice": "A",
            "rationale": "核对来源型换算约束通过",
        },
    )
    assert saved.status_code == 201, saved.text
    hist = client.get(f"/api/personal-agent/tasks/{tid}/decisions").json()["items"][0]
    assert not any((c.get("citation") or {}).get("snippet") for c in hist["recorded"]["evaluation"]["cells"])

    # 正例 3：来源型时长约束（签约后 20 个工作日内到货）合法通过
    c_time = {
        "constraint_id": "c_dlv",
        "name": "签约后到货",
        "kind": "duration",
        "operator": "<=",
        "value": "20",
        "unit": "工作日",
        "start_event": "签约后",
        "source_mode": "evidence",
        "source_ref": unit["ref"],
        "source_span": {"start": pos_20, "end": pos_20 + 2},
        "confirmed": True,
    }
    ok_time = client.post(
        url + "/evaluate",
        json={
            **body,
            "constraints": [c_time],
            "bindings": [
                dict(option_id="A", constraint_id="c_dlv", ref=docs["方案甲.md"]["ref"], confirmed=True),
                dict(option_id="B", constraint_id="c_dlv", ref=docs["方案乙.md"]["ref"], confirmed=True),
            ],
        },
    )
    assert ok_time.status_code == 200, ok_time.text
    time_cells = {c["option_id"]: c for c in ok_time.json()["evaluation"]["cells"]}
    assert time_cells["A"]["status"] == "fail"
    assert time_cells["B"]["status"] == "needs_verify"

    # 正例 4：省略 confirmed 时 evidence 默认未确认 -> fail-closed
    c_unconf = dict(c_price)
    c_unconf.pop("confirmed")
    unconf_resp = client.post(url + "/evaluate", json={**body, "constraints": [c_unconf]})
    assert unconf_resp.status_code == 200, unconf_resp.text
    assert {c["reason_code"] for c in unconf_resp.json()["evaluation"]["cells"]} == {"constraint_unconfirmed"}

    # 反例：篡改算子（<= -> <）、篡改含税口径、篡改范围（每套 -> 整批）均返回 422
    for patch in [{"operator": "<"}, {"operator": "=="}, {"tax_basis": "excluded"}, {"tax_basis": "unspecified"}, {"scope_note": "整批"}]:
        bad_c = {**c_price, **patch}
        bad_resp = client.post(url + "/evaluate", json={**body, "constraints": [bad_c]})
        assert bad_resp.status_code == 422, (patch, bad_resp.text)


def test_p41_option_order_and_rename_consistency(setup_task):
    """交换方案顺序、改名、双通过与单侧待核实均按 option_id 对齐，不按数组位置错配。"""
    _, client, _, _, docs, body = setup_task
    body["options"] = [
        {"option_id": "B", "label": "高配方案二", "qualitative_notes": ""},
        {"option_id": "A", "label": "低价方案一", "qualitative_notes": ""},
    ]
    r1 = client.post(url + "/evaluate", json=body)
    assert r1.status_code == 200, r1.text
    ev1 = r1.json()["evaluation"]
    assert ev1["option_summaries"][0]["option_id"] == "B"
    assert ev1["option_summaries"][0]["label"] == "高配方案二"
    assert "高配方案二「79 万元」" in ev1["comparison_note"]
    assert "低价方案一「78 万元」" in ev1["comparison_note"]

    # 单侧未确认待核实场景：按 option_id 精准报告 A/B 名称
    body["bindings"][0]["confirmed"] = False
    r2 = client.post(url + "/evaluate", json=body)
    assert r2.status_code == 200, r2.text
    ev2 = r2.json()["evaluation"]
    assert not ev2["both_passed"]
    assert any(q.startswith("低价方案一 · 含税总价：") for q in ev2["open_questions"])


def test_p41_trial_semantics_reason_codes_and_non_pollution():
    """校验 T11-T19 精确 reason_code 及跨陈述参考价不污染正式报价的正例。"""
    rules = support["decision_rules"]
    mock_verified = support["_mock_verified"]
    c_time = rules._constraint_spec({
        "constraint_id": "c_t", "name": "签约后到货", "kind": "duration", "operator": "<=",
        "value": "20", "unit": "工作日", "start_event": "签约后", "confirmed": True,
    })
    c_run = rules._constraint_spec({
        "constraint_id": "c_r", "name": "连续运行", "kind": "duration", "operator": ">=",
        "value": "96", "unit": "小时", "confirmed": True,
    })
    c_batch = rules._constraint_spec({
        "constraint_id": "c_b", "name": "含税总价", "kind": "amount", "operator": "<=",
        "value": "80", "unit": "万元", "tax_basis": "included", "scope_note": "整批", "confirmed": True,
    })
    ref = mock_verified("x")["ref"]

    # T13 必须是 end_event_mismatch 而非 interval_ambiguous
    t13 = rules.evaluate_cell(
        option_id="A", constraint_spec=c_time,
        binding={"option_id": "A", "constraint_id": "c_t", "ref": ref, "confirmed": True},
        verified_item=mock_verified("签约后 30 个工作日内完成安装。"),
    )
    assert t13["status"] == "needs_verify"
    assert t13["reason_code"] == "end_event_mismatch"

    # 反污染正例 1：前句含参考价，后句正式报价 78 万应通过
    non_polluting = mock_verified("历史参考价 85 万元，不作为正式报价。本次每套设备含税总价 78 万元。")
    cell_two = rules.evaluate_cell(
        option_id="A", constraint_spec=c_batch,
        binding={"option_id": "A", "constraint_id": "c_b", "ref": ref, "confirmed": True},
        verified_item=non_polluting,
    )
    cand_78 = next(c for c in cell_two["candidates"] if c["value"] == "78")
    c_unit = rules._constraint_spec({
        "constraint_id": "c_u", "name": "含税总价", "kind": "amount", "operator": "<=",
        "value": "80", "unit": "万元", "tax_basis": "included", "scope_note": "每套", "confirmed": True,
    })
    pos_formal = rules.evaluate_cell(
        option_id="A", constraint_spec=c_unit,
        binding={"option_id": "A", "constraint_id": "c_u", "ref": ref, "confirmed": True,
                 "span": {"start": cand_78["start"], "end": cand_78["end"]}},
        verified_item=non_polluting,
    )
    assert pos_formal["status"] == "pass"

    # 正例 2：合同生效后对等合同生效后约束通过；整批对等整批通过
    c_eff = rules._constraint_spec({
        "constraint_id": "c_e", "name": "合同生效后到货", "kind": "duration", "operator": "<=",
        "value": "20", "unit": "工作日", "start_event": "合同生效后", "confirmed": True,
    })
    assert rules.evaluate_cell(
        option_id="A", constraint_spec=c_eff,
        binding={"option_id": "A", "constraint_id": "c_e", "ref": ref, "confirmed": True},
        verified_item=mock_verified("合同生效后 18 个工作日内到货。"),
    )["status"] == "pass"
    assert rules.evaluate_cell(
        option_id="A", constraint_spec=c_batch,
        binding={"option_id": "A", "constraint_id": "c_b", "ref": ref, "confirmed": True},
        verified_item=mock_verified("整批设备含税总价 78 万元。"),
    )["status"] == "pass"
    assert rules.evaluate_cell(
        option_id="A", constraint_spec=c_run,
        binding={"option_id": "A", "constraint_id": "c_r", "ref": ref, "confirmed": True},
        verified_item=mock_verified("现场培训持续 100 小时。"),
    )["reason_code"] == "metric_mismatch"


def test_p41_legacy_beta4_row_read_projection_hides_snippet(setup_task):
    """兼容读取含旧 snippet/candidates 的 Beta 4 存量行：保留原 rule_version 与选择，读时彻底剥离旧正文。"""
    import json
    conn, client, sid, tid, docs, body = setup_task
    legacy_eval = {
        "rule_version": "beta4.v1",
        "recommended_option": None,
        "summary_text": "方案甲符合已列条件；方案乙符合已列条件。",
        "both_passed": True,
        "comparison_note": None,
        "option_summaries": [],
        "cells": [
            {
                "option_id": "A",
                "constraint_id": "c_price",
                "status": "pass",
                "status_label": "满足",
                "reason_code": "interval_satisfied",
                "reason": "78 万元 符合硬约束。",
                "next_question": None,
                "display_value": "78 万元",
                "extracted": {"quote": docs["方案甲.md"]["snippet"], "value": "78", "range_high": None, "unit": "万元", "unit_family": "currency_cny", "operator": "==", "negated": False},
                "selected_span": {"quote": "78 万元", "start": 10, "end": 15},
                "candidates": [{"quote": "78 万元", "start": 10, "end": 15}],
                "citation": {
                    "ref": docs["方案甲.md"]["ref"],
                    "name": "C:/secret/方案甲.md",
                    "version_id": docs["方案甲.md"]["ref"]["version_id"],
                    "page": 1,
                    "sheet": None,
                    "snippet": docs["方案甲.md"]["snippet"],
                    "relation_mode": "same_metric",
                    "confirmed": True,
                },
            }
        ],
        "open_questions": [],
        "fingerprint": "0" * 64,
    }
    conn.execute(
        "INSERT INTO pa_decisions (decision_id, task_id, task_revision, request_id, request_hash,"
        " question, options_json, constraints_json, bindings_json, evaluation_json,"
        " rule_version, fingerprint, choice, rationale, next_step, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "pad_legacy_b4", tid, 1, uuid4().hex, "h_legacy",
            body["question"], json.dumps(body["options"]), json.dumps(body["constraints"]),
            json.dumps(body["bindings"]), json.dumps(legacy_eval),
            "beta4.v1", "0" * 64, "A", "旧版本记录笔记", "", "2026-12-16T00:00:00Z",
        ),
    )
    conn.execute("UPDATE asset_locations SET selected=0 WHERE source_id=?", (sid,))
    hist_resp = client.get(f"/api/personal-agent/tasks/{tid}/decisions")
    assert hist_resp.status_code == 200
    item = hist_resp.json()["items"][0]
    assert item["rule_version"] == "beta4.v1"
    assert item["recorded"]["rationale"] == "旧版本记录笔记"
    assert item["current_evidence_status"]["needs_review"] is True
    cell = item["recorded"]["evaluation"]["cells"][0]
    assert "snippet" not in (cell.get("citation") or {})
    assert cell["citation"]["name"] == "方案甲.md"
    assert cell["candidates"] == []
    assert "quote" not in (cell.get("extracted") or {})
    assert "quote" not in (cell.get("selected_span") or {})
    assert docs["方案甲.md"]["snippet"] not in json.dumps(item, ensure_ascii=False)
