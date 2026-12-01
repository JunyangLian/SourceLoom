"""前提改写的守恒校验与增强数据构建（不访问网络）。"""

import json

from benchmarks import paraphrase_augment as augment


def test_validate_requires_numbers_and_units():
    original = "项目合同金额 480 万元，累计支出 300 万元，进度 75%。"
    ok, reason = augment.validate(
        original, "该项目合同额为 480 万元，已支出 300 万元，完成 75%。")
    assert ok, reason
    ok, reason = augment.validate(
        original, "该项目合同额为 480 万元，已支出 320 万元，完成 75%。")
    assert not ok
    assert reason == "number_mismatch"
    ok, reason = augment.validate(
        original, "项目合同金额 480，支出 300，进度 75%。")
    assert not ok
    assert reason == "unit_missing"


def test_build_augmented_replaces_only_premise(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    records = [
        {"id": "d1_00", "doc_id": "d1", "split": "train",
         "premise": "原文 70 个样本。", "claim": "共 70 个样本。",
         "label": 1, "category": "supported"},
        {"id": "d2_00", "doc_id": "d2", "split": "dev",
         "premise": "原文 30 个样本。", "claim": "共 30 个样本。",
         "label": 1, "category": "supported"},
        {"id": "d3_00", "doc_id": "d3", "split": "test",
         "premise": "原文 40 个样本。", "claim": "共 40 个样本。",
         "label": 1, "category": "supported"},
    ]
    (source / "train.jsonl").write_text(
        json.dumps(records[0], ensure_ascii=False) + "\n", encoding="utf-8")
    (source / "dev.jsonl").write_text(
        json.dumps(records[1], ensure_ascii=False) + "\n", encoding="utf-8")
    (source / "test.jsonl").write_text(
        json.dumps(records[2], ensure_ascii=False) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    manifest = augment.build_augmented(
        source, out, {"d1": "改写后仍为 70 个样本。"})
    assert manifest["train_original"] == 1
    assert manifest["train_augmented"] == 2
    rows = [json.loads(line) for line in
            (out / "train.jsonl").read_text(encoding="utf-8").splitlines()]
    assert {row["claim"] for row in rows} == {"共 70 个样本。"}
    assert {row["premise"] for row in rows} == {"原文 70 个样本。",
                                                "改写后仍为 70 个样本。"}
    assert rows[1]["id"] == "d1_00_p"
