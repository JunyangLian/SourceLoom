"""HANS 域外测试导入的纯逻辑。"""

import json

from benchmarks import km_dataset
from benchmarks import km_import_hans as hans


def _row(pair, gold, heuristic="lexical_overlap", premise="The dog runs .",
         claim="The dog runs ."):
    return {"pairID": pair, "gold_label": gold, "heuristic": heuristic,
            "subcase": "sub", "sentence1": premise, "sentence2": claim}


def test_convert_maps_binary_labels_and_passes_schema():
    record = hans.convert(_row("ex1", "entailment"))
    assert record["label"] == "supported"
    assert record["provenance"] == "human_verified"
    assert record["license"] == "MIT"
    assert record["split"] == "out_of_domain_test"
    assert km_dataset.validate_record(record) == []
    other = hans.convert(_row("ex2", "non-entailment"))
    assert other["label"] == "insufficient"


def test_convert_rejects_incomplete_rows():
    assert hans.convert(_row("ex1", "neutral")) is None
    assert hans.convert(_row("ex1", "entailment", premise="")) is None


def test_stratified_sample_is_balanced_and_deterministic():
    rows = []
    for heuristic in ("constituent", "lexical_overlap"):
        for gold in ("entailment", "non-entailment"):
            for index in range(4):
                rows.append(_row(f"{gold}-{heuristic}-{index}", gold, heuristic))
    first = hans.stratified_sample(rows, per_group=2)
    second = hans.stratified_sample(list(reversed(rows)), per_group=2)
    assert [row["pairID"] for row in first] == [row["pairID"] for row in second]
    assert len(first) == 8
    counts = {}
    for row in first:
        key = (row["gold_label"], row["heuristic"])
        counts[key] = counts.get(key, 0) + 1
    assert set(counts.values()) == {2}


def test_import_rows_writes_valid_records_and_merges(tmp_path):
    source = tmp_path / "hans.jsonl"
    source.write_text("\n".join(json.dumps(_row(f"ex{index}", gold))
                                for index, gold in
                                enumerate(["entailment", "non-entailment"] * 2))
                      + "\n", encoding="utf-8")
    base = tmp_path / "base.jsonl"
    base.write_text(json.dumps({
        "id": "b1", "task": "verifier", "language": "zh", "domain": "test",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "train", "premise": "原文。",
        "claim": "陈述。", "query": "", "label": "supported",
        "provenance": "rule_verified", "annotator": "rule",
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    out = tmp_path / "ood.jsonl"
    merged = tmp_path / "all.jsonl"
    summary = hans.import_rows(source, out, per_group=1, base=base,
                               merged_out=merged)
    assert summary["rows"] == 2
    assert summary["merged"]["rows"] == 3
    records = km_dataset.load(out)
    assert all(record["split"] == "out_of_domain_test" for record in records)
    assert all(km_dataset.validate_record(record) == [] for record in records)
    assert len({record["id"] for record in records}) == 2
