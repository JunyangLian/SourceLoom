"""合成 claim 数据生成器的结构、切分与清单校验。"""

import json

from benchmarks import synthetic_claims


def test_generate_splits_by_document_and_has_both_labels():
    splits = synthetic_claims.generate(20, seed=7)
    assert all(splits[name] for name in ("train", "dev", "test"))
    records = [record for rows in splits.values() for record in rows]
    assert {record["label"] for record in records} == {0, 1}
    ids = [record["id"] for record in records]
    assert len(ids) == len(set(ids)), "同一文档内 id 必须唯一"
    assert len({record["category"] for record in records}) >= 12


def test_premises_do_not_leak_across_splits():
    splits = synthetic_claims.generate(30, seed=11)
    premises = {name: {record["premise"] for record in rows}
                for name, rows in splits.items()}
    assert not premises["train"] & premises["dev"]
    assert not premises["train"] & premises["test"]
    assert not premises["dev"] & premises["test"]


def test_manifest_roundtrip_and_tamper_detection(tmp_path):
    splits = synthetic_claims.generate(10, seed=3)
    manifest = synthetic_claims.write_dataset(tmp_path, splits)
    assert not manifest["premise_overlap"]
    assert synthetic_claims.check_dataset(tmp_path)["ok"]
    path = tmp_path / "train.jsonl"
    rows = path.read_text(encoding="utf-8").splitlines()
    rows[0] = json.dumps({"id": "tampered"}, ensure_ascii=False)
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    result = synthetic_claims.check_dataset(tmp_path)
    assert not result["ok"]
    assert any("哈希不一致" in problem or "条数" in problem
               for problem in result["problems"])
