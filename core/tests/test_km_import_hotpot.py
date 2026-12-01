"""HotpotQA partial_support 导入的纯逻辑。"""

import json

from benchmarks import km_dataset
from benchmarks import km_import_hotpot as hotpot


def _row(qid="q1", type_="bridge", answer="Alice", question="Who directed it?",
         facts=(("Film", 0), ("Person", 0)), answer_sentences=(1,)):
    context = {
        "title": ["Film", "Person"],
        "sentences": [["The film won an award."], ["Alice directed the film."]],
    }
    return {
        "id": qid, "type": type_, "answer": answer, "question": question,
        "supporting_facts": {
            "title": [title for title, _ in facts],
            "sent_id": [sent for _, sent in facts],
        },
        "context": context,
    }


def test_convert_picks_supporting_fact_without_answer():
    record = hotpot.convert(_row())
    assert record["label"] == "partial_support"
    assert record["claim"] == "The film won an award."
    assert record["query"] == "Who directed it?"
    assert record["provenance"] == "rule_verified"
    assert record["license"] == "CC-BY-SA-4.0"
    assert record["task"] == "aligner"
    assert km_dataset.validate_record(record) == []


def test_convert_rejects_comparison_and_both_answer_facts():
    assert hotpot.convert(_row(type_="comparison")) is None
    both = _row()
    both["context"]["sentences"] = [["Alice won."], ["Alice directed it."]]
    assert hotpot.convert(both) is None


def test_build_stats_and_deterministic_split():
    records, stats = hotpot.build([_row("q1"), _row("q2"), _row("q3")])
    assert len(records) == 3
    assert stats["rows"] == 3
    assert sum(1 for record in records if record["split"] == "train") + \
        sum(1 for record in records if record["split"] == "development") == 3
    assert hotpot.split_of("q1") == hotpot.split_of("q1")
    assert hotpot.split_of("q1") in {"train", "development"}


def test_filter_overlap_drops_train_rows_sharing_dev_text(tmp_path):
    base = [{
        "id": "b1", "task": "verifier", "language": "en", "domain": "x",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "development",
        "premise": "The film won an award.", "claim": "The film won an award.",
        "query": "", "label": "supported", "provenance": "rule_verified",
        "annotator": "rule", "augmented": False, "parent_id": "",
    }]
    records, _ = hotpot.build([_row("q1"), _row("q2")])
    for record in records:
        record["split"] = "train"
    kept, dropped = hotpot.filter_overlap(records, base)
    assert len(dropped) == 2
    assert kept == []


def test_sample_train_is_deterministic_and_capped():
    records, _ = hotpot.build([_row(f"q{index}") for index in range(10)])
    train = [record for record in records if record["split"] == "train"]
    assert len(train) >= 3
    first = hotpot.sample_train(train, 3)
    second = hotpot.sample_train(list(reversed(train)), 3)
    assert len(first) == 3
    assert [item["id"] for item in first] == [item["id"] for item in second]
    assert hotpot.sample_train(train, 0) == train


def test_import_rows_writes_valid_files(tmp_path):
    source = tmp_path / "hotpot.jsonl"
    source.write_text("\n".join(json.dumps(_row(f"q{index}"))
                                for index in range(10)) + "\n",
                      encoding="utf-8")
    base = tmp_path / "base.jsonl"
    base.write_text(json.dumps({
        "id": "b1", "task": "verifier", "language": "en", "domain": "x",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "train", "premise": "另 一 段。",
        "claim": "不 同。", "query": "", "label": "supported",
        "provenance": "rule_verified", "annotator": "rule",
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    summary = hotpot.import_rows(
        source, train_out=tmp_path / "train.jsonl",
        dev_out=tmp_path / "dev.jsonl", base=base,
        merged_out=tmp_path / "merged.jsonl")
    assert summary["rows"] == 10
    assert summary["train"] + summary["dev"] == 10
    assert summary["merged"]["rows"] == summary["train"] + 1
    for name in ("train.jsonl", "dev.jsonl", "merged.jsonl"):
        records = km_dataset.load(tmp_path / name)
        assert records
        assert all(km_dataset.validate_record(record) == []
                   for record in records)
