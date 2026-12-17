"""Beta 5.0 补充复核。只用受控模型替身，沿用 tests 里的隔离样例。"""
import json
import pytest
from shiyuan import knowledge
from test_personal_agent_resume import corpus_env, _configure_external_model, _pick_first_ref
from test_personal_agent_resume_review import resume


@pytest.mark.parametrize("withdraw,selected", [(False, "E1"), (True, "E1"), (False, "E2"), (True, "E2")])
def test_resume_citation_dependency(corpus_env, monkeypatch, withdraw, selected):
    env = corpus_env
    conn = env["conn"]
    _configure_external_model(conn)
    ref, _ = _pick_first_ref(conn, goal="样本排除标准", source_id=env["src_a"])
    calls = []
    def stub(settings, messages, *args, **kwargs):
        calls.append(json.dumps(messages, ensure_ascii=False))
        if len(calls) == 1:
            return json.dumps({"queries":[{"q":"样本排除标准","purpose":"核对筛选要求"}]})
        if withdraw:
            conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (ref["location_id"],))
            conn.commit()
        return json.dumps({"selected_ids":[selected], "action":"请按 E2 的组会意见，在草稿中补充小于30秒的排除标准。",
                           "basis":"依据 E2 核对样本要求", "insufficient_evidence":False, "gaps":[]})
    monkeypatch.setattr(knowledge, "_request", stub)
    result = resume(env, "信任研究做到哪了？")
    assert len(calls) == 2 and "[E2]" in calls[1] and "组会意见.md" in calls[1]
    live = {item["id"]:item["name"] for item in result["evidence"]}
    s = result.get("suggestion") or {}
    print(withdraw,selected,live,result["mode"],s)
    if withdraw:
        assert "组会意见.md" not in live.values()
        assert any(c["state"] == "unavailable" and c["ref"]["location_id"] == ref["location_id"] for c in result["evidence_changes"])
        assert "E2" not in json.dumps(s,ensure_ascii=False)
        assert "小于30秒" not in json.dumps(s,ensure_ascii=False)
    else:
        assert live["E2"] == "组会意见.md"
        if selected == "E2":
            assert result["mode"] == "assisted"
        if "E2" in s.get("action",""):
            assert "E2" in s.get("evidence_ids",[])


def test_withdrawn_fact_without_citation_id(corpus_env, monkeypatch):
    """第二步进行中撤出 E2，模型正文只复述 E2 中的事实而未提及编号：也必须整体弃用并退回本地。"""
    env = corpus_env
    conn = env["conn"]
    _configure_external_model(conn)
    ref, _ = _pick_first_ref(conn, goal="样本排除标准", source_id=env["src_a"])
    calls = []

    def stub(settings, messages, *args, **kwargs):
        calls.append(json.dumps(messages, ensure_ascii=False))
        if len(calls) == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "核对筛选要求"}]})
        conn.execute("UPDATE asset_locations SET selected = 0 WHERE location_id = ?", (ref["location_id"],))
        conn.commit()
        return json.dumps({
            "selected_ids": ["E1"],
            "action": "请根据组会讨论，在草稿中补齐作答时间小于30秒和失访的排除规则。",
            "basis": "依据 E1 核对",
            "insufficient_evidence": False,
            "gaps": ["尚未确认小于30秒作答阈值的执行细则"],
        })

    monkeypatch.setattr(knowledge, "_request", stub)
    result = resume(env, "信任研究做到哪了？")
    assert len(calls) == 2
    assert result["stats"]["model_calls"] == 2
    assert result["mode"] == "local"
    assert result["status"] == "partial"

    live = {item["id"]: item["name"] for item in result["evidence"]}
    assert "组会意见.md" not in live.values()
    assert any(c["state"] == "unavailable" and c["ref"]["location_id"] == ref["location_id"] for c in result["evidence_changes"])
    assert any(ev["id"] == "E1" and ev["name"] == "研究草稿.md" and ev["model_selected"] is False for ev in result["evidence"])

    s = result.get("suggestion") or {}
    assert "小于30秒" not in json.dumps(s, ensure_ascii=False)
    assert "小于30秒" not in json.dumps(result.get("gaps") or [], ensure_ascii=False)
    assert set(s.get("evidence_ids") or []).issubset(live.keys())


def test_citation_merge_syncs_basis_and_model_selected(corpus_env, monkeypatch):
    """未撤出时，模型只在 action 引用 E2 而 selected_ids 仅声明 E1：依据与选中标记应同步合并两项。"""
    env = corpus_env
    conn = env["conn"]
    _configure_external_model(conn)
    calls = []

    def stub(settings, messages, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            return json.dumps({"queries": [{"q": "样本排除标准", "purpose": "核对筛选要求"}]})
        return json.dumps({
            "selected_ids": ["E1"],
            "action": "请结合 E2 核对并补充研究草稿中的排除规则。",
            "basis": "仅依据 E1",
            "insufficient_evidence": False,
            "gaps": [],
        })

    monkeypatch.setattr(knowledge, "_request", stub)
    result = resume(env, "信任研究做到哪了？")
    assert result["mode"] == "assisted"
    s = result["suggestion"]
    assert s["source"] == "model"
    assert s["evidence_ids"] == ["E1", "E2"]
    assert "E1《研究草稿.md》" in s["basis"]
    assert "E2《组会意见.md》" in s["basis"]
    by_id = {ev["id"]: ev for ev in result["evidence"]}
    assert by_id["E1"]["model_selected"] is True
    assert by_id["E2"]["model_selected"] is True
