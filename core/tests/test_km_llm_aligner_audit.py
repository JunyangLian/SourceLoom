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


def test_sample_by_label_supports_custom_labels():
    records = [_row(f"s{index}", "supported") for index in range(5)]
    records += [_row(f"c{index}", "contradicted") for index in range(5)]
    labels = ("supported", "contradicted", "insufficient")
    picked = audit.sample_by_label(
        records, {"supported": 2, "insufficient": 2}, seed=3, labels=labels)
    assert len(picked) == 2
    assert all(row["label"] == "supported" for row in picked)


def test_payload_truncates_and_keeps_id():
    record = {"id": "x", "premise": "a" * 900, "claim": "b" * 50}
    payload = audit._payload(record, ("premise", "claim"), limit=800)
    assert payload["id"] == "x"
    assert len(payload["premise"]) == 800
    assert payload["claim"] == "b" * 50


def test_load_ids_supports_csv_and_plain_lines(tmp_path):
    csv_path = tmp_path / "packet.csv"
    csv_path.write_text("id,task,language\nA1,verifier,zh\nA2,aligner,en\n",
                        encoding="utf-8")
    plain_path = tmp_path / "ids.txt"
    plain_path.write_text("B1\nB2\n", encoding="utf-8")
    assert audit.load_ids(csv_path) == {"A1", "A2"}
    assert audit.load_ids(plain_path) == {"B1", "B2"}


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
