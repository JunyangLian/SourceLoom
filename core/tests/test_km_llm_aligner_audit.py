"""Aligner 规则标签 LLM 抽检的纯逻辑（不联网）。"""

from benchmarks import km_llm_aligner_audit as audit


def _row(id, label):
    return {"id": id, "label": label, "split": "development",
            "source": "unit", "language": "zh", "query": "q", "claim": "c"}


def test_sample_by_label_is_deterministic_and_stratified():
    records = [_row(f"p{index}", "partial_support") for index in range(10)]
    records += [_row(f"d{index}", "direct_support") for index in range(10)]
    limits = {"partial_support": 3, "direct_support": 2}
    first = audit.sample_by_label(records, limits, seed=7)
    second = audit.sample_by_label(list(reversed(records)), limits, seed=7)
    assert [row["id"] for row in first] == [row["id"] for row in second]
    assert sum(1 for row in first if row["label"] == "partial_support") == 3
    assert sum(1 for row in first if row["label"] == "direct_support") == 2


def test_summarize_counts_confusion_and_missing():
    rows = [
        {"id": "1", "gold": "partial_support", "llm": "partial_support"},
        {"id": "2", "gold": "partial_support", "llm": "direct_support"},
        {"id": "3", "gold": "direct_support", "llm": None},
    ]
    summary = audit.summarize(rows)
    assert summary["rows"] == 3
    assert summary["missing"] == 1
    assert summary["agreement"] == 0.3333
    assert summary["per_label"]["partial_support"] == {
        "rows": 2, "agree": 1, "agreement": 0.5}
    assert summary["confusion"]["partial_support->direct_support"] == 1
