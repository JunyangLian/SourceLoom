"""独立 claim 集的预注册校验（不含模型）。"""

from benchmarks import independent_claims_eval as independent

FROZEN_HASH = "799284d93b9622f73ba88829fde73c3d2612e7f1a11299696f2fdf5d0d317dda"


def test_claims_are_frozen():
    assert independent.freeze_hash() == FROZEN_HASH, (
        "修改文档或陈述会使预注册哈希变化；应先新建版本，而不是改题")


def test_claims_shape_and_documents():
    pairs = independent.PAIRS
    assert len(pairs) == 44
    assert sum(1 for pair in pairs if pair[2] == 1) == 21
    assert sum(1 for pair in pairs if pair[2] == 0) == 23
    assert all(pair[0] in independent.DOCS for pair in pairs)
    assert len({pair[3] for pair in pairs}) >= 15


def test_deterministic_catches_missing_year_but_not_wrong_unit():
    doc = independent.DOCS["rice"]
    assert independent.base.deterministic(doc, "2023 年开展了该水稻试验。")[0] == 0
    assert independent.base.deterministic(doc, "施氮量为每亩 12 吨。")[0] == 1
