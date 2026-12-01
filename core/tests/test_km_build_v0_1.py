"""数据集合并脚本的幂等与重复 id 保护（不访问网络）。"""

import json

import pytest

from benchmarks import km_build_v0_1


def _write(path, records):
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n",
                    encoding="utf-8")


def test_build_merges_sources_in_fixed_order(tmp_path):
    for name in km_build_v0_1.SOURCES:
        _write(tmp_path / f"{name}.jsonl", [{"id": name}])
    result = km_build_v0_1.build(tmp_path, tmp_path / "out.jsonl")
    assert result["rows"] == len(km_build_v0_1.SOURCES)
    lines = (tmp_path / "out.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["id"] for line in lines] == list(
        km_build_v0_1.SOURCES)


def test_build_rejects_duplicate_ids(tmp_path):
    for name in km_build_v0_1.SOURCES:
        _write(tmp_path / f"{name}.jsonl", [{"id": "same-id"}])
    with pytest.raises(ValueError):
        km_build_v0_1.build(tmp_path, tmp_path / "out.jsonl")
