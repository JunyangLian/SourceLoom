"""Task 50：三模式评测的确定性部分（不调用任何模型）。"""

import shutil
import tempfile
from pathlib import Path

from benchmarks import three_mode_eval as evaluator


def _run_standalone():
    folder = tempfile.mkdtemp(prefix="three-mode-test-")
    conn = evaluator.build_corpus(Path(folder) / "corpus")
    try:
        return evaluator.run(conn, modes=("standalone",))
    finally:
        conn.close()
        shutil.rmtree(folder, ignore_errors=True)


def test_f1_and_normalization_helpers():
    assert evaluator._norm("本次 实验。") == "本次实验"
    assert evaluator._number("70.0") == "70"
    assert evaluator._f1({"a"}, {"a"})["f1"] == 1.0
    assert evaluator._f1({"a"}, set())["f1"] == 0.0
    assert evaluator._f1(set(), set())["f1"] == 1.0


def test_model_parsers_normalize_payloads():
    numeric = evaluator.model_numeric(
        {"payload": {"items": [{"subject": "本次实验", "value": 70, "unit": "个"}]}})
    assert numeric == {("本次实验", "70", "个")}
    dedup = evaluator.model_dedup(
        {"payload": {"items": [{"a": "重复报告 v1.md", "b": "重复报告 v2.md"}]}})
    assert dedup == {("重复报告v1", "重复报告v2")}
    conflicts = evaluator.model_conflicts(
        {"payload": {"items": [{"subject": "本次实验", "values": [150, 70]}]}})
    assert conflicts == {("本次实验", "70", "150")}
    assert evaluator._structure_ok(
        "numeric_fact", {"payload": {"items": []}}) is True
    assert evaluator._structure_ok(
        "numeric_fact", {"payload": {"facts": []}}) is False


def test_standalone_tasks_on_controlled_corpus():
    rows = _run_standalone()["standalone"]["rows"]
    assert rows["numeric_fact"]["f1"] == 1.0
    assert rows["deduplication"]["f1"] == 1.0
    assert rows["conflict_analysis"]["f1"] == 1.0
    assert rows["knowledge_page"]["f1"] == 1.0
    assert rows["knowledge_page"]["citation_rate"] == 1.0
    assert rows["query_constraint"]["f1"] == 1.0
    for task in ("document_classification", "topic_tags", "qualifier_detection",
                 "method_extraction", "relation_discovery"):
        assert rows[task]["status"] == "no_deterministic_path"


def test_model_mode_pipeline_with_mock(monkeypatch):
    """Mock 只验证调用/解析/评分/Token 统计链路，不代表模型质量。"""

    def fake_call(settings, prompt, *, timeout=0.0):
        if "抽取带数值与单位的事实" in prompt:
            payload = {"items": [
                {"subject": "本次实验", "value": 70, "unit": "个"},
                {"subject": "本次实验", "value": 150, "unit": "个"},
                {"subject": "质控后", "value": 65, "unit": "个"},
                {"subject": "雌性样本", "value": 30, "unit": "个"},
                {"subject": "雄性样本", "value": 40, "unit": "个"},
                {"subject": "项目A的样本量", "value": 120, "unit": "例"},
                {"subject": "项目B的样本量", "value": 80, "unit": "例"},
                {"subject": "2017年汕头市数据", "value": 11, "unit": "个"},
            ]}
        elif "解析查询约束" in prompt:
            qid = next((key for key in ("q1", "q2", "q3", "q4", "q5")
                        if f"{key} =" in prompt), "q1")
            payload = {"items": [{"id": qid, "subjects": [], "predicates": [],
                                  "years": [], "qualifiers": {}}]}
        elif "内容重复的文档对" in prompt:
            payload = {"items": [{"a": "重复报告 v1.md", "b": "重复报告 v2.md"}]}
        else:
            payload = {"items": []}
        return {"ok": True, "payload": payload, "latency_ms": 10.0,
                "usage": {"input": 100, "output": 50}}

    monkeypatch.setattr(evaluator, "call_model", fake_call)
    result = evaluator.run_model_mode(
        "local", {"provider": "ollama", "model": "mock"}, timeout=1)
    assert result["rows"]["numeric_fact"]["f1"] == 1.0
    assert result["rows"]["deduplication"]["f1"] == 1.0
    assert result["rows"]["query_constraint"]["structure_success"] == 1.0
    assert result["input_tokens"] > 0 and result["output_tokens"] > 0


def test_strategy_prefers_deterministic_unless_model_clearly_better():
    supported = {"supported": True, "f1": 0.9, "status": "ok"}
    unsupported = {"supported": False, "f1": 0.0, "status": "no_deterministic_path"}
    assert evaluator.decide(supported, {"status": "ok", "f1": 0.95}, None) == \
        "deterministic_preferred"
    assert evaluator.decide(supported, {"status": "ok", "f1": 1.0}, None) == \
        "local_enhancement_optional"
    assert evaluator.decide(unsupported, {"status": "ok", "f1": 0.6}, None) == \
        "local_enhancement_optional"
    assert evaluator.decide(unsupported, None, None) == "insufficient_evidence"
