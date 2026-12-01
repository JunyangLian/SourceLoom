"""逐字支持样本构造的纯逻辑（不读真实数据）。"""

from benchmarks import km_build_verbatim as verbatim
from benchmarks import km_dataset


def _aligner(id, language, label, premise, claim):
    return {"id": id, "task": "aligner", "language": language,
            "domain": "cmrc2018", "doc_id": "d1", "family_id": "f1",
            "source": "cmrc2018", "license": "CC-BY-SA-4.0", "split": "train",
            "premise": premise, "claim": claim, "query": "谁获得博士学位？",
            "label": label, "provenance": "rule_verified",
            "annotator": "unit", "notes": "", "augmented": False,
            "parent_id": ""}


def test_convert_keeps_only_substring_direct_support():
    rows = [
        _aligner("a1", "zh", "direct_support", "张三于2001年获得博士学位。",
                 "张三于2001年获得博士学位。"),
        _aligner("a2", "zh", "related_only", "张三获得博士学位。", "李四获得学位。"),
        _aligner("a3", "zh", "direct_support", "张三获得博士学位。", "李四获得学位。"),
    ]
    records, stats = verbatim.convert(rows, {"zh": 5})
    assert [record["parent_id"] for record in records] == ["a1"]
    assert stats["zh"] == {"available": 1, "picked": 1, "supported": 1,
                           "contradicted": 0}
    record = records[0]
    assert record["task"] == "verifier"
    assert record["label"] == "supported"
    assert record["augmented"] is True
    assert record["split"] == "train"
    assert km_dataset.validate_record(record) == []


def test_convert_respects_language_limits():
    rows = [_aligner(f"a{index}", "zh", "direct_support", "句子内容。",
                     "句子内容。") for index in range(5)]
    records, stats = verbatim.convert(rows, {"zh": 2, "en": 1})
    assert len(records) == 2
    assert stats["zh"] == {"available": 5, "picked": 2, "supported": 2,
                           "contradicted": 0}


def test_require_pair_drops_claims_without_numbers():
    rows = [
        _aligner("a1", "zh", "direct_support", "张三于2001年获得博士学位。",
                 "张三于2001年获得博士学位。"),
        _aligner("a2", "zh", "direct_support", "张三获得博士学位。",
                 "张三获得博士学位。"),
    ]
    records, stats = verbatim.convert(rows, {"zh": 5},
                                      paired_contradicted=True,
                                      require_pair=True)
    assert len(records) == 2
    assert stats["zh"]["supported"] == 1
    assert stats["zh"]["contradicted"] == 1


def test_paired_contradicted_mutates_one_number():
    premise = "张三于2001年获得博士学位。"
    claim = "张三于2001年获得博士学位。"
    rows = [_aligner("a1", "zh", "direct_support", premise, claim)]
    records, stats = verbatim.convert(rows, {"zh": 1},
                                      paired_contradicted=True)
    assert len(records) == 2
    assert records[0]["label"] == "supported"
    assert records[1]["label"] == "contradicted"
    assert records[1]["claim"] == "张三于2002年获得博士学位。"
    assert stats["zh"]["contradicted"] == 1
    assert km_dataset.validate_record(records[1]) == []
