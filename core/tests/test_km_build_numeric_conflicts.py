"""数值冲突 hard negative 的纯逻辑（不读真实数据）。"""

from benchmarks import km_build_numeric_conflicts as numeric
from benchmarks import km_dataset


def _record(id="a1", query="NGC 6231 是什么？", claim="NGC 6231 是一个疏散星团。",
            label="direct_support", split="train"):
    return {
        "id": id, "task": "aligner", "language": "zh", "domain": "test",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": split, "premise": claim,
        "claim": claim, "query": query, "label": label,
        "provenance": "rule_verified", "annotator": "rule",
        "notes": "", "augmented": False, "parent_id": "",
    }


def test_increment_integer_and_decimal():
    assert numeric._increment("6231") == "6232"
    assert numeric._increment("6.7") == "7.7"


def test_conflict_record_changes_number_and_label():
    record = numeric.conflict_record(_record())
    assert record is not None
    assert record["claim"] == "NGC 6232 是一个疏散星团。"
    assert record["label"] == "constraint_mismatch"
    assert record["augmented"] is True
    assert record["parent_id"] == "a1"
    assert record["id"] == "a1_numconflict"
    assert km_dataset.validate_record(record) == []


def test_conflict_record_does_not_mutate_year_digits():
    record = _record(query="1936年1月发生了什么？", claim="1936年1月3日发生了某事。")
    conflict = numeric.conflict_record(record)
    assert conflict is not None
    assert conflict["claim"] == "1936年2月3日发生了某事。"
    assert conflict["notes"] == "number_conflict:1->2"


def test_conflict_record_rejects_year_and_missing_number():
    year = _record(query="2008 年发生了什么？", claim="2008 年举办了奥运会。")
    assert numeric.conflict_record(year) is None
    no_number = _record(query="谁导演了这部电影？", claim="张三导演了这部电影。")
    assert numeric.conflict_record(no_number) is None


def test_build_only_uses_train_direct():
    records = [_record(), _record(id="a2", split="development"),
               _record(id="a3", label="related_only")]
    conflicts, stats = numeric.build(records)
    assert [record["parent_id"] for record in conflicts] == ["a1"]
    assert stats["rows"] == 3
