"""HotpotQA partial_support 导入的纯逻辑。"""

import json

from benchmarks import km_dataset
from benchmarks import km_import_hotpot as hotpot


def _row(qid="q1", type_="bridge", answer="Alice", question=None):
    film, person = f"Film-{qid}", f"Person-{qid}"
    question = question or f"Who directed {qid}?"
    context = {
        "title": [film, person],
        "sentences": [[f"The film {qid} won an award."],
                      [f"Alice directed {qid} film."]],
    }
    return {
        "id": qid, "type": type_, "answer": answer, "question": question,
        "supporting_facts": {
            "title": [film, person],
            "sent_id": [0, 0],
        },
        "context": context,
    }


def test_convert_picks_supporting_fact_without_answer():
    record = hotpot.convert(_row())
    assert record["label"] == "partial_support"
    assert record["claim"] == "The film q1 won an award."
    assert record["query"] == "Who directed q1?"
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


def test_component_roots_merge_questions_sharing_paragraphs():
    def multi(qid, titles):
        context = {"title": list(titles),
                   "sentences": [[f"{title} text."] for title in titles]}
        context["sentences"][-1] = [f"Alice in {titles[-1]}."]
        return {"id": qid, "type": "bridge", "answer": "Alice",
                "question": "Who?", "supporting_facts": {
                    "title": list(titles), "sent_id": [0] * len(titles)},
                "context": context}

    rows = [multi("q1", ["A", "B"]), multi("q2", ["B", "C"]),
            multi("q3", ["D", "E"])]
    roots = hotpot.component_roots(rows)
    assert roots["q1"] == roots["q2"]
    assert roots["q1"] != roots["q3"]
    records, _ = hotpot.build(rows)
    splits = {record["id"]: record["split"] for record in records}
    assert splits["hotpot_q1"] == splits["hotpot_q2"]


def test_filter_train_dev_overlap_drops_shared_text():
    train = [{"id": "t1", "split": "train",
              "premise": "The film won an award.", "claim": "x", "query": "q"}]
    dev = [{"id": "d1", "split": "development",
            "premise": "The film won an award.", "claim": "y", "query": "q"}]
    kept, dropped = hotpot.filter_train_dev_overlap(train, dev)
    assert kept == []
    assert dropped[0]["id"] == "t1"


def test_filter_overlap_drops_train_rows_sharing_dev_text(tmp_path):
    base = [{
        "id": "b1", "task": "verifier", "language": "en", "domain": "x",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "development",
        "premise": "The film q1 won an award.", "claim": "The film q1 won an award.",
        "query": "", "label": "supported", "provenance": "rule_verified",
        "annotator": "rule", "augmented": False, "parent_id": "",
    }, {
        "id": "b2", "task": "verifier", "language": "en", "domain": "x",
        "doc_id": "d2", "family_id": "f2", "source": "public",
        "license": "CC-BY-4.0", "split": "development",
        "premise": "The film q2 won an award.", "claim": "The film q2 won an award.",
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
