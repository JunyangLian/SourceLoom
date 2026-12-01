"""KM v0.1 数据 schema、切分泄漏与复核导出。"""

import csv

from benchmarks import km_dataset


def _record(**overrides):
    record = {
        "id": "a1", "task": "verifier", "language": "zh", "domain": "test",
        "doc_id": "d1", "family_id": "f1", "source": "public",
        "license": "CC-BY-4.0", "split": "train", "premise": "原文 70 个。",
        "claim": "共 70 个。", "query": "", "label": "supported",
        "provenance": "rule_verified", "annotator": "rule",
        "notes": "", "augmented": False, "parent_id": "",
    }
    record.update(overrides)
    return record


def test_schema_validation_and_label_sets():
    assert km_dataset.validate_record(_record()) == []
    assert "bad_label" in km_dataset.validate_record(
        _record(label="maybe"))
    assert "augmented_outside_train" in km_dataset.validate_record(
        _record(split="development", augmented=True))
    assert "missing:query" in km_dataset.validate_record(
        _record(task="aligner"))


def test_document_and_family_leak_detection():
    records = [_record(), _record(id="a2", split="development")]
    manifest = km_dataset.check(records)
    assert "doc_leak:1" in manifest["errors"]
    assert "family_leak:1" in manifest["errors"]
    assert manifest["ok"] is False


def test_frozen_test_must_be_human_verified():
    manifest = km_dataset.check([
        _record(split="frozen_test", provenance="llm_verified")])
    assert any(error.startswith("frozen_not_human") for error in manifest["errors"])


def test_build_seed_is_development_only():
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "seed.jsonl"
        manifest = km_dataset.build_seed(path)
    assert manifest["rows"] == 44
    assert manifest["splits"] == {"development": 44}
    assert manifest["provenance"] == {"rule_verified": 44}
    assert manifest["ok"] is True


def test_export_review_hides_model_label(tmp_path):
    records = [_record(), _record(id="a2", split="development")]
    out = tmp_path / "review.csv"
    km_dataset.export_review(records, "development", out)
    with out.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert "label" not in rows[0]
    assert rows[0]["reviewer_label"] == ""
    assert "supported" in rows[0]["allowed_labels"]


def test_import_review_converts_only_valid_rows(tmp_path):
    records = [_record(id="a1"), _record(id="a2"), _record(id="a3")]
    csv_path = tmp_path / "review.csv"
    csv_path.write_text(
        "id,reviewer_label,reviewer_note\n"
        "a1,supported,核对无误\n"
        "a2,,未填写\n"
        "a3,maybe,非法标签\n"
        "a9,supported,未知 id\n", encoding="utf-8")
    out = tmp_path / "gold.jsonl"
    summary = km_dataset.import_review(csv_path, records, out,
                                       split="frozen_test")
    assert summary["rows"] == 1
    imported = km_dataset.load(out)
    assert imported[0]["id"] == "a1"
    assert imported[0]["provenance"] == "human_verified"
    assert imported[0]["annotator"] == "human_reviewer"
    assert imported[0]["split"] == "frozen_test"
    assert imported[0]["notes"] == "核对无误"


def test_import_review_records_reviewer_id(tmp_path):
    records = [_record(id="a1")]
    csv_path = tmp_path / "review.csv"
    csv_path.write_text(
        "id,reviewer_id,reviewer_label,reviewer_note\n"
        "a1,reviewer-01,supported,核对无误\n", encoding="utf-8")
    out = tmp_path / "gold.jsonl"
    km_dataset.import_review(csv_path, records, out, split="frozen_test")
    assert km_dataset.load(out)[0]["annotator"] == "reviewer-01"


def test_check_review_accepts_clean_packet(tmp_path):
    records = [
        _record(id="a1"),
        _record(id="d1", split="development", doc_id="d2", family_id="f2",
                premise="完全不同的原文。", claim="不同的陈述。"),
    ]
    out = tmp_path / "review.csv"
    km_dataset.export_review(records, "development", out)
    result = km_dataset.check_review(out, records)
    assert result["rows"] == 1
    assert result["ok"] is True
    assert result["issues"] == []


def test_check_review_flags_ids_and_train_overlap(tmp_path):
    records = [
        _record(id="a1"),
        _record(id="d1", split="development", doc_id="d2", family_id="f2"),
        _record(id="d2", split="development", doc_id="d3", family_id="f3",
                premise="完全不同。", claim="不同陈述。"),
    ]
    csv_path = tmp_path / "review.csv"
    csv_path.write_text(
        "id,reviewer_id,reviewer_label,reviewer_note\n"
        "d1,,,\n"
        "d1,,,\n"
        "d9,,,\n", encoding="utf-8")
    result = km_dataset.check_review(csv_path, records)
    assert result["duplicate_ids"] == ["d1"]
    assert result["unknown_ids"] == ["d9"]
    assert [row["id"] for row in result["overlaps"]] == ["d1"]
    assert "duplicate_id:1" in result["issues"]
    assert "unknown_id:1" in result["issues"]
    assert "train_overlap:1" in result["issues"]
    assert result["ok"] is False


def test_export_review_stratified_sample_is_deterministic(tmp_path):
    labels = ["supported"] * 4 + ["contradicted"] * 4 + ["insufficient"] * 4
    records = [_record(id=f"a{index:02d}", label=label)
               for index, label in enumerate(labels)]
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    summary = km_dataset.export_review(records, "train", first, sample=6)
    km_dataset.export_review(records, "train", second, sample=6)
    assert summary["rows"] == 6
    assert first.read_bytes() == second.read_bytes()
    with first.open(encoding="utf-8-sig", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == 6
