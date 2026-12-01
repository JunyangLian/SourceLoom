"""KM 训练脚本的纯函数：记录筛选、文本配对与指标。"""

import json

import pytest

from benchmarks import km_train


def _record(**overrides):
    record = {
        "id": "t1", "task": "verifier", "language": "zh", "domain": "test",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "train", "premise": "原文 70 个。",
        "claim": "共 70 个。", "query": "", "label": "supported",
        "provenance": "rule_verified", "annotator": "rule",
        "notes": "", "augmented": False, "parent_id": "",
    }
    record.update(overrides)
    return record


def test_select_records_filters_task_and_split(tmp_path):
    path = tmp_path / "data.jsonl"
    rows = [
        _record(),
        _record(id="t2", task="aligner", label="direct_support",
                query="问题"),
        _record(id="t3", split="development"),
    ]
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                              for row in rows) + "\n", encoding="utf-8")
    assert [row["id"] for row in
            km_train.select_records(path, "verifier", {"train"})] == ["t1"]
    aligner = km_train.select_records(path, "aligner", {"train"})
    assert [row["id"] for row in aligner] == ["t2"]


def test_select_records_rejects_bad_label(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text(json.dumps(_record(label="maybe"), ensure_ascii=False)
                    + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        km_train.select_records(path, "verifier", {"train"})


def test_texts_and_metrics():
    verifier = _record()
    assert km_train._texts(verifier, "verifier") == ("原文 70 个。", "共 70 个。")
    aligner = _record(task="aligner", query="问题", label="direct_support")
    text_a, text_b = km_train._texts(aligner, "aligner")
    assert text_a == "问题"
    # 候选知识必须在证据之前，截断时才不会丢标签信号
    assert text_b.startswith(aligner["claim"])
    assert "[证据]" in text_b
    metrics = km_train._metrics([0, 1, 1, 0], [0, 1, 0, 0],
                                ["supported", "contradicted"])
    assert metrics["accuracy"] == 0.75
    assert len(metrics["confusion"]) == 2
    assert set(metrics["labels"]) == {"supported", "contradicted"}
