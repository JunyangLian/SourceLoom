"""代理式检索测试：拆解、分路检索、选读、引用校验、预算与降级。

全部用 monkeypatch 假模型，不发起真实网络请求。
"""

from __future__ import annotations

import json

import pytest

from shiyuan import agent, db, indexer, knowledge, model_settings, scanner, store


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "agent.db")
    db.init_db(connection)
    yield connection
    connection.close()


@pytest.fixture()
def indexed(conn, tmp_path):
    root = tmp_path / "资料"
    root.mkdir()
    (root / "成本记录.md").write_text(
        "A 方案的直接成本为 120 万元，B 方案的直接成本为 80 万元。\n", encoding="utf-8")
    (root / "风险记录.md").write_text(
        "A 方案的主要风险是工期延误，B 方案的主要风险是供应商单一。\n", encoding="utf-8")
    source = store.add_source(conn, root)
    scanner.scan_source(conn, source["source_id"])
    indexer.index_pending(conn, source["source_id"])
    return source


def _run(conn, question, **kwargs):
    return list(agent.run(conn, question, **kwargs))


def _fake_model(monkeypatch, payloads: dict[str, dict | str]):
    """按 system 提示词分派假模型；值为字符串时原样返回（用于制造非法 JSON）。"""

    def fake_request(settings, messages, timeout, **kwargs):
        system = messages[0]["content"]
        for marker, payload in payloads.items():
            if marker in system:
                if isinstance(payload, str):
                    return payload
                return json.dumps(payload, ensure_ascii=False)
        raise AssertionError(f"未匹配的提示词：{system[:40]}")

    monkeypatch.setattr(knowledge, "_request", fake_request)


def _enable_local_model(conn):
    model_settings.update_settings(conn, {"provider": "ollama", "model": "fake-model"})


PLAN = {"simple": False, "sub_questions": [
    {"question": "A 方案的成本", "queries": ["成本", "A 方案"]},
    {"question": "B 方案的成本", "queries": ["成本", "B 方案"]},
    {"question": "两个方案的风险", "queries": ["风险"]},
]}
PICK = {"picks": [{"sub": 1, "indexes": [0]}, {"sub": 2, "indexes": [0]},
                  {"sub": 3, "indexes": [0]}]}
ANSWER = {"answer": [["", "总结：A 成本更高。 [1][2]"], ["风险", "A 的风险是工期。 [3]"]],
          "gaps": [], "conflicts": ["两份记录的统计口径不同。"]}


def test_fallback_without_model(conn, indexed):
    """未配置模型时不调用模型，仍能检索并给出模板汇总。"""
    events = _run(conn, "A 方案和 B 方案的成本与风险")

    plan = events[0]
    assert plan["type"] == "plan"
    assert plan["mode"] == "fallback"
    assert len(plan["sub_questions"]) == 1

    tools = [event for event in events if event["type"] == "step"]
    assert all(event["tool"] in {"search", "read"} for event in tools)
    assert any(event["tool"] == "search" for event in tools)

    answer = next(event for event in events if event["type"] == "answer")
    assert answer["mode"] == "fallback"
    assert answer["answer"]
    assert events[-1]["type"] == "done"
    assert events[-1]["usage"]["model_calls"] == 0


def test_model_flow_splits_and_cites(conn, indexed, monkeypatch):
    """完整流程：拆成 3 个子问题，分路检索，回答里的引用都能落到证据上。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {"检索规划助手": PLAN, "资料筛选助手": PICK,
                             "知识库问答助手": ANSWER})

    events = _run(conn, "A 方案和 B 方案的成本与风险有什么区别")

    plan = events[0]
    assert plan["mode"] == "model"
    assert [item["question"] for item in plan["sub_questions"]] == [
        "A 方案的成本", "B 方案的成本", "两个方案的风险"]

    searches = [event for event in events if event["type"] == "step"
                and event["tool"] == "search"]
    assert len(searches) >= 3

    answer = next(event for event in events if event["type"] == "answer")
    assert answer["mode"] == "model"
    assert answer["citations"]
    for citation in answer["citations"]:
        assert citation["location_id"]
        assert citation["name"]
    cited = {citation["name"] for citation in answer["citations"]}
    assert cited <= {"成本记录.md", "风险记录.md"}
    assert answer["conflicts"] == ["两份记录的统计口径不同。"]
    assert answer["files"]
    assert events[-1]["usage"]["model_calls"] == 3


def test_invalid_citation_is_removed(conn, indexed, monkeypatch):
    """模型编造的编号会被删除，只保留真实存在的证据编号。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {
        "检索规划助手": PLAN,
        "资料筛选助手": PICK,
        "知识库问答助手": {"answer": [["", "一句编造的引用 [99] 和真实引用 [1]"]],
                          "gaps": [], "conflicts": []},
    })

    events = _run(conn, "成本")
    answer = next(event for event in events if event["type"] == "answer")

    text = "".join(body for _, body in answer["answer"])
    assert "[99]" not in text
    assert "[1]" in text
    assert len(answer["citations"]) == 1


def test_budget_limits_sub_questions(conn, indexed, monkeypatch):
    """模型拆出 6 个子问题时只处理 4 个。"""
    _enable_local_model(conn)
    many = {"simple": False, "sub_questions": [
        {"question": f"子问题 {index}", "queries": ["成本"]} for index in range(6)]}
    _fake_model(monkeypatch, {"检索规划助手": many, "资料筛选助手": PICK,
                             "知识库问答助手": ANSWER})

    events = _run(conn, "成本")
    assert len(events[0]["sub_questions"]) == 4


def test_invalid_plan_falls_back_to_single_question(conn, indexed, monkeypatch):
    """拆解输出不是合法 JSON 时，退回用整句检索，流程仍能完成。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {"检索规划助手": "这不是 JSON",
                             "资料筛选助手": PICK, "知识库问答助手": ANSWER})

    events = _run(conn, "成本")
    assert events[0]["type"] == "plan"
    assert len(events[0]["sub_questions"]) == 1
    assert any(event["type"] == "answer" for event in events)


def test_read_failure_keeps_going(conn, indexed, monkeypatch):
    """读取原文失败时只记录失败步骤，不中断整个回答。"""
    calls = {"count": 0}

    def broken(connection, location_id, max_chars=None):
        calls["count"] += 1
        raise KeyError("未找到该文件")

    monkeypatch.setattr(agent.indexer, "location_text", broken)

    events = _run(conn, "成本")
    assert calls["count"] >= 1
    failed = [event for event in events if event["type"] == "step_done"
              and "读取失败" in event["summary"]]
    assert failed
    assert any(event["type"] == "answer" for event in events)
    assert events[-1]["type"] == "done"


def test_compose_accepts_string_answer(conn, indexed, monkeypatch):
    """模型把 answer 写成纯字符串时，按小标题拆段而不是退回模板。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {
        "检索规划助手": PLAN,
        "资料筛选助手": PICK,
        "知识库问答助手": {
            "answer": "## 总结\nA 方案成本更高 [1]\n\n## 风险\nA 的主要风险是工期延误 [3]",
        },
    })

    events = _run(conn, "成本")
    answer = next(event for event in events if event["type"] == "answer")

    assert answer["mode"] == "model"
    assert [title for title, _ in answer["answer"]] == ["总结", "风险"]
    assert "[1]" in answer["answer"][0][1]


def test_compose_accepts_plain_text(conn, indexed, monkeypatch):
    """模型完全不输出 JSON 时，直接按 Markdown 小标题拆段。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {
        "检索规划助手": PLAN,
        "资料筛选助手": PICK,
        "知识库问答助手": "## 总结\nA 方案成本更高 [1]\n## 说明\n依据成本记录 [2]",
    })

    events = _run(conn, "成本")
    answer = next(event for event in events if event["type"] == "answer")

    assert answer["mode"] == "model"
    assert len(answer["answer"]) == 2
    assert answer["citations"]


def test_no_evidence_with_model_reports_evidence_gap(conn, indexed, monkeypatch):
    """有模型但检索不到证据时，提示应为「没有检索到证据」而不是「未配置模型」。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {
        "检索规划助手": {"simple": False, "sub_questions": [
            {"question": "完全不存在的主题", "queries": ["zzz-不存在-zzz"]},
        ]},
        "资料筛选助手": {"picks": []},
        "知识库问答助手": ANSWER,
    })

    events = _run(conn, "完全不存在的主题")
    answer = next(event for event in events if event["type"] == "answer")

    assert answer["mode"] == "fallback"
    assert answer["note"] == agent.NO_EVIDENCE_NOTE
    assert answer["evidence"] == []


def test_fallback_note_mentions_missing_model(conn, indexed):
    events = _run(conn, "成本")
    answer = next(event for event in events if event["type"] == "answer")
    assert answer["note"] == agent.NO_MODEL_NOTE


def test_follow_up_is_rewritten_before_search(conn, indexed, monkeypatch):
    """追问先改写成独立问题，再用改写后的文本检索。"""
    _enable_local_model(conn)
    _fake_model(monkeypatch, {
        "问题改写助手": {"question": "Siganus oramin 的正选择分析结果"},
        "检索规划助手": {"simple": True},
        "资料筛选助手": PICK,
        "知识库问答助手": ANSWER,
    })

    events = _run(conn, "那它呢？", history=[{
        "question": "Siganus guttatus 和 Siganus oramin 的基因组研究有哪些主要发现？",
        "answer": "两种鱼都有染色体水平基因组，S. guttatus 的正选择分析识别出 mediated transport。",
    }])

    plan = events[0]
    assert plan["rewritten"] == "Siganus oramin 的正选择分析结果"
    assert plan["sub_questions"][0]["queries"] == ["Siganus oramin 的正选择分析结果"]


def test_overlap_detection():
    """同一文件同一分块或同一页视为重叠，读取时只保留一份。"""
    first = {"location_id": "loc_1", "chunk_id": "chk_1", "range": None}
    second = {"location_id": "loc_1", "chunk_id": "chk_1", "range": None}
    assert agent._overlaps(first, second)

    page_a = {"location_id": "loc_1", "chunk_id": "chk_2",
              "range": {"kind": "page", "page": 3}}
    page_b = {"location_id": "loc_1", "chunk_id": "chk_3",
              "range": {"kind": "page", "page": 3}}
    assert agent._overlaps(page_a, page_b)

    other = {"location_id": "loc_2", "chunk_id": "chk_4", "range": None}
    assert not agent._overlaps(first, other)

def test_fallback_does_not_mix_libraries(conn, tmp_path, indexed):
    other = tmp_path / "空库"
    other.mkdir()
    empty = store.add_source(conn, other)
    (tmp_path / "资料" / "调研.txt").write_text("样本量为 381 人。", encoding="utf8")
    scanner.scan_source(conn, indexed["source_id"])
    indexer.index_pending(conn, indexed["source_id"])
    assert agent.knowledge_pack.build(conn, "样本量是多少")["facts"]
    answer = next(event for event in _run(conn, "样本量是多少", source_id=empty["source_id"])
                  if event["type"] == "answer")
    assert "381" not in str(answer)
    assert not answer["citations"] and answer["gaps"]
